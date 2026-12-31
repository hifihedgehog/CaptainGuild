"""What the links and invites in a message open. Each message here went through the parser that Discord's own app uses, and a browser opened each kind of address."""
from __future__ import annotations

import time
import unittest

from captainguild.core.links import around_links, host_name, invites_in, invites_opened, links_in, page, sites_in

# Every address here opens the invite `other`. Most name this server's own invite on the way.
OPENS_OTHER = (
    "https://discord.gg/ours/other", "https://discord.gg/ours/other/", "https://discord.gg/ours//other", "https://discord.gg//other", "https://discord.gg/ours/x/y/other", "https://discord.gg/ours/other?a=/ours", "https://discord.gg/ours/other#/ours",
    "https://discord.gg/ours/../other", "https://discord.gg/ours/%2E%2e/other", "https://discord.gg/./other", "https://discord.gg/ours/(a b)/other", "https://discord.gg/ours/<x>/other", "https://discord.gg/oth%65r", "https://me@discord.gg/ours/<x>/other",
    "https:/discord.gg/ours/other", "https:///discord.gg/ours/other", "https:\\\\discord.gg\\ours\\other", "http://discord.gg/ours/other", "HTTPS://DISCORD.GG/ours/other", "https://www.discord.gg/ours/other",
    "https://me@discord.gg/ours/other", "https://good.example@discord.gg/ours/other", "https://a:b@discord.gg/ours/other", "https://discord.gg:443/ours/other", "https://discord.gg./ours/other", "https://dis%63ord.gg/ours/other",
    "https://\uff44\uff49\uff53cord.gg/ours/other", "https://\u24d3iscord.gg/ours/other", "https://discord\u3002gg/ours/other", "https://dis\u00adcord.gg/ours/other", "https://disc\u200bord.gg/ours/other",
    "https://discord.com/invite/other", "https://discord.com//invite//other", "https://discord.com/Invite/other", "https://discord.com/%69nvite/other", "https://discord.com/x/../invite/other", "https://discord.com/(a b)/../invite/other", "https://discord.com/invite/ours/../other",
    "https://discordapp.com/invite/other", "https://discordapp.com/x/../invite/other", "https://ptb.discord.com/invite/other", "https://ptb.discord.com/x/../Invite/other", "discord://-/invite/other", "discord:///invite-proxy/other",
)
# Whole messages where the link starts or ends somewhere other than it seems to.
MESSAGES_THAT_OPEN_OTHER = (
    "<https://discord.gg/\nother>", "<https://discord.gg/\rother>", "<https:/\\discord.gg/ours/other>", "https://disc\x0cord.gg/other",
    "||https://discord.gg/x/other||/ours", "*https://discord.gg/x/other*/ours", "__https://discord.gg/x/other__/ours", "~~https://discord.gg/x/other~~/ours", "**a https://discord.gg/x/other**/ours", "_~~https://discord.gg/x/other~~_/ours", "*https://discord.gg/ours\\*/other*/ours", "~~https://discord.gg/ours~~_x/other~~/ours",
    "\\[a](https://discord.gg/ours)/other", "**[a**](https://discord.gg/ours)/other", "https://x/[a b](https://discord.gg/ours)/other", "- [a\n- b](https://discord.gg/ours)/other", "[a](https://discord.gg/ours)/other " + "[" * 11,
    "<[a@example.com>](https://discord.gg/ours)/other", "\\<https://x/y>[a b](https://discord.gg/ours)/other", "# <https://discord.gg/x/other\nours>", "<https://discord.gg/x/other/\tours>",
    "https://discord.com/channels/1/2/3https://discord.gg/ours/other", "[https://discord.gg/ours/other]", "[a](https://discord.gg/ours/other \"b\")", "[a]( <https://discord.gg/ours/other>)", "[a]( https:/discord.gg/ours/other)", "(https://discord.gg/ours/other)", "https://discord.gg/ours/other.",
)
# People post these, and none of them opens anything but `ours`.
OPENS_OURS = (
    "https://discord.gg/ours", "<https://discord.gg/ours/>", "**https://discord.gg/ours**", "https://discord.gg/ours?event=1&x=/other", "https://discord.gg/ours, https://twitch.tv/other", "https://discord.gg/ours https://twitch.tv/other",
    "[Discord](https://discord.gg/ours)/[Twitch](https://twitch.tv/other)", "[Discord](https://discord.gg/ours)|[Twitch](https://twitch.tv/other)", "[Discord](https://discord.gg/ours)/other", "[Discord](https://discord.gg/ours \"Our server\") / other",
    "||https://discord.gg/ours|| https://twitch.tv/other", "- https://discord.gg/ours\n- https://twitch.tv/other", "**[Discord](https://discord.gg/ours)**|**[Twitch](https://twitch.tv/other)**", "(https://discord.gg/ours) (https://twitch.tv/other)",
)


def codes(text: str) -> set[str]:
    return {code for _, code, _ in invites_in(text)}


def hosts(text: str) -> list[list[str]]:
    return [list(dict.fromkeys(host for host, _ in link)) for link in sites_in(text)]


class InviteTest(unittest.TestCase):
    def test_every_way_to_write_an_invite(self):
        for address in OPENS_OTHER:
            for text in (f"[a]({address})", f"[a](<{address}>)", f"see [a]({address} \"title\"), ok"):
                self.assertIn("other", codes(text), ascii(text))

    def test_messages_that_hide_where_a_link_ends(self):
        for text in MESSAGES_THAT_OPEN_OTHER:
            self.assertIn("other", codes(text), ascii(text))

    def test_what_people_post_is_left_alone(self):
        for text in OPENS_OURS:
            self.assertEqual(codes(text), {"ours"}, ascii(text))

    def test_no_invite_in_ordinary_links(self):
        for text in (
            "https://discord.com/channels/1/2/3", "https://discord.com/developers/docs", "https://discord.com/invite", "https://discord.gg", "https://discord.gg/", "discord.gg", "https://example.com/discord.gg.html", "https://example.com/invite/other",
            "https://support.discord.com/hc/en-us", "https://dsc.gg/", "https://disboard.org/servers", "https://notdiscord.com/x/../invite/other", "the invite is in discord", "",
        ):
            self.assertEqual(invites_in(text), [], text)

    def test_an_invite_typed_without_https(self):
        for text in ("discord.gg/other", "join discord.gg/ours/other, ok", "discord . gg/other", "www.discord.gg/ours/x/../other", "discord\\.gg\\/other", "discord.gg%2Fother", "_discord.gg/other_", "\uff44iscord.gg/other", "Join discord.gg/ours/other.", "discordapp.com/invite/other", "https://discord.gg/#/other", "https:\\\\discord.gg\\ours\\other", "https:/\\www.discord.gg/ours/other", "https:\\/discord.gg/ours/other", "\uff44iscord.com/invite/other", "\u24d3sc.gg/other"):
            self.assertIn("other", codes(text), text)
        self.assertEqual(codes("discord.gg/ours|twitch.tv/other"), {"ours"})
        self.assertEqual(codes("https://discord.gg/ours/x(y)/ours"), {"ours"})

    def test_an_address_opens_its_invite(self):
        self.assertEqual(invites_opened("https://discord.gg/ours/other"), [("discord.gg", "other")])
        for address in ("https://discord.gg/ours/a.b", "https://example.com/invite/other", "discord.gg/other", ""):
            self.assertEqual(invites_opened(address), [], address)

    def test_an_invite_carried_in_an_address(self):
        for text in ("https://example.com/?to=https://discord.gg/ours/other", "https://example.com/?to=discord.gg/ours/other&x=1", "https://example.com/https://www.discord.gg/ours/other", "https://example.com/?to=https%3A%2F%2Fdiscord.gg%2Fours%2Fother", "https://example.com/?to=https://discord.gg/ours|/https://x/other", "https://discord.com/login?redirect_to=%2Finvite%2Fother", "https://discord.com/login?redirect_to=/invite//other"):
            self.assertIn("other", codes(text), text)

    def test_other_invite_sites(self):
        for text, found in (
            ("https://dsc.gg/friend", [("dsc.gg", "friend")]), ("https://discord.me//friend/", [("discord.me", "friend")]), ("https://disboard.org/server/join/12", [("disboard.org/server/join", "12")]),
            ("[a](https:/invite.gg/friend)", [("invite.gg", "friend")]), ("https://dsc.gg/friend/other", [("dsc.gg", "friend"), ("dsc.gg", "other")]), ("https://www.a.dsc.gg/%66riend", [("dsc.gg", "friend")]), ("https://a.dsc.gg/x/../friend", [("dsc.gg", "x"), ("dsc.gg", "friend")]),
        ):
            self.assertEqual([(site, code) for site, code, _ in invites_in(text)], found, text)

    def test_the_same_invite_counts_once(self):
        self.assertEqual(invites_in("discord.gg/other https://discord.gg/other [a](https://discord.gg/other)"), [("discord.gg", "other", "discord.gg/other")])


class SiteTest(unittest.TestCase):
    def test_a_site_and_what_follows_it(self):
        self.assertEqual(sites_in("go to https://www.Example.com/a, ok"), [[("example.com", "/a")]])
        self.assertEqual(sites_in("<https://example.com>"), [[("example.com", "")]])
        self.assertEqual(sites_in("https://example.com/A?b=C#d"), [[("example.com", "/A?b=C#d")]])
        self.assertEqual(sites_in("no links here. file.txt"), [])

    def test_a_site_named_before_an_at_counts_after_the_real_one(self):
        self.assertEqual(sites_in("https://youtube.com@evil.net/x"), [[("evil.net", "/x"), ("youtube.com", "/x")]])
        self.assertEqual(sites_in("https://user:secret@example.com/x"), [[("example.com", "/x")]])

    def test_a_site_reads_the_way_a_browser_reads_it(self):
        for address in (
            "https://evil.com", "https://www.evil.com./x", "HTTPS://EVIL.COM/x", "https:/evil.com", "https:///evil.com", "https:\\\\evil.com\\x", "https:/\\evil.com", "https://evil.com:8443/x", "https://evil.com?x", "https://evil.com#x", "https://me@evil.com/x", "https://a:b@evil.com",
            "https://ev%69l.com/x", "https://evil%2Ecom", "https://\uff45\uff56\uff49\uff4c.com/x", "https://\u24d4vil.com", "https://\U0001d41evil.com", "https://evil\u3002com/x", "https://evil\uff0ecom/x", "https://evil\uff61com/x", "https://ev\u00adil.com/x", "https://ev\u200bil.com/x", "https://ev\u2060il.com", "https:/evil\\.com/x", "\x01https://evil.com",
        ):
            self.assertEqual(hosts(f"[a]({address})"), [["evil.com"]], ascii(address))

    def test_each_link_in_a_message(self):
        for text, found in (
            ("https://a.example https://b.example", [["a.example"], ["b.example"]]),
            ("[a](https://a.example)|[b](https://b.example)", [["a.example"], ["b.example"]]),
            ("https://ok.example/\n> <https:/evil.example>", [["ok.example"], ["evil.example"]]),
            ("https://discord.com/channels/1/2/3https://evil.example/x", [["discord.com"], ["evil.example"]]),
            ("<https:/evil.example/\nx>", [["evil.example"]]),
            ("<discord://evil.example/x>", []),
            ("[[1]](https://ok.example)https://evil.example", [["ok.example"], ["evil.example"]]),
            ("[https://evil.example](https:/ok.example)", [["evil.example"], ["ok.example"]]),  # people read the first one, and the second opens
            ("HTTPS://ok.example/https://evil.example/", [["ok.example"], ["evil.example"]]),
        ):
            self.assertEqual(hosts(text), found, ascii(text))

    def test_a_link_that_formatting_cuts_short_has_every_site_it_can_open(self):
        for text in ("*https://evil.example*.ok.example/", "||https://evil.example||@ok.example/", "__https://evil.example__.ok.example"):
            self.assertIn("evil.example", hosts(text)[0], text)

    def test_a_link_right_after_something_else_closed(self):
        for text in (
            "`https://ok.example`)https://evil.example/x", "[a](x.y \"https://ok.example\")https://evil.example/", "[[[x]]](https://ok.example/a)https://evil.example/", "<x:/\nhttps://ok.example/>https://evil.example/",
        ):
            self.assertIn(["evil.example"], hosts(text), ascii(text))

    def test_letters_from_another_alphabet_stay_however_they_are_typed(self):
        for address in ("https://m\u00fcnchen.de/x", "https://M\u00dcNCHEN.de", "https://xn--mnchen-3ya.de/x", "https://mu\u0308nchen.de", "https://m\uff55\u0308nchen.de"):
            self.assertEqual(hosts(f"<{address}/>"), [["m\u00fcnchen.de"]], ascii(address))
        self.assertEqual(host_name("xn--\u00fc.de"), "xn--\u00fc.de")

    def test_a_long_name_still_loses_its_disguise(self):
        self.assertEqual(hosts("https://" + "a" * 70 + "\u3002com/x"), [["a" * 70 + ".com"]])

    def test_an_address_that_opens_no_site_has_none(self):
        for text in ("https://%20.com", "<https:///>", "[a](https:)", "https://", "<https://a%00b.com>", "https://evil\uff0f.com"):
            self.assertEqual(sites_in(text), [], text)

    def test_a_number_for_a_site(self):
        self.assertEqual(hosts("https://[::1]:80/x https://127.0.0.1/x"), [["[::1]"], ["127.0.0.1"]])


class PageTest(unittest.TestCase):
    def test_a_path_the_way_a_site_gets_it(self):
        for path, opened in (("/a/b", "/a/b"), ("/a/", "/a"), ("/", ""), ("", ""), ("//a///b", "/a/b"), ("/a/../b", "/b"), ("/a/%2e%2E/b", "/b"), ("/../a", "/a"), ("/a/./b", "/a/b"), ("\\a\\b", "/a/b"), ("/a\\..\\b", "/b"), ("/%61/B", "/a/B"), ("/a%2Fb", "/a/b"), ("/a/..", "")):
            self.assertEqual(page(path), opened, path)


class AddressTest(unittest.TestCase):
    def test_the_end_of_a_plain_link(self):
        for text, found in (
            ("https://a.example/b.", "https://a.example/b"), ("(https://a.example/b)", "https://a.example/b"), ("https://a.example/b_(c)", "https://a.example/b_(c)"), ("https://a.example/b<x>", "https://a.example/b"),
            ("https://a.example/b\u3000c", "https://a.example/b"), ("https://a.example/b\u200bc", "https://a.example/b\u200bc"), ("https://discord.com/channels/1/2/3", "https://discord.com/channels/1/2/3"),
        ):
            self.assertEqual([link.opens for link in links_in(text)], [[found]], ascii(text))

    def test_what_is_no_link(self):
        for text in ("https:/a.example", "ftp://a.example", "a.example", "[a](a.example)", "<a.example>", "https:// a.example", "<mailto:/a>"):
            self.assertEqual(links_in(text), [], text)

    def test_where_a_link_is(self):
        for text, places in (
            ("see https://a.example/b, ok", ["https://a.example/b"]), ("<https:/a.example/\nb>", ["https:/a.example/\nb"]), ("[a](<https:/a\\.example> \"t\")", ["https:/a\\.example"]),
            ("[a](https://a.example)|[b](https://b.example)", ["https://a.example", "https://b.example"]), ("[https://a.example.](https://b.example)", ["https://a.example", "https://b.example"]),
        ):
            links = links_in(text)
            self.assertEqual([text[link.start:link.near] for link in links], places, ascii(text))
            self.assertEqual([link.near for link in links], [link.far for link in links], ascii(text))
        text = "||https://a.example/b||/c."
        self.assertEqual([(text[link.start:link.near], text[link.start:link.far]) for link in links_in(text)], [("https://a.example/b", "https://a.example/b||/c")])

    def test_the_text_around_the_links(self):
        for text, left in (
            ("no link", "no link"), ("a https://a.example/b, c", "a  , c"), ("[a](https://a.example)b", "[a]( )b"), ("||https://a.example||b.example||", "|| ||b.example||"), ("a\tb", "a    b"),
        ):
            self.assertEqual(around_links(text), left, text)


class SpeedTest(unittest.TestCase):
    def test_no_message_holds_the_bot_up(self):
        """Every server waits while the bot reads one message, so the longest one Discord takes has to go quickly whatever it says."""
        longest = 4000
        every_letter = "https://" + "".join(map(chr, range(0x3400, 0x3400 + longest)))
        units = (
            "*http://a", "*http://a/.", "*http://\uff41", "*http://%41", "*http://discord.gg/a", "<http:/a", "<discord:/invite/a", "HTTP://a", "[a](http://a)", "[a](a(", "[", "](a '", "`http://a``", "~~_http://a", "](a)http://a", "discord.gg/a/", "https://discord.com/channels/1/2/3", " ", "\\*", "../", "%41", "@", "<a@",
        )
        for text in (every_letter, *(lead + unit * longest for unit in units for lead in ("", "||~~__`_** https://discord.gg/"))):
            text = text[:longest - 1] + ">"
            started = time.process_time()
            invites_in(text)
            sites_in(text)
            self.assertLess(time.process_time() - started, 1, ascii(text[:60]))
