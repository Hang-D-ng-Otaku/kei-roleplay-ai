"""Hydrate @user / #channel mentions in model output from recent raw messages.

Discord's clean_content turns mentions into display names. This module keeps a
small, per-channel TTL cache of name -> id pairs seen in raw messages, then turns
@Name / #channel in outgoing text back into real Discord mention tokens.

No extra intents are required: message.mentions / message.channel_mentions are
already parsed by discord.py. The cache is short-lived and only contains
mentions actually seen recently.
"""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from dataclasses import dataclass

try:
    import discord
except Exception:  # pragma: no cover - tests can import without discord
    discord = None

try:
    from logger import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger("mentions")


TICK = chr(96)
TTL_SECONDS = 30 * 60
MAX_CHANNELS = 128
MAX_ENTRIES_PER_CHANNEL = 400

_FENCE_RE = re.compile(r"(?:" + TICK + r"{3,}|~{3,})")
_URL_START_RE = re.compile(r"https?://", re.IGNORECASE)


@dataclass
class _Entry:
    mention: str
    expires_at: float


_maps: "OrderedDict[int, OrderedDict[str, _Entry]]" = OrderedDict()
_compiled: dict[int, tuple[re.Pattern[str], dict[str, str]]] = {}


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


def _channel_map(channel_id: int) -> "OrderedDict[str, _Entry]":
    now = time.monotonic()
    entries = _maps.get(channel_id)
    if entries is None:
        entries = OrderedDict()
        _maps[channel_id] = entries
    else:
        _maps.move_to_end(channel_id)

    expired = [key for key, entry in entries.items() if entry.expires_at <= now]
    for key in expired:
        entries.pop(key, None)
    if expired:
        _compiled.pop(channel_id, None)

    while len(_maps) > MAX_CHANNELS:
        evicted_id, _ = _maps.popitem(last=False)
        _compiled.pop(evicted_id, None)
    return entries


def _put(channel_id: int, key: str, mention: str) -> None:
    if not key or not mention:
        return
    entries = _channel_map(channel_id)
    entries[key] = _Entry(mention=mention, expires_at=time.monotonic() + TTL_SECONDS)
    entries.move_to_end(key)
    while len(entries) > MAX_ENTRIES_PER_CHANNEL:
        entries.popitem(last=False)
    _compiled.pop(channel_id, None)


def _remember_author(channel_id: int, user) -> None:
    if user is None or getattr(user, "id", None) is None:
        return
    mention = f"<@{getattr(user, 'id')}>"
    for attr in ("display_name", "global_name", "name"):
        name = getattr(user, attr, None)
        if name:
            _put(channel_id, "@" + _norm(name), mention)


def _remember_channel(channel_id: int, channel) -> None:
    if channel is None:
        return
    cid = getattr(channel, "id", None)
    name = getattr(channel, "name", None)
    if cid is None or not name:
        return
    _put(channel_id, "#" + _norm(name), f"<#{cid}>")


def remember_message(message) -> None:
    """Remember mentions from a raw Discord message (safe to call often)."""
    try:
        channel = getattr(message, "channel", None)
        channel_id = getattr(channel, "id", None)
        if channel_id is None:
            return

        _remember_author(channel_id, getattr(message, "author", None))

        for user in getattr(message, "mentions", ()) or ():
            _remember_author(channel_id, user)

        for mentioned_channel in getattr(message, "channel_mentions", ()) or ():
            _remember_channel(channel_id, mentioned_channel)

        reference = getattr(message, "reference", None)
        resolved = getattr(reference, "resolved", None) if reference is not None else None
        if resolved is not None and (discord is None or isinstance(resolved, discord.Message)):
            _remember_author(channel_id, getattr(resolved, "author", None))
            for user in getattr(resolved, "mentions", ()) or ():
                _remember_author(channel_id, user)
            for mentioned_channel in getattr(resolved, "channel_mentions", ()) or ():
                _remember_channel(channel_id, mentioned_channel)
    except Exception:
        logger.debug("Không ghi được mention cache", exc_info=True)


def _build_regex(channel_id: int):
    cached = _compiled.get(channel_id)
    if cached is not None:
        return cached

    entries = _channel_map(channel_id)
    users = sorted((key[1:] for key in entries if key.startswith("@")), key=len, reverse=True)
    channels = sorted((key[1:] for key in entries if key.startswith("#")), key=len, reverse=True)
    parts: list[str] = []
    if users:
        parts.append(r"(?<![\w@])@(" + "|".join(re.escape(name) for name in users) + r")(?![\w])")
    if channels:
        parts.append(r"(?<![\w#])#(" + "|".join(re.escape(name) for name in channels) + r")(?![\w])")

    mapping = {key: entry.mention for key, entry in entries.items()}
    if not parts:
        result = (re.compile(r"(?!x)x"), mapping)
    else:
        result = (re.compile("|".join(parts), re.IGNORECASE), mapping)
    _compiled[channel_id] = result
    return result


def _replace_segment(segment: str, pattern: re.Pattern[str], mapping: dict[str, str]) -> str:
    if not segment:
        return segment

    def repl(match: re.Match[str]) -> str:
        original = match.group(0)
        key = original[0] + _norm(original[1:])
        return mapping.get(key, original)

    return pattern.sub(repl, segment)


def _copy_until_boundary(text: str, index: int) -> int:
    next_index = len(text)
    found = text.find(TICK, index)
    if found != -1:
        next_index = min(next_index, found)
    found_url = _URL_START_RE.search(text, index)
    if found_url is not None:
        next_index = min(next_index, found_url.start())
    return next_index


def hydrate(text: str, channel_id: int) -> str:
    """Turn @Name / #channel into Discord mentions outside code and URLs."""
    if not text or ("@" not in text and "#" not in text):
        return text

    if channel_id not in _maps:
        return text
    entries = _channel_map(channel_id)
    if not entries:
        return text

    pattern, mapping = _build_regex(channel_id)
    if not mapping:
        return text

    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        fence = _FENCE_RE.match(text, index)
        if fence is not None:
            marker = fence.group(0)
            close = text.find(marker, fence.end())
            if close == -1:
                out.append(text[index:])
                break
            close += len(marker)
            out.append(text[index:close])
            index = close
            continue

        if text[index] == TICK:
            run = 1
            while index + run < length and text[index + run] == TICK:
                run += 1
            marker = TICK * run
            close = text.find(marker, index + run)
            if close == -1:
                out.append(text[index:])
                break
            close += run
            out.append(text[index:close])
            index = close
            continue

        if _URL_START_RE.match(text, index):
            match = re.match(r"https?://\S+", text[index:], re.IGNORECASE)
            if match is not None:
                url = match.group(0)
                out.append(url)
                index += len(url)
                continue

        next_index = _copy_until_boundary(text, index)
        segment = text[index:next_index]
        out.append(_replace_segment(segment, pattern, mapping))
        index = next_index

    return "".join(out)
