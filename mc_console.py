import asyncio
import os
import shlex
import sys
import time
from datetime import datetime

import discord

import config
from client import bot
from affection import affection
from logger import logger
from status_notifier import notify_offline

_START_TS = time.time()


def print_fake_mc_done_log():
    elapsed = time.time() - _START_TS
    print(
        f"[{datetime.now().strftime('%H:%M:%S')} INFO]: Listening on /[0:0:0:0:0:0:0:0]:{config.CONTROL_PORT}",
        flush=True,
    )
    print(f"[{datetime.now().strftime('%H:%M:%S')} INFO]: Done ({elapsed}s)!", flush=True)


def _stdin_lines():
    """Đọc stdin ở mức fd, không dùng input()/BufferedReader.

    input() giữ lock của BufferedReader; nếu thread daemon còn kẹt trong đó lúc
    interpreter shutdown sẽ gây "_enter_buffered_busy". os.read() không giữ lock.
    """
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return
    buf = b""
    while True:
        try:
            chunk = os.read(fd, 4096)
        except (OSError, ValueError):
            return
        if not chunk:
            return
        buf += chunk
        while b"\n" in buf:
            raw_line, buf = buf.split(b"\n", 1)
            yield raw_line.decode("utf-8", "replace").rstrip("\r")


def console_command_listener(loop: asyncio.AbstractEventLoop):
    for line in _stdin_lines():
        raw = line.strip()
        cmd = raw.lower()
        if not cmd:
            continue

        if cmd == "status" or cmd.startswith("status "):
            asyncio.run_coroutine_threadsafe(handle_status_command(raw), loop)
            continue

        if cmd == "reload":
            asyncio.run_coroutine_threadsafe(handle_reload_command(), loop)
            continue

        if cmd in ["stop", "end"]:
            asyncio.run_coroutine_threadsafe(_shutdown(), loop)
            break


_STATUS_MAP = {
    "dnd": discord.Status.dnd,
    "idle": discord.Status.idle,
    "online": discord.Status.online,
    "invisible": discord.Status.invisible,
}
_ACTIVITY_TYPES = {
    "P": discord.ActivityType.playing,
    "L": discord.ActivityType.listening,
    "S": discord.ActivityType.streaming,
    "W": discord.ActivityType.watching,
    "C": discord.ActivityType.competing,
    "T": discord.ActivityType.custom,
}
_STATUS_USAGE = (
    "Usage: STATUS dnd/idle/online/invisible P/L/S/W/C/T \"text\" [url]  "
    "(T = custom text status, the bubble above the avatar)"
)


async def handle_status_command(cmd: str):
    """STATUS dnd/idle/online/invisible P/L/S/W/C/T "text" [url]

    Example: STATUS online T "you have a sandevistan too?"
    """
    try:
        parts = shlex.split(cmd)
        if len(parts) < 4:
            print(_STATUS_USAGE, flush=True)
            return

        status_str = parts[1].lower()
        type_str = parts[2].upper()
        name = parts[3]
        url = parts[4] if len(parts) > 4 else "https://www.youtube.com/@BlueArchive_JP"

        if status_str not in _STATUS_MAP:
            print("Invalid status! Use: dnd, idle, online, invisible", flush=True)
            return
        if type_str not in _ACTIVITY_TYPES:
            print("Invalid activity type! Use: P, L, S, W, C, T", flush=True)
            return

        if type_str == "S":
            activity = discord.Streaming(name=name, url=url)
        elif type_str == "P":
            activity = discord.Game(name=name)
        elif type_str == "T":
            activity = discord.CustomActivity(name=name)
        else:
            activity = discord.Activity(type=_ACTIVITY_TYPES[type_str], name=name)

        await bot.change_presence(status=_STATUS_MAP[status_str], activity=activity)
        print(f"Status updated: {status_str.upper()} - {type_str} - {name!r}", flush=True)
    except Exception as e:
        print(f"Failed to update status: {e}", flush=True)


async def reload_runtime() -> dict:
    """Nạp lại .env và thay client AI mới mà không cần restart bot."""
    import client as client_module
    import daily_memory
    import memory_reflection
    import model as model_module
    import model_settings
    from openai import AsyncOpenAI

    info = config.reload_env()
    new_client = AsyncOpenAI(
        base_url=config.LM_BASE_URL, api_key=config.LM_API_KEY, max_retries=0,
    )
    old_client = client_module.client_ai
    client_module.client_ai = new_client
    # Các module import tên client_ai trực tiếp nên phải trỏ lại thủ công.
    for module in (model_module, daily_memory, memory_reflection):
        module.client_ai = new_client
    model_settings.invalidate_all()
    if old_client is not None:
        try:
            await old_client.close()
        except Exception:
            logger.warning("Không đóng được client AI cũ khi reload", exc_info=True)
    return info


async def handle_reload_command():
    try:
        info = await reload_runtime()
    except Exception as exc:
        logger.exception("Reload config thất bại")
        print(f"Reload failed: {exc}", flush=True)
        return
    print(
        f"Reloaded: {info['model_count']} model, default {info['model_name']}, "
        f"endpoint {info['base_url']}",
        flush=True,
    )


async def _shutdown():
    try:
        await notify_offline()
        await affection.shutdown()
        await bot.close()
    except Exception:
        pass
