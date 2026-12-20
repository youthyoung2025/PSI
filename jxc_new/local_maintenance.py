"""Small, single-thread maintenance loop for the standalone SQLite launcher."""
from contextlib import closing, contextmanager
from datetime import datetime
import logging
import os
from threading import Event, Thread
import time

import tasks

log = logging.getLogger("uvicorn.error")


last_activity = time.monotonic()


def touch():
    global last_activity
    last_activity = time.monotonic()


def _has_snapshot(today):
    """A successful, atomically published backup also survives restarting the launcher."""
    prefix = f"jxc_full_{today:%Y%m%d}_"
    try:
        return any(size > 0 and name.startswith(prefix) and "_auto" in name and name.endswith(".db")
                   for _, name, _, size in tasks._backup_files())
    except FileNotFoundError:
        return False


class Maintenance:
    def __init__(self, interval, idle_seconds=0):
        self.interval = interval
        self.idle_seconds = idle_seconds
        self.due_since = None
        # The service already purges expired sessions while initializing the database.
        self.next_clean = time.monotonic() + interval
        self.backed_up = None

    def tick(self, now):
        if time.monotonic() >= self.next_clean:
            try:
                import dbcompat
                with closing(dbcompat.get_db()) as conn:
                    conn.execute("DELETE FROM auth_tokens WHERE expires_at < ?", (now.strftime("%Y-%m-%d %H:%M:%S"),))
                    conn.commit()
                self.next_clean = time.monotonic() + self.interval
            except Exception as exc:
                log.warning("会话清理失败，下轮重试（%s）", type(exc).__name__)
        if self.backed_up == now.date():
            return
        try:
            if now.hour < tasks.get_backup_config(strict=True)["hour"]:
                return
            if not _has_snapshot(now.date()):
                # 避免启动或开单时和机械盘抢 I/O。连续使用也不会无限期推迟备份。
                at = time.monotonic()
                if self.due_since is None:
                    self.due_since = at
                if at - last_activity < self.idle_seconds and at - self.due_since < 180:
                    return
                result = tasks.create_full_backup("auto")
                if result.get("warning"):
                    log.warning("%s", result["warning"])
                log.info("本机自动备份已完成，%s", result["file"])
            self.backed_up = now.date()
            self.due_since = None
        except Exception as exc:
            log.warning("本机自动备份失败，下轮重试（%s）", type(exc).__name__)

    def run(self, stop):
        # Leave the CPU and disk free for application startup. Event.wait wakes on shutdown.
        if stop.wait(5):
            return
        while not stop.is_set():
            self.tick(datetime.now())
            stop.wait(min(self.interval, 60))


@contextmanager
def running():
    """Run only via start_local. Docker maintains its separate scheduler."""
    if os.getenv("JXC_DB_DSN", "").strip() or os.getenv("JXC_LOCAL_MAINTENANCE", "1").strip().lower() in {"0", "no", "off", "false"}:
        yield
        return
    try:
        interval = int(os.getenv("CLEAN_INTERVAL_SEC", "3600"))
        if interval < 1:
            raise ValueError
    except ValueError:
        raise SystemExit("请将 CLEAN_INTERVAL_SEC 设为正整数，单位为秒。") from None
    stop = Event()
    thread = Thread(target=Maintenance(interval, idle_seconds=30).run, args=(stop,), name="jxc-local-maintenance", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=30)
        if thread.is_alive():
            log.warning("本机维护未在 30 秒内结束，请检查备份目录。未完成的临时文件不会作为备份发布。")
