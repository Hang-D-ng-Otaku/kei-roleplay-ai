"""Backfill milestone 'lần đầu' từ lịch sử chat thật (một lần, idempotent).

Đọc global_history, tìm lần xuất hiện sớm nhất của các cử chỉ thân mật
(hôn, ôm, nắm tay, âu yếm, ngủ chung, tắm chung, sờ mó, show) rồi ghi
milestone cho user cũ. Milestone được đánh dấu đã thông báo để bot không
tự nhắc lại trong chat.

Dùng: python backfill_firsts.py [duong_dan_db]
"""
import asyncio
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from database import Database
import memories

PATTERNS = {
    "first_kiss": re.compile(r"\b(hôn|nụ hôn|kiss(?:ed|ing)?)\b", re.IGNORECASE),
    "first_hug": re.compile(
        r"\b(ôm (?:em|chặt|nhau|vào lòng)|cái ôm|vòng tay|hug(?:ged|ging)?)\b",
        re.IGNORECASE,
    ),
    "first_hand": re.compile(
        r"\b(nắm tay|đan (?:tay|ngón)|nắm chặt tay|hold(?:ing)? hands?)\b",
        re.IGNORECASE,
    ),
    "first_cuddle": re.compile(
        r"\b(âu yếm|ngồi (?:trong )?lòng|dựa (?:vào )?lòng|rúc vào lòng|cuddle)\b",
        re.IGNORECASE,
    ),
    "first_sleep": re.compile(
        r"\b(ngủ chung|ngủ cùng|ngủ cạnh|ngủ với|sleep(?:ing)? together|sleepover)\b",
        re.IGNORECASE,
    ),
    "first_bathe": re.compile(
        r"\b(tắm chung|tắm cùng|tắm với|tắm cho|bath(?:e|ing)? together|shower together)\b",
        re.IGNORECASE,
    ),
    "first_grope": re.compile(
        r"\b(sờ (?:ngực|mông|đùi|hông)|bóp (?:mông|ngực|đùi)|xoa (?:ngực|mông|đùi)|grope)\b",
        re.IGNORECASE,
    ),
    "first_show": re.compile(
        r"\b(show (?:hàng|body|thân)|khoe (?:thân|cơ thể|hàng)|expose)\b",
        re.IGNORECASE,
    ),
}


# Cụm từ cho thấy match chỉ là nhắc tới / đồ vật / câu hỏi, không phải hành vi thật.
REJECT = {
    "first_kiss": ("kết hôn", "hôn nhân", "để hôn", "muốn hôn", "định hôn"),
    "first_hug": ("gối", "chính mình", "lấy mặt", "che mặt", "con gấu", "búp bê"),
    "first_sleep": ("giỏi ngủ", "ngủ với cầm"),
    "first_grope": ("cho anh sờ", "muốn sờ", "được không", "sờ em được"),
}


def scan_history(path: str):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT user_id, role, content, created_at FROM global_history "
            "WHERE content IS NOT NULL AND content <> '' ORDER BY created_at ASC"
        ).fetchall()
    finally:
        conn.close()
    found: dict[int, dict[str, str]] = {}
    for row in rows:
        uid = int(row["user_id"])
        text = str(row["content"])
        per_user = found.setdefault(uid, {})
        for key, pattern in PATTERNS.items():
            if key in per_user:
                continue
            for match in pattern.finditer(text):
                window = text[max(0, match.start() - 25): match.end() + 25].lower()
                if any(bad in window for bad in REJECT.get(key, ())):
                    continue
                per_user[key] = str(row["created_at"])
                break
    return found


async def main():
    path = sys.argv[1] if len(sys.argv) > 1 else config.DB_PATH
    db = Database(path)
    await db.init()
    found = scan_history(path)
    inserted = 0
    skipped = 0
    for uid, keys in found.items():
        reset_at = await db.get_user_setting(uid, memories.RESET_SETTING)
        for key, created_at in keys.items():
            if reset_at and created_at < reset_at:
                skipped += 1
                continue
            if await db.get_memory_event(uid, key):
                skipped += 1
                continue
            ok = await db.record_memory_event(
                uid,
                "milestone",
                key,
                memories.first_time_title(key),
                detail="Ghi nhận từ lịch sử trò chuyện",
                source="backfill",
                created_at=created_at,
                announced_at=datetime.now(timezone.utc).isoformat(),
            )
            if ok:
                inserted += 1
    print(f"BACKFILL users={len(found)} inserted={inserted} skipped={skipped}")
    for uid, keys in list(found.items())[:10]:
        print(" ", uid, sorted(keys))


if __name__ == "__main__":
    asyncio.run(main())
