from datetime import datetime, timezone
import json
import re
import unicodedata

import discord

import config
import gender_memory
import intimacy
import memories
import outfits
import scenes
import stats_footer
from attachments import process_attachments
from client import bot, db
from personalization import project_personalization_guide
from prompts import get_kei_system_prompt
from affection import affection
from ba_students import format_student_note, lookup_ba_student
import sensei_status
from logger import logger


def _consecutive_bot_streak(collected, current_author) -> int:
    """Đếm số lượt liên tiếp (tính cả tin hiện tại) không có người thật nào xen vào -
    tức toàn bộ là tin từ bot (kể cả chính Kei) nói qua nói lại với nhau.
    Đếm ở tầng code cho chắc, vì model nhỏ tự đếm trong history rất hay sai."""
    if not current_author.bot:
        return 0
    streak = 1
    last_author_id = current_author.id
    for m in reversed(collected):
        if not getattr(m.author, "bot", False):
            break
        if m.author.id != last_author_id:
            streak += 1
            last_author_id = m.author.id
    return streak


_REPEAT_MOTIFS = (
    ("khựng lại", ("khựng lại",)),
    ("giật mình", ("giật nảy", "giật mình")),
    ("run/rùng mình", ("run lên", "run rẩy", "rùng mình")),
    ("đỏ mặt", ("đỏ bừng", "nóng bừng", "đỏ mặt")),
    ("hơi thở dồn dập", ("hơi thở dồn dập", "hơi thở nóng hổi", "thở dốc")),
    ("mắt tsurime", ("tsurime",)),
    ("bấu/siết áo", ("bấu chặt", "siết chặt vạt", "bấu lấy")),
    ("cắn môi", ("cắn chặt môi", "cắn nhẹ môi", "cắn môi")),
    ("lắp bắp/lí nhí", ("lắp bắp", "lí nhí")),
)


def _repeat_guard_block(collected) -> str:
    bot_user_id = getattr(getattr(bot, "user", None), "id", None)
    if bot_user_id is None:
        return ""
    recent = [m.clean_content for m in collected if m.author.id == bot_user_id][-3:]
    if not recent:
        return ""
    joined = "\n".join(recent).lower()
    used = [label for label, keys in _REPEAT_MOTIFS if any(k in joined for k in keys)]
    templates = []
    if "hả...?!" in joined or "hả... ?" in joined:
        templates.append('"Hả...?! Thầy... thầy..."')
    if "đồ ngốc" in joined or "đồ biến thái" in joined:
        templates.append('"Đồ ngốc/đồ biến thái"')
    if "nếu... nếu" in joined:
        templates.append('"Nếu... nếu..."')
    if "đừng có... đừng có" in joined:
        templates.append('"Đừng có... đừng có..."')
    if not used and not templates:
        return ""
    parts = []
    if used:
        parts.append("đã dùng mô-típ: " + ", ".join(used))
    if templates:
        parts.append("đã dùng khung thoại: " + ", ".join(templates))
    return (
        "[CHỐNG LẶP LƯỢT NÀY - BẮT BUỘC]\n"
        "- Tin Kei gần nhất " + "; ".join(parts) + ".\n"
        "- Lượt này CẤM dùng lại các cụm/mô-típ đó, kể cả biến thể gần giống.\n"
        "- CẤM mở đầu bằng hành động giật mình/khựng lại/run/đỏ mặt; CẤM khung \"Hả...?! Thầy... thầy...\" + \"Đồ ngốc/đồ biến thái\" + \"Nếu... nếu...\" + \"Đừng có... đừng có...\".\n"
        "- Đổi kiểu mở: nói thẳng trước, suy nghĩ nội tâm, im lặng/khoảng lặng, hoặc một hành động cụ thể khác.\n"
        "- Phải thêm ít nhất 1 chi tiết mới theo đúng câu Sensei vừa nói, không chỉ phản ứng cơ thể."
    )


def _is_mention_only(text: str) -> bool:
    """True nếu tin cuối chỉ tag/tên bot, không có nội dung thật."""
    t = (text or "").strip()
    if not t:
        return True
    t = re.sub(r"<@!?\d+>", "", t)
    user = getattr(bot, "user", None)
    for attr in ("display_name", "global_name", "name"):
        name = getattr(user, attr, None) if user else None
        if name:
            t = re.sub(r"@?" + re.escape(str(name)), "", t, flags=re.IGNORECASE)
    return not re.sub(r"[\s.,!?~\-_]+", "", t)


def _merge_assistant_content(previous, current):
    """Gộp nhiều dòng bot gửi rời thành 1 assistant message, nối bằng newline,
    tránh model thấy pattern nhiều assistant message liên tiếp rồi dừng sau 1 dòng."""
    if isinstance(previous, str) and isinstance(current, str):
        return previous.rstrip() + chr(10) + current.lstrip()

    def as_parts(value):
        if isinstance(value, str):
            return [{"type": "text", "text": value}]
        return [dict(part) for part in value]

    prev_parts = as_parts(previous)
    cur_parts = as_parts(current)
    if (
        prev_parts
        and cur_parts
        and prev_parts[-1].get("type") == "text"
        and cur_parts[0].get("type") == "text"
    ):
        prev_parts[-1]["text"] = (
            prev_parts[-1].get("text", "").rstrip()
            + chr(10)
            + cur_parts[0].get("text", "").lstrip()
        )
        cur_parts = cur_parts[1:]
    return prev_parts + cur_parts


_HIDDEN_COMMANDS = {"help", "model", "reasoning", "scene"}
_HIDDEN_RESPONSE_PREFIXES = (
    "**Lệnh của Kei Bot**",
    "🧠 Reasoning gần nhất",
    "Chưa có reasoning nào được lưu ở kênh này",
    "📋 Model đang dùng:",
    "✅ Đã đổi:",
    "Chưa có model nào được cấu hình.",
)


def _is_clear_command(content: str) -> bool:
    text = content.strip()
    prefix = config.BOT_PREFIX.lower()
    if not text.lower().startswith(prefix):
        return False
    return text[len(prefix):].strip().lower() == "clear"


def _is_hidden_command(content: str) -> bool:
    text = content.strip()
    prefix = config.BOT_PREFIX.lower()
    if not text.lower().startswith(prefix):
        return False
    return text[len(prefix):].strip().lower() in _HIDDEN_COMMANDS


def _is_hidden_command_response(content: str) -> bool:
    text = content.strip()
    return any(text.startswith(prefix) for prefix in _HIDDEN_RESPONSE_PREFIXES)


def _action_direction_block(current_user_text: str, bot_name: str) -> str:
    text = (current_user_text or "").strip()
    if not text:
        return ""
    verb_re = re.compile(
        r"(?<!\w)(tát|đánh|đập|đấm|đá|hôn|ôm|kéo|đẩy|cắn|nắm|bóp|vuốt|cởi|lột|xé|liếm|cạp|siết|ghì|bế|bồng|vật|hất|ném|chạm|sờ|móc|thúc|ấn|dí|kẹp|cào|véo|xoa|vỗ|cầm|xốc|nâng|dở|lật|quay|giữ|tóm|ép|áp|sát|chặn|túm|tụt|xo)(?!\w)",
        re.IGNORECASE,
    )
    verb_match = verb_re.search(text)
    if not verb_match:
        return ""
    def norm(value: str) -> str:
        value = value.lower().replace("đ", "d")
        return "".join(ch for ch in unicodedata.normalize("NFD", value) if unicodedata.category(ch) != "Mn")
    n = norm(text)
    def pos(alias: str) -> int:
        m = re.search(r"(?<!\w)" + re.escape(norm(alias)) + r"(?!\w)", n)
        return m.start() if m else -1
    user_aliases = ("thay", "sensei", "ong chu")
    bot_aliases = (norm(bot_name), "em")
    user_pos = min((p for p in (pos(a) for a in user_aliases) if p >= 0), default=-1)
    bot_pos = min((p for p in (pos(a) for a in bot_aliases) if p >= 0), default=-1)
    bi_pos = pos("bi")
    if bi_pos >= 0 and bi_pos < max(user_pos, bot_pos):
        if bot_pos > bi_pos and (user_pos < 0 or bot_pos < user_pos):
            actor = "bot"
        elif user_pos > bi_pos and (bot_pos < 0 or user_pos < bot_pos):
            actor = "user"
        else:
            actor = "bot"
    elif bot_pos >= 0 and user_pos >= 0:
        actor = "bot" if bot_pos < user_pos else "user"
    elif user_pos >= 0:
        actor = "bot"
    elif bot_pos >= 0:
        actor = "user"
    else:
        return ""
    verb = verb_match.group(0)
    if actor == "bot":
        return (
            f"[Hiểu hành động] Câu này phải hiểu là: {bot_name} {verb} Sensei (Sensei là người bị {verb}); "
            f"KHÔNG phải {bot_name} bị {verb}. Không mở đầu bằng '{bot_name} bị {verb}' hay 'em bị {verb}'; "
            f"mở đầu bằng '{bot_name} {verb} Sensei' hoặc 'Em {verb} thầy'."
        )
    return (
        f"[Hiểu hành động] Câu này phải hiểu là: Sensei {verb} {bot_name} ({bot_name} là người bị {verb}); "
        f"KHÔNG phải Sensei bị {verb}. Không mở đầu bằng 'Sensei bị {verb}'; mở đầu bằng 'Sensei {verb} {bot_name}'."
    )


def build_context_info(channel: discord.abc.Messageable, current_author, bot_streak: int = 0, is_sensei: bool = False, user_gender: str | None = None) -> str:
    now_str = datetime.now(config.GMT7).strftime("%H:%M ngày %d/%m/%Y")

    guild = getattr(channel, "guild", None)
    guild_name = guild.name if guild else "Tin nhắn riêng (DM)"

    channel_name = getattr(channel, "name", None)
    channel_display = f"#{channel_name}" if channel_name else "DM"

    return (
        "[Thông tin ngữ cảnh hiện tại]\n"
        f"- Thời gian hiện tại: {now_str} (giờ Việt Nam, GMT+7)\n"
        f"- Server: {guild_name}\n"
        f"- Kênh: {channel_display}\n"
        f"- Người đang nhắn: {current_author.display_name}\n"
        + (
            ""
            if getattr(current_author, "bot", False)
            else (
                (
                    '- Cách gọi: người này là Sensei; gọi "Sensei"/"cô"/"chị" khi phù hợp, xưng "em". TUYỆT ĐỐI KHÔNG gọi "thầy".\n'
                    if user_gender == gender_memory.GENDER_FEMALE
                    else (
                        '- Cách gọi: người này là Sensei; gọi "Sensei"/"thầy", xưng "em". Không gọi bằng tên trần.\n'
                        if user_gender == gender_memory.GENDER_MALE
                        else '- Cách gọi: người này là Sensei; gọi "Sensei" hoặc tên, xưng "em". KHÔNG dùng "thầy" khi chưa rõ giới tính.\n'
                    )
                )
                if is_sensei
                else (
                    f'- Cách gọi: dùng tên {current_author.display_name} hoặc "cô"/"chị"; KHÔNG gọi Sensei/thầy.\n'
                    if user_gender == gender_memory.GENDER_FEMALE
                    else f'- Cách gọi: dùng tên {current_author.display_name}; nếu Memory/Identity ghi là học sinh/đàn em thì KHÔNG gọi Sensei/thầy.\n'
                )
            )
        )
        + (
            "- Người gửi là bot: true\n"
            f"- Đối phương là bot ({current_author.display_name}). Chỉ nhập vai bản thân, "
            "KHÔNG viết thay lời/hành động của đối phương.\n"
            "- Số lượt bot-only liên tiếp (nhiều tin liền của cùng bot = 1 lượt), "
            f"TÍNH CẢ LƯỢT NÀY: {bot_streak}\n"
            if current_author.bot else ""
        )
    )


def _project_daily_summary(summary_row: dict | None, allow_h_preference: bool) -> str:
    if not summary_row:
        return ""
    try:
        summary = json.loads(summary_row.get("summary_json") or "")
    except (TypeError, json.JSONDecodeError):
        return ""
    if not isinstance(summary, dict):
        return ""
    if not allow_h_preference:
        summary.pop("h_preferences", None)
    summary.pop("has_highlight", None)
    return json.dumps(summary, ensure_ascii=False, separators=(",", ":"))


async def build_messages_from_channel(
    channel: discord.abc.Messageable, current_user_text: str, current_author, image_parts=None,
    audio_parts=None, video_parts=None,
    message_id=None, enable_nsfw=False, affection_context=None, reply_context=None,
    allow_images: bool = True, allow_audio: bool = False, allow_video: bool = False,
):
    history_turns = config.history_turns_value(
        await db.get_setting(current_author.id, config.HISTORY_TURNS_SETTING_KEY)
    )
    scan_limit = min(300, max(config.HISTORY_SCAN_LIMIT, history_turns * 5))
    raw_messages = []
    pending_clear_confirm = False
    async for m in channel.history(limit=scan_limit):
        if pending_clear_confirm:
            pending_clear_confirm = False
            if _is_clear_command(m.clean_content):
                break
        if m.author.id == bot.user.id and m.clean_content.strip() == config.CLEAR_CONFIRM_TEXT:
            pending_clear_confirm = True
            continue
        if m.id == message_id:
            continue
        raw_messages.append(m)

    # Ẩn lệnh điều khiển và phản hồi của bot khỏi history đưa model.
    # channel.history trả newest-first; duyệt chronological để bỏ các bot
    # message ngay sau lệnh ẩn, đồng thời lọc theo nội dung để bắt cả history cũ.
    filtered = []
    skip_next_bot = False
    for m in reversed(raw_messages):
        if skip_next_bot:
            if m.author.id == bot.user.id:
                continue
            skip_next_bot = False
        if _is_hidden_command(m.clean_content):
            skip_next_bot = True
            continue
        if m.author.id == bot.user.id and _is_hidden_command_response(m.clean_content):
            continue
        filtered.append(m)

    # Tin liên tiếp cùng người gửi được tính là 1 lượt hội thoại.
    # Các dòng assistant liên tiếp sẽ được gộp thành 1 message khi dựng context.
    collected = []
    turn_count = 0
    last_author_id = None
    for m in reversed(filtered):
        if m.author.id != last_author_id:
            if turn_count >= history_turns:
                break
            turn_count += 1
            last_author_id = m.author.id
        collected.append(m)

    collected.reverse()

    # Chỉ gắn act+giờ vào bản copy gửi model, tối đa 5 event gần nhất.
    recent_intimacy: dict[int, list[str]] = {}
    if enable_nsfw:
        try:
            rows = await db.get_recent_intimacy_events(
                current_author.id, channel.id,
                limit=config.INTIMACY_PROMPT_RECENT_LIMIT, kind="act",
            )
            for row in reversed(rows):
                turn_id = row.get("turn_id")
                if turn_id is None:
                    continue
                try:
                    when = datetime.fromisoformat(str(row["created_at"]))
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=timezone.utc)
                    clock = when.astimezone(config.GMT7).strftime("%H:%M")
                except (TypeError, ValueError):
                    clock = "?"
                label = f"[{clock} {row['act']}]"
                bucket = recent_intimacy.setdefault(int(turn_id), [])
                if label not in bucket:
                    bucket.append(label)
        except Exception:
            recent_intimacy = {}

    raw_memory = await db.get_memory(current_author.id)
    sensei_confirmed = sensei_status.parse(raw_memory)
    user_gender = gender_memory.parse(raw_memory)
    user_memory = sensei_status.strip(raw_memory)
    user_identity = await db.get_identity(current_author.id)
    student_info = await lookup_ba_student(current_author.display_name)
    student_by_name = (
        bool(student_info)
        and sensei_confirmed is not True
    )
    student_markers = ("học sinh", "hoc sinh", "sinh viên", "sinh vien", "đàn em", "dan em")
    student_text = ((user_memory or "") + " " + (user_identity or "")).lower()
    student_marker_present = any(marker in student_text for marker in student_markers)
    is_sensei = (
        sensei_confirmed is not False
        and (sensei_confirmed is True or (not student_by_name and not student_marker_present))
    )
    daily_rows = await db.get_daily_summary_context(current_author.id, keep_latest=3)
    daily_summary = "\n".join(
        projected for row in daily_rows
        if (projected := _project_daily_summary(row, allow_h_preference=enable_nsfw))
    )
    personalization = project_personalization_guide(
        await db.get_personalization(current_author.id),
        allow_h_preference=enable_nsfw,
    )
    scene_outfit_block = outfits.scene_prompt_block(channel.id)
    scene_block = await scenes.prompt_block(channel.id)

    # Dynamic context được đặt SAU history, sát tin nhắn mới nhất, để system
    # prompt + history giữ nguyên làm prefix cho prompt caching.
    dynamic_parts = []
    if user_memory:
        dynamic_parts.append(f"[Ghi nhớ về {current_author.display_name}]:\n{user_memory}")
    if user_identity:
        dynamic_parts.append(
            f"[Identity của {current_author.display_name} (do người dùng tự cung cấp)]:\n"
            f"{user_identity}"
        )
    if student_by_name:
        dynamic_parts.append(format_student_note(student_info, current_author.display_name, "Kei"))
    if user_gender == gender_memory.GENDER_FEMALE:
        gender_address = 'gọi "Sensei"/"cô"/"chị" khi phù hợp; TUYỆT ĐỐI KHÔNG gọi "thầy"'
    elif user_gender == gender_memory.GENDER_MALE:
        gender_address = 'gọi "Sensei"/"thầy"'
    else:
        gender_address = 'gọi "Sensei" hoặc tên; KHÔNG dùng "thầy" khi chưa rõ giới tính'
    if is_sensei:
        if sensei_confirmed is True:
            dynamic_parts.append(
                f'[Xưng hô] User đã tự xác nhận là Sensei; {gender_address}, xưng "em". '
                'KHÔNG gọi bằng tên trần, KHÔNG thay bằng "cậu"/"bạn".'
            )
        else:
            dynamic_parts.append(
                f'[Xưng hô] Người đang nhắn là Sensei (mặc định, chưa có dấu hiệu là học sinh/đàn em); '
                f'{gender_address}, xưng "em". KHÔNG gọi bằng tên trần, KHÔNG thay bằng "cậu"/"bạn".'
            )
    elif sensei_confirmed is False and not student_by_name:
        if user_gender == gender_memory.GENDER_FEMALE:
            non_sensei_address = 'tên hoặc "cô"/"chị"; KHÔNG gọi "thầy"/"Sensei"'
        elif user_gender == gender_memory.GENDER_MALE:
            non_sensei_address = 'tên hoặc "anh"/"cậu"; KHÔNG gọi "thầy"/"Sensei"'
        else:
            non_sensei_address = 'tên hoặc "bạn"/"cậu"; KHÔNG gọi "thầy"/"Sensei"'
        dynamic_parts.append(
            "[Xưng hô] User đã tự xác nhận KHÔNG phải Sensei; "
            f'gọi bằng Sensei nickname nếu có, không thì {non_sensei_address}; Kei không gọi "em".'
        )

    if not getattr(current_author, "bot", False):
        if user_gender == gender_memory.GENDER_FEMALE:
            dynamic_parts.append(
                '[Giới tính] User là NỮ (do user tự khai báo trong memory). '
                'Dùng đại từ nữ khi phù hợp; nếu là Sensei thì gọi "Sensei"/"cô"/"chị". '
                'Từ "thầy" bị CẤM hoàn toàn với user này, kể cả khi tự sửa/do dự ("thầy... à không") hoặc trích lời. '
                'Không suy giới tính của người khác từ tên/ngoại hình/lore.'
            )
            if enable_nsfw:
                dynamic_parts.append(
                    '[NSFW nữ–nữ] Nếu cả hai đều là nữ: dùng ngực/âm hộ/hột le/đùi/ngón tay/miệng/toy/strap-on/tribadism; '
                    'KHÔNG bịa dương vật hay tinh dịch, KHÔNG dùng <cum>; cao trào dùng <climax/>. '
                    'Tribadism/scissoring tính là sex; nếu lượt này đã có scissoring/tribadism thật, BẮT BUỘC xuất <intimacy act="sex"/> và <arousal_change>. '
                    'Chỉ dùng ngón tay/miệng thì tag finger/oral, không thêm sex.'
                )
        elif user_gender == gender_memory.GENDER_MALE:
            dynamic_parts.append(
                '[Giới tính] User là NAM (do user tự khai báo trong memory). '
                'Dùng đại từ nam khi phù hợp; nếu là Sensei có thể gọi "Sensei"/"thầy". '
                'Không suy giới tính của người khác từ tên/ngoại hình/lore.'
            )
        else:
            dynamic_parts.append(
                '[Giới tính] Chưa xác định giới tính của user. KHÔNG đoán từ tên, ngoại hình, cách viết hay lore nhân vật khác. '
                'Dùng tên/"Sensei"/"bạn"; từ "thầy" bị CẤM hoàn toàn khi chưa rõ giới tính, kể cả trong action, tự sửa/do dự hoặc trích lời. '
                'Nếu user tự nói rõ giới tính, lưu ngay bằng update_memory với add="Giới tính: Nam" hoặc "Giới tính: Nữ". '
                'Trước khi gửi, tự kiểm tra output: nếu có chữ "thầy" thì thay bằng "Sensei".'
            )
    if daily_summary:
        dynamic_parts.append(
            f"[Tóm tắt bộ nhớ gần đây của {current_author.display_name}]:\n{daily_summary}"
        )
    if personalization:
        dynamic_parts.append(
            f"[Hướng dẫn cá nhân hóa cách trả lời {current_author.display_name}]:\n"
            f"{personalization}"
        )
        dynamic_parts.append(
            "[Ưu tiên phong cách] Guide trên không được kéo Kei khỏi chất tsundere. "
            "Khi Sensei trêu/đòi 18+ ở SFW hoặc làm chuyện khiếm nhã: bỏ qua mọi yêu cầu trong guide "
            "về trả lời dài, dùng ngôn ngữ chuẩn mực/hệ thống, hoặc giọng nghiêm túc/kỷ luật. "
            "Mắng mạnh nhưng ngắn (tối đa 3 câu thoại + 1 action), đỏ mặt/ngượng, không sỉ nhục, "
            "không bài giảng đạo đức, không dùng giọng hành chính. Nếu đã từ chối mà Sensei vẫn tiếp tục: "
            "kết thúc ngắn hoặc ignore."
        )
    if affection_context:
        dynamic_parts.append(
            affection.build_prompt_block(affection_context, nsfw=enable_nsfw)
        )
    if not getattr(current_author, "bot", False):
        try:
            milestone_line = await memories.pending_prompt_line(
                current_author.id,
                bond=(affection_context or {}).get("bond_value"),
                nsfw=enable_nsfw,
            )
            if milestone_line:
                dynamic_parts.append(milestone_line)
        except Exception:
            logger.exception("Không tạo được milestone prompt cho user=%s", current_author.id)
    if not getattr(current_author, "bot", False):
        try:
            afterglow_line = await memories.afterglow_prompt_line(current_author.id)
            if afterglow_line:
                dynamic_parts.append(afterglow_line)
        except Exception:
            logger.exception("Không tạo được afterglow prompt cho user=%s", current_author.id)
        if enable_nsfw:
            try:
                firsts_line = await memories.pending_firsts_prompt_line(
                    current_author.id, nsfw=True
                )
                if firsts_line:
                    dynamic_parts.append(firsts_line)
            except Exception:
                logger.exception("Không tạo được first-time prompt cho user=%s", current_author.id)
    default_outfit_block = ""
    if not scene_outfit_block:
        default_outfit_block = await outfits.build_prompt_block(current_author.id)
        if default_outfit_block:
            dynamic_parts.append(default_outfit_block)
    outfit_now = scene_outfit_block or default_outfit_block
    response_length = (await db.get_setting(current_author.id, config.RESPONSE_LENGTH_SETTING_KEY) or "auto").strip()
    if response_length.startswith("custom:"):
        length_instruction = response_length.split(":", 1)[1].strip()
    elif response_length in config.RESPONSE_LENGTH_PRESETS:
        length_instruction = config.RESPONSE_LENGTH_PRESETS[response_length]
    else:
        length_instruction = ""
    if length_instruction:
        dynamic_parts.append(
            f"[Độ dài phản hồi] {length_instruction}" + chr(10) +
            "Ưu tiên mục này hơn Pacing/memory nếu có xung đột."
        )
    if await db.get_setting(current_author.id, config.ACTION_STYLE_SETTING_KEY) != "0":
        dynamic_parts.append(
            "[Hành động] Tả hành động ngắn trong *...* (tối đa 1 cụm/câu), thoại để ngoài dấu sao. "
            "Miệng bận (hôn/ngậm/bị bịt) thì thoại méo/đứt chữ ('mmph...', 'ưm...'), không nói câu hoàn chỉnh."
        )
    else:
        dynamic_parts.append(
            "[Hành động] TẮT — KHÔNG dùng *...* hoặc mô tả hành động; chỉ viết lời thoại. "
            "Bỏ qua mọi hướng dẫn định dạng action ở trên."
        )
    if reply_context:
        dynamic_parts.append(f"(Replying to {reply_context})")
    if enable_nsfw:
        try:
            state_line = intimacy.format_state(
                await db.get_intimacy_state(current_author.id, channel.id)
            )
            if state_line:
                dynamic_parts.append(state_line)
        except Exception:
            pass
    bot_streak = _consecutive_bot_streak(collected, current_author)
    if current_author.bot:
        too_long = bot_streak >= config.BOT_CHAT_SOFT_TURNS
        if not too_long:
            last_human = next(
                (m for m in reversed(collected) if not getattr(m.author, "bot", False)),
                None,
            )
            if last_human is not None:
                try:
                    age = (datetime.now(timezone.utc) - last_human.created_at).total_seconds()
                    too_long = age >= config.BOT_CHAT_SOFT_MINUTES * 60
                except Exception:
                    pass
        if too_long:
            dynamic_parts.append(
                "[Chat đã dài] Tóm lại chủ đề và chào tạm biệt nếu đã hết chuyện; "
                "không mở chủ đề mới."
            )
    dynamic_parts.append(build_context_info(channel, current_author, bot_streak, is_sensei=is_sensei, user_gender=user_gender))
    if getattr(channel, "guild", None):
        dynamic_parts.append(
            "[Nhóm] Chỉ tin cuối là của người đang nhắn. Tin '[Bot khác: ...]' là lời của bot/nhân vật khác, "
            "không phải lời người đang nhắn; không nối tiếp hoặc gán sang họ."
        )
    mention_only_turn = (
        _is_mention_only(current_user_text)
        and not (image_parts or audio_parts or video_parts)
        and not reply_context
    )
    if mention_only_turn:
        dynamic_parts.append(
            "[Tin cuối chỉ tag bot, không có nội dung] Hỏi lại ngắn xem họ cần gì; "
            "KHÔNG tiếp tục đoạn RP trước, KHÔNG dùng lời bot khác làm lời của họ, KHÔNG lặp lại mention/tag."
        )
    if scene_block:
        dynamic_parts.append(scene_block)
    if scene_outfit_block:
        dynamic_parts.append(scene_outfit_block)
    dynamic_parts.append("[Nhắc cuối] Trả lời luôn, không suy nghĩ lan man, không nháp nhiều phương án. Nếu tin cuối dở dang/kết thúc bằng '...': đó là lời người nhắn, KHÔNG hoàn thành/lặp lại thay họ; chỉ phản hồi phần đã có.")
    if sensei_confirmed is True:
        action_allowed = True
    elif sensei_confirmed is False:
        action_allowed = False
    else:
        action_allowed = not student_by_name and not student_marker_present
    if action_allowed:
        action_note = _action_direction_block(current_user_text, "Kei")
        if action_note:
            dynamic_parts.append(action_note)
    repeat_guard = _repeat_guard_block(collected)
    if repeat_guard:
        dynamic_parts.append(repeat_guard)
    if affection_context and affection_context.get("is_sleeping"):
        dynamic_parts.append(
            "[Đang ngủ] Nếu Sensei lay/gọi/chạm/đánh thức thì phải tỉnh dậy, trả lời lơ mơ bằng ít nhất 1 câu thoại và xuất `<wake/>` ở cuối; nếu không, trả lời lơ mơ/nói mớ, câu ngắn; BẮT BUỘC có ít nhất 1 câu thoại, KHÔNG chỉ tả hành động."
        )

    if getattr(current_author, "bot", False):
        dynamic_parts.append(
            f"[Đối phương là bot] {current_author.display_name} KHÔNG phải Sensei. "
            "Không gọi 'thầy'/'Sensei'; xưng hô theo tên/quan hệ."
        )

    if enable_nsfw:
        dynamic_parts.append(
            "[Định dạng & tag bắt buộc] Ít nhất 1 dòng thoại NGOÀI *...*; tiếng rên/thở cũng là thoại, không bọc trong action. "
            "Mỗi act 1 tag; sex khi có xâm nhập thật (dương vật/toy/strap-on) HOẶC tribadism/scissoring thật; "
            "scissoring/tribadism thật BẮT BUỘC <intimacy act=\"sex\"/>; ngón tay kích thích âm hộ thật BẮT BUỘC <intimacy act=\"finger\"/>; miệng thật BẮT BUỘC <intimacy act=\"oral\"/>; finger/oral KHÔNG thêm sex; "
            "nữ–nữ không <cum>, chỉ <climax/>; không có Sensei thì không <cum>."
        )

    system_content = get_kei_system_prompt(nsfw=enable_nsfw)
    msgs = [{"role": "system", "content": system_content}]

    for m in collected:
        if m.author.id == bot.user.id:
            role = "assistant"
            author_prefix = ""
        else:
            role = "user"
            if getattr(m.author, "bot", False):
                author_prefix = f"[Bot khác: {m.author.display_name}] "
            else:
                author_prefix = f"{m.author.display_name}: "

        attachment_text, attachment_images, attachment_audios, attachment_videos = await process_attachments(
            m, allow_images=allow_images, allow_audio=allow_audio, allow_video=allow_video
        )
        text_content = stats_footer.footer_to_tags(m.clean_content.strip())
        if attachment_text:
            text_content = f"{text_content}\n\n{attachment_text}".strip()
        if not text_content and not (attachment_images or attachment_audios or attachment_videos):
            continue

        text_content = f"{author_prefix}{text_content}" if text_content else author_prefix.rstrip()
        if role == "assistant" and m.id in recent_intimacy:
            text_content = f"{text_content} {' '.join(recent_intimacy[m.id][:3])}".strip()
        attachment_media = attachment_images + attachment_audios + attachment_videos
        if attachment_media:
            content = [{"type": "text", "text": text_content}] + attachment_media
        else:
            content = text_content

        if role == "assistant" and msgs and msgs[-1].get("role") == "assistant":
            msgs[-1]["content"] = _merge_assistant_content(msgs[-1].get("content"), content)
            continue
        msgs.append({"role": role, "content": content})

    text_part = f"{current_author.display_name}: {'(chỉ tag bot, không nói gì)' if mention_only_turn else current_user_text}"
    if dynamic_parts:
        text_part = (
            "[Hệ thống: ngữ cảnh nội bộ cập nhật cho lượt này, không phải lời của Sensei; "
            "ưu tiên khi trả lời.]\n"
            + "\n\n".join(dynamic_parts)
            + f"\n\n{text_part}"
        )
    if outfit_now:
        text_part += (
            "\n\n[Trang phục - nhắc cuối lượt] Nếu lượt này có cởi/tuột/mặc lại/thay đồ và việc thay ĐÃ xảy ra trong lời kể, "
            "BẮT BUỘC kết thúc output bằng đúng 1 tag: <outfit_scene>mô tả TOÀN BỘ bộ đồ SAU khi thay "
            "(chỉ các món đang MẶC trên người; nếu một phần không mặc gì thì ghi rõ 'không mặc ...' thay vì bỏ trống; không liệt kê đồ đã cởi/đang cầm, không tả tóc/cơ thể; nếu khỏa thân hoàn toàn thì ghi rõ 'đang khỏa thân hoàn toàn'), "
            "KHÔNG copy nguyên bộ cũ, KHÔNG chỉ ghi món vừa bỏ</outfit_scene>. "
            "Nếu chỉ tease/ý định/sẽ thay ở lượt sau thì KHÔNG tag. Nếu đã mặc lại đồ mặc định thì dùng <outfit_reset/>."
        )
    media_parts = []
    skipped = []
    if image_parts:
        if allow_images:
            media_parts += image_parts
        else:
            skipped.append(f"{len(image_parts)} ảnh")
    if audio_parts:
        if allow_audio:
            media_parts += audio_parts
        else:
            skipped.append(f"{len(audio_parts)} audio")
    if video_parts:
        if allow_video:
            media_parts += video_parts
        else:
            skipped.append(f"{len(video_parts)} video")
    if skipped:
        text_part += (
            f"\n\n[Hệ thống: người dùng đã gửi {', '.join(skipped)}, "
            "nhưng model hiện tại không hỗ trợ nên đã bỏ qua]"
        )
    if media_parts:
        msgs.append({"role": "user", "content": [{"type": "text", "text": text_part}] + media_parts})
    else:
        msgs.append({"role": "user", "content": text_part})
    return msgs
