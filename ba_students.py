import asyncio
import json
import re
import time
import unicodedata
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path

try:
    from logger import logger
except Exception:
    import logging
    logger = logging.getLogger("schale")


CACHE_TTL = 86400
INDEX_VERSION = 2
CACHE_PATH = Path("logs/schale_students_cache.json")
_HEADERS = {"User-Agent": "Mozilla/5.0"}

_cache = None
_loaded_at = 0.0
_lock = asyncio.Lock()


def _latin(value: str) -> str:
    value = (value or "").lower().replace("đ", "d")
    value = "".join(ch for ch in unicodedata.normalize("NFD", value) if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def _compact(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").lower()
    return re.sub(r"[^\w]+|_", "", value, flags=re.UNICODE)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _full(family: str, personal: str) -> str:
    return " ".join(part for part in (family, personal) if part).strip()


def _fetch_region(region: str) -> dict:
    req = urllib.request.Request(f"https://schaledb.com/data/{region}/students.json", headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def _build_indexes(records: dict):
    latin_index = []
    jp_index = []
    latin_fields = (
        ("full_en", "full"),
        ("personal_en", "personal"),
        ("family_en", "family"),
        ("name_en", "name"),
        ("path_name", "path"),
        ("dev_name", "dev"),
    )
    jp_fields = (
        ("full_jp", "full"),
        ("personal_jp", "personal"),
        ("family_jp", "family"),
        ("name_jp", "name"),
    )
    for sid, rec in records.items():
        for key, kind in latin_fields:
            norm = _latin(rec.get(key, ""))
            if norm:
                latin_index.append([norm, sid, kind])
        for key, kind in jp_fields:
            norm = _compact(rec.get(key, ""))
            if norm:
                jp_index.append([norm, sid, kind])
    return latin_index, jp_index


def _fetch_cache() -> dict:
    en = _fetch_region("en")
    jp = _fetch_region("jp")
    records = {}
    for sid, erow in en.items():
        jrow = jp.get(sid, {})
        family_en = _text(erow.get("FamilyName"))
        personal_en = _text(erow.get("PersonalName")) or _text(erow.get("Name"))
        family_jp = _text(jrow.get("FamilyName"))
        personal_jp = _text(jrow.get("PersonalName")) or _text(jrow.get("Name"))
        rec = {
            "id": sid,
            "name_en": _text(erow.get("Name")),
            "family_en": family_en,
            "personal_en": personal_en,
            "full_en": _full(family_en, personal_en),
            "name_jp": _text(jrow.get("Name")),
            "family_jp": family_jp,
            "personal_jp": personal_jp,
            "full_jp": _full(family_jp, personal_jp),
            "path_name": _text(erow.get("PathName")),
            "dev_name": _text(erow.get("DevName")),
            "age_en": _text(erow.get("CharacterAge")),
            "age_jp": _text(jrow.get("CharacterAge")),
            "height": _text(erow.get("CharHeightMetric")) or _text(jrow.get("CharHeightMetric")),
            "birthday_en": _text(erow.get("Birthday")),
            "birthday_jp": _text(jrow.get("Birthday")),
            "school": _text(erow.get("School")) or _text(jrow.get("School")),
            "club": _text(erow.get("Club")) or _text(jrow.get("Club")),
            "school_year": _text(erow.get("SchoolYear")) or _text(jrow.get("SchoolYear")),
            "hobby": _text(erow.get("Hobby")) or _text(jrow.get("Hobby")),
        }
        if rec["name_en"] or rec["name_jp"]:
            records[sid] = rec
    latin_index, jp_index = _build_indexes(records)
    return {
        "records": records,
        "latin_index": latin_index,
        "jp_index": jp_index,
        "index_version": INDEX_VERSION,
    }


def _read_disk_cache():
    try:
        if not CACHE_PATH.exists():
            return None
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("records"):
            return data
    except Exception:
        logger.exception("Không đọc được cache SchaleDB")
    return None


def _write_disk_cache(data: dict):
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        logger.exception("Không ghi được cache SchaleDB")


async def _ensure_loaded():
    global _cache, _loaded_at
    now = time.time()
    if _cache is not None and now - _loaded_at < CACHE_TTL:
        return
    async with _lock:
        now = time.time()
        if _cache is not None and now - _loaded_at < CACHE_TTL:
            return
        if _cache is None:
            disk = _read_disk_cache()
            if disk:
                if disk.get("index_version") != INDEX_VERSION:
                    disk["latin_index"], disk["jp_index"] = _build_indexes(disk.get("records", {}))
                    disk["index_version"] = INDEX_VERSION
                    _write_disk_cache(disk)
                _cache = disk
                _loaded_at = float(disk.get("loaded_at", 0) or 0)
                if now - _loaded_at < CACHE_TTL:
                    return
        try:
            fresh = await asyncio.to_thread(_fetch_cache)
            fresh["loaded_at"] = now
            _cache = fresh
            _loaded_at = now
            _write_disk_cache(fresh)
            logger.info("SchaleDB đã load: %s học sinh", len(fresh.get("records", {})))
        except Exception:
            logger.exception("Load SchaleDB thất bại")
            if _cache is None:
                _cache = {"records": {}, "latin_index": [], "jp_index": []}
            _loaded_at = now - CACHE_TTL + 300


_DECOR_TOKENS = {
    "sensei", "teacher", "thay", "student", "hocsinh", "hoc", "sinh",
    "bot", "app", "official", "chan", "san", "kun", "sama", "senpai",
    "kouhai", "admin", "mod", "moderator", "user",
}


def _entry_parts(entry):
    if len(entry) >= 3:
        return entry[0], entry[1], entry[2]
    return entry[0], entry[1], "unknown"


def _token_is_decor(token: str) -> bool:
    return token.isdigit() or token in _DECOR_TOKENS


def _extra_tokens_ok(tokens, matched: str, sid: str, index) -> bool:
    families = {
        key
        for key, entry_sid, kind in (_entry_parts(entry) for entry in index)
        if entry_sid == sid and kind == "family"
    }
    for token in tokens:
        if token == matched or token in families:
            continue
        if not _token_is_decor(token):
            return False
    return True


def _match(display_name: str, cache: dict):
    la = _latin(display_name)
    jp = _compact(display_name)
    latin_index = cache.get("latin_index", [])
    jp_index = cache.get("jp_index", [])
    padded = f" {la} " if la else ""

    if la:
        tokens = la.split()
        token_set = set(tokens)

        # 1) Full name: khớp nguyên cụm hoặc cả chuỗi.
        # name chỉ khớp nguyên chuỗi, không khớp token rời.
        for entry in latin_index:
            key, sid, kind = _entry_parts(entry)
            if kind == "full" and (la == key or f" {key} " in padded):
                return sid, "en"
            if kind == "name" and la == key:
                return sid, "en"

        # 2) Tên riêng/path/dev: chỉ nhận nếu các token còn lại là họ của
        # đúng student đó hoặc là hậu tố trang trí. "Hikari Aozuki" sẽ không
        # bị nhận nhầm thành Tachibana Hikari.
        for entry in latin_index:
            key, sid, kind = _entry_parts(entry)
            if kind in ("personal", "path", "dev") and key in token_set:
                if _extra_tokens_ok(tokens, key, sid, latin_index):
                    return sid, "en"

        # 3) Fuzzy chỉ dùng cho tên riêng/path/dev, ngưỡng cao, cùng điều
        # kiện họ/trang trí như trên.
        for token in tokens:
            if len(token) < 4:
                continue
            best = None
            for entry in latin_index:
                key, sid, kind = _entry_parts(entry)
                if kind not in ("personal", "path", "dev"):
                    continue
                if abs(len(token) - len(key)) > 2:
                    continue
                ratio = SequenceMatcher(None, token, key).ratio()
                if ratio >= 0.86 and _extra_tokens_ok(tokens, token, sid, latin_index):
                    if best is None or ratio > best[0]:
                        best = (ratio, sid)
            if best:
                return best[1], "en"

    if jp:
        # Tên Nhật: full/name khớp cả chuỗi; tên riêng chỉ khớp khi đứng một
        # mình. Không khớp chỉ bằng họ hoặc tên riêng + họ lạ.
        for entry in jp_index:
            key, sid, kind = _entry_parts(entry)
            if kind in ("full", "name", "personal") and key == jp:
                return sid, "jp"
        for entry in jp_index:
            key, sid, kind = _entry_parts(entry)
            if kind in ("full", "name") and len(key) >= 4 and key in jp:
                return sid, "jp"
    return None, None


async def lookup_ba_student(name: str):
    if not (name or "").strip():
        return None
    await _ensure_loaded()
    if not _cache:
        return None
    sid, lang = _match(name, _cache)
    if not sid:
        return None
    rec = _cache.get("records", {}).get(sid)
    if not rec:
        return None
    result = dict(rec)
    result["matched_lang"] = lang
    return result


def format_student_note(info: dict, display_name: str, bot_name: str) -> str:
    lang = info.get("matched_lang", "en")
    full = info.get(f"full_{lang}") or info.get("full_en") or info.get("full_jp") or display_name
    other = info.get("full_en") if lang == "jp" else info.get("full_jp")
    name_text = f"{full} / {other}" if other and other != full else full
    age = info.get(f"age_{lang}") or info.get("age_en") or info.get("age_jp")
    birthday = info.get(f"birthday_{lang}") or info.get("birthday_en") or info.get("birthday_jp")
    fields = [
        ("Họ tên", name_text),
        ("Tuổi", age),
        ("Chiều cao", info.get("height")),
        ("Sinh nhật", birthday),
        ("Trường", info.get("school")),
        ("CLB", info.get("club")),
        ("Năm học", info.get("school_year")),
        ("Sở thích", info.get("hobby")),
    ]
    profile = "; ".join(f"{label}: {value}" for label, value in fields if value)
    if bot_name.lower() == "kei":
        role = "gọi bằng tên hoặc cậu/bạn; KHÔNG gọi Sensei/thầy và KHÔNG gọi em"
    else:
        role = "gọi bằng tên hoặc em/cậu/bạn; có thể xưng chị với đàn em; KHÔNG gọi Sensei/thầy"
    return (
        f"[Xưng hô] Tên {display_name} khớp hồ sơ học sinh Blue Archive: {profile}. "
        "Có thể chỉ trùng tên. Nếu user không nói rõ là Sensei, coi là học sinh: "
        f"{role}. Nếu user nói rõ là Sensei, ưu tiên lời user. "
        "Nếu Memory có 'Sensei nickname: X', dùng X để gọi; không bỏ qua nickname."
    )
