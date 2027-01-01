"""仅用于已鉴权、与用户身份无关的本机 GET 结果。键只能包含公开路径及规范化查询参数。"""
from collections import OrderedDict
from concurrent.futures import Future
from threading import Lock

import dbcompat


class SnapshotCache:
    MAX_BYTES = 4 * 1024 * 1024
    MAX_ENTRIES = 32
    MAX_ITEM = 1024 * 1024

    def __init__(self, revision=dbcompat.local_revision):
        self._revision = revision
        self._lock = Lock()
        self._items = OrderedDict()
        self._building = {}
        self._size = 0
        self._current = None
        self._stats = dict(hits_total=0, misses_total=0, joined_total=0, bypass_total=0,
                           evictions_total=0, changed_total=0, failures_total=0)

    def snapshot(self):
        with self._lock:
            return dict(self._stats, entries=len(self._items), bytes=self._size, building=len(self._building))

    def get(self, key, build, *, required_revision=None):
        while True:
            before = self._revision()
            # 调用方已开只读事务。若期间发生提交，不能读取新缓存，也不能把旧结果存入新版本。
            if required_revision is not None and before != required_revision:
                with self._lock:
                    self._stats['bypass_total'] += 1
                return build()
            # data_version 只在同一条观察连接上可比较，键必须保留连接标识和版本。
            token = (before, key)
            with self._lock:
                if before != self._current:
                    self._items.clear()
                    self._size = 0
                    self._current = before
                if before is None:
                    self._stats['bypass_total'] += 1
                    break
                if token in self._items:
                    self._stats['hits_total'] += 1
                    self._items.move_to_end(token)
                    return self._items[token]
                future = self._building.get(token)
                if future is None:
                    self._stats['misses_total'] += 1
                    self._building[token] = future = Future()
                    break
                self._stats['joined_total'] += 1
            # 不持锁等待。发生写入或换库时，等待者按当前版本重新取值。
            value = future.result()
            if value is not None and self._revision() == before:
                return value
        if before is None:
            return build()
        try:
            value = build()
            if type(value) is not bytes:
                raise TypeError('快照只支持 bytes')
            stable = self._revision() == before
            with self._lock:
                stable = stable and self._current == before
                if not stable:
                    self._stats['changed_total'] += 1
                elif len(value) > self.MAX_ITEM:
                    self._stats['bypass_total'] += 1
                else:
                    while len(self._items) >= self.MAX_ENTRIES or self._size + len(value) > self.MAX_BYTES:
                        self._size -= len(self._items.popitem(last=False)[1])
                        self._stats['evictions_total'] += 1
                    self._items[token] = value
                    self._size += len(value)
            future.set_result(value if stable else None)
            return value
        except BaseException as exc:
            with self._lock:
                self._stats['failures_total'] += 1
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                del self._building[token]
