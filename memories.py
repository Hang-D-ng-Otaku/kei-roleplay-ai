"""Milestones, birthday countdown, treasure log, and promise tracker.

All helpers are lazy: no scheduler and no extra model call. SQLite is the source of truth.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timezone

import config
from logger import logger

BIRTHDAY_SETTING = "birthday_mmdd"
RESET_SETTING = "memories_reset_at"
FIRST_MEET_KEY = "first_meet"
_CACHE_SECONDS = 60
_CACHE: dict[int, float] = {}

_ACTUAL_INTIMACY_ACTS = ("sex", "job", "toy", "finger", "oral")
_FIRST_ACT_KEYS = {
    "sex": ("first_sex", "Lần đầu sex"),
    "job": ("first_job", "Lần đầu job"),
    "toy": ("first_toy", "Lần đầu dùng toy"),
    "finger": ("first_finger", "Lần đầu dùng ngón tay"),
    "oral": ("first_oral", "Lần đầu oral"),
}
_BOND_MILESTONES = (
    (50, "bond_50", "Bond 50 — thân thiết hơn"),
    (75, "bond_75", "Bond 75 — rất thân"),
    (90, "bond_90", "Bond 90 — gần như tri kỷ"),
    (100, "bond_100", "Bond 100 — Sensei của Hoshino"),
)
_TITLES = {
    "first_meet": "Lần đầu gặp nhau",
    "first_gift": "Món quà đầu tiên",
    "first_treasure": "Kỷ niệm đầu tiên",
    "first_intimacy": "Lần đầu thân mật",
    "first_finish": "Lần đầu xuất tinh",
    "first_creampie": "Lần đầu xuất trong",
    "first_mouth": "Lần đầu xuất vào miệng",
    "first_show": "Lần đầu show hàng",
    "first_confession": "Lần đầu tỏ tình",
    "first_lover": "Thành người yêu",
    "first_date": "Lần đầu hẹn hò",
    "first_kiss": "Lần đầu hôn",
    "first_special": "Quan hệ đặc biệt",
    "ring_given": "Được Sensei tặng nhẫn",
}
NSFW_MILESTONE_KEYS = {
    "first_intimacy", "first_sex", "first_oral", "first_toy", "first_finger",
    "first_job", "first_finish", "first_creampie", "first_mouth", "first_show",
}
_CONFESSION_RE = re.compile(r"(tỏ\s*tình|to\s*tinh|confess(?:ion|ed)?)", re.IGNORECASE)
_LOVER_RE = re.compile(
    r"(người\s*yêu|nguoi\s*yeu|lover|boyfriend|girlfriend|yêu\s*nhau|anh\s*yêu|em\s*yêu)",
    re.IGNORECASE,
)
_MILESTONE_TAG_RE = re.compile(r"<milestone\b[^>]*?/?>", re.IGNORECASE)
_MILESTONE_KEY_RE = re.compile(r"key\s*=\s*['\"]([^'\"]+)['\"]", re.IGNORECASE)
_MILESTONE_KEY_MAP = {
    "confession": "first_confession",
    "first_confession": "first_confession",
    "lover": "first_lover",
    "first_lover": "first_lover",
    "date": "first_date",
    "first_date": "first_date",
    "kiss": "first_kiss",
    "first_kiss": "first_kiss",
    "ring": "ring_given",
    "first_ring": "ring_given",
    "ring_given": "ring_given",
    "special": "first_special",
    "first_special": "first_special",
}


def _db():
    from client import db
    return db


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today() -> date:
    return datetime.now(config.GMT7).date()


def _local_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(config.GMT7).date()


def parse_birthday(text: str) -> tuple[int, int] | None:
    """Accept DD/MM, DD-MM or DD.MM; return (month, day). Year is intentionally ignored."""
    match = re.fullmatch(r"\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*", text or "")
    if not match:
        return None
    day, month = int(match.group(1)), int(match.group(2))
    try:
        date(2000, month, day)  # leap year accepts 29/02
    except ValueError:
        return None
    return month, day


def _stored_birthday(value: str | None) -> tuple[int, int] | None:
    match = re.fullmatch(r"(\d{2})-(\d{2})", (value or "").strip())
    if not match:
        return None
    month, day = int(match.group(1)), int(match.group(2))
    try:
        date(2000, month, day)
    except ValueError:
        return None
    return month, day


def _next_birthday(month: int, day: int, today: date | None = None) -> date | None:
    today = today or _today()
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            if month == 2 and day == 29:
                candidate = date(year, 2, 28)
            else:
                return None
        if candidate >= today:
            return candidate
    return None


def _clean_detail(text: str, limit: int = 160) -> str:
    return " ".join(str(text or "").split())[:limit]


def _parse_expiry(value) -> date | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed.astimezone(config.GMT7).date()
        return parsed.date()
    except (TypeError, ValueError):
        pass
    try:
        return date.fromisoformat(text[:10])
    except (TypeError, ValueError):
        return None


async def record_milestone(
    user_id: int,
    event_key: str,
    title: str | None = None,
    detail: str = "",
    created_at: str | None = None,
    announced: bool = False,
    source: str = "auto",
) -> bool:
    db = _db()
    inserted = await db.record_memory_event(
        int(user_id),
        "milestone",
        event_key,
        title or _TITLES.get(event_key, event_key),
        detail=_clean_detail(detail),
        source=source,
        created_at=created_at,
        announced_at=_now_iso() if announced else None,
    )
    if inserted:
        logger.info("[memories] milestone user=%s key=%s", user_id, event_key)
    return inserted


async def sync_bond_milestones(user_id: int, bond: float) -> None:
    for threshold, event_key, title in _BOND_MILESTONES:
        if float(bond or 0) >= threshold:
            await record_milestone(int(user_id), event_key, title=title)


async def sync_intimacy_milestones(user_id: int, since: str | None = None) -> None:
    db = _db()
    if since is None:
        since = await db.get_user_setting(int(user_id), RESET_SETTING)
    firsts = await db.get_intimacy_firsts(int(user_id), since=since)
    acts = firsts.get("acts") or {}
    cums = firsts.get("cums") or {}

    actual = {act: at for act, at in acts.items() if act in _ACTUAL_INTIMACY_ACTS and at}
    if actual or cums:
        first_at = min(list(actual.values()) + list(cums.values()))
        await record_milestone(int(user_id), "first_intimacy", created_at=first_at)

    for act, (event_key, title) in _FIRST_ACT_KEYS.items():
        if acts.get(act):
            # Only first sex is a "major" popup; the other firsts stay in the command log.
            await record_milestone(
                int(user_id), event_key, title=title,
                created_at=acts[act], announced=(act != "sex"),
            )

    if acts.get("show"):
        await record_milestone(
            int(user_id), "first_show", title=_TITLES["first_show"], created_at=acts["show"]
        )

    if cums:
        await record_milestone(
            int(user_id), "first_finish", created_at=min(cums.values())
        )
    if cums.get("inside"):
        await record_milestone(int(user_id), "first_creampie", created_at=cums["inside"])
    if cums.get("mouth"):
        await record_milestone(
            int(user_id), "first_mouth", created_at=cums["mouth"], announced=True
        )


async def ensure_milestones(user_id: int, bond: float | None = None, force: bool = False) -> None:
    """Create due milestones lazily. Cached briefly to keep per-message DB work tiny."""
    uid = int(user_id)
    now = time.monotonic()
    if not force and now - _CACHE.get(uid, 0.0) < _CACHE_SECONDS:
        return
    db = _db()
    try:
        reset_at = await db.get_user_setting(uid, RESET_SETTING)
        first = await db.get_memory_event(uid, FIRST_MEET_KEY)
        if not first:
            first_at = await db.get_first_history_at(uid, since=reset_at)
            first_at = first_at or reset_at or _now_iso()
            await record_milestone(
                uid, FIRST_MEET_KEY, created_at=first_at, announced=True
            )
            first = await db.get_memory_event(uid, FIRST_MEET_KEY)

        if bond is None:
            try:
                from affection import affection
                bond = affection.get_bond(uid)
            except Exception:
                bond = 0.0
        await sync_bond_milestones(uid, bond or 0.0)

        first_at = first.get("created_at") if first else None
        first_date = _local_date(first_at)
        today = _today()
        days = max(0, (today - first_date).days) if first_date else 0
        if days >= 100:
            await record_milestone(
                uid, "anniversary_100d", title="100 ngày bên nhau",
                detail="Mốc 100 ngày kể từ lần đầu gặp.",
            )
        if days >= 365:
            await record_milestone(
                uid, "anniversary_365d", title="1 năm bên nhau",
                detail="Mốc một năm kể từ lần đầu gặp.",
            )

        birthday = _stored_birthday(await db.get_user_setting(uid, BIRTHDAY_SETTING))
        if birthday and (today.month, today.day) == birthday:
            await record_milestone(
                uid,
                f"birthday:{today.year}",
                title=f"Sinh nhật Sensei ({today.year})",
                detail="Hôm nay là sinh nhật của Sensei.",
            )

        await sync_intimacy_milestones(uid, since=reset_at)
        await sync_memory_milestones(uid)
        _CACHE[uid] = time.monotonic()
    except Exception:
        logger.exception("[memories] ensure failed user=%s", uid)


async def pending_prompt_line(
    user_id: int, bond: float | None = None, nsfw: bool = False,
) -> str:
    """Return at most one short, unannounced milestone line for the next prompt."""
    uid = int(user_id)
    await ensure_milestones(uid, bond=bond)
    row = await _db().get_pending_milestone(
        uid, exclude_keys=None if nsfw else NSFW_MILESTONE_KEYS
    )
    if not row:
        return ""
    await _db().mark_memory_event_announced(row["id"])
    title = _clean_detail(row.get("title"), 90)
    detail = _clean_detail(row.get("detail"), 80)
    text = f"{title} — {detail}" if detail and detail.lower() not in title.lower() else title
    return f"[Cột mốc mới: {text[:180]}]"


async def record_gift(user_id: int, gift_name: str = "") -> bool:
    detail = f"Sensei tặng {_clean_detail(gift_name, 60)}" if gift_name else ""
    return await record_milestone(int(user_id), "first_gift", detail=detail)


async def record_first_date(user_id: int, detail: str = "Buổi hẹn hò đầu tiên") -> bool:
    return await record_milestone(int(user_id), "first_date", detail=detail)


async def record_ring_given(user_id: int, gift_name: str = "") -> bool:
    detail = f"Sensei tặng {_clean_detail(gift_name, 60)}" if gift_name else "Sensei trao nhẫn"
    return await record_milestone(int(user_id), "ring_given", detail=detail)


def parse_milestone_tags(text: str) -> list[str]:
    keys: list[str] = []
    for match in _MILESTONE_TAG_RE.finditer(text or ""):
        key_match = _MILESTONE_KEY_RE.search(match.group(0))
        if not key_match:
            continue
        event_key = _MILESTONE_KEY_MAP.get(key_match.group(1).strip().lower())
        if event_key and event_key not in keys:
            keys.append(event_key)
    return keys


def strip_tags(text: str) -> str:
    return _MILESTONE_TAG_RE.sub("", text or "").strip()


async def record_tags(user_id: int, text: str, source: str = "main") -> list[str]:
    inserted = []
    for event_key in parse_milestone_tags(text):
        detail = {
            "first_confession": "Sensei đã tỏ tình",
            "first_lover": "Hai người chính thức thành đôi",
            "first_date": "Buổi hẹn hò đầu tiên",
            "first_kiss": "Nụ hôn đầu tiên",
            "ring_given": "Sensei trao nhẫn",
        }.get(event_key, "")
        if await record_milestone(int(user_id), event_key, detail=detail, source=source):
            inserted.append(event_key)
    return inserted


async def sync_memory_milestones(user_id: int) -> None:
    """Hook the existing confession/lover/special-relationship features into the log."""
    uid = int(user_id)
    db = _db()
    text = await db.get_memory(uid) or ""
    if _CONFESSION_RE.search(text):
        await record_milestone(uid, "first_confession", detail="Sensei đã tỏ tình")
    if _LOVER_RE.search(text):
        await record_milestone(uid, "first_lover", detail="Hai người chính thức thành đôi")

    try:
        from affection import special
        info = special.get(uid)
    except Exception:
        info = None
    if info:
        label = _clean_detail(info.get("label"), 60)
        desc = _clean_detail(info.get("desc"), 80)
        await record_milestone(uid, "first_special", detail=label or desc)
        if _LOVER_RE.search(f"{label} {desc}"):
            await record_milestone(uid, "first_lover", detail=label or desc)


async def record_treasure(
    user_id: int,
    amount: float,
    reply_text: str,
    turn_id: int | None = None,
    source: str = "main",
) -> bool:
    if float(amount or 0) <= 0:
        return False
    snippet = _clean_detail(reply_text, 160)
    if not snippet or snippet in ("...", "…"):
        return False
    db = _db()
    inserted = await db.record_memory_event(
        int(user_id),
        "treasure",
        "treasure",
        "Kỷ niệm",
        detail=snippet,
        amount=float(amount),
        source=source,
        turn_id=turn_id,
        created_at=_now_iso(),
    )
    if inserted:
        logger.info("[memories] treasure user=%s amount=%+g", user_id, amount)
        await record_milestone(
            int(user_id), "first_treasure", detail=snippet[:100]
        )
    return inserted


async def upcoming_dates(user_id: int) -> dict:
    uid = int(user_id)
    await ensure_milestones(uid)
    db = _db()
    first = await db.get_memory_event(uid, FIRST_MEET_KEY)
    first_date = _local_date(first.get("created_at") if first else None)
    today = _today()
    days = max(0, (today - first_date).days) if first_date else 0

    if days <= 0:
        next_100 = 100
    else:
        next_100 = days if days % 100 == 0 else ((days // 100) + 1) * 100
    if days <= 0:
        next_365 = 365
    else:
        next_365 = days if days % 365 == 0 else ((days // 365) + 1) * 365

    birthday = _stored_birthday(await db.get_user_setting(uid, BIRTHDAY_SETTING))
    bday_next = _next_birthday(*birthday, today=today) if birthday else None
    return {
        "days_together": days,
        "first_meet_at": first.get("created_at") if first else None,
        "birthday": (
            {
                "month": birthday[0],
                "day": birthday[1],
                "next": bday_next,
                "days_left": (bday_next - today).days if bday_next else None,
            }
            if birthday else None
        ),
        "next_100": {"days": next_100, "days_left": max(0, next_100 - days)},
        "next_365": {"days": next_365, "days_left": max(0, next_365 - days)},
    }


async def get_treasures(user_id: int, limit: int = 10) -> list[dict]:
    return await _db().get_memory_events(int(user_id), kind="treasure", limit=limit)


async def get_milestones(user_id: int, limit: int = 12) -> list[dict]:
    return await _db().get_memory_events(int(user_id), kind="milestone", limit=limit)


async def get_promises(user_id: int, limit: int = 5) -> list[dict]:
    """Read promises from the latest daily summary and latest compaction; no model call."""
    db = _db()
    rows: list[dict] = []
    seen: set[str] = set()
    today = _today()
    for source, row in (
        ("summary", await db.get_latest_daily_summary(int(user_id))),
        ("compaction", await db.get_latest_daily_compaction(int(user_id))),
    ):
        if not row:
            continue
        try:
            payload = json.loads(row.get("summary_json") or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        values = payload.get("promises")
        if not isinstance(values, list):
            continue
        for item in values:
            if isinstance(item, dict):
                text = str(item.get("value") or "").strip()
                expires = _parse_expiry(item.get("expires_at"))
            else:
                text = str(item or "").strip()
                expires = None
            if not text or (expires and expires < today):
                continue
            key = re.sub(r"\s+", " ", text).lower()
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "text": _clean_detail(text, 300),
                "expires_at": expires.isoformat() if expires else None,
                "source": source,
            })
            if len(rows) >= int(limit):
                return rows
    return rows


async def birthday_status(user_id: int) -> dict | None:
    uid = int(user_id)
    birthday = _stored_birthday(await _db().get_user_setting(uid, BIRTHDAY_SETTING))
    if not birthday:
        return None
    today = _today()
    nxt = _next_birthday(*birthday, today=today)
    return {
        "month": birthday[0],
        "day": birthday[1],
        "text": f"{birthday[1]:02d}/{birthday[0]:02d}",
        "next": nxt,
        "days_left": (nxt - today).days if nxt else None,
    }


async def set_birthday(user_id: int, text: str) -> str | None:
    parsed = parse_birthday(text)
    if not parsed:
        return None
    month, day = parsed
    value = f"{month:02d}-{day:02d}"
    await _db().set_user_setting(int(user_id), BIRTHDAY_SETTING, value)
    _CACHE.pop(int(user_id), None)
    return f"{day:02d}/{month:02d}"


async def clear_birthday(user_id: int) -> None:
    await _db().delete_setting(int(user_id), BIRTHDAY_SETTING)
    _CACHE.pop(int(user_id), None)


async def forget(user_id: int) -> None:
    """Clear event-derived memories and remember the reset point for backfill guards."""
    uid = int(user_id)
    await _db().clear_memory_events(uid)
    await _db().delete_setting(uid, BIRTHDAY_SETTING)
    await _db().set_setting(uid, RESET_SETTING, _now_iso())
    _CACHE.pop(uid, None)
