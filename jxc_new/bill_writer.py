"""SQLite 新购销单合并提交。组长就是本组首个请求的线程，无后台线程和自动重试。"""
from collections import deque
from contextvars import Context, copy_context
from dataclasses import dataclass, field
import math
import sqlite3
from threading import Condition, Event, get_ident
from time import monotonic
from typing import Callable

from fastapi import HTTPException


@dataclass(slots=True)
class _Job:
    run: Callable
    context: Context = field(default_factory=copy_context)
    result: object = None
    error: BaseException | None = None


@dataclass(slots=True, eq=False)
class _Batch:
    db: Callable
    lock: object
    deadline: float
    owner: int = field(default_factory=get_ident)
    jobs: list[_Job] = field(default_factory=list)
    done: Event = field(default_factory=Event)
    sealed: bool = False
    committed: bool = False


class Writer:
    """每个应用实例各建一个。job(c) 只能操作当前事务，禁止提交、回滚或关闭连接。"""

    def __init__(self, batch_size=8, wait_ms=1.0, max_pending=64):
        if (not isinstance(batch_size, int) or not 1 <= batch_size <= 16 or
                not isinstance(max_pending, int) or max_pending < 1 or not math.isfinite(wait_ms) or wait_ms < 0):
            raise ValueError('购销合批参数无效')
        self.size, self.delay, self.limit = batch_size, wait_ms / 1000, max_pending
        self._cv = Condition()
        self._queue = deque()
        self._stats = dict(pending=0, peak_pending=0, largest_batch=0, commits_total=0, committed_total=0,
                           mixed_batches_total=0, failed_total=0, rejected_total=0, batch_failures_total=0, cleanup_errors_total=0)

    def snapshot(self):
        with self._cv:
            return dict(self._stats, batch_size=self.size, wait_us=int(self.delay * 1_000_000), max_pending=self.limit)

    def write(self, db, lock, job):
        task = _Job(job)
        with self._cv:
            if self._queue and self._queue[0].owner == get_ident():
                raise RuntimeError('购销单写入不能递归调用')
            stats = self._stats
            if stats['pending'] >= self.limit:
                stats['rejected_total'] += 1
                raise HTTPException(503, '购销单队列已满，本次请求尚未执行')
            batch = self._queue[-1] if self._queue else None
            first = batch is None or batch.sealed or batch.db is not db or batch.lock is not lock
            if first:
                batch = _Batch(db, lock, monotonic() + self.delay)
                self._queue.append(batch)
            batch.jobs.append(task)
            stats['pending'] += 1
            stats['peak_pending'] = max(stats['pending'], stats['peak_pending'])
            if len(batch.jobs) >= self.size or stats['pending'] == self.limit:
                batch.sealed = True
                self._cv.notify_all()
        if first:
            self._lead(batch)
        else:
            # 入队后不再做超时重放。此时原单可能正在提交，只有组长知道最终结果。
            batch.done.wait()
        if task.error is not None:
            raise task.error
        return task.result

    def _lead(self, batch):
        failure = None
        try:
            with self._cv:
                self._cv.wait_for(lambda: self._queue[0] is batch)
                self._cv.wait_for(lambda: batch.sealed or self._queue[-1] is not batch,
                                  timeout=batch.deadline - monotonic())
                batch.sealed = True
            with batch.lock:
                c = batch.db()
                try:
                    self._transaction(c, batch)
                finally:
                    c.close()
        except BaseException as exc:
            failure = exc
        finally:
            # 包括获取锁、建连、保存点、落盘与清理异常，任何出口都要唤醒同组和下一组。
            with self._cv:
                self._queue.remove(batch)
                stats = self._stats
                count = len(batch.jobs)
                stats['pending'] -= count
                stats['largest_batch'] = max(stats['largest_batch'], count)
                if batch.committed:
                    # 落盘已确认，后续清理异常不能把成功单据报成失败，诱发重复入账。
                    stats['commits_total'] += 1
                    stats['cleanup_errors_total'] += int(failure is not None)
                else:
                    stats['batch_failures_total'] += 1
                    if failure is None:  # 自定义锁若吞掉事务异常，同样不能报告成功。
                        failure = RuntimeError('购销单事务未确认提交，请先核对单据')
                    for task in batch.jobs:
                        if task.error is None:
                            task.error = failure
                success = sum(task.error is None for task in batch.jobs)
                stats['mixed_batches_total'] += int(batch.committed and 0 < success < count)
                stats['committed_total'] += success
                stats['failed_total'] += count - success
                batch.done.set()
                self._cv.notify_all()

    @staticmethod
    def _transaction(c, batch):
        if getattr(c, '_is_pg', False):
            raise ValueError('购销合批只适用于 SQLite')
        try:
            c.execute('BEGIN IMMEDIATE')
            for task in batch.jobs:
                c.execute('SAVEPOINT jxc_bill')
                try:
                    # 借用组长线程，保留每单独立的登录用户和请求上下文。
                    task.result = task.context.run(task.run, c)
                except Exception as exc:
                    task.error = exc
                    if isinstance(exc, (OSError, sqlite3.Error)) and not isinstance(exc, sqlite3.IntegrityError):
                        raise
                    c.execute('ROLLBACK TO jxc_bill')
                c.execute('RELEASE jxc_bill')
            c.commit()
            batch.committed = True
        except BaseException:
            c.rollback()
            raise
