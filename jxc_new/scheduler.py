# -*- coding: utf-8 -*-
# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
"""scheduler.py — 定时任务容器: 过期令牌清理 + 每日数据快照"""
import os, time, sys, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server
import tasks

INTERVAL_CLEAN = int(os.environ.get('CLEAN_INTERVAL_SEC', '3600'))   # 每小时
SNAPSHOT_HOUR = int(os.environ.get('SNAPSHOT_HOUR', '2'))            # 每日 02:00

def clean_tokens():
    c = server.db()
    try:
        n = c.execute('SELECT COUNT(*) AS n FROM auth_tokens WHERE expires_at < ?',
                      (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),)).fetchone()['n']
        c.execute('DELETE FROM auth_tokens WHERE expires_at < ?',
                  (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),))
        c.commit()
        print('[scheduler] 清理过期令牌:', n, datetime.datetime.now().strftime('%H:%M:%S'), flush=True)
    finally:
        c.close()

def maybe_snapshot(last=None):
    now = datetime.datetime.now()
    try:
        cfg = tasks.get_backup_config()
        hour = cfg.get('hour', SNAPSHOT_HOUR)
    except Exception:
        hour = SNAPSHOT_HOUR
    if now.hour == hour and (last is None or last.date() != now.date()):
        try:
            r = tasks.create_full_backup('auto')
            print('[scheduler] 全库备份完成:', r, flush=True)
        except Exception as e:
            print('[scheduler] 全库备份失败，本小时内下轮重试', type(e).__name__, flush=True)
            return last
        return now
    return last

if __name__ == '__main__':
    print('[scheduler] 启动: 清理间隔 %ss, 快照时间 %02d:00' % (INTERVAL_CLEAN, SNAPSHOT_HOUR), flush=True)
    last_snap = None
    last_clean = 0
    while True:
        try:
            if time.time() - last_clean >= INTERVAL_CLEAN:
                clean_tokens(); last_clean = time.time()
            last_snap = maybe_snapshot(last_snap)
        except Exception as e:
            print('[scheduler] 循环异常:', e, flush=True)
        time.sleep(60)
