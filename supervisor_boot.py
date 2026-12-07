"""MCSS supervisor: giữ nguyên PID MCSS theo dõi và respawn worker khi restart."""
import os
import signal
import sys


def parent_name() -> str:
    try:
        import psutil

        parent = psutil.Process().parent()
        return (parent.name() if parent else "").lower()
    except Exception:
        return ""


def run_supervisor() -> None:
    import subprocess
    import time

    env = os.environ.copy()
    env["HOSHINO_WORKER"] = "1"
    bot_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.py")
    argv = [sys.executable, bot_path, *sys.argv[1:]]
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


def maybe_run_supervisor() -> None:
    """Chỉ chạy ở process gốc do MCSS spawn, trước khi import logger."""
    if os.environ.get("HOSHINO_WORKER") == "1":
        return
    if os.environ.get("HOSHINO_SUPERVISE") == "1" or (
        os.name == "nt" and parent_name() == "mcss.exe"
    ):
        run_supervisor()
