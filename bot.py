import asyncio
import os
import signal
import sys
import threading

import config
from client import bot
from control_server import start_control_server
from logger import logger
from mc_console import console_command_listener
from status_notifier import notify_offline, notify_restart
import events  # noqa: F401

try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass


def _parent_name() -> str:
    try:
        import psutil

        parent = psutil.Process().parent()
        return (parent.name() if parent else "").lower()
    except Exception:
        return ""


def _run_supervisor() -> None:
    """Giữ nguyên PID mà MCSS đang theo dõi, tự spawn lại worker khi cần restart."""
    import subprocess
    import time

    env = os.environ.copy()
    env["HOSHINO_WORKER"] = "1"
    argv = [sys.executable, os.path.abspath(__file__), *sys.argv[1:]]
    child = {"proc": None}

    def _stop_supervisor(*_args):
        proc = child.get("proc")
        if proc and proc.poll() is None:
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        raise SystemExit(0)

    for _sig in ("SIGINT", "SIGTERM", "SIGBREAK"):
        try:
            signal.signal(getattr(signal, _sig), _stop_supervisor)
        except (AttributeError, OSError, ValueError):
            pass

    print("[supervisor] Khởi động worker...", flush=True)
    while True:
        proc = subprocess.Popen(
            argv,
            env=env,
            stdin=sys.stdin,
            stdout=sys.stdout,
            stderr=sys.stderr,
            close_fds=True,
        )
        child["proc"] = proc
        rc = proc.wait()
        if rc == 75:
            print("[supervisor] Worker xin restart, spawn lại...", flush=True)
            time.sleep(0.3)
            continue
        print(f"[supervisor] Worker dừng (rc={rc}), thoát theo.", flush=True)
        raise SystemExit(rc)


def _watch_supervisor() -> None:
    """Worker tự thoát nếu supervisor (process MCSS đang giữ) biến mất."""
    if os.environ.get("HOSHINO_WORKER") != "1":
        return
    import time

    import psutil

    try:
        ppid = os.getppid()
        parent = psutil.Process(ppid)
        created = parent.create_time()
    except Exception:
        return
    while True:
        time.sleep(1)
        try:
            proc = psutil.Process(ppid)
            if abs(proc.create_time() - created) > 0.5:
                raise psutil.NoSuchProcess(ppid)
        except Exception:
            logger.warning("Supervisor đã dừng — worker tự thoát để không thành process mồ côi.")
            os._exit(0)


async def main():
    logger.info("=== Khởi động Hoshino Bot === LOG_LEVEL=%s LOG_DIR=%s", config.LOG_LEVEL, os.path.abspath(config.LOG_DIR))
    loop = asyncio.get_running_loop()

    # Ctrl+C/SIGTERM hoặc HTTP control -> đặt event để kịp gửi thông báo trước khi đóng bot.
    stop_event = asyncio.Event()
    shutdown_state = {"restart": False}

    def _request_action(action: str):
        shutdown_state["restart"] = action == "restart"
        try:
            loop.call_soon_threadsafe(stop_event.set)
        except RuntimeError:
            stop_event.set()

    def _request_stop_signal(*_args):
        _request_action("stop")

    try:
        signal.signal(signal.SIGINT, _request_stop_signal)
        signal.signal(signal.SIGTERM, _request_stop_signal)
    except (AttributeError, OSError, ValueError):
        logger.debug("Không cài được signal handler dừng bot", exc_info=True)

    control_runner = None
    try:
        control_runner = await start_control_server(_request_action)
    except OSError as exc:
        logger.error(
            "Không mở được control server ở port %s (%s). "
            "Có thể đã có instance khác đang chạy — dừng bot để tránh duplicate.",
            config.CONTROL_PORT,
            exc,
        )
        raise SystemExit(1)
    except Exception:
        logger.exception("Không mở được control server ở port %s", config.CONTROL_PORT)
        raise SystemExit(1)

    threading.Thread(target=console_command_listener, args=(loop,), daemon=True).start()
    threading.Thread(target=_watch_supervisor, daemon=True).start()

    async with bot:
        bot_task = asyncio.create_task(bot.start(config.DISCORD_TOKEN))
        stop_task = asyncio.create_task(stop_event.wait())
        done, _pending = await asyncio.wait(
            {bot_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
        )

        if stop_task in done and not bot_task.done():
            if shutdown_state["restart"]:
                await notify_restart()
            else:
                await notify_offline()
            await bot.close()
        elif bot_task.done() and not stop_task.done():
            stop_task.cancel()

        await bot_task

    if control_runner is not None:
        try:
            await control_runner.cleanup()
        except Exception:
            logger.exception("Không đóng được control server")

    if shutdown_state["restart"]:
        logger.info("Đang khởi động lại bot...")
        if os.environ.get("HOSHINO_WORKER") == "1":
            # Supervisor giữ PID mà MCSS theo dõi; exit 75 để nó spawn worker mới.
            logger.info("Worker dưới supervisor — thoát mã 75 để supervisor spawn lại.")
            os._exit(75)
        if os.name == "nt" and _parent_name() == "mcss.exe":
            # MCSS quản lý process: tự spawn sẽ thành process mồ côi và MCSS mất dấu.
            # Thoát để MCSS tự bật lại đúng entry của nó.
            logger.info("Chạy dưới MCSS — thoát để MCSS khởi động lại, không spawn process rời.")
            os._exit(0)
        argv = [sys.executable, os.path.abspath(__file__), *sys.argv[1:]]
        if os.name == "nt":
            import subprocess

            flags = 0
            for attr in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP"):
                val = getattr(subprocess, attr, 0)
                if val:
                    flags |= val
            subprocess.Popen(argv, creationflags=flags, close_fds=True)
            # Thoát thẳng, bỏ qua interpreter finalization để tránh lỗi
            # "_enter_buffered_busy" do daemon thread còn giữ stdin lúc restart.
            os._exit(0)
        os.execv(sys.executable, argv)


if __name__ == "__main__":
    _supervise = os.environ.get("HOSHINO_SUPERVISE") == "1" or (
        os.environ.get("HOSHINO_WORKER") != "1"
        and os.name == "nt"
        and _parent_name() == "mcss.exe"
    )
    if _supervise:
        _run_supervisor()
    elif not config.DISCORD_TOKEN:
        print("!!! Chưa có DISCORD_TOKEN. Tạo file .env (xem .env.example) rồi điền vào trước khi chạy nhé.")
    else:
        try:
            asyncio.run(main())
        except KeyboardInterrupt:
            logger.info("Nhận tín hiệu dừng (Ctrl+C hoặc lệnh stop).")
        except SystemExit:
            raise
        except Exception:
            logger.exception("Bot crash ngoài ý muốn, thoát chương trình.")
            raise
        finally:
            logger.info("=== Hoshino Bot đã dừng ===")
