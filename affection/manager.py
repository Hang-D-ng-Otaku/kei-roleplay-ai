"""
affection/manager.py
~~~~~~~~~~~~~~~~~~~~
Facade. Import this everywhere.

    from affection import affection

Startup:
    await affection.initialize()
    asyncio.create_task(affection.start())

Per message:
    ctx = await affection.on_interaction(user_id, scope={"is_dm": ...})
    block = affection.build_prompt_block(ctx)      # goes into the system prompt

Model output (stripped from the reply, effects applied):
    text = affection.parse_and_apply_mood_tag(text, user_id=..., scope=..., turn_id=message.id)

Tags understood:
    <mood>joy+8 anxiety+3 | reason</mood>   emotion vector (per-user offset + a little global leak)
    <mood>-5</mood>                         legacy number (N/30 x 0.15 -> joy / sadness)
    <shocked>reason</shocked>               surprise spike (global)
    <bond>N</bond>                          bond change for the current speaker (see bond.adjust)
"""

import config as C
import re
import time

from client import db
from gifts import CUSTOM_GIFT_ACTIVE, clamp_custom_bond
from config import (
    AFFECTION_AROUSED_BOND_THRESHOLD,
    LUST_MAX_LEVEL,
    LUST_PROACTIVE_LEVEL,
    SPEEDRUN_BOND_MULT,
    SPEEDRUN_BOND_START,
    SPEEDRUN_LUST_FLOOR,
    SPEEDRUN_NSFW_BOND_THRESHOLD,
    TAG_DEDUPE_WINDOW,
)
from affection import mood as _mood
from affection import bond as _bond
from affection import special as _special
from affection import relation as _relation
from affection.lust import lust as _lust
from affection.experience import experience as _experience

# Anything between <mood> and </mood>: new emotion syntax or a plain number.
# Closing tag is optional so a truncated/unclosed tag does not leak its body into the reply.
_MOOD_ANY_RE = re.compile(r"<mood>(?P<body>.*?)(?:</mood>|$)", re.IGNORECASE | re.DOTALL)

# Last-resort recovery for a bare mood body with no tags at all, e.g.
# "Hừ~ ... curiosity+5 surprise+2 | bị gọi bất ngờ".
_MOOD_EMO_NAMES = "joy|warmth|excitement|sadness|anger|anxiety|surprise|fatigue|curiosity"
_BARE_MOOD_RE = re.compile(
    rf"(?P<lead>^|[ \t])(?P<body>"
    rf"(?:(?:{_MOOD_EMO_NAMES})[ \t]*[+\-−–—][ \t]*\d+(?:\.\d+)?[ \t]*){{1,3}}"
    rf"(?:\|[^\n]*)?)$",
    re.IGNORECASE,
)

# Malformed legacy variants the model has been seen to produce (kept from the old parser).
_MOOD_LEGACY_RE = re.compile(
    r"<mood>\s*(?P<v1>[+-]?\d+(?:\.\d+)?)\s*</mood>"    # canonical:  <mood>-5</mood>
    r"|</mood>\s*\[(?P<v2>[+-]?\d+(?:\.\d+)?)\]"        # malformed:  </mood>[-5]
    r"|</mood>\s*(?P<v3>[+-]?\d+(?:\.\d+)?)>"           # malformed:  </mood>-5>
    r"|</mood>\s*(?P<v4>[+-]?\d+(?:\.\d+)?)\s*</mood>"  # malformed:  </mood>25</mood>
    r"|<:mood>\s*(?P<v5>[+-]?\d+(?:\.\d+)?)\s*</mood>", # malformed:  <:mood>30</mood>
    re.IGNORECASE,
)
_STRAY_MOOD_RE = re.compile(r"</?:?mood\s*/?>", re.IGNORECASE)

_SHOCKED_TAG_RE = re.compile(
    r"<shocked>\s*(?P<reason>.+?)\s*</shocked>",   # canonical:  <shocked>Sensei confessed out of nowhere</shocked>
    re.IGNORECASE | re.DOTALL,
)

_BOND_TAG_RE = re.compile(
    r"<bond>\s*(?P<v>[+\-–—]?\s*\d+(?:\.\d+)?)\s*</bond>",   # canonical:  <bond>-4</bond>
    re.IGNORECASE,
)

_AROUSED_TAG_RE = re.compile(r"<aroused\s*/>", re.IGNORECASE)

_REL_TAG_RE = re.compile(r"<rel>(?P<body>.*?)</rel>", re.IGNORECASE | re.DOTALL)

_SLEEP_TAG_RE = re.compile(r"<sleep>(?P<reason>.*?)</sleep>|<sleep\s*/>", re.IGNORECASE | re.DOTALL)
_WAKE_TAG_RE = re.compile(r"<wake\s*/>|<wake>\s*</wake>", re.IGNORECASE)

# (turn_id, kind, normalized content) -> time first applied. The same turn can pass through the parser more than
# once (text sent alongside a tool call, then the final reply); an identical tag must only count once.
_seen: dict[tuple, float] = {}


def _first_time(turn_id, kind: str, content: str, now: float) -> bool:
    if turn_id is None:
        return True   # no turn to tie it to (scheduler): apply
    for k in [k for k, t in _seen.items() if now - t > TAG_DEDUPE_WINDOW]:   # tiny dict, cheap
        del _seen[k]
    key = (turn_id, kind, re.sub(r"\s+", " ", content.strip().lower()))
    if key in _seen and now - _seen[key] <= TAG_DEDUPE_WINDOW:
        return False
    _seen[key] = now
    return True


class AffectionManager:

    _speedrun_cache: dict[int, bool] = {}

    async def is_speedrun(self, user_id: int) -> bool:
        uid = int(user_id)
        if uid in self._speedrun_cache:
            return self._speedrun_cache[uid]
        val = await db.get_setting(uid, C.SPEEDRUN_SETTING_KEY)
        state = val == "1"
        self._speedrun_cache[uid] = state
        return state

    async def toggle_speedrun(self, user_id: int) -> dict:
        uid = int(user_id)
        current = await self.is_speedrun(uid)
        new_state = not current
        await db.set_setting(uid, C.SPEEDRUN_SETTING_KEY, "1" if new_state else "0")
        self._speedrun_cache[uid] = new_state
        result = {
            "state": new_state,
            "bond": _bond.get(uid),
            "lust": await _lust.get_lust_level(uid),
            "bonus_applied": False,
        }
        if new_state:
            result.update(await self._apply_speedrun_bonus(uid))
            result["bond"] = _bond.get(uid)
            result["lust"] = await _lust.get_lust_level(uid)
        return result

    async def _apply_speedrun_bonus(self, user_id: int) -> dict:
        """One-time speedrun setup: Bond floor + Lust floor (never re-applied)."""
        uid = int(user_id)
        bonus_done = await db.get_setting(uid, C.SPEEDRUN_BONUS_APPLIED_KEY) == "1"
        floor_done = await db.get_setting(uid, C.SPEEDRUN_LUST_FLOOR_APPLIED_KEY) == "1"
        bond_before = _bond.get(uid)
        lust_before = await _lust.get_lust_level(uid)
        bond_raised = False
        lust_floor_applied = False

        if not bonus_done:
            bond_raised = bond_before < SPEEDRUN_BOND_START
            if bond_raised:
                await _bond.set_bond(uid, SPEEDRUN_BOND_START)
            await db.set_setting(uid, C.SPEEDRUN_BONUS_APPLIED_KEY, "1")

        if not floor_done:
            lust_after = max(lust_before, min(int(LUST_MAX_LEVEL), int(SPEEDRUN_LUST_FLOOR)))
            if lust_after != lust_before:
                await _lust.set_lust_level(uid, lust_after)
                lust_floor_applied = True
            await db.set_setting(uid, C.SPEEDRUN_LUST_FLOOR_APPLIED_KEY, "1")
        else:
            lust_after = lust_before

        return {
            "bonus_applied": (not bonus_done) or (not floor_done),
            "bond_raised": bond_raised,
            "bond_before": bond_before,
            "lust_before": lust_before,
            "lust_after": lust_after,
            "lust_floor_applied": lust_floor_applied,
        }

    async def _migrate_speedrun_bonus(self):
        """Apply one-time Bond/Lust floors to users who enabled speedrun before they existed."""
        try:
            user_ids = await db.get_user_ids_with_setting(C.SPEEDRUN_SETTING_KEY, "1")
            for uid in user_ids:
                await self._apply_speedrun_bonus(uid)
        except Exception as e:
            from console import console
            console.log(f"[speedrun] migration failed: {e}", "WARN")

    async def initialize(self):
        await _mood.initialize()
        await _bond.initialize()
        await _lust.initialize()
        await _experience.initialize()
        await _relation.initialize()
        await self._migrate_speedrun_bonus()

    async def start(self):
        """Pass to asyncio.create_task()."""
        import asyncio
        # Start emotion tick loop
        asyncio.create_task(_mood.tick_loop())
        # Start bond health check loop
        asyncio.create_task(_bond.health_check_loop())
        # Start bond idle-decay loop
        asyncio.create_task(_bond.decay_loop())
        await _lust.start()
        await _experience.start()

    async def shutdown(self):
        """Call during bot shutdown to ensure all pending DB writes complete."""
        await _lust.shutdown()
        await _experience.shutdown()
        await _mood.shutdown()
        await _bond.shutdown()
        await _relation.shutdown()

    # Mood (sync - in-memory)

    def get_mood(self) -> float:
        """Global valence, -100..100 (baseline = 0)."""
        return _mood.get()

    def get_mood_label(self, user_id: int | None = None) -> tuple[str, str]:
        return _mood.label(user_id)

    def describe_mood(self, user_id: int | None = None, is_dm: bool = False) -> dict:
        """Label, blend text, valence, privacy-aware 'why' lines and the full emotion vector."""
        return _mood.describe(user_id, is_dm)

    def nudge_mood(self, delta: float):
        _mood.nudge(delta)

    def punish(self, delta: float):
        """Pass a negative value. Non-blocking."""
        _mood.nudge(delta)

    def parse_and_apply_mood_tag(self, text: str, user_id: int | None = None, scope: dict | None = None,
                                 turn_id=None, stats_out: dict | None = None) -> str:
        """
        Scan a model response for <mood>, <shocked> and <bond> tags, apply them, strip them, return the text.

        user_id  resolved id of the current speaker (None for scheduler/system text: mood goes to the global
                 vector, bond tags are ignored but still stripped)
        scope    {"is_dm": bool, "guild_id": ..., "channel_id": ...}; DM reasons are stored as private
        turn_id  e.g. message.id; an identical tag seen twice in the same turn is applied once
        """
        now = time.time()
        uid = int(user_id) if user_id is not None else None

        def _rec(kind, values):
            if stats_out is None or not values:
                return
            bucket = stats_out.setdefault(kind, {})
            for key, val in values.items():
                bucket[key] = bucket.get(key, 0) + val

        is_dm = bool(scope.get("is_dm")) if isinstance(scope, dict) else False

        # <shocked> first: when present it owns `surprise`, a surprise delta in <mood> of the same text is dropped.
        shocked_reason = None
        shocked_match = _SHOCKED_TAG_RE.search(text)
        if shocked_match:
            shocked_reason = shocked_match.group("reason")
        text = _SHOCKED_TAG_RE.sub("", text)

        for match in _MOOD_ANY_RE.finditer(text):
            body = match.group("body")
            if not _first_time(turn_id, "mood", body, now):
                continue
            try:
                deltas, reason, _legacy = _mood.parse_tag_body(body)
                if shocked_reason:
                    deltas.pop("surprise", None)
                if deltas:
                    _mood.apply_emotions(deltas, reason, user_id=uid, is_dm=is_dm, now=now)
                    _rec("mood", deltas)
                if not re.search(r"</mood>\s*$", match.group(0), re.IGNORECASE):
                    from console import console
                    console.log(
                        f"[mood] recovered unclosed <mood> tag (emotions={list(deltas)}), stripped",
                        "WARNING",
                    )
            except Exception as e:  # a bad tag must never break the reply
                from console import console
                console.log(f"[mood] tag ignored: {e}", "WARN")
        text = _MOOD_ANY_RE.sub("", text)

        # Malformed legacy leftovers (e.g. '</mood>[-5]')
        for match in _MOOD_LEGACY_RE.finditer(text):
            value = next((g for g in match.groups() if g is not None), None)
            if value is None or not _first_time(turn_id, "mood", "legacy:" + value, now):
                continue
            try:
                deltas, _reason, _legacy = _mood.parse_tag_body(value.replace("—", "-").replace("–", "-"))
                if deltas:
                    _mood.apply_emotions(deltas, "", user_id=uid, is_dm=is_dm, now=now)
            except Exception:
                pass
        text = _MOOD_LEGACY_RE.sub("", text)
        text = _STRAY_MOOD_RE.sub("", text)

        if shocked_reason and _first_time(turn_id, "shocked", shocked_reason, now):
            _mood.trigger_shocked(shocked_reason, user_id=uid, is_dm=is_dm)
            if stats_out is not None:
                stats_out["shocked"] = _mood.clean_reason(shocked_reason)

        # Sleep / wake tags: strip always, apply once, wake wins if both appear.
        sleep_match = _SLEEP_TAG_RE.search(text)
        wake_match = _WAKE_TAG_RE.search(text)
        text = _SLEEP_TAG_RE.sub("", text)
        text = _WAKE_TAG_RE.sub("", text)
        if wake_match:
            if _mood.is_sleeping():
                _mood.wake()
        elif sleep_match and not _mood.is_sleeping():
            _mood.request_sleep()

        # Legacy arousal signal is no longer a mood overlay; always strip it.
        text = _AROUSED_TAG_RE.sub("", text)

        # <bond>N</bond> - the current speaker only; always stripped. If the model sent several, the last wins.
        bond_matches = list(_BOND_TAG_RE.finditer(text))
        if bond_matches:
            if uid is not None:
                raw = bond_matches[-1].group("v").replace("—", "-").replace("–", "-").replace(" ", "")
                try:
                    if _first_time(turn_id, "bond", raw, now):
                        _delta = float(raw)
                        if CUSTOM_GIFT_ACTIVE.get():
                            _delta = clamp_custom_bond(_delta)
                        _bond.adjust(uid, _delta)
                        if stats_out is not None:
                            stats_out["bond"] = _delta
                except (ValueError, TypeError):
                    pass
            text = _BOND_TAG_RE.sub("", text)

        # <rel>trust+3 tension-2 | reason</rel> - the current speaker only; always stripped.
        for match in _REL_TAG_RE.finditer(text):
            if uid is not None and _first_time(turn_id, "rel", match.group("body"), now):
                try:
                    _relation.apply_tag(match.group("body"), uid, is_dm, now)
                    _rel_deltas, _ = _relation.parse_tag_body(match.group("body"))
                    _rec("rel", _rel_deltas)
                except Exception as e:
                    from console import console
                    console.log(f"[rel] tag ignored: {e}", "WARN")
        text = _REL_TAG_RE.sub("", text)

        # Model sometimes drops the tags entirely and appends a bare mood body.
        text = text.rstrip()
        bare = _BARE_MOOD_RE.search(text)
        if bare:
            body = bare.group("body")
            try:
                deltas, reason, _legacy = _mood.parse_tag_body(body)
                if shocked_reason:
                    deltas.pop("surprise", None)
                if deltas and _first_time(turn_id, "mood", body, now):
                    _mood.apply_emotions(deltas, reason, user_id=uid, is_dm=is_dm, now=now)
                    _rec("mood", deltas)
                from console import console
                console.log(
                    f"[mood] recovered bare mood body (emotions={list(deltas)}), stripped",
                    "WARNING",
                )
            except Exception as e:
                from console import console
                console.log(f"[mood] bare mood ignored: {e}", "WARN")
            text = text[:bare.start()].rstrip()

        return text.strip()

    # Bond (async - DB)

    def get_bond(self, user_id: int) -> float:
        return _bond.get(int(user_id))

    def get_rank(self, user_id: int) -> str:
        return _bond.rank_name(_bond.get(int(user_id)))

    # Arousal (transient) + Lust level (persistent)

    async def get_arousal(self, user_id: int) -> float:
        return await _lust.get_arousal(user_id)

    async def add_arousal(self, user_id: int, amount: float) -> float:
        return await _lust.add_arousal(user_id, amount)

    async def reset_arousal(self, user_id: int):
        await _lust.reset_arousal(user_id)

    async def reset_lewd(self, user_id: int):
        await db.reset_lewd(user_id)

    async def add_bond_bonus(self, user_id: int, amount: float) -> float:
        return await _bond.add_and_get_immediate(int(user_id), float(amount))

    async def get_arousal_level(self, user_id: int) -> int:
        return await _lust.get_arousal_level(user_id)

    async def get_lust_level(self, user_id: int) -> int:
        return await _lust.get_lust_level(user_id)

    async def add_lust_level(self, user_id: int, delta: int) -> int:
        return await _lust.add_lust_level(user_id, delta)

    async def get_lewd(self, user_id: int) -> dict:
        await _lust.get_lust_level(user_id)  # áp decay
        return await db.get_lewd(user_id)

    async def add_lewd(self, user_id: int, points: float) -> dict:
        return await db.add_lewd(user_id, points)

    def get_lust_label(self, level: int) -> str:
        return _lust.lust_name(level)

    def get_lust_desc(self, level: int) -> str:
        return _lust.lust_desc(level)

    def parse_lust_tags(self, text: str) -> dict:
        """Parse `<lust_change>`, `<arousal_change>`, `<climax/>` (and legacy `<lust/>`)."""
        return _lust.parse_tags(text)

    def strip_lust_tags(self, text: str) -> str:
        return _lust.strip_tags(text)

    # Experience (async - DB)

    async def get_experience(self, user_id: int) -> float:
        """Get experience value."""
        return await _experience.get_experience(user_id)

    async def increment_experience(self, user_id: int, amount: float):
        """Increment experience."""
        await _experience.increment_experience(user_id, amount)

    async def decrement_experience(self, user_id: int, amount: float):
        """Decrement experience."""
        await _experience.decrement_experience(user_id, amount)

    async def reset_experience(self, user_id: int):
        """Reset experience to 0."""
        await _experience.reset_experience(user_id)

    def parse_experience_change_tag(self, text: str) -> float:
        """Parse `<experience_change amount="X"/>` tags. Returns total change."""
        return _experience.parse_experience_change_tag(text)

    def strip_experience_tags(self, text: str) -> str:
        return _experience.strip_control_tags(text)

    # Per-message event

    async def on_interaction(self, user_id: int, mood_delta: float = 0.0, scope: dict | None = None) -> dict:
        """
        Call once per incoming user message.

        Returns a context dict to be injected into the system prompt:
            {
                "was_sleeping": bool,
                "mood_label":   str,    # halo/label from the collapsed dominant emotion
                "mood_desc":    str,
                "mood_blend":   str,    # e.g. "mostly joy (strong), with some anxiety (slight)"
                "mood_why":     list,   # privacy-aware causes, e.g. 'joy: "Sensei thanked me" (~10m ago)'
                "mood_value":   float,  # valence, kept for compatibility
                "bond_line":    str,
            }
        """
        from console import console
        user_id = int(user_id)
        is_dm = bool(scope.get("is_dm")) if isinstance(scope, dict) else False
        console.log(f"[bond] on_interaction() START user={user_id}", "DEBUG")
        sleeping = _mood.is_sleeping()
        if sleeping:
            _mood.touch_user(user_id)
            was_sleeping = False
        else:
            _mood.wake()
            was_sleeping = _mood.just_woke()
        _bond.touch(user_id)  # activity clock + any pending idle decay

        b = _bond.get(user_id)
        console.log(f"[bond] on_interaction() after get(): bond={b:.2f}", "DEBUG")
        current_mood = _mood.get_for(user_id)   # how she feels toward THIS user scales the exp
        exp = _bond.exp_for_message(b, mood=current_mood, mood_delta=mood_delta) * _relation.exp_mult(user_id)
        speedrun = await self.is_speedrun(user_id)
        if speedrun:
            exp *= SPEEDRUN_BOND_MULT
        b = _bond.add_and_get(user_id, exp)  # fire and forget - shutdown waits for all tasks

        if mood_delta != 0.0:
            _mood.nudge(mood_delta)

        d = _mood.describe(user_id, is_dm)
        arousal_value = await _lust.get_arousal(user_id)
        arousal_level = _lust.arousal_level(arousal_value)
        lust_level = await _lust.get_lust_level(user_id)
        return {
            "was_sleeping": was_sleeping,
            "is_sleeping": sleeping,
            "mood_label":   d["label"],
            "mood_desc":    d["desc"],
            "mood_blend":   d["blend"],
            "mood_why":     d["why"],
            "mood_value":   d["valence"],
            "bond_line":    _bond.prompt_line(b),
            "bond_value":   b,
            "special":      _special.prompt_line(user_id),
            "rel":          _relation.prompt_line(user_id, is_dm),
            "arousal_value": arousal_value,
            "arousal_level": arousal_level,
            "lust_level":   lust_level,
            "speedrun":     speedrun,
            "experience_value": await _experience.get_experience(user_id),
        }

    # Prompt helpers

    def prompt_line(self, user_id: int) -> str:
        """Single relationship line for the system prompt."""
        return _bond.prompt_line(_bond.get(int(user_id)))

    def build_prompt_block(self, ctx: dict, nsfw: bool = False) -> str:
        """
        Convert the dict returned by on_interaction() into a hidden system-prompt block (kept tiny on purpose:
        it is sent with every message). Example:
            <affection>
            Relationship with this user: 25-45 (Bond 31.2/100)
            Mood: happy: mostly joy (strong), with some anxiety (slight). Kei is happy - warm, expressive ...
            Why: joy "Sensei thanked me" (~10m ago); anxiety: the machine ... (~3m ago)
            </affection>
        """
        mood = f"Mood: {ctx['mood_label']}: {ctx['mood_blend']}."
        if ctx["mood_label"] != "default":
            mood += " " + ctx["mood_desc"]
        lines = [ctx["bond_line"]]
        if ctx.get("speedrun"):
            lines.append("[Speedrun mode: ON]")
            if nsfw:
                lines.append(
                    "Speedrun ON: người dùng muốn thỏa mãn nhanh. Nếu họ gợi ý/chủ động 18+, "
                    "đi thẳng vào hành vi ngay, tối đa 1 nhịp tease, không kéo dài màn dạo đầu; "
                    "vẫn giữ đúng tính cách/cách nói của nhân vật."
                )
        if ctx.get("special"):
            lines.append(ctx["special"])
        if ctx.get("rel"):
            lines.append(ctx["rel"])
        lines.append(mood)
        if ctx.get("mood_why"):
            lines.append("Why: " + "; ".join(ctx["mood_why"]))

        lust_level = int(ctx.get("lust_level", 0) or 0)
        lines.append(
            f"Lust nền: {_lust.lust_name(lust_level)} (lv{lust_level}/{LUST_MAX_LEVEL}) - "
            f"{_lust.lust_desc(lust_level)}."
        )

        arousal_level = int(ctx.get("arousal_level", 0) or 0)
        arousal_value = float(ctx.get("arousal_value", 0.0) or 0.0)
        if not nsfw:
            lines.append(
                f"Arousal lv{arousal_level} ({arousal_value:.0f}/100, tạm thời). "
                "Dùng Lust nền + Arousal để chọn cách từ chối; giữ không khí SFW trong sáng, KHÔNG lái sang 18+."
            )
        if arousal_level:
            if nsfw:
                speedrun = bool(ctx.get("speedrun"))
                bond_threshold = SPEEDRUN_NSFW_BOND_THRESHOLD if speedrun else AFFECTION_AROUSED_BOND_THRESHOLD
                bond_allows_proactive = ctx.get("bond_value", 0.0) >= bond_threshold
                lust_level = int(ctx.get("lust_level", 0) or 0)
                lust_allows_proactive = lust_level >= LUST_PROACTIVE_LEVEL
                allows_proactive = bond_allows_proactive or lust_allows_proactive
                lines.append(
                    f"Arousal lv{arousal_level} ({arousal_value:.0f}/100, tạm thời). Lust {_lust.lust_name(lust_level)}. "
                    "CẤM tiết lộ hay giải thích tag này cho Sensei."
                )
                if arousal_level == 1:
                    lines.append("Arousal lv1: Đổi tone ngượng ngùng tự nhiên, không vội thân mật sâu.")
                elif allows_proactive:
                    if bond_allows_proactive:
                        reason = f"Bond ≥{int(bond_threshold)}" + (" (speedrun)" if speedrun else "")
                    else:
                        reason = "Lust nền cao"
                    lines.append(
                        f"{reason}: Có thể chủ động thả thính/đáp lại 18+ nếu đúng ngữ cảnh, "
                        "giữ đúng nét tsundere/kiêu hãnh của Kei; không đổi sang giọng ngọt trơn."
                    )
                else:
                    lines.append(
                        f"Bond <{int(bond_threshold)}: Chỉ đáp lại khi Sensei chủ động tiến tới trước, CẤM gạ gẫm trước."
                    )

        if nsfw:
            lines.append(
                "Hứng rõ thì xuất tag ẩn `<arousal_change amount=\"+X\"/>` (X ≤ 40); "
                "lên đỉnh thì `<climax/>`."
            )
        if ctx["was_sleeping"]:
            lines.append("Just woke up: slightly drowsy, mention at most once.")
        if ctx.get("is_sleeping"):
            lines.append(
                "ĐANG NGỦ: nếu Sensei lay/gọi/chạm/đánh thức thì phải tỉnh dậy, trả lời lơ mơ bằng ít nhất 1 câu thoại và xuất `<wake/>` ở cuối; nếu không, trả lời lơ mơ/nói mớ, câu ngắn, ngắt quãng; BẮT BUỘC có ít nhất 1 câu thoại, KHÔNG chỉ tả hành động."
            )

        exp_value = ctx.get("experience_value", 0.0)
        if exp_value > 0:
            exp_label, exp_desc = _experience.get_experience_label(exp_value)
            lines.append(f"Kỷ niệm vặt với Sensei: {exp_label} ({exp_value:.1f}) — {exp_desc}")

        return "<affection>\n" + "\n".join(lines) + "\n</affection>"


affection = AffectionManager()
