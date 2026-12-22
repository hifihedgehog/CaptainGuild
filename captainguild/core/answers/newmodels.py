"""Finding AI models that came out after this version of the bot, so a server can pick one without waiting for an update.

The service lists its models for free, and the bot asks once an hour. A model released on or after the day of the newest one this
version was built with is new, and older ones the version leaves out stay out. A command offers a new model once three things hold:

- The service says the model takes every effort level on the settings page, and a reply as long as the commands allow.
- The service's price page has its price. The cost log and the monthly budget run on prices, so a model without one waits for it.
- The model takes the command's own request, sent once with a question that needs no work and cut off after a few tokens. The service's
  free token count can't settle this: it passed a model that then turned down the real request.

Finding a model changes no server's settings. It joins the list on the settings page, and a command moves to it when someone picks it.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import Counter
from typing import Any, Awaitable, Callable

import anthropic

from ..outside import OutsideError
from . import engine, modelmaker
from .catalog import BUILT_IN, EFFORTS, Catalog, Found, Price

log = logging.getLogger(__name__)

LIST_PAGE = 1000  # the most the service lists at once
LIST_SECONDS = 60.0
PRICE_PAGE = "https://platform.claude.com/docs/en/about-claude/pricing.md"
PRICE_HOSTS = frozenset({"platform.claude.com"})
PRICE_PAGE_MAX = 4 * 1024 * 1024
DAY = 86400
PRICE_SECONDS = DAY  # how often a found model's price is read again
REFUSAL_SECONDS = DAY  # how long a command's refusal stands before the model is tried again, since support can arrive later
TRIAL_TOKENS = 8
TRIAL_SECONDS = 120
REPLY_TOKENS = max(engine.MAX_TOKENS, modelmaker.MAX_TOKENS)  # the longest reply any command asks for

Trial = Callable[[str, str], Awaitable[None]]  # (model, command). It raises what the service answers when the request doesn't go through.
Keep = Callable[[], Awaitable[None]]  # saves the catalog

# The service turned this request down. An account out of credit or past its spending limit gets a 400 as well, whatever the model.
REFUSALS = (anthropic.BadRequestError, anthropic.PermissionDeniedError, anthropic.NotFoundError)


async def trial(client: Any, *, model: str, **parts: Any) -> engine.Answer:
    """Send a command's request to a model once, with a question that needs no work, cut off after a few tokens. `parts` is what the
    command sends besides its prompt. The answer holds what the trial cost."""
    request = {**engine.round_request(model=model, system="Reply with OK.", **parts), "max_tokens": TRIAL_TOKENS}
    async with asyncio.timeout(TRIAL_SECONDS):
        response = await engine.final_message(client, **request, tool_choice={"type": "auto"}, messages=[{"role": "user", "content": "OK?"}])
    used = engine.tokens_used(response)
    return engine.Answer(status="ok", model=model, rounds=1, usage=Counter(used), billed=engine.token_cost(model, used))


# ---- the price page ----

# Each column of the price table by words from its heading, in the order Price.rates holds them. The page has other tables, for batches,
# fast mode and tools, with the same models at other prices. None of those has all four columns.
_COLUMNS = ("base input", "output token", "5m cache write", "cache hit")
_FOOTNOTE = re.compile(r"<sup>.*?</sup>")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_DOLLARS = re.compile(r"\$([0-9]+(?:\.[0-9]+)?)(?: USD)? ?/ ?MTok")
_UP_TO = re.compile(r"\(for prompts up to ([0-9,]+) tokens\)")
_OVER = re.compile(r"\(for prompts over ([0-9,]+) tokens\)")

Rows = list[tuple[str, tuple[float, ...] | None]]  # a row's name, and its prices, or None when one of them isn't a price


def _cells(line: str) -> list[str]:
    return [_LINK.sub(r"\1", _FOOTNOTE.sub("", cell)).strip() for cell in line.strip().strip("|").split("|")]


def price_rows(page: str) -> Rows:
    """The rows of the page's table of standard prices."""
    rows: Rows = []
    places: list[int] | None = None  # where the table being read has each column
    for line in page.splitlines():
        if not line.lstrip().startswith("|"):
            places = None
            continue
        cells = _cells(line)
        if places is None:
            heads = [cell.lower() for cell in cells]
            found = [next((at for at, head in enumerate(heads) if words in head), -1) for words in _COLUMNS]
            places = found if -1 not in found else []  # an empty list is a table of something else
        elif places and len(cells) > max(places) and not set(cells[0]) <= set("-: "):
            prices = [_DOLLARS.fullmatch(cells[at]) for at in places]
            rows.append((cells[0], tuple(float(price.group(1)) for price in prices) if all(prices) else None))
    return rows


def price_of(name: str, rows: Rows) -> Price | None:
    """A model's price from the rows that bear its name. A row can add a condition after the name. Prompt size is one the bot can price
    by. Any other, such as a date, takes the highest price in each column, so the estimate isn't low."""
    mine = [(row[len(name):].strip(), rates) for row, rates in rows if row == name or re.match(re.escape(name) + r" [(a-z]", row)]
    if not mine or any(rates is None for _, rates in mine):
        return None
    if len(mine) == 2:
        up_to, over = _UP_TO.fullmatch(mine[0][0]), _OVER.fullmatch(mine[1][0])
        if up_to and over and up_to.group(1) == over.group(1):
            return Price(mine[0][1], int(up_to.group(1).replace(",", "")), mine[1][1])
    return Price(tuple(max(column) for column in zip(*(rates for _, rates in mine))))


async def read_prices(outside: Any, names: dict[str, str]) -> Rows:
    """The price page's rows, or none when the page can't be read. `names` gives the built-in models the names the page has them under.
    Most of them have to show the price this version knows, or the columns aren't what the bot takes them for."""
    try:
        reply = await outside.get(PRICE_PAGE, max_bytes=PRICE_PAGE_MAX, hosts=PRICE_HOSTS)
    except OutsideError as error:
        log.warning("The AI price page couldn't be read: %s", error)
        return []
    rows = price_rows(reply.text()) if reply.status == 200 else []
    read = {model: price_of(name, rows) for model, name in names.items()}
    known = [model for model, price in read.items() if price is not None]
    agree = [model for model in known if read[model] == BUILT_IN[model]]
    if len(agree) * 2 <= len(known):
        log.warning("The AI price page answered %d, and %d of the %d built-in models on it have the price the bot knows, so it isn't used",
                    reply.status, len(agree), len(known))
        return []
    return rows


# ---- one look ----

def released(model: Any) -> float | None:
    """When a model came out, or None when the service doesn't know, which it shows as a date at the start of Unix time."""
    at = model.created_at
    return at.timestamp() if at is not None and at.year > 1970 else None


def fits(model: Any) -> bool:
    """Whether the service says a model takes every effort level and a reply as long as the commands allow. What it leaves out counts as no."""
    effort = getattr(model.capabilities, "effort", None)
    return (model.max_tokens or 0) >= REPLY_TOKENS and all(getattr(getattr(effort, level, None), "supported", False) is True for level in EFFORTS)


async def accepts(try_model: Trial, model: str, command: str, control: str | None) -> bool | None:
    """Whether a model takes a command's request, or None when a refusal says nothing about the model: the control, a built-in model the
    request works on, is turned down too, or the service runs none of those anymore."""
    try:
        await try_model(model, command)
        return True
    except REFUSALS as error:
        refusal = error
    compared = "the service runs no built-in model to compare it with"
    if control is not None:
        try:
            await try_model(control, command)
            log.info("%s can't be used for /%s: %s", model, command, refusal)
            return False
        except REFUSALS:
            compared = f"{control} was turned down too"
    log.warning("The AI service turned down /%s's request on %s. That doesn't settle whether the model can be used, since %s: %s", command, model, compared, refusal)
    return None


async def look(catalog: Catalog, client: Any, outside: Any, try_model: Trial, keep: Keep, *, commands: tuple[str, ...], now: float) -> None:
    """Ask the service for its models once, and get each new one as far as it goes. The catalog is saved after every trial, so no trial
    is paid for twice, and the next look carries on from there. Raises what the service raises when its list doesn't come."""
    listing = [model async for model in client.models.list(limit=LIST_PAGE, timeout=LIST_SECONDS)]
    names = {model.id: model.display_name for model in listing if model.id in BUILT_IN}
    if not names:
        log.warning("The AI service lists none of the models this version was built with, so there's nothing to tell new ones by")
        return
    dates = {model.id: released(model) for model in listing}
    if catalog.looked_at is None:
        catalog.undated = [model for model, date in dates.items() if date is None]
    catalog.since = max([catalog.since, *(dates[model] or 0.0 for model in names)])
    running = [model for model in listing if model.lifecycle != "retired"]  # a retired model stays on the list, and requests to it fail
    catalog.listed, catalog.looked_at = [model.id for model in running], now
    for model in reversed(listing):  # the service lists the newest first, and the catalog keeps them in the order they came
        date = dates[model.id]
        # By the day, since some release times are to the minute and others say midnight.
        new = date // DAY >= catalog.since // DAY if date is not None else model.id not in catalog.undated
        if new and model.lifecycle == "active" and model.id not in BUILT_IN and model.id not in catalog.found:
            catalog.found[model.id] = Found(model.display_name, now)
            log.info("The AI service has a new model: %s", model.id)
    control = min((model for model in names if model in catalog.listed), key=lambda model: BUILT_IN[model].rates, default=None)
    rows: Rows | None = None  # the price page, read once when a model needs it
    for model in running:
        found = catalog.found.get(model.id)
        if found is None:
            continue
        if found.price is None or now - found.priced_at >= PRICE_SECONDS:
            rows = await read_prices(outside, names) if rows is None else rows
            price = price_of(found.name, rows)
            if price is not None:
                found.price, found.priced_at = price, now
        untried = [command for command in commands if command not in found.accepted and now - found.refused.get(command, 0.0) >= REFUSAL_SECONDS]
        if not untried:
            continue
        found.waiting = "limits" if not fits(model) else "price" if found.price is None else "trial"
        if found.waiting != "trial":
            continue
        try:
            for command in untried:
                taken = await accepts(try_model, model.id, command, control)
                if taken:
                    found.accepted.append(command)
                    found.refused.pop(command, None)
                    log.info("%s is on offer for /%s", model.id, command)
                elif taken is False:
                    found.refused[command] = now
                await keep()
        except (anthropic.APIError, TimeoutError) as error:
            log.warning("Trying %s stopped partway, and the next look goes on with it: %s", model.id, error or type(error).__name__)
            continue
        if all(command in found.accepted or command in found.refused for command in commands):
            found.waiting = "" if found.accepted else "refused"
    await keep()
