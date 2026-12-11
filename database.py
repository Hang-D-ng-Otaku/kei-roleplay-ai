import asyncio
import math
import time
from datetime import datetime, timedelta, timezone

import aiosqlite

import config as C
import gender_memory


class Database:
    def __init__(self, path: str):
        self.path = path
        self._lock = asyncio.Lock()

    async def _ensure_daily_summary_schema(self):
        """Apply the daily-summary migration for databases created by older builds."""
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """CREATE TABLE IF NOT EXISTS daily_summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    window_start TEXT NOT NULL,
                    window_end TEXT NOT NULL,
                    source_first_history_id INTEGER,
                    source_last_history_id INTEGER,
                    source_count INTEGER NOT NULL DEFAULT 0,
                    content_hash TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    token_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'completed',
                    prompt_version TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, window_start, window_end, content_hash)
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS daily_summary_compactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    source_first_summary_id INTEGER NOT NULL,
                    source_last_summary_id INTEGER NOT NULL,
                    window_start TEXT NOT NULL,
                    window_end TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    token_count INTEGER NOT NULL DEFAULT 0,
                    prompt_version TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(user_id, source_last_summary_id, content_hash)
                )"""
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_daily_summaries_user_window "
                "ON daily_summaries(user_id, window_start, window_end)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_summary_compactions_user "
                "ON daily_summary_compactions(user_id, window_end DESC)"
            )
            await db.commit()

    async def init(self):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute("PRAGMA busy_timeout=5000;")
            await db.execute(
                """CREATE TABLE IF NOT EXISTS user_memory (
                    user_id INTEGER PRIMARY KEY,
                    memory TEXT NOT NULL DEFAULT '',
                    updated_at TEXT
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS user_personalization (
                    user_id INTEGER PRIMARY KEY,
                    guide TEXT NOT NULL DEFAULT '',
                    updated_at TEXT
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS user_identity (
                    user_id INTEGER PRIMARY KEY,
                    content TEXT NOT NULL DEFAULT '',
                    updated_at TEXT
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS auto_channels (
                    channel_id INTEGER PRIMARY KEY,
                    guild_id INTEGER,
                    added_at TEXT
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS reasoning_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    channel_id INTEGER,
                    reasoning TEXT,
                    created_at TEXT
                )"""
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_reasoning_channel ON reasoning_log(channel_id)"
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS global_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    role TEXT,
                    content TEXT,
                    channel_id INTEGER,
                    channel_name TEXT,
                    guild_id INTEGER,
                    guild_name TEXT,
                    created_at TEXT
                )"""
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_global_history_user ON global_history(user_id)"
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS intimacy_scenes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    last_act_at TEXT NOT NULL,
                    closed_at TEXT
                )"""
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_intimacy_scenes_user_channel "
                "ON intimacy_scenes(user_id, channel_id, id DESC)"
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS intimacy_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scene_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    turn_id INTEGER,
                    kind TEXT NOT NULL DEFAULT 'act',
                    act TEXT NOT NULL,
                    cum_place TEXT,
                    source TEXT NOT NULL DEFAULT 'main',
                    raw_tag TEXT,
                    created_at TEXT NOT NULL
                )"""
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_intimacy_events_user_channel "
                "ON intimacy_events(user_id, channel_id, id DESC)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_intimacy_events_turn "
                "ON intimacy_events(user_id, turn_id)"
            )
            await db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_intimacy_act_once "
                "ON intimacy_events(scene_id, act) WHERE kind = 'act'"
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS user_settings (
                    user_id INTEGER NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at TEXT,
                    PRIMARY KEY (user_id, key)
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS channel_settings (
                    channel_id INTEGER NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at TEXT,
                    PRIMARY KEY (channel_id, key)
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS user_lust (
                    user_id INTEGER PRIMARY KEY,
                    lust_value REAL NOT NULL DEFAULT 0.0,
                    updated_at TEXT
                )"""
            )
            # Migration: tách Lust (cấp độ lâu dài) khỏi Arousal (hưng phấn tạm thời).
            async with db.execute("PRAGMA table_info(user_lust)") as _cur:
                _lust_cols = {_r[1] for _r in await _cur.fetchall()}
            for _col, _ddl in (
                ("arousal", "ALTER TABLE user_lust ADD COLUMN arousal REAL NOT NULL DEFAULT 0.0"),
                ("arousal_at", "ALTER TABLE user_lust ADD COLUMN arousal_at REAL"),
                ("lust_level", "ALTER TABLE user_lust ADD COLUMN lust_level INTEGER NOT NULL DEFAULT 0"),
                ("lust_day", "ALTER TABLE user_lust ADD COLUMN lust_day TEXT"),
                ("lust_gained", "ALTER TABLE user_lust ADD COLUMN lust_gained INTEGER NOT NULL DEFAULT 0"),
                ("lewd_points", "ALTER TABLE user_lust ADD COLUMN lewd_points REAL NOT NULL DEFAULT 0.0"),
                ("last_intimacy_at", "ALTER TABLE user_lust ADD COLUMN last_intimacy_at TEXT"),
                ("lewd_curve", "ALTER TABLE user_lust ADD COLUMN lewd_curve INTEGER NOT NULL DEFAULT 0"),
            ):
                if _col not in _lust_cols:
                    await db.execute(_ddl)
            if "lewd_curve" not in _lust_cols:
                # Migrate điểm lẻ kiểu cũ (0..100 mỗi cấp) sang ngưỡng parabol mới,
                # giữ nguyên % tiến độ trong cấp hiện tại.
                async with db.execute(
                    "SELECT user_id, lust_level, lewd_points FROM user_lust"
                ) as _cur:
                    _rows = await _cur.fetchall()
                for _uid, _lv, _pts in _rows:
                    _lv = max(0, min(int(_lv or 0), int(C.LUST_MAX_LEVEL)))
                    _need = C.lust_level_need(min(_lv + 1, int(C.LUST_MAX_LEVEL)))
                    _new = float(_pts or 0.0) / 100.0 * _need
                    await db.execute(
                        "UPDATE user_lust SET lewd_points = ?, lewd_curve = 1 WHERE user_id = ?",
                        (_new, _uid),
                    )
            if "lust_curve_v2" not in _lust_cols:
                # Đổi thang Lust 5 cấp (0..5) sang 10 cấp (0..10): giữ vị trí tương đối,
                # reset tiến độ trong cấp (điểm cũ không cùng thang đo).
                await db.execute(
                    "ALTER TABLE user_lust ADD COLUMN lust_curve_v2 INTEGER NOT NULL DEFAULT 0"
                )
                async with db.execute(
                    "SELECT user_id, lust_level FROM user_lust"
                ) as _cur:
                    _rows = await _cur.fetchall()
                for _uid, _lv in _rows:
                    _new_lv = min(int(C.LUST_MAX_LEVEL), max(0, int(_lv or 0)) * 2)
                    await db.execute(
                        "UPDATE user_lust SET lust_level = ?, lewd_points = 0, "
                        "lust_curve_v2 = 1 WHERE user_id = ?",
                        (_new_lv, _uid),
                    )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS user_experience (
                    user_id INTEGER PRIMARY KEY,
                    experience_value REAL NOT NULL DEFAULT 0.0,
                    updated_at TEXT
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS memory_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    event_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    amount REAL NOT NULL DEFAULT 0.0,
                    source TEXT NOT NULL DEFAULT '',
                    turn_id INTEGER,
                    created_at TEXT NOT NULL,
                    announced_at TEXT
                )"""
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_events_user_kind "
                "ON memory_events(user_id, kind, id DESC)"
            )
            await db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_memory_milestone_once "
                "ON memory_events(user_id, event_key) WHERE kind = 'milestone'"
            )
            await db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_memory_treasure_turn "
                "ON memory_events(user_id, kind, turn_id) "
                "WHERE kind = 'treasure' AND turn_id IS NOT NULL"
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS daily_summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    window_start TEXT NOT NULL,
                    window_end TEXT NOT NULL,
                    source_first_history_id INTEGER,
                    source_last_history_id INTEGER,
                    source_count INTEGER NOT NULL DEFAULT 0,
                    content_hash TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    token_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'completed',
                    prompt_version TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, window_start, window_end, content_hash)
                )"""
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_daily_summaries_user_window "
                "ON daily_summaries(user_id, window_start, window_end)"
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS daily_summary_compactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    source_first_summary_id INTEGER NOT NULL,
                    source_last_summary_id INTEGER NOT NULL,
                    window_start TEXT NOT NULL,
                    window_end TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    token_count INTEGER NOT NULL DEFAULT 0,
                    prompt_version TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(user_id, source_last_summary_id, content_hash)
                )"""
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_summary_compactions_user "
                "ON daily_summary_compactions(user_id, window_end DESC)"
            )
            await db.commit()

    async def get_memory(self, user_id: int) -> str:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT memory FROM user_memory WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                return row["memory"] if row else ""

    async def set_memory(self, user_id: int, memory: str):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO user_memory (user_id, memory, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET memory=excluded.memory, updated_at=excluded.updated_at""",
                (user_id, memory.strip(), now),
            )
            await db.commit()

    async def set_gender_memory(self, user_id: int, value: str | None) -> str:
        """Ghi/xóa giới tính trong user_memory, luôn dùng đúng một dòng chuẩn."""
        current = await self.get_memory(user_id)
        new_memory = gender_memory.upsert(current, value)
        await self.set_memory(user_id, new_memory)
        return new_memory

    async def get_personalization(self, user_id: int) -> str:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT guide FROM user_personalization WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                return row["guide"] if row else ""

    async def set_personalization(self, user_id: int, guide: str):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO user_personalization (user_id, guide, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET guide=excluded.guide, updated_at=excluded.updated_at""",
                (user_id, guide.strip(), now),
            )
            await db.commit()

    async def clear_personalization(self, user_id: int):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM user_personalization WHERE user_id = ?", (user_id,))
            await db.commit()

    async def get_identity(self, user_id: int) -> str:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT content FROM user_identity WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                return row["content"] if row else ""

    async def set_identity(self, user_id: int, content: str):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO user_identity (user_id, content, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET content=excluded.content, updated_at=excluded.updated_at""",
                (user_id, content.strip(), now),
            )
            await db.commit()

    async def clear_identity(self, user_id: int):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM user_identity WHERE user_id = ?", (user_id,))
            await db.commit()

    async def get_user_setting(self, user_id: int, key: str, default: str | None = None) -> str | None:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT value FROM user_settings WHERE user_id = ? AND key = ?", (user_id, key)
            ) as cur:
                row = await cur.fetchone()
                return row["value"] if row else default

    async def set_user_setting(self, user_id: int, key: str, value: str):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO user_settings (user_id, key, value, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                (user_id, key, value, now),
            )
            await db.commit()

    async def append_memory(self, user_id: int, note: str):
        if gender_memory.is_gender_line(note):
            await self.set_gender_memory(user_id, gender_memory.normalize(note))
            return
        current = await self.get_memory(user_id)
        combined = (current + "\n- " + note.strip()).strip() if current else "- " + note.strip()
        await self.set_memory(user_id, combined)

    async def apply_memory_diff(self, user_id: int, add: list[str] = None, remove: list[str] = None) -> str:
        """Cập nhật memory theo dạng diff: xoá các dòng khớp `remove`, rồi thêm các dòng mới trong `add`."""
        add = [a.strip() for a in (add or []) if a and a.strip()]
        remove = [r.strip() for r in (remove or []) if r and r.strip()]

        current = await self.get_memory(user_id)
        lines = [l for l in current.split("\n") if l.strip()] if current else []

        if remove:
            def _should_keep(line: str) -> bool:
                stripped = line.lstrip("- ").strip().lower()
                return not any(r.lower() in stripped for r in remove)

            lines = [l for l in lines if _should_keep(l)]

        for note in add:
            lines.append(note if note.startswith("-") else f"- {note}")

        new_memory = "\n".join(lines)
        await self.set_memory(user_id, new_memory)
        return new_memory

    async def clear_memory(self, user_id: int):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM user_memory WHERE user_id = ?", (user_id,))
            await db.commit()

    async def add_auto_channel(self, channel_id: int, guild_id: int):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT OR IGNORE INTO auto_channels (channel_id, guild_id, added_at) VALUES (?, ?, ?)",
                (channel_id, guild_id, now),
            )
            await db.commit()

    async def remove_auto_channel(self, channel_id: int) -> bool:
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute("DELETE FROM auto_channels WHERE channel_id = ?", (channel_id,))
            await db.commit()
            return cur.rowcount > 0

    async def is_auto_channel(self, channel_id: int) -> bool:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT 1 FROM auto_channels WHERE channel_id = ?", (channel_id,)
            ) as cur:
                return (await cur.fetchone()) is not None

    async def list_auto_channels(self, guild_id: int):
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT channel_id FROM auto_channels WHERE guild_id = ?", (guild_id,)
            ) as cur:
                rows = await cur.fetchall()
                return [r[0] for r in rows]

    async def save_reasoning(self, user_id: int, channel_id: int, reasoning: str):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT INTO reasoning_log (user_id, channel_id, reasoning, created_at) VALUES (?, ?, ?, ?)",
                (user_id, channel_id, reasoning[:6000], now),
            )
            await db.execute(
                """DELETE FROM reasoning_log WHERE channel_id = ? AND id NOT IN (
                       SELECT id FROM reasoning_log WHERE channel_id = ? ORDER BY id DESC LIMIT 20
                   )""",
                (channel_id, channel_id),
            )
            await db.commit()

    async def get_last_reasoning(self, channel_id: int, user_id: int | None = None):
        sql = "SELECT reasoning, created_at FROM reasoning_log WHERE channel_id = ?"
        params = [channel_id]
        if user_id is not None:
            sql += " AND user_id = ?"
            params.append(user_id)
        sql += " ORDER BY id DESC LIMIT 1"
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(sql, tuple(params)) as cur:
                return await cur.fetchone()

    async def add_global_history(self, user_id: int, role: str, content: str, channel_id: int = None, channel_name: str = None, guild_id: int = None, guild_name: str = None, keep: int = 60):
        if not content or not content.strip():
            return
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT INTO global_history (user_id, role, content, channel_id, channel_name, guild_id, guild_name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, role, content.strip(), channel_id, channel_name, guild_id, guild_name, now),
            )
            await db.execute(
                """DELETE FROM global_history WHERE user_id = ? AND id NOT IN (
                       SELECT id FROM global_history WHERE user_id = ? ORDER BY id DESC LIMIT ?
                   )""",
                (user_id, user_id, keep),
            )
            await db.commit()

    async def get_global_history(self, user_id: int, limit: int = 30):
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT role, content FROM global_history WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ) as cur:
                rows = await cur.fetchall()
                return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    async def search_global_history(
        self, user_id: int, query: str = None, channel_id: int = None, guild_id: int = None,
        channel_name: str = None, guild_name: str = None, limit: int = 10,
    ):
        conditions = ["user_id = ?"]
        params = [user_id]
        if channel_id is not None:
            conditions.append("channel_id = ?")
            params.append(channel_id)
        if guild_id is not None:
            conditions.append("guild_id = ?")
            params.append(guild_id)
        if channel_name:
            conditions.append("channel_name LIKE ?")
            params.append(f"%{channel_name}%")
        if guild_name:
            conditions.append("guild_name LIKE ?")
            params.append(f"%{guild_name}%")
        if query:
            conditions.append("content LIKE ?")
            params.append(f"%{query}%")
        where = " AND ".join(conditions)
        params.append(limit)
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT role, content, channel_id, channel_name, guild_id, guild_name, created_at FROM global_history WHERE {where} ORDER BY id DESC LIMIT ?",
                params,
            ) as cur:
                rows = await cur.fetchall()
                return [dict(r) for r in reversed(rows)]

    async def get_global_history_window(self, user_id: int, window_start: str, window_end: str):
        """Return raw history rows for one summarizer window, oldest first."""
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT id, role, content, channel_id, channel_name, guild_id,
                          guild_name, created_at
                     FROM global_history
                    WHERE user_id = ? AND created_at >= ? AND created_at < ?
                    ORDER BY id ASC""",
                (user_id, window_start, window_end),
            ) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def get_first_history_at(self, user_id: int, since: str | None = None) -> str | None:
        """Return the earliest user-message timestamp, optionally after a reset point."""
        sql = "SELECT MIN(created_at) FROM global_history WHERE user_id = ? AND role = 'user'"
        params: list = [user_id]
        if since:
            sql += " AND created_at >= ?"
            params.append(since)
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(sql, params) as cur:
                row = await cur.fetchone()
        return row[0] if row and row[0] else None

    async def get_global_history_user_ids(self):
        async with aiosqlite.connect(self.path) as db:
            async with db.execute("SELECT DISTINCT user_id FROM global_history WHERE user_id IS NOT NULL") as cur:
                return [row[0] for row in await cur.fetchall()]

    async def save_daily_summary(
        self,
        user_id: int,
        window_start: str,
        window_end: str,
        summary_json: str,
        content_hash: str,
        source_first_history_id: int | None = None,
        source_last_history_id: int | None = None,
        source_count: int = 0,
        token_count: int = 0,
        prompt_version: str | None = None,
    ) -> bool:
        """Persist a non-empty canonical summary; duplicate retries are no-ops."""
        if not summary_json.strip() or source_count <= 0:
            return False

        await self._ensure_daily_summary_schema()
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                """INSERT OR IGNORE INTO daily_summaries (
                       user_id, window_start, window_end,
                       source_first_history_id, source_last_history_id,
                       source_count, content_hash, summary_json, token_count,
                       status, prompt_version, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?, ?)""",
                (
                    user_id,
                    window_start,
                    window_end,
                    source_first_history_id,
                    source_last_history_id,
                    source_count,
                    content_hash,
                    summary_json.strip(),
                    token_count,
                    prompt_version,
                    now,
                    now,
                ),
            )
            await db.commit()
            return cur.rowcount > 0

    async def get_daily_summary_window(self, user_id: int, window_start: str, window_end: str):
        await self._ensure_daily_summary_schema()
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT id, content_hash, source_count, token_count, status
                     FROM daily_summaries
                    WHERE user_id = ? AND window_start = ? AND window_end = ?
                    ORDER BY id DESC LIMIT 1""",
                (user_id, window_start, window_end),
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def get_latest_daily_summary(self, user_id: int):
        await self._ensure_daily_summary_schema()
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM daily_summaries
                    WHERE user_id = ? AND status = 'completed'
                    ORDER BY window_end DESC, id DESC LIMIT 1""",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def get_daily_summaries_older_than(self, user_id: int, cutoff: str, after_id: int = 0):
        await self._ensure_daily_summary_schema()
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM daily_summaries
                    WHERE user_id = ? AND window_end <= ? AND status = 'completed' AND id > ?
                    ORDER BY window_start ASC, id ASC""",
                (user_id, cutoff, after_id),
            ) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def get_latest_daily_compaction(self, user_id: int):
        await self._ensure_daily_summary_schema()
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM daily_summary_compactions
                    WHERE user_id = ? ORDER BY source_last_summary_id DESC, id DESC LIMIT 1""",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def save_daily_compaction(
        self, user_id: int, source_first_summary_id: int, source_last_summary_id: int,
        window_start: str, window_end: str, summary_json: str, content_hash: str,
        token_count: int = 0, prompt_version: str | None = None,
    ) -> bool:
        if not summary_json.strip():
            return False
        await self._ensure_daily_summary_schema()
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                """INSERT OR IGNORE INTO daily_summary_compactions (
                    user_id, source_first_summary_id, source_last_summary_id,
                    window_start, window_end, content_hash, summary_json,
                    token_count, prompt_version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, source_first_summary_id, source_last_summary_id,
                 window_start, window_end, content_hash, summary_json.strip(),
                 token_count, prompt_version, now),
            )
            await db.commit()
            return cur.rowcount > 0

    async def get_daily_summary_context(self, user_id: int, keep_latest: int = 3):
        """Return one old-period compaction plus the newest daily summaries."""
        await self._ensure_daily_summary_schema()
        compaction = await self.get_latest_daily_compaction(user_id)
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                                """SELECT summary.* FROM daily_summaries summary
                                        WHERE summary.user_id = ? AND summary.status = 'completed'
                                            AND summary.id IN (
                                                SELECT MAX(id) FROM daily_summaries latest
                                                 WHERE latest.user_id = summary.user_id
                                                     AND latest.window_end = summary.window_end
                                                     AND latest.status = 'completed'
                                            )
                                        ORDER BY summary.window_end DESC, summary.id DESC LIMIT ?""",
                                (user_id, keep_latest),
            ) as cur:
                latest = [dict(row) for row in reversed(await cur.fetchall())]
        return ([compaction] if compaction else []) + latest

    async def clear_global_history(self, user_id: int):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM global_history WHERE user_id = ?", (user_id,))
            await db.commit()

    # Memory events (milestones + treasures)
    async def record_memory_event(
        self, user_id: int, kind: str, event_key: str, title: str,
        detail: str = "", amount: float = 0.0, source: str = "",
        turn_id: int | None = None, created_at: str | None = None,
        announced_at: str | None = None,
    ) -> bool:
        """Insert a milestone/treasure; duplicate milestone or turn is ignored."""
        now = created_at or datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                """INSERT OR IGNORE INTO memory_events
                   (user_id, kind, event_key, title, detail, amount, source,
                    turn_id, created_at, announced_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, kind, event_key, title, detail.strip(), float(amount),
                 source, turn_id, now, announced_at),
            )
            await db.commit()
            return cur.rowcount > 0

    async def get_memory_event(self, user_id: int, event_key: str) -> dict | None:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM memory_events
                   WHERE user_id = ? AND event_key = ?
                   ORDER BY id DESC LIMIT 1""",
                (user_id, event_key),
            ) as cur:
                row = await cur.fetchone()
        return dict(row) if row else None

    async def get_memory_events(
        self, user_id: int, kind: str | None = None, limit: int = 10,
    ) -> list[dict]:
        where = ["user_id = ?"]
        params: list = [user_id]
        if kind:
            where.append("kind = ?")
            params.append(kind)
        params.append(int(limit))
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""SELECT * FROM memory_events WHERE {' AND '.join(where)}
                    ORDER BY id DESC LIMIT ?""",
                params,
            ) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def get_pending_milestone(
        self, user_id: int, exclude_keys: list[str] | None = None,
    ) -> dict | None:
        where = [
            "user_id = ?", "kind = 'milestone'",
            "announced_at IS NULL", "event_key <> 'first_meet'",
        ]
        params: list = [user_id]
        if exclude_keys:
            placeholders = ", ".join("?" for _ in exclude_keys)
            where.append(f"event_key NOT IN ({placeholders})")
            params.extend(exclude_keys)
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""SELECT * FROM memory_events WHERE {' AND '.join(where)}
                    ORDER BY id DESC LIMIT 1""",
                params,
            ) as cur:
                row = await cur.fetchone()
        return dict(row) if row else None

    async def mark_memory_event_announced(self, event_id: int):
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "UPDATE memory_events SET announced_at = ? WHERE id = ?",
                (now, int(event_id)),
            )
            await db.commit()

    async def get_milestone_keys(self, user_id: int) -> set[str]:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT event_key FROM memory_events WHERE user_id = ? AND kind = 'milestone'",
                (int(user_id),),
            ) as cur:
                return {str(row[0]) for row in await cur.fetchall()}

    async def mark_milestones_announced(self, user_id: int, event_keys: list[str]):
        keys = [k for k in (event_keys or []) if k]
        if not keys:
            return
        now = datetime.now(timezone.utc).isoformat()
        placeholders = ", ".join("?" for _ in keys)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                f"UPDATE memory_events SET announced_at = COALESCE(announced_at, ?) "
                f"WHERE user_id = ? AND kind = 'milestone' AND event_key IN ({placeholders})",
                [now, int(user_id), *keys],
            )
            await db.commit()

    async def clear_memory_events(self, user_id: int):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM memory_events WHERE user_id = ?", (user_id,))
            await db.commit()

    # Intimacy stats (scene + event)
    @staticmethod
    def _parse_utc(value: str | None):
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    async def record_intimacy_events(
        self,
        user_id: int,
        channel_id: int,
        turn_id: int | None,
        acts: list[str],
        cums: list[str],
        source: str = "main",
        raw_tag: str = "",
        idle_minutes: int | None = None,
        cum_dedupe_minutes: int | None = None,
    ) -> dict:
        """Ghi act/cum vào scene hiện tại; act chỉ tính 1 lần/scene."""
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        idle_minutes = int(idle_minutes or C.INTIMACY_SCENE_IDLE_MINUTES)
        cum_dedupe_minutes = int(cum_dedupe_minutes or C.INTIMACY_CUM_DEDUPE_MINUTES)
        acts = list(dict.fromkeys(a for a in acts if a))
        cums = list(cums or [])
        added_acts: list[str] = []
        added_cums: list[str] = []

        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            # Đổi kênh = đóng scene cũ. Reflection không được đóng scene hiện tại.
            if source == "main":
                await db.execute(
                    """UPDATE intimacy_scenes SET closed_at = ?
                       WHERE user_id = ? AND channel_id <> ? AND closed_at IS NULL""",
                    (now_iso, user_id, channel_id),
                )
            async with db.execute(
                """SELECT * FROM intimacy_scenes
                   WHERE user_id = ? AND channel_id = ? AND closed_at IS NULL
                   ORDER BY id DESC LIMIT 1""",
                (user_id, channel_id),
            ) as cur:
                scene = await cur.fetchone()

            if scene:
                last_at = self._parse_utc(scene["last_act_at"])
                started_at = self._parse_utc(scene["started_at"])
                stale = not last_at or (now - last_at).total_seconds() > idle_minutes * 60
                new_day = bool(
                    started_at
                    and started_at.astimezone(C.GMT7).date()
                    != now.astimezone(C.GMT7).date()
                )
                if stale or new_day:
                    await db.execute(
                        "UPDATE intimacy_scenes SET closed_at = ? WHERE id = ?",
                        (now_iso, scene["id"]),
                    )
                    scene = None

            if scene is None and source == "reflection":
                async with db.execute(
                    """SELECT 1 FROM intimacy_scenes
                       WHERE user_id = ? AND channel_id <> ? AND closed_at IS NULL
                       LIMIT 1""",
                    (user_id, channel_id),
                ) as cur:
                    other_open = await cur.fetchone()
                if other_open:
                    await db.commit()
                    return {"scene_id": None, "acts_added": [], "cums_added": []}

            if scene is None:
                cursor = await db.execute(
                    """INSERT INTO intimacy_scenes
                       (user_id, channel_id, started_at, last_act_at)
                       VALUES (?, ?, ?, ?)""",
                    (user_id, channel_id, now_iso, now_iso),
                )
                scene_id = cursor.lastrowid
            else:
                scene_id = scene["id"]
                await db.execute(
                    "UPDATE intimacy_scenes SET last_act_at = ? WHERE id = ?",
                    (now_iso, scene_id),
                )

            for act in acts:
                async with db.execute(
                    "SELECT 1 FROM intimacy_events WHERE scene_id = ? AND kind = 'act' AND act = ? LIMIT 1",
                    (scene_id, act),
                ) as cur:
                    exists = await cur.fetchone()
                if exists:
                    continue
                await db.execute(
                    """INSERT INTO intimacy_events
                       (scene_id, user_id, channel_id, turn_id, kind, act, cum_place,
                        source, raw_tag, created_at)
                       VALUES (?, ?, ?, ?, 'act', ?, NULL, ?, ?, ?)""",
                    (scene_id, user_id, channel_id, turn_id, act, source, raw_tag, now_iso),
                )
                added_acts.append(act)

            for place in cums:
                async with db.execute(
                    """SELECT created_at FROM intimacy_events
                       WHERE scene_id = ? AND kind = 'cum'
                       ORDER BY id DESC LIMIT 1""",
                    (scene_id,),
                ) as cur:
                    last_cum = await cur.fetchone()
                last_cum_at = self._parse_utc(last_cum["created_at"]) if last_cum else None
                if last_cum_at and (now - last_cum_at).total_seconds() <= cum_dedupe_minutes * 60:
                    continue
                await db.execute(
                    """INSERT INTO intimacy_events
                       (scene_id, user_id, channel_id, turn_id, kind, act, cum_place,
                        source, raw_tag, created_at)
                       VALUES (?, ?, ?, ?, 'cum', 'cum', ?, ?, ?, ?)""",
                    (scene_id, user_id, channel_id, turn_id, place, source, raw_tag, now_iso),
                )
                added_cums.append(place)

            await db.execute(
                "UPDATE intimacy_scenes SET last_act_at = ? WHERE id = ?",
                (now_iso, scene_id),
            )
            await db.commit()

        return {
            "scene_id": scene_id,
            "acts_added": added_acts,
            "cums_added": added_cums,
        }

    async def close_all_intimacy_scenes(self, user_id: int) -> bool:
        now_iso = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                """UPDATE intimacy_scenes SET closed_at = ?
                   WHERE user_id = ? AND closed_at IS NULL""",
                (now_iso, user_id),
            )
            await db.commit()
            return bool(cur.rowcount)

    async def close_intimacy_scene(self, user_id: int, channel_id: int) -> bool:
        now_iso = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                """UPDATE intimacy_scenes SET closed_at = ?
                   WHERE id = (
                       SELECT id FROM intimacy_scenes
                       WHERE user_id = ? AND channel_id = ? AND closed_at IS NULL
                       ORDER BY id DESC LIMIT 1
                   )""",
                (now_iso, user_id, channel_id),
            )
            await db.commit()
            return bool(cur.rowcount)

    async def get_intimacy_state(self, user_id: int, channel_id: int) -> dict | None:
        now = datetime.now(timezone.utc)
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM intimacy_scenes
                   WHERE user_id = ? AND channel_id = ? AND closed_at IS NULL
                   ORDER BY id DESC LIMIT 1""",
                (user_id, channel_id),
            ) as cur:
                scene = await cur.fetchone()
            if not scene:
                return None
            last_at = self._parse_utc(scene["last_act_at"])
            started_at = self._parse_utc(scene["started_at"])
            if not last_at or (now - last_at).total_seconds() > C.INTIMACY_SCENE_IDLE_MINUTES * 60:
                return None
            if started_at and started_at.astimezone(C.GMT7).date() != now.astimezone(C.GMT7).date():
                return None
            async with db.execute(
                """SELECT act FROM intimacy_events
                   WHERE scene_id = ? AND kind = 'act' ORDER BY id""",
                (scene["id"],),
            ) as cur:
                acts = [row["act"] for row in await cur.fetchall()]
            async with db.execute(
                "SELECT COUNT(*) FROM intimacy_events WHERE scene_id = ? AND kind = 'cum'",
                (scene["id"],),
            ) as cur:
                cum_count = int((await cur.fetchone())[0] or 0)
        elapsed = int((now - started_at).total_seconds() // 60) if started_at else 0
        return {
            "scene_id": scene["id"],
            "elapsed_minutes": max(0, elapsed),
            "acts": acts,
            "cum_count": cum_count,
        }

    async def get_recent_intimacy_events(
        self,
        user_id: int,
        channel_id: int | None = None,
        limit: int = 5,
        kind: str | None = "act",
    ) -> list[dict]:
        where = ["user_id = ?"]
        params: list = [user_id]
        if channel_id is not None:
            where.append("channel_id = ?")
            params.append(channel_id)
        if kind is not None:
            where.append("kind = ?")
            params.append(kind)
        params.append(int(limit))
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""SELECT * FROM intimacy_events WHERE {' AND '.join(where)}
                    ORDER BY id DESC LIMIT ?""",
                params,
            ) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def get_intimacy_stats(self, user_id: int) -> dict:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT act, COUNT(*) AS n FROM intimacy_events
                   WHERE user_id = ? AND kind = 'act' GROUP BY act""",
                (user_id,),
            ) as cur:
                acts = {row["act"]: int(row["n"]) for row in await cur.fetchall()}
            async with db.execute(
                """SELECT cum_place, COUNT(*) AS n FROM intimacy_events
                   WHERE user_id = ? AND kind = 'cum' GROUP BY cum_place""",
                (user_id,),
            ) as cur:
                cums = {row["cum_place"]: int(row["n"]) for row in await cur.fetchall()}
            async with db.execute(
                """SELECT * FROM intimacy_events WHERE user_id = ?
                   ORDER BY id DESC LIMIT 1""",
                (user_id,),
            ) as cur:
                last_row = await cur.fetchone()
        return {
            "acts": acts,
            "cums": cums,
            "last": dict(last_row) if last_row else None,
        }

    async def get_intimacy_firsts(self, user_id: int, since: str | None = None) -> dict:
        """Earliest occurrence of each act/cum place, optionally after a reset point."""
        since_sql = " AND created_at >= ?" if since else ""
        params: list = [user_id] + ([since] if since else [])
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""SELECT act, MIN(created_at) AS first_at FROM intimacy_events
                    WHERE user_id = ? AND kind = 'act'{since_sql}
                    GROUP BY act""",
                params,
            ) as cur:
                acts = {row["act"]: row["first_at"] for row in await cur.fetchall()}
            async with db.execute(
                f"""SELECT cum_place, MIN(created_at) AS first_at FROM intimacy_events
                    WHERE user_id = ? AND kind = 'cum'{since_sql}
                    GROUP BY cum_place""",
                params,
            ) as cur:
                cums = {row["cum_place"]: row["first_at"] for row in await cur.fetchall()}
        return {"acts": acts, "cums": cums}

    async def get_latest_daily_summary(self, user_id: int) -> dict | None:
        await self._ensure_daily_summary_schema()
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT * FROM daily_summaries
                   WHERE user_id = ? AND status = 'completed'
                   ORDER BY window_end DESC, id DESC LIMIT 1""",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
        return dict(row) if row else None

    # Lust (persistent level) + Arousal (transient)
    async def get_arousal(self, user_id: int) -> float:
        """Arousal 0..100 with lazy exponential decay (half-life from config)."""
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT arousal, arousal_at FROM user_lust WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return 0.0
        value = float(row["arousal"] or 0.0)
        at = row["arousal_at"]
        if value > 0 and at:
            dt = max(0.0, time.time() - float(at))
            value *= math.pow(0.5, dt / float(C.AROUSAL_HALFLIFE))
        return max(0.0, min(float(C.AROUSAL_MAX), value))

    async def set_arousal(self, user_id: int, value: float):
        """Set arousal directly (writes the decay clock)."""
        value = max(0.0, min(float(C.AROUSAL_MAX), float(value)))
        now = time.time()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO user_lust (user_id, arousal, arousal_at, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET arousal=excluded.arousal,
                       arousal_at=excluded.arousal_at, updated_at=excluded.updated_at""",
                (user_id, value, now, datetime.now(timezone.utc).isoformat()),
            )
            await db.commit()

    async def add_arousal(self, user_id: int, amount: float) -> float:
        """Add to the decayed arousal and clamp to 0..100. Returns the new value."""
        value = max(0.0, min(float(C.AROUSAL_MAX), await self.get_arousal(user_id) + float(amount)))
        await self.set_arousal(user_id, value)
        return value

    async def reset_arousal(self, user_id: int):
        """Reset transient arousal to 0 (climax)."""
        await self.set_arousal(user_id, 0.0)

    async def reset_lewd(self, user_id: int):
        """Reset persistent lust (level + progress) to 0."""
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "UPDATE user_lust SET lust_level = 0, lewd_points = 0, updated_at = ? "
                "WHERE user_id = ?",
                (datetime.now(timezone.utc).isoformat(), user_id),
            )
            await db.commit()

    async def get_lust_level(self, user_id: int) -> int:
        """Persistent lust level 0..LUST_MAX_LEVEL (optional very slow decay)."""
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT lust_level, updated_at FROM user_lust WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return 0
        level = int(row["lust_level"] or 0)
        rate = float(C.LUST_DECAY_PER_DAY)
        at = row["updated_at"]
        if rate > 0 and level > 0 and at:
            try:
                days = max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(at)).total_seconds() / 86400.0)
                level -= int(days * rate)
            except Exception:
                pass
        return max(0, min(int(C.LUST_MAX_LEVEL), level))

    async def set_lust_level(self, user_id: int, level: int):
        """Set the persistent lust level directly."""
        level = max(0, min(int(C.LUST_MAX_LEVEL), int(level)))
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO user_lust (user_id, lust_level, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET lust_level=excluded.lust_level, updated_at=excluded.updated_at""",
                (user_id, level, datetime.now(timezone.utc).isoformat()),
            )
            await db.commit()

    async def add_lust_level(self, user_id: int, delta: int) -> int:
        """Change the persistent level (per-tag clamp only). Returns the new level."""
        delta = max(-int(C.LUST_TAG_MAX), min(int(C.LUST_TAG_MAX), int(delta)))
        if delta == 0:
            return await self.get_lust_level(user_id)
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT lust_level FROM user_lust WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
            current = int(row["lust_level"] or 0) if row else 0
            new_level = max(0, min(int(C.LUST_MAX_LEVEL), current + delta))
            await db.execute(
                """INSERT INTO user_lust (user_id, lust_level, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET lust_level=excluded.lust_level,
                       updated_at=excluded.updated_at""",
                (user_id, new_level, datetime.now(timezone.utc).isoformat()),
            )
            await db.commit()
        return new_level

    async def get_lewd(self, user_id: int) -> dict:
        """Tra ve {'level': int, 'points': float} diem dam hien tai."""
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT lust_level, lewd_points FROM user_lust WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
        return {
            "level": int(row["lust_level"] or 0) if row else 0,
            "points": float(row["lewd_points"] or 0.0) if row else 0.0,
        }

    async def add_lewd(self, user_id: int, points: float) -> dict:
        """Cong/tru diem dam. Du nguong -> +Lust; tut duoi 0 -> -Lust."""
        points = float(points)
        if points == 0:
            return await self.get_lewd(user_id)
        max_lv = int(C.LUST_MAX_LEVEL)

        def _need(lv: int) -> float:
            return max(1.0, float(C.lust_level_need(lv)))
        now = datetime.now(timezone.utc)
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT lust_level, lewd_points FROM user_lust WHERE user_id = ?",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
            level = int(row["lust_level"] or 0) if row else 0
            pts = float(row["lewd_points"] or 0.0) if row else 0.0
            pts += points
            levels = 0
            while level < max_lv and pts >= _need(level + 1):
                pts -= _need(level + 1)
                level += 1
                levels += 1
            while pts < 0 and level > 0:
                pts += _need(level)
                level -= 1
                levels -= 1
            if pts < 0:
                pts = 0.0
            if level >= max_lv:
                pts = min(pts, _need(max_lv))
            await db.execute(
                """INSERT INTO user_lust (user_id, lust_level, lewd_points, last_intimacy_at, lewd_curve, updated_at)
                   VALUES (?, ?, ?, ?, 1, ?)
                   ON CONFLICT(user_id) DO UPDATE SET lust_level=excluded.lust_level,
                       lewd_points=excluded.lewd_points, lewd_curve=1,
                       last_intimacy_at=COALESCE(excluded.last_intimacy_at, user_lust.last_intimacy_at),
                       updated_at=excluded.updated_at""",
                (user_id, level, pts,
                 now.isoformat() if points > 0 else None, now.isoformat()),
            )
            await db.commit()
        return {"level": level, "points": pts, "levels": levels}

    async def decay_lewd(self, user_id: int):
        """Khong than mat >= LUST_DECAY_DAYS ngay -> tru mot nguong moi chu ky (ve trang)."""
        days = float(getattr(C, "LUST_DECAY_DAYS", 30) or 0)
        if days <= 0:
            return
        now = datetime.now(timezone.utc)
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT last_intimacy_at, lust_level FROM user_lust WHERE user_id = ?",
                (user_id,),
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return
        if not row["last_intimacy_at"]:
            async with aiosqlite.connect(self.path) as db:
                await db.execute(
                    "UPDATE user_lust SET last_intimacy_at = ? WHERE user_id = ?",
                    (now.isoformat(), user_id),
                )
                await db.commit()
            return
        try:
            last = datetime.fromisoformat(row["last_intimacy_at"])
        except ValueError:
            return
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        cycles = int((now - last).total_seconds() // (days * 86400))
        if cycles < 1:
            return
        _lv = int(row["lust_level"] or 0)
        _penalty = float(C.lust_level_need(max(1, _lv)))
        await self.add_lewd(user_id, -cycles * _penalty)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "UPDATE user_lust SET last_intimacy_at = ? WHERE user_id = ?",
                ((last + timedelta(days=days * cycles)).isoformat(), user_id),
            )
            await db.commit()

    async def clear_lust(self, user_id: int):
        """Clear all lust/arousal data for a user."""
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM user_lust WHERE user_id = ?", (user_id,))
            await db.commit()

    # Experience table
    async def get_experience(self, user_id: int) -> float:
        """Get experience value."""
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT experience_value FROM user_experience WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                return float(row["experience_value"]) if row else 0.0

    async def set_experience(self, user_id: int, experience_value: float):
        """Set experience value directly."""
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO user_experience (user_id, experience_value, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET experience_value=excluded.experience_value, updated_at=excluded.updated_at""",
                (user_id, max(0.0, experience_value), now),
            )
            await db.commit()

    async def increment_experience(self, user_id: int, amount: float):
        """Increment experience with clamping to >= 0."""
        current = await self.get_experience(user_id)
        new_value = max(0.0, current + amount)
        await self.set_experience(user_id, new_value)

    async def clear_experience(self, user_id: int):
        """Clear experience for a user."""
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM user_experience WHERE user_id = ?", (user_id,))
            await db.commit()

    # User settings (speedrun etc.)
    async def get_setting(self, user_id: int, key: str) -> str | None:
        """Get a single user setting value, or None if not set."""
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT value FROM user_settings WHERE user_id = ? AND key = ?", (user_id, key)
            ) as cur:
                row = await cur.fetchone()
        return row["value"] if row else None

    async def set_setting(self, user_id: int, key: str, value: str):
        """Set a single user setting value."""
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO user_settings (user_id, key, value, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
                (user_id, key, value, now),
            )
            await db.commit()

    async def delete_setting(self, user_id: int, key: str):
        """Delete one user setting (e.g. birthday)."""
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "DELETE FROM user_settings WHERE user_id = ? AND key = ?", (user_id, key)
            )
            await db.commit()

    async def clear_user_settings(self, user_id: int):
        """Clear all per-user settings (dùng cho !forget)."""
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM user_settings WHERE user_id = ?", (user_id,))
            await db.commit()

    # Channel settings (scene, v.v.)
    async def get_channel_setting(self, channel_id: int, key: str) -> str | None:
        """Get a single channel setting value, or None if not set."""
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT value FROM channel_settings WHERE channel_id = ? AND key = ?",
                (channel_id, key),
            ) as cur:
                row = await cur.fetchone()
        return row["value"] if row else None

    async def set_channel_setting(self, channel_id: int, key: str, value: str):
        """Set a single channel setting value."""
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO channel_settings (channel_id, key, value, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(channel_id, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
                (channel_id, key, value, now),
            )
            await db.commit()

    async def delete_channel_setting(self, channel_id: int, key: str):
        """Delete one channel setting."""
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "DELETE FROM channel_settings WHERE channel_id = ? AND key = ?",
                (channel_id, key),
            )
            await db.commit()

    async def get_user_ids_with_setting(self, key: str, value: str) -> list[int]:
        """Return all user IDs whose setting `key` equals `value`."""
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT user_id FROM user_settings WHERE key = ? AND value = ?", (key, value)
            ) as cur:
                rows = await cur.fetchall()
        return [int(row[0]) for row in rows]
