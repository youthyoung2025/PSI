# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
"""PSI 2.8.0-local. Acquire capacity before occupying a thread or database connection."""
import asyncio
from contextlib import AsyncExitStack
import os
from time import monotonic

from starlette.responses import JSONResponse
from capacity import detect, pool_limits, plan


class Admission:
    def __init__(self, app, postgres=False, state=None, bill_slots=0):
        self.app = app
        self.postgres = postgres
        self.pool_min, self.pool_max = pool_limits(os.environ) if postgres else (0, 0)
        self.hardware = detect()
        self.plan = plan(os.environ, self.hardware)
        setting = os.getenv('JXC_ACTIVE_REQUESTS', 'auto').strip().lower()
        automatic = setting in ('', 'auto')
        self.limit = (6 if postgres else self.plan.ordinary) if automatic else max(1, int(setting))
        if postgres:
            self.limit = min(self.limit, max(1, (self.pool_max - 2) // 2))
        self.queue = max(1, int(os.getenv('JXC_WAITING_REQUESTS', '384')))
        self.timeout = max(1, int(os.getenv('JXC_QUEUE_SECONDS', '30')))
        auto_logins = 2 if postgres else self.plan.logins
        self.login_limit = min(self.limit, max(1, min(4, int(os.getenv('JXC_LOGIN_PARALLEL', str(auto_logins))))))
        self.write_limit = min(self.limit, 3 if postgres else 1)
        self.pending = self.running = self.peak_running = self.peak_waiting = 0
        self.rejected = self.timed_out = self.started = 0
        self.wait_seconds = 0.0
        # Reserve capacity for reads and ordinary writes during a burst of sales.
        self.bill_limit = max(0, min(16, bill_slots)) if not postgres else 0
        self.ordinary_limit = self.limit
        if self.bill_limit and automatic:
            self.limit += self.bill_limit
        self.bill_limit = min(self.bill_limit, max(0, self.limit - 1))
        self.bills = asyncio.Semaphore(self.bill_limit) if self.bill_limit else None
        self.ordinary = asyncio.Semaphore(self.ordinary_limit) if self.bills else None
        self.active = asyncio.Semaphore(self.limit)
        self.login = asyncio.Semaphore(self.login_limit)
        self.write = asyncio.Semaphore(self.write_limit)
        self.large_limit = 1 if postgres else min(self.plan.large, max(1, self.ordinary_limit - 1))
        self.large = asyncio.Semaphore(self.large_limit)
        self.maintenance = asyncio.Semaphore(1)
        if state is not None:
            state.gate = self

    def capacity(self):
        return dict(cpus=self.hardware.cpus, memory_mib=self.hardware.memory_mib,
                    profile=self.plan.profile, large_limit=self.large_limit,
                    ordinary_limit=self.ordinary_limit, bill_limit=self.bill_limit,
                    login_limit=self.login_limit, workers=int(os.getenv('WORKERS', '1'))
                    if self.postgres and os.getenv('WORKERS', '').isdigit() else 1)

    def snapshot(self):
        # 进程内计数。无账号、连接地址和业务参数。
        return dict(active_limit=self.limit, ordinary_limit=self.ordinary_limit, large_limit=self.large_limit, bill_limit=self.bill_limit, write_limit=self.write_limit, login_limit=self.login_limit,
                    pg_pool_min=self.pool_min, pg_pool_max=self.pool_max, active=self.running,
                    waiting=max(0, self.pending - self.running), peak_active=self.peak_running,
                    peak_waiting=self.peak_waiting, queue_full_total=self.rejected,
                    queue_timeout_total=self.timed_out, started_total=self.started,
                    wait_seconds_total=round(self.wait_seconds, 6))

    def _lane(self, path, method):
        if self.bills and method == 'POST' and path in ('/api/sale', '/api/purchase'):
            return self.bills
        if path == '/api/login':
            return self.login
        if path.startswith(('/api/import', '/api/backup')):
            return self.maintenance
        if path.startswith(('/api/export/', '/api/jobs/export', '/api/report2/')):
            return self.large
        if method not in ('GET', 'HEAD', 'OPTIONS'):
            return self.write
        return None

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        if (scope['type'] != 'http' or not path.startswith('/api/') or
                path in ('/api/health', '/api/metrics', '/api/version')):
            return await self.app(scope, receive, send)
        if self.pending >= self.queue + self.limit:
            self.rejected += 1
            return await self.busy(scope, receive, send)
        queued_at = monotonic()
        self.pending += 1
        try:
            async with AsyncExitStack() as stack:
                # 先等待具体资源，避免大批写入阻塞普通读取。
                try:
                    async with asyncio.timeout(self.timeout):
                        lane = self._lane(path, scope['method'])
                        if self.active.locked() or (lane is not None and lane.locked()):
                            self.peak_waiting = max(self.peak_waiting, self.pending - self.running)
                        if lane is not None:
                            await stack.enter_async_context(lane)
                        if lane is self.maintenance:
                            await stack.enter_async_context(self.large)
                        if self.ordinary and lane is not self.bills:
                            await stack.enter_async_context(self.ordinary)
                        await stack.enter_async_context(self.active)
                except TimeoutError:
                    self.timed_out += 1
                    return await self.busy(scope, receive, send)
                # 已交给应用的写入不能因排队超时而被取消或自动重放。
                self.wait_seconds += monotonic() - queued_at
                self.started += 1
                self.running += 1
                self.peak_running = max(self.peak_running, self.running)
                try:
                    await self.app(scope, receive, send)
                finally:
                    self.running -= 1
        finally:
            self.pending -= 1

    @staticmethod
    async def busy(scope, receive, send):
        response = JSONResponse({'detail':'服务器繁忙，本次请求尚未执行，请稍后重试'}, status_code=503,
                                headers={'Retry-After':'3','Cache-Control':'no-store'})
        await response(scope, receive, send)
