"""内存级接口限流（P7）。

单进程固定窗口滑动计数，按「客户端 IP + 方法 + 路径」限流，超限返回 429。
说明：多进程 / 多实例部署需换 Redis 等共享存储；当前内网单实例够用。
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


class RateLimiter:
    """固定窗口滑动限流器（线程安全）。"""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True

    def clear(self) -> None:
        """清空计数（测试隔离用：限流器是进程级单例，用例间会互相计数）。"""
        with self._lock:
            self._hits.clear()


def rate_limit(limit: int, window_seconds: float):
    """返回一个 FastAPI 依赖：按客户端 IP 限流，超限抛 429。"""
    limiter = RateLimiter(limit, window_seconds)

    def dependency(request: Request) -> None:
        host = request.client.host if request.client else "unknown"
        key = f"{host}:{request.method}:{request.url.path}"
        if not limiter.allow(key):
            raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")

    # 暴露内部限流器：测试需要按用例清空计数（见 tests/conftest.py）
    dependency.limiter = limiter  # type: ignore[attr-defined]
    return dependency
