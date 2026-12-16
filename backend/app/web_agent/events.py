"""进程内事件总线：后台分析线程 → SSE 订阅者。

单进程部署（`BackgroundTasks`）下的最小实现：按 ask_id 分组的订阅队列。
不保留回放缓冲——新订阅者先拿数据库快照，再接收之后发生的事件；
发布方不等消费者，队列满也不会阻塞分析线程。
"""

from __future__ import annotations

import queue
import threading
from contextlib import contextmanager
from typing import Iterator

# 单个订阅者的缓冲上限：前端断线后不会无限堆积
_QUEUE_SIZE = 256


class EventBroker:
    def __init__(self) -> None:
        self._subscribers: dict[int, set[queue.Queue]] = {}
        self._lock = threading.Lock()

    def publish(self, ask_id: int, event: dict) -> int:
        """向该 ask 的所有订阅者投递；返回投递成功的订阅者数量。"""
        with self._lock:
            inboxes = list(self._subscribers.get(int(ask_id), ()))
        delivered = 0
        for inbox in inboxes:
            try:
                inbox.put_nowait(event)
                delivered += 1
            except queue.Full:  # 慢消费者：丢掉旧事件也不阻塞分析
                continue
        return delivered

    def open_subscription(self, ask_id: int) -> queue.Queue:
        """先订阅再读快照，避免两者之间的状态更新丢失。"""
        inbox: queue.Queue = queue.Queue(maxsize=_QUEUE_SIZE)
        with self._lock:
            self._subscribers.setdefault(int(ask_id), set()).add(inbox)
        return inbox

    def close_subscription(self, ask_id: int, inbox: queue.Queue) -> None:
        key = int(ask_id)
        with self._lock:
            inboxes = self._subscribers.get(key)
            if inboxes is not None:
                inboxes.discard(inbox)
                if not inboxes:
                    self._subscribers.pop(key, None)

    @contextmanager
    def subscribe(self, ask_id: int) -> Iterator[queue.Queue]:
        inbox = self.open_subscription(ask_id)
        try:
            yield inbox
        finally:
            self.close_subscription(ask_id, inbox)

    def subscriber_count(self, ask_id: int) -> int:
        with self._lock:
            return len(self._subscribers.get(int(ask_id), ()))


broker = EventBroker()
