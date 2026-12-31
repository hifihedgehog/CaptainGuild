"""What the links and invites in a message open, read the way Discord and a browser read them.

A filter that reads an address any other way than a browser does can be walked around: https://discord.gg/a/b opens the invite b, a browser
drops a line break and steps back at /../, and a full-width letter in a site's name is the plain one. Where formatting around a link leaves
more than one way to read it, every way counts.
"""
from __future__ import annotations

import functools
import re
import string
import unicodedata
from bisect import bisect_left
from collections.abc import Callable
from itertools import chain
from typing import NamedTuple
from urllib.parse import unquote

import idna

DISCORD_INVITE_SITES = ("discord.gg", "discord.com/invite", "discordapp.com/invite")
# Other invite sites, with what comes before the code in their addresses.
_OTHER_INVITE_SITES = {"dsc.gg": "", "discord.me": "", "discord.io": "", "discord.li": "", "discordy.com": "", "invite.gg": "", "disboard.org": "/server/join"}

# An invite as typed, with or without https://. Doubled slashes and backslashes still reach the invite in a browser. One behind /#/ doesn't, and people read it all the same.
_TYPED_INVITE = re.compile(
    r"(?:https?:[/\\]+)?(?:www\.)?(discord(?:app)?\.com[/\\]+invite|discord\s?\.\s?gg|dsc\.gg|discord\.me|discord\.io|discord\.li|discordy\.com|invite\.gg|disboard\.org[/\\]+server[/\\]+join)"
    r"(?:/+#)?[/\\]+([a-zA-Z0-9-]+)", re.IGNORECASE)
_CODE = re.compile(r"[a-zA-Z0-9-]+")
_INVITE_PATH = re.compile(r"[/\\]invite(?:-proxy)?[/\\]+([a-zA-Z0-9-]+)", re.IGNORECASE)
# An invite inside the address of a site that forwards to it, such as https://example.com/?to=https://discord.gg/a/b.
_CARRIED_INVITE = re.compile(r"[=&?/\\]https?:[/\\]+(?:www\.)?discord\.gg\.?(?::\d*)?[/\\]([^?#&\s<]*)", re.IGNORECASE)
# One typed without https://, or with backslashes after it. It's no link to Discord, and whoever copies it into a browser opens the last part all the same.
_BARE_INVITE = re.compile(r"(?:(?<![\w./\\-])|(?<=:\\\\)|(?<=:/\\)|(?<=:\\/))(?:www\.)?discord\s?\.\s?gg[/\\]([\w.%/\\-]+)", re.IGNORECASE)

# What counts as a space in Discord's rules. A plain link ends at one.
_SPACE = "\t\n\x0b\x0c\r \xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_CONTROLS = "".join(map(chr, range(33)))
_HIDDEN = re.compile(rf"\\([^0-9A-Za-z{_SPACE}])")
# The three ways a link starts: <address>, a plain address and [name](address "title"). A backslash hides the mark after it.
_START = re.compile(rf"\\[^0-9A-Za-z{_SPACE}]|<[^:<> ]+:/|https?://(?=[^{_SPACE}<])|\[", re.IGNORECASE)
_PLAIN_END = re.compile(rf"[{_SPACE}<]")
_ANGLED_END = re.compile("[ >]")
_PLAIN = re.compile(rf"https?://[^{_SPACE}<]+", re.IGNORECASE)
_ANGLED = re.compile("<([^:<> ]+:/)")
_EMAIL = re.compile(rf"<[^{_SPACE}<>@]+@[^{_SPACE}<>@]+>")
# What follows the name in a [name](address "title") link. Brackets in the address can hold spaces.
_BEFORE_TARGET = rf"\]\([{_SPACE}]*+<?"
_IN_TARGET = rf"(?:\([^)]*\)|[^{_SPACE}\\()]|\\.)"
_TARGET = rf"{_BEFORE_TARGET}(?P<target>{_IN_TARGET}*?)>?(?:[{_SPACE}]++['\"][\s\S]*?['\"])?[{_SPACE}]*+\)"
_NAMED = re.compile(rf"\[(?P<name>(?:[^\[\]\n]|\[[^\[\]\n]{{0,90}}\])*+){_TARGET}")
# These find overlapping ones, since what came before decides which of them Discord sees.
_EACH_TARGET = re.compile(rf"(?=({_TARGET}))")
_EACH_OPEN_TARGET = re.compile(rf"(?={_BEFORE_TARGET}(?P<target>{_IN_TARGET}*+))")
# Discord ends a link to one of its channels after the channel or the message, whatever follows.
_CHANNEL = re.compile(r"https://(?:(?:canary\.|ptb\.)?discord(?:app)?.com|staging\.discord\.co)/channels/(?:\d+|@me)(?:/(?:\d+|[a-zA-Z-]+)){0,2}", re.ASCII)
_MARK = re.compile(r"(?<!\\)(\\*)(\*+|_+)|~~(?!_)|\|\||`+")

# The scheme, and the site with any login before it.
_ADDRESS = re.compile(r"(https?|discord):[/\\]*([^/\\?#]*)", re.IGNORECASE)
# A browser opens no site with one of these in its name.
_NOT_IN_A_HOST = re.compile(r"[\x00-\x20\x7f#/:<>?@\[\\\]^|%]")


def decoded(text: str) -> str:
    """Percent escapes undone, since a browser undoes them and a filter has to read what it reads."""
    return unicodedata.normalize("NFC", unquote(text))


@functools.lru_cache(maxsize=8192)
def _host_letter(letter: str) -> str:
    try:
        return idna.uts46_remap(letter, std3_rules=False)
    except idna.IDNAError:
        return letter  # a browser opens no site with this in its name


def unmasked(text: str) -> str:
    """Text with the letters a browser reads in a site's name: full-width and circled ones are plain, other full stops are dots, invisible ones are gone."""
    return text if text.isascii() else unicodedata.normalize("NFC", "".join(letter if letter.isascii() else _host_letter(letter) for letter in text))


def _reads_brackets(text: str) -> bool:
    """Whether Discord looks for [name](address) links in all of this text. It gives up where brackets are deep or crowded."""
    depth = deep = crowd = 0
    for letter in text:
        deep = deep + 1 if depth >= 2 else 0
        if letter == ")":
            crowd = 0
        elif letter in "[](":
            crowd += 1
            depth += (letter == "[") - (letter == "]" and depth > 0)
        if depth > 10 or deep > 100 or crowd > 200:
            return False
    return True


def _trimmed(address: str) -> str:
    """A plain link without the punctuation after it. Discord leaves out one closing bracket too, when nothing in the link opened it."""
    address = address.rstrip(".,:;\"']")
    closing = len(address) - len(address.rstrip(")"))
    return address[:-1] if closing > address.count("(") else address


def _closing_marks(text: str) -> list[tuple[int, list[int]]]:
    """For each kind of formatting in the text, where its first mark ends and every place it can close."""
    places: dict[str, list[int]] = {}
    for mark in _MARK.finditer(text):
        run = mark[2]
        if run is None:
            places.setdefault("`" if mark[0][0] == "`" else mark[0], []).append(mark.start())
            continue
        hidden = len(mark[1]) % 2  # a backslash hides the mark after it
        at, size = mark.start(2) + hidden, len(run) - hidden
        if size > 1:
            places.setdefault(run[0] * 2, []).append(at)
        # A single _ doesn't close in the middle of a word.
        if size % 2 and (run[0] == "*" or size > 1 or not re.match(r"[0-9A-Za-z]", text[mark.end():mark.end() + 1])):
            places.setdefault(run[0], []).append(at)
    return [(text.index(kind) + len(kind), at) for kind, at in places.items()]


def _next_end(pattern: re.Pattern[str], text: str) -> Callable[[int], int]:
    """Finds where a link that starts here ends: at the next match, or with the text. Asked from left to right, it reads no stretch of text twice."""
    found = -1

    def end(start: int) -> int:
        nonlocal found
        if found < start:
            match = pattern.search(text, start)
            found = match.start() if match else len(text)
        return found
    return end


class Link(NamedTuple):
    """A link in a text: where it starts, the nearest and the furthest place where it can end, and each address it can open. It has more than one where formatting around it can end it early."""

    start: int
    near: int
    far: int
    opens: list[str]


def tidied(text: str) -> str:
    """What Discord does to a text before it looks for links. The places in a `Link` are places in this."""
    return re.sub(r"\r\n?", "\n", text).replace("\f", "").replace("\t", "    ")


def links_in(text: str) -> list[Link]:
    """The links in this text, from first to last."""
    if ":" not in text:
        return []
    text = tidied(text)
    found: dict[int, dict[str, int]] = {}  # where a link starts, and each address it can open with where that ends

    def add(at: int, typed: str, address: str | None = None) -> None:
        whole = (typed if address is None else address).replace("\n", "").strip(_CONTROLS)  # a browser drops these
        if _ADDRESS.match(whole):
            found.setdefault(at, {})[whole] = at + len(typed)

    # A link inside something that opened before it can end where that ends. What follows is then read afresh.
    outer: dict[int, int] = {}  # where it ends, and where it opened
    for link in _EACH_OPEN_TARGET.finditer(text):
        target = link["target"].removesuffix(">")
        add(link.start("target"), target, _HIDDEN.sub(r"\1", target))
    angled_end = _next_end(_ANGLED_END, text)
    angled: dict[int, int] = {}
    for link in _ANGLED.finditer(text):
        end = angled_end(link.end())
        if link.end() < end < len(text) and text[end] == ">":
            add(link.start(1), text[link.start(1):end])
            angled[link.start()] = end + 1
            outer[end + 1] = min(link.start(), outer.get(end + 1, link.start()))
    for link in chain(_EACH_TARGET.finditer(text), _EMAIL.finditer(text)):
        end = link.end(1) if link.re is _EACH_TARGET else link.end()
        outer[end] = min(link.start(), outer.get(end, link.start()))
    waiting = sorted(((opened, end) for end, opened in outer.items()), reverse=True)
    inside: set[int] = set()
    marks = _closing_marks(text)

    def early_ends(start: int, stop: int) -> list[int]:
        while waiting and waiting[-1][0] < start:
            inside.add(waiting.pop()[1])
        inside.difference_update([end for end in inside if end <= start])
        ends = {end for end in inside if end < stop}
        for opened, places in marks:
            index = bisect_left(places, start)
            if opened <= start and index < len(places) and places[index] < stop:
                ends.add(places[index])
        return sorted(ends)

    plain_end = _next_end(_PLAIN_END, text)
    brackets = "](" in text and _reads_brackets(text)
    position = run_stop = 0
    while piece := _START.search(text, position):
        start, position = piece.start(), piece.end()
        if text[start] == "\\":
            continue
        if text[start] in "hH":
            stop = run_stop = plain_end(start)
            ends = early_ends(start, stop)
            if (channel := _CHANNEL.match(text, start)) and channel.end() < stop:
                ends = sorted([*ends, channel.end()])
            add(start, _trimmed(text[start:stop]))
            for end in ends:
                add(start, _trimmed(text[start:end].rstrip("~")))  # ~~ closes in front of a _ only where the _ closes too
            # In capitals it's an address to people and plain text to Discord, which looks for links inside it.
            position = start + 5 if not text.startswith("http", start) else ends[0] if ends else stop
            continue
        named = _NAMED.match(text, start) if text[start] == "[" and brackets else None
        stop = named.end() if named else angled.get(start, start)
        if stop == start or early_ends(start, stop) or "\n" in text[start:stop] or start < run_stop < stop:
            position = start + 1  # not a link, or not surely one
            continue
        position = stop
        if named:
            for link in _PLAIN.finditer(text, *named.span("name")):
                add(link.start(), _trimmed(link[0]))
    return [Link(at, min(found[at].values()), max(found[at].values()), list(found[at])) for at in sorted(found)]


def around_links(text: str) -> str:
    """What's left of a text without its links."""
    text, left, at = tidied(text), [], 0
    for link in links_in(text):
        left.append(text[at:link.start])
        at = max(at, link.near)
    return " ".join([*left, text[at:]])


def _split(address: str) -> tuple[str, str, str, str]:
    """The scheme, the site with any login before it, the path, and what follows the path."""
    match = _ADDRESS.match(address)
    assert match is not None  # `links_in` finds nothing else
    whole = address[match.end():]
    path = whole.partition("#")[0].partition("?")[0]
    return match[1].lower(), match[2], path, whole[len(path):]


def page(path: str) -> str:
    """The path of an address the way a site gets it: back a step at each /../, percent escapes undone, and one slash at a time."""
    path = path.replace("\\", "/")
    if "/." in path or "/%2" in path:
        parts: list[str] = []
        for part in path.split("/"):
            dots = part.lower().replace("%2e", ".")
            if dots == "..":
                del parts[-1:]
            elif dots != ".":
                parts.append(part)
        path = "/".join(["", *parts])
    return re.sub("//+", "/", decoded(path).replace("\\", "/")).rstrip("/")


def _letters(label: str) -> str:
    """One part of a site's name with its own letters, when it's written in the plain ones that computers use for them."""
    if label.startswith("xn--") and len(label) < 64:
        try:
            return label[4:].encode("ascii").decode("punycode")
        except UnicodeError:
            pass
    return label


def host_name(name: str) -> str:
    """How a browser reads a site's name, or nothing if it can't open one like that. A name with real letters from another alphabet has them here, however it was typed."""
    if name.startswith("["):
        return name.partition("]")[0] + "]"  # an IPv6 address
    host = unmasked(decoded(name.partition(":")[0])).lower().rstrip(string.punctuation + string.whitespace)
    return "" if _NOT_IN_A_HOST.search(host) else ".".join(map(_letters, host.split("."))).removeprefix("www.")


def sites_in(text: str) -> list[list[tuple[str, str]]]:
    """The sites each link in this text can open, as (host, what follows it as typed). A site named before an @ counts after the real one."""
    links = []
    for link in links_in(text):
        sites: dict[tuple[str, str], None] = {}
        for address in link.opens:
            scheme, authority, path, rest = _split(address)
            if scheme == "discord":
                continue
            login, _, name = authority.rpartition("@")
            for host in (host_name(name), host_name(login) if "." in decoded(login.partition(":")[0]) else ""):
                if host:
                    sites[host, path + rest] = None
        if sites:
            links.append(list(sites))
    return links


def _under(host: str, site: str) -> bool:
    return host == site or host.endswith("." + site)


def invites_opened(address: str) -> list[tuple[str, str]]:
    """The invites that one address opens, as (site, code). One without its https:// opens none."""
    if not _ADDRESS.match(address):
        return []
    scheme, authority, path, rest = _split(address)
    if scheme == "discord":  # an address inside the Discord app
        return [("discord.com/invite", code) for code in _INVITE_PATH.findall(page(f"/{authority}{path}"))]
    host = host_name(authority.rpartition("@")[2])
    if _under(host, "discord.gg"):
        code = page(path).rpartition("/")[2]  # Discord opens the last part
        return [("discord.gg", code)] if _CODE.fullmatch(code) else []
    for site in ("discord.com", "discordapp.com"):
        if _under(host, site):
            whole = decoded(path + rest)
            return [(f"{site}/invite", code) for code in _INVITE_PATH.findall(page(path)) + _INVITE_PATH.findall(whole)] if "invite" in whole.lower() else []
    for site, before in _OTHER_INVITE_SITES.items():
        if _under(host, site) and (opened := page(path)).lower().startswith(before + "/"):
            # Only the site knows which part it opens, so each of them counts.
            return [(site + before, code) for code in opened[len(before):].split("/") if re.match(r"[\w-]", code)]
    return []


def invites_typed(text: str) -> dict[tuple[str, str], str]:
    """The invites that people can read in this text, whether it links them or not: each (site, code), and how to show it."""
    found: dict[tuple[str, str], str] = {}
    # Discord's markdown hides a backslash in front of a dot. The pattern already takes one where a slash goes.
    plain = decoded(text).replace("\\.", ".")
    bare = unmasked(plain)
    for source in (plain, bare) if bare != plain else (plain,):
        for match in _TYPED_INVITE.finditer(source):
            site = re.sub(r"[/\\]+", "/", re.sub(r"\s", "", match[1])).lower()
            found.setdefault((site, match[2]), match[0])
    last_parts = (page(path.rstrip(".")).rpartition("/")[2] for pattern in (_CARRIED_INVITE, _BARE_INVITE) for path in pattern.findall(bare))
    for code in filter(_CODE.fullmatch, last_parts):
        found.setdefault(("discord.gg", code), f"https://discord.gg/{code}")
    return found


def invites_in(text: str) -> list[tuple[str, str, str]]:
    """Every invite in this text once, as (site, code, how to show it): the ones typed out, and the ones a link opens."""
    found = invites_typed(text)
    for site, code in chain.from_iterable(invites_opened(address) for link in links_in(text) for address in link.opens):
        found.setdefault((site, code), f"https://{site}/{code}")
    return [(site, code, shown) for (site, code), shown in found.items()]
