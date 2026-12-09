// The courier's one job: once a minute, find the newest posts of each followed account and hand the new ones to Captain Guild.
//
// Each account's posts are found two ways: Reddit's list of the account's posts, and the newest posts of the communities the courier
// watches. An account that hides its posts from its profile leaves its list empty, and a Reddit search by its name finds nothing. Its
// posts still appear in the communities it posted them in. Only the followed accounts' posts are kept from a community's list.
//
// A post counts as handed over only when Discord took every part of it. Anything that fails stays unsent and is tried again on the
// next run. The bot ignores a post it already has, so sending one twice does no harm.
import { reddit, redis, settings } from "@devvit/web/server";
import type { Post } from "@devvit/web/server";
import { OLDEST_SECONDS, candidates, deliveryAddress, messagesFor, parseAccounts, parseCommunities, parseWebhookUrl, payloadFor, type Payload, type PostLike } from "../shared/protocol";
import { PRESET } from "./preset";

const BUDGET_MS = 20_000; // Reddit gives a request 30 seconds, and a run stops well short of that
const FETCH_TIMEOUT_MS = 8_000;
const LISTING = 25;
const COMMUNITY_LISTING = 100; // the most one request returns. A busy community takes about that many posts in half a day.
const DEEP_LISTING = 500; // once an hour, five requests reach back about three days, for a post that showed up late
const KEPT = 300; // how many handed-over posts are remembered for each account
const HOUR_MS = 60 * 60 * 1000;
const BEAT_KEY = "beat";
const DEEP_KEY = "deep";

function describe(error: unknown): string {
  if (!(error instanceof Error)) return String(error);
  const cause = error.cause instanceof Error ? ` (cause: ${error.cause.message})` : "";
  return `${error.name}: ${error.message}${cause}`;
}

function seconds(moment: Date): number {
  return Math.floor(moment.getTime() / 1000);
}

function wait(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

export async function deliverAll(): Promise<void> {
  const started = Date.now();
  const rawAddress = (await settings.get<string>("discordWebhookUrl")) || PRESET.webhook;
  const rawAccounts = (await settings.get<string>("accounts")) || PRESET.accounts;
  if (!rawAddress || !rawAccounts) return; // installed but not set up yet
  const webhook = parseWebhookUrl(rawAddress);
  const accounts = parseAccounts(rawAccounts);
  const communities = parseCommunities((await settings.get<string>("communities")) || PRESET.communities);
  // A run with nothing new says nothing, so one line an hour shows in the log that the courier is still running.
  if (started - Number((await redis.get(BEAT_KEY)) ?? 0) > HOUR_MS) {
    await redis.set(BEAT_KEY, String(started));
    const watching = communities.length > 0 ? `, and watching ${communities.map((community) => `r/${community}`).join(", ")}` : "";
    console.log(`deliver: running, and following ${accounts.map((account) => `u/${account}`).join(", ")}${watching}`);
  }
  // Once an hour the read reaches further back. A deeper read that fails is not tried again until the next hour, so the reads between stay at 100.
  const deep = communities.length > 0 && started - Number((await redis.get(DEEP_KEY)) ?? 0) > HOUR_MS;
  if (deep) await redis.set(DEEP_KEY, String(started));
  const watched = await watchedPosts(communities, accounts, deep ? DEEP_LISTING : COMMUNITY_LISTING);
  for (const account of accounts) {
    if (Date.now() - started > BUDGET_MS) {
      console.log("deliver: out of time, and the rest waits for the next run");
      return;
    }
    try {
      await deliverAccount(account, webhook, started, watched);
    } catch (error) {
      console.error(`deliver: u/${account} failed: ${describe(error)}`); // one account failing must not stop the others
    }
  }
}

type Watched = { posts: Post[]; read: boolean };

/** The followed accounts' posts among the newest posts of each watched community. Every other post is dropped here. `read` is true when at
 *  least one community answered. A community that fails is left out of this run. */
async function watchedPosts(communities: string[], accounts: string[], limit: number): Promise<Watched> {
  const followed = new Set(accounts.map((account) => account.toLowerCase()));
  const reads = await Promise.allSettled(
    communities.map((community) => reddit.getNewPosts({ subredditName: community, limit, pageSize: COMMUNITY_LISTING }).all()),
  );
  const watched: Watched = { posts: [], read: false };
  reads.forEach((outcome, index) => {
    if (outcome.status === "rejected") {
      console.error(`deliver: r/${communities[index]} could not be read: ${describe(outcome.reason)}`);
      return;
    }
    watched.read = true;
    watched.posts.push(...outcome.value.filter((post) => followed.has((post.authorName ?? "").toLowerCase())));
  });
  return watched;
}

/** Every post Reddit shows for the account: its own list together with what the watched communities show. */
async function postsOf(account: string, watched: Watched, first: boolean): Promise<Post[]> {
  try {
    return [...(await reddit.getPostsByUser({ username: account, sort: "new", limit: LISTING, pageSize: LISTING }).all()), ...watched.posts];
  } catch (error) {
    // The first look has to see the account's own list, or posts left out of it would later go out as new.
    if (first || !watched.read) throw error;
    console.error(`deliver: Reddit's list of u/${account}'s posts failed, and the watched communities stood in: ${describe(error)}`);
    return watched.posts;
  }
}

async function deliverAccount(account: string, webhook: URL, started: number, watched: Watched): Promise<void> {
  const name = account.toLowerCase();
  const sentKey = `sent:${name}`;
  const seededKey = `seeded:5:${name}`; // a new number here makes every account's first look, and its check, run again
  const first = !(await redis.get(seededKey));
  const posts = await postsOf(account, watched, first);

  if (first) {
    // The first look at an account. What is already there is remembered, so installing the courier floods nobody.
    const own = candidates(account, posts, 0);
    if (own.length > 0) {
      await redis.zAdd(sentKey, ...own.map((post) => ({ member: post.id, score: seconds(post.createdAt) })));
    }
    // The newest post goes out once all the same, as a check that the courier reaches the bot. The bot relays only posts made after it
    // began following the account, so an older one is taken in and goes no further. Until this check gets through, the first look repeats.
    // A post pinned to the account's profile leads Reddit's list whatever its age, so the newest is found by its time.
    const newest = own[own.length - 1];
    console.log(`deliver: Reddit shows for u/${account}: ${own.slice(-5).reverse().map((post) => `${post.id} ${post.createdAt.toISOString()}`).join(", ") || "no post"}`);
    if (newest && !(await send(webhook, payloadFor(newest as PostLike), started))) {
      console.error(`deliver: the first delivery for u/${account} did not get through, and it is tried again next minute`);
      return;
    }
    await redis.set(seededKey, String(Date.now()));
    console.log(`deliver: now following u/${account}, with ${own.length} earlier posts on record, and ${newest ? newest.id : "no post"} handed over as the check`);
    return;
  }

  // A post Reddit showed late, or one a failed run missed, still goes out while it is under two weeks old.
  const fresh = [];
  for (const post of candidates(account, posts, Date.now() / 1000 - OLDEST_SECONDS)) {
    const known = await redis.zScore(sentKey, post.id);
    if (known === undefined || known === null) fresh.push(post);
  }

  for (const post of fresh) {
    if (Date.now() - started > BUDGET_MS) return;
    const delivered = await send(webhook, payloadFor(post as PostLike), started);
    if (!delivered) return; // it stays unsent, and the later ones wait behind it so they arrive in order
    await redis.zAdd(sentKey, { member: post.id, score: seconds(post.createdAt) });
    console.log(`deliver: handed over ${post.id} from u/${account}`);
  }

  const count = await redis.zCard(sentKey);
  if (count > KEPT) await redis.zRemRangeByRank(sentKey, 0, count - KEPT - 1);
}

/** Posts every part of one delivery. True when Discord took them all. */
async function send(webhook: URL, payload: Payload, started: number): Promise<boolean> {
  for (const body of messagesFor(payload)) {
    let taken = false;
    for (let attempt = 0; attempt < 2 && !taken; attempt += 1) {
      if (Date.now() - started > BUDGET_MS) return false;
      let response: Response;
      try {
        response = await fetch(deliveryAddress(webhook), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
        });
      } catch (error) {
        console.error(`deliver: Discord could not be reached for ${payload.id}: ${describe(error)}`);
        return false;
      }
      if (response.status === 200 || response.status === 204) {
        taken = true;
      } else if (response.status === 429 && attempt === 0) {
        // Discord says how long to wait. The wait is taken when it fits in the time this run has left.
        const pause = Math.ceil(Number(response.headers?.get("retry-after") ?? "1") * 1000);
        if (!Number.isFinite(pause) || Date.now() - started + pause > BUDGET_MS) return false;
        await wait(pause);
      } else {
        console.error(`deliver: Discord answered ${response.status} for ${payload.id}`);
        return false;
      }
    }
    if (!taken) return false;
  }
  return true;
}
