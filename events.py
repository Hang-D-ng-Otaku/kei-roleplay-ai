import asyncio
import re
from collections import deque

import discord

import config
import endpoint_profiles
import gifts
import intimacy
from attachments import process_attachments
from client import bot, db
from commands import handle_command
from formatting import split_message, summarize_error
from logger import logger
from mc_console import print_fake_mc_done_log
from memory_reflection import reflect_and_update_memory
from daily_memory import daily_summary_loop
from model import IGNORE_REPLY, call_model
from model_settings import get_model_for_user
from status_notifier import notify_online
from affection import affection


_channel_requests = {}
_reflection_tasks: dict[int, asyncio.Task] = {}
_affection_started = False
_daily_summary_stop = None
_daily_summary_task = None
_status_online_sent = False


async def _get_reply_context(message: discord.Message) -> str | None:
    reference = message.reference
    if reference is None or reference.message_id is None:
        return None

    referenced = reference.resolved
    if not isinstance(referenced, discord.Message):
        try:
            referenced = await message.channel.fetch_message(reference.message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            logger.debug("Không lấy được message được reply: %s", reference.message_id)
            return None

    content = referenced.content.strip()
    if not content:
        content = "(tin nhắn không có nội dung văn bản)"
    return f"{referenced.author.display_name}: {content}"


def _cancel_reflection(user_id: int) -> None:
    """Huỷ reflection đang chạy của user (nếu có) để không đụng lượt mới."""
    task = _reflection_tasks.pop(int(user_id), None)
    if task is not None and not task.done():
        task.cancel()
        logger.info("Huỷ reflection đang chạy của user=%s", user_id)


async def _save_cancelled_turn(author, channel, message, user_text: str, partial_state: dict) -> None:
    """Lưu phần đã gửi của lượt bị huỷ vào global history."""
    reply = (partial_state.get("reply") or "").strip()
    if not reply or reply == IGNORE_REPLY:
        return
    try:
        guild_id = message.guild.id if message.guild else None
        guild_name = message.guild.name if message.guild else None
        channel_name = getattr(channel, "name", None) or "DM"
        await db.add_global_history(
            author.id, "user", f"{author.display_name}: {user_text}",
            channel_id=channel.id, channel_name=channel_name,
            guild_id=guild_id, guild_name=guild_name, keep=config.GLOBAL_HISTORY_KEEP,
        )
        await db.add_global_history(
            author.id, "assistant", reply,
            channel_id=channel.id, channel_name=channel_name,
            guild_id=guild_id, guild_name=guild_name, keep=config.GLOBAL_HISTORY_KEEP,
        )
        logger.info(
            "Đã lưu lượt bị huỷ của user=%s channel=%s (%d ký tự)",
            author.id, channel.id, len(reply),
        )
    except Exception:
        logger.exception(
            "Không lưu được lượt bị huỷ của user=%s channel=%s", author.id, channel.id,
        )


async def _run_request(channel, request, state):
    state["request"] = request
    request_author = request["author"]
    message = request["message"]
    user_text = request["user_text"]
    mood_already_applied = False
    scene_outfit_tagged = False
    partial_state: dict = {}
    state["started"] = False

    def mark_started():
        state["started"] = True

    try:
        if True: #async with channel.typing():
            try:
                nsfw = request["nsfw"]
                try:
                    await intimacy.close_scene_if_stopped(request_author.id, channel.id, user_text)
                except Exception:
                    logger.exception("Không đóng được intimacy scene cho user=%s", request_author.id)
                model_info = request.get("model_info") or await get_model_for_user(request_author.id)
                custom_gift_token = gifts.CUSTOM_GIFT_ACTIVE.set(bool(request.get("custom_gift")))
                try:
                    reply, used_messages, mood_already_applied, scene_outfit_tagged = await call_model(
                        channel, user_text, request_author,
                        image_parts=request["image_parts"],
                        audio_parts=request["audio_parts"],
                        video_parts=request["video_parts"],
                        message_id=message.id,
                        stream_reply=True, nsfw=nsfw,
                        reply_message=message, on_first_send=mark_started,
                        affection_context=request["affection_context"],
                        reply_context=request["reply_context"],
                        model_name=model_info.get("id"),
                        allow_images=model_info.get("multimodal", model_info.get("image", True)),
                        allow_audio=model_info.get("audio", False),
                        allow_video=model_info.get("video", False),
                        model_info=model_info,
                        forced_stats=request.get("forced_stats"),
                        partial_state=partial_state,
                    )
                finally:
                    gifts.CUSTOM_GIFT_ACTIVE.reset(custom_gift_token)
            except asyncio.CancelledError:
                await asyncio.shield(
                    _save_cancelled_turn(request_author, channel, message, user_text, partial_state)
                )
                raise
            except Exception as e:
                if (request.get("model_info") or {}).get("profile_id"):
                    logger.error(
                        "Endpoint profile failed for user=%s channel=%s error_type=%s",
                        request_author.id, channel.id, type(e).__name__,
                    )
                else:
                    logger.exception(
                        "Lỗi xử lý tin nhắn từ %s (%s) trong channel=%s",
                        request_author, request_author.id, channel.id,
                    )
                if (request.get("model_info") or {}).get("profile_id"):
                    reply = "...endpoint model đang lỗi, Sensei kiểm tra lại profile trong `!kei config` nha."
                else:
                    reply = f"...lỗi rồi, chắc server sập. ({summarize_error(e)})"
                used_messages = None
                mark_started()
                for index, chunk in enumerate(split_message(reply, 1900)):
                    if index == 0:
                        await message.reply(chunk)
                    else:
                        await channel.send(chunk)

        if used_messages is not None and reply != IGNORE_REPLY:
            guild_id = message.guild.id if message.guild else None
            guild_name = message.guild.name if message.guild else None
            channel_name = getattr(channel, "name", None) or "DM"
            await db.add_global_history(
                request_author.id, "user", f"{request_author.display_name}: {user_text}",
                channel_id=channel.id, channel_name=channel_name,
                guild_id=guild_id, guild_name=guild_name, keep=config.GLOBAL_HISTORY_KEEP,
            )
            await db.add_global_history(
                request_author.id, "assistant", reply,
                channel_id=channel.id, channel_name=channel_name,
                guild_id=guild_id, guild_name=guild_name, keep=config.GLOBAL_HISTORY_KEEP,
            )
            messages_with_reply = used_messages + [{"role": "assistant", "content": reply}]
            _cancel_reflection(request_author.id)
            reflection_task = asyncio.create_task(
                reflect_and_update_memory(
                    channel.id,
                    request_author,
                    messages_with_reply,
                    allow_h_preference=request["nsfw"],
                    mood_already_applied=mood_already_applied,
                    scene_outfit_already_applied=scene_outfit_tagged,
                    is_dm=message.guild is None,
                    turn_id=message.id,
                )
            )
            _reflection_tasks[request_author.id] = reflection_task
            reflection_task.add_done_callback(
                lambda done, uid=request_author.id: (
                    _reflection_tasks.pop(uid, None)
                    if _reflection_tasks.get(uid) is done else None
                )
            )
    finally:
        if state.get("active") is asyncio.current_task():
            state["active"] = None
            if state["queue"]:
                next_request = state["queue"].popleft()
                state["request"] = next_request
                state["active"] = asyncio.create_task(
                    _run_request(channel, next_request, state)
                )
            else:
                _channel_requests.pop(channel.id, None)


def _enqueue_request(channel, request):
    state = _channel_requests.setdefault(
        channel.id, {"active": None, "started": False, "request": None, "queue": deque()}
    )
    active = state["active"]
    if active is None:
        state["request"] = request
        state["active"] = asyncio.create_task(_run_request(channel, request, state))
        return

    current_request = state["request"]
    if current_request is not None and current_request["author"].id == request["author"].id:
        # Tin mới của cùng user: huỷ ngay lượt đang chạy (kể cả đang stream dở)
        # rồi gộp nội dung vào một request mới.
        logger.info(
            "Huỷ lượt đang chạy của user=%s channel=%s do có tin nhắn mới",
            request["author"].id, channel.id,
        )
        _cancel_reflection(request["author"].id)
        active.cancel()
        request["user_text"] = f"{current_request['user_text']}\n{request['user_text']}"
        state["request"] = request
        state["active"] = asyncio.create_task(_run_request(channel, request, state))
        return

    state["queue"].append(request)


@bot.event
async def on_ready():
    global _affection_started, _daily_summary_stop, _daily_summary_task, _status_online_sent
    print_fake_mc_done_log()   # MCSS nhận bot đã start ngay khi Discord ready
    await db.init()
    if not _status_online_sent:
        _status_online_sent = await notify_online()
    if not _affection_started:
        await affection.initialize()
        await affection.start()
        _affection_started = True
    if _daily_summary_task is None or _daily_summary_task.done():
        _daily_summary_stop = asyncio.Event()
        _daily_summary_task = asyncio.create_task(daily_summary_loop(_daily_summary_stop))
        logger.info("daily_summary.task_created task_id=%s", id(_daily_summary_task))
    logger.info("Bot sẵn sàng: %s (id=%s), đang ở %d server", bot.user, bot.user.id, len(bot.guilds))


_BOT_NOISE_RE = re.compile(
    r"(welcome|chào mừng|level up|lên cấp|rank up|xp|đã tham gia|đã rời|"
    r"boost|ticket|report|notification|thông báo|reminder|giveaway|poll)",
    re.IGNORECASE,
)
_BOT_BURSTS = {}


def _is_reply_to_me(message: discord.Message) -> bool:
    reference = getattr(message, "reference", None)
    resolved = getattr(reference, "resolved", None) if reference else None
    author = getattr(resolved, "author", None)
    me = getattr(bot, "user", None)
    return bool(me and author and getattr(author, "id", None) == me.id)


def _is_bot_noise(message: discord.Message) -> bool:
    if getattr(message, "type", None) != discord.MessageType.default:
        return True
    content = (message.clean_content or "").strip()
    if not content:
        return True
    return bool(_BOT_NOISE_RE.search(content))


def _restart_bot_burst_task(key, state):
    task = state.get("task")
    if task is not None and not task.done():
        task.cancel()
    state["task"] = asyncio.create_task(_run_bot_burst(key, state))


def _schedule_bot_burst(message: discord.Message):
    key = (message.channel.id, message.author.id)
    state = _BOT_BURSTS.get(key)
    if state is None:
        state = {
            "task": None,
            "messages": [],
            "last": None,
            "last_activity": 0.0,
            "typing_until": 0.0,
        }
        _BOT_BURSTS[key] = state
    state["messages"].append(message)
    state["last"] = message
    state["last_activity"] = asyncio.get_running_loop().time()
    _restart_bot_burst_task(key, state)


def _cancel_bot_bursts(channel_id: int):
    for key, state in list(_BOT_BURSTS.items()):
        if key[0] != channel_id:
            continue
        task = state.get("task")
        if task is not None and not task.done():
            task.cancel()
        _BOT_BURSTS.pop(key, None)


async def _run_bot_burst(key, state):
    try:
        loop = asyncio.get_running_loop()
        while True:
            target = max(
                float(state.get("last_activity") or 0.0) + float(config.BOT_REPLY_DELAY),
                float(state.get("typing_until") or 0.0),
            )
            wait = target - loop.time()
            if wait <= 0:
                break
            await asyncio.sleep(wait)

        if _BOT_BURSTS.get(key) is not state:
            return
        _BOT_BURSTS.pop(key, None)

        messages = list(state.get("messages") or [])
        parts = [(m.clean_content or "").strip() for m in messages]
        parts = [p for p in parts if p]
        if not parts:
            return
        last = messages[-1]
        request = await _build_request(last, "\n".join(parts))
        if request is None:
            return
        if key in _BOT_BURSTS:
            return
        _enqueue_request(last.channel, request)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Lỗi xử lý burst bot channel=%s", key[0])


async def _build_request(message: discord.Message, user_text: str):
    try:
        model_info = await get_model_for_user(message.author.id)
    except endpoint_profiles.ProfileStoreError as exc:
        await message.reply(str(exc))
        return None
    extra_text, image_parts, audio_parts, video_parts = await process_attachments(
        message,
        allow_images=model_info.get("multimodal", model_info.get("image", True)),
        allow_audio=model_info.get("audio", False),
        allow_video=model_info.get("video", False),
    )
    if extra_text:
        user_text = f"{user_text}\n\n{extra_text}".strip()
    if not user_text:
        user_text = "..."
    is_dm = message.guild is None
    nsfw = is_dm or bool(getattr(message.channel, "nsfw", False))
    affection_context = await affection.on_interaction(
        message.author.id, scope={"is_dm": is_dm}
    )
    reply_context = await _get_reply_context(message)
    return {
        "message": message,
        "author": message.author,
        "user_text": user_text,
        "image_parts": image_parts,
        "audio_parts": audio_parts,
        "video_parts": video_parts,
        "nsfw": nsfw,
        "model_info": model_info,
        "affection_context": affection_context,
        "reply_context": reply_context,
    }


@bot.event
async def on_typing(channel, user, when):
    if not getattr(user, "bot", False):
        return
    me = getattr(bot, "user", None)
    if me and user.id == me.id:
        return
    key = (channel.id, user.id)
    state = _BOT_BURSTS.get(key)
    if state is None:
        return
    loop = asyncio.get_running_loop()
    state["last_activity"] = loop.time()
    state["typing_until"] = max(
        float(state.get("typing_until") or 0.0),
        loop.time() + float(config.BOT_TYPING_WINDOW),
    )
    _restart_bot_burst_task(key, state)


@bot.event
async def on_message(message: discord.Message):
    if message.author.id == bot.user.id:
        return

    content = message.clean_content.strip()
    is_mention = bot.user in message.mentions
    is_prefix = content.startswith(config.BOT_PREFIX)
    is_dm = message.guild is None
    is_reply_to_me = _is_reply_to_me(message)

    # Bot và người đều dùng command như nhau.
    if is_prefix:
        cmd_text = content[len(config.BOT_PREFIX):].strip()
        handled = await handle_command(message, cmd_text)
        if handled:
            return
        # Command không hợp lệ của chính bot mình -> bỏ, không đem đi roleplay.
        return

    # Lệnh rõ ràng nhưng dành cho bot khác -> không roleplay, không giả vờ thi hành.
    if content.startswith(("!", "/")):
        return

    if message.author.bot:
        if content.startswith(("!", "/")):
            return
        if not (is_mention or is_reply_to_me or is_dm or await db.is_auto_channel(message.channel.id)):
            return
        if _is_bot_noise(message):
            return
        _schedule_bot_burst(message)
        return

    # Người thật ưu tiên: bỏ mọi burst bot đang chờ trong channel này.
    _cancel_bot_bursts(message.channel.id)

    if is_prefix or is_mention or is_dm:
        user_text = content
    else:
        if not await db.is_auto_channel(message.channel.id):
            return
        user_text = content

    request = await _build_request(message, user_text)
    if request is not None:
        _enqueue_request(message.channel, request)
