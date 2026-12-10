import re

from logger import logger

ACT_LABELS = {
    "sex": "Sex",
    "job": "Job",
    "toy": "Toy",
    "finger": "Finger",
    "oral": "Oral",
    "show": "Show",
    "kiss": "Kiss",
    "hug": "Hug",
    "hand": "Nắm tay",
    "cuddle": "Âu yếm",
    "sleep": "Ngủ chung",
    "bathe": "Tắm chung",
    "grope": "Sờ mó",
}
CUM_LABELS = {
    "inside": "trong",
    "outside": "ngoài",
    "body": "người",
    "hand": "tay",
    "foot": "chân",
    "thigh": "đùi",
    "mouth": "miệng",
}

_ACT_ALIASES = {
    "sex": "sex",
    "intercourse": "sex",
    "job": "job",
    "handjob": "job",
    "blowjob": "job",
    "bj": "job",
    "footjob": "job",
    "thighjob": "job",
    "toy": "toy",
    "finger": "finger",
    "fingering": "finger",
    "oral": "oral",
    "cunnilingus": "oral",
    "show": "show",
    "expose": "show",
    "exhibition": "show",
    "kiss": "kiss",
    "kissing": "kiss",
    "hug": "hug",
    "hugging": "hug",
    "hand": "hand",
    "handhold": "hand",
    "holdhands": "hand",
    "hold_hands": "hand",
    "cuddle": "cuddle",
    "cuddling": "cuddle",
    "lap": "cuddle",
    "sleep": "sleep",
    "sleepover": "sleep",
    "sleep_together": "sleep",
    "bathe": "bathe",
    "bath": "bathe",
    "shower": "bathe",
    "bathe_together": "bathe",
    "grope": "grope",
    "groping": "grope",
    "fondle": "grope",
}
_CUM_ALIASES = {
    "inside": "inside",
    "in": "inside",
    "outside": "outside",
    "out": "outside",
    "body": "body",
    "hand": "hand",
    "foot": "foot",
    "thigh": "thigh",
    "mouth": "mouth",
}

_ACT_TAG_RE = re.compile(
    r"<intimacy\b[^>]*\bact\s*=\s*[\"']?\s*([a-z_]+)\s*[\"']?[^>]*?/?>",
    re.IGNORECASE,
)
_CUM_TAG_RE = re.compile(
    r"<(?:cum|finish)\b[^>]*\b(?:at|place)\s*=\s*[\"']?\s*([a-z_]+)\s*[\"']?[^>]*?/?>",
    re.IGNORECASE,
)
_ANY_INTIMACY_TAG_RE = re.compile(
    r"<intimacy\b[^>]*?/?>|<(?:cum|finish)\b[^>]*?/?>",
    re.IGNORECASE,
)
_STOP_RE = re.compile(
    r"^\s*(?:dừng|ngừng|thôi|kết thúc|stop)(?:\s+lại)?\s*[.!~]*\s*$",
    re.IGNORECASE,
)


def parse_tags(text: str) -> dict:
    """Return normalized intimacy tags. Tags are control data, never display text."""
    acts: list[str] = []
    cums: list[str] = []
    raw: list[str] = []
    for match in _ACT_TAG_RE.finditer(text or ""):
        act = _ACT_ALIASES.get(match.group(1).lower())
        if act and act not in acts:
            acts.append(act)
            raw.append(match.group(0))
    for match in _CUM_TAG_RE.finditer(text or ""):
        place = _CUM_ALIASES.get(match.group(1).lower())
        if place and place not in cums:
            cums.append(place)
            raw.append(match.group(0))
    return {
        "acts": acts[:3],
        "cums": cums[:1],
        "raw": raw,
    }


def strip_tags(text: str) -> str:
    return _ANY_INTIMACY_TAG_RE.sub("", text or "").strip()


async def record_tags(
    user_id: int,
    channel_id: int,
    turn_id: int | None,
    text: str,
    source: str = "main",
) -> dict:
    parsed = parse_tags(text)
    if not parsed["acts"] and not parsed["cums"]:
        return parsed
    from client import db

    result = await db.record_intimacy_events(
        user_id,
        channel_id,
        turn_id,
        parsed["acts"],
        parsed["cums"],
        source=source,
        raw_tag=" ".join(parsed["raw"]),
    )
    if result["acts_added"] or result["cums_added"]:
        logger.info(
            "[intimacy] source=%s user=%s channel=%s scene=%s acts=%s cums=%s",
            source,
            user_id,
            channel_id,
            result["scene_id"],
            result["acts_added"],
            result["cums_added"],
        )
    return {**parsed, "result": result}


async def close_scene_if_stopped(user_id: int, channel_id: int, text: str) -> bool:
    if not _STOP_RE.match((text or "").strip()):
        return False
    from client import db

    closed = await db.close_all_intimacy_scenes(user_id)
    if closed:
        logger.info("[intimacy] scene closed by explicit stop user=%s channel=%s", user_id, channel_id)
    return closed


def format_state(state: dict | None) -> str:
    if not state:
        return ""
    acts = ", ".join(state.get("acts") or []) or "chưa có"
    line = f"[Scene hiện tại: mở {state.get('elapsed_minutes', 0)}p | đã có: {acts}"
    if state.get("cum_count"):
        line += f" | cum: {state['cum_count']}"
    return line + "]"
