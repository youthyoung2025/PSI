"""python tools/check_recovery.py。只在临时 HTTP 服务自身模拟提交前、提交后中断。
不接受外部库、服务或进程号。检验进程异常退出后的恢复，不模拟设备或整机断电。
"""
import contextlib
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx

import load_100 as driver
from check_burst import accept, line_total, order, replay, verify_database
from load_100 import USERS, api, burst, check, fixtures, output


# 注入仅在 load_100 启动的隔离子进程中执行。已有路径防护和延时保持原样。
# 第一份成功响应到达后，下一批只在明确处于销售写事务时中断。
_INTERRUPT = """
        signal = appdir / 'interrupt'
        if signal.is_file() and self._raw.in_transaction:
            pending = self._raw.execute('SELECT custom_num FROM sale_orders').fetchall()
            import sqlite3
            reader = sqlite3.connect((appdir / 'jxc_new.db').as_uri() + '?mode=ro', uri=True)
            try:
                previous = [r[0] for r in reader.execute('SELECT custom_num FROM sale_orders')]
            finally:
                reader.close()
            if len(pending) > len(previous):
                phase = signal.read_text(encoding='ascii')
                if phase == 'after':
                    real_commit(self)
                info = dict(phase=phase, pid=os.getpid(), previous=previous, orders=[r[0] for r in pending],
                            sync=self._raw.execute('PRAGMA synchronous').fetchone()[0])
                (appdir / 'interrupted.json').write_text(json.dumps(info), encoding='ascii')
                os._exit(86)
"""


def recover(db, pid, phase, receipts, tasks, responses):
    witness = json.loads((db.parent / 'interrupted.json').read_text(encoding='ascii'))
    check(witness['pid'] == pid and witness['phase'] == phase and witness['sync'] == 2,
          '中断点、临时服务或 FULL 同步模式不符')
    # 异常退出后取得独占写入资格，不复用任何服务连接。保留 WAL 供 SQLite 自行恢复。
    with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=rw', uri=True, timeout=10)) as c:
        c.execute('BEGIN IMMEDIATE')
        saved = c.execute('SELECT custom_num,num FROM sale_orders').fetchall()
        c.rollback()
    actual = dict(saved)
    check(len(actual) == len(saved) == len(set(actual.values())), '请求标记或销售单号重复')
    known = {task[1]['custom_num'] for task in tasks}
    previous, observed = set(witness['previous']), set(witness['orders'])
    check(previous < observed <= known, '未观察到独立的待提交销售事务')
    if phase == 'before':
        check(set(actual) == previous, '提交前中断未完整回滚待提交的销售事务')
    else:
        check(set(actual) == observed, '已提交但未响应的销售单丢失')
    confirmed = 0
    for i, (task, result) in enumerate(zip(tasks, responses, strict=True)):
        marker = task[1]['custom_num']
        if result is not None:
            check(actual.get(marker) == result['num'], f'{marker} 已确认成功却未恢复')
            accept(receipts, i, task, result)
            confirmed += 1
        elif marker in actual:
            # 连接中断不等于过账失败。按原请求构建参照，绝不重发。
            total = sum(map(line_total, task[1]['items']))
            accept(receipts, i, task, dict(num=actual[marker], total=total))
    check(0 < confirmed < USERS, '未覆盖部分请求已成功的中断场景')
    check(phase != 'after' or len(saved) > confirmed, '未覆盖提交后响应前中断')
    expected, _ = replay(db, receipts, [])
    verify_database(db, expected)
    output(phase=phase, interrupted_batch=len(observed - previous), acknowledged=confirmed,
           unknown_saved=len(saved) - confirmed,
           unknown_absent=USERS - len(saved), integrity_check='ok', stock_and_cost='ok')


def run(phase):
    target = '        return real_commit(self)'
    check(driver._BOOT.count(target) == 1, '临时服务启动器已变更，无法定位安全的提交中断点')
    boot = driver._BOOT.replace(target, _INTERRUPT + target)
    with patch.object(driver, '_BOOT', boot), driver.temporary_server(sync='FULL', delay_ms=30) as server:
        base, db, secret, pid = server
        fixtures(db)
        with contextlib.ExitStack() as scope:
            clients = [scope.enter_context(httpx.Client(base_url=base, trust_env=False, timeout=60))
                       for _ in range(USERS)]
            pool = scope.enter_context(ThreadPoolExecutor(max_workers=USERS))
            users = [dict(username=f'qa{i:03}', password=secret) for i in range(USERS)]
            results = burst(pid, pool, clients, 'login', [('login', u) for u in users])
            for user, client, (status, result) in zip(users, clients, results):
                check(status == 200 and result.get('username') == user['username'], '登录失败')
                client.headers['Authorization'] = 'Bearer ' + result['token']
            api(clients[0], 'cost_method', method='fifo')
            seed = order('seed', 0)
            seed[1]['items'][2]['qty'] = 30.0000000001
            receipts = {}
            accept(receipts, 0, seed, api(clients[0], seed[0], **seed[1]))
            tasks = [order('sell', i) for i in range(USERS)]
            gate = threading.Barrier(USERS, timeout=30)
            lock = threading.Lock()
            signal = db.parent / 'interrupt'

            def send(i):
                gate.wait()
                try:
                    response = clients[i].post('sale', json=tasks[i][1])
                except httpx.TransportError:
                    return None
                response.raise_for_status()
                data = response.json()
                with lock:
                    if not signal.exists():
                        tmp = signal.with_suffix('.tmp')
                        tmp.write_text(phase, encoding='ascii')
                        tmp.replace(signal)
                return data

            responses = list(pool.map(send, range(USERS)))
        recover(db, pid, phase, receipts, tasks, responses)


if __name__ == '__main__':
    for when in ('before', 'after'):
        run(when)
    output(complete=True, sync='FULL', interrupted_service_only=True)
