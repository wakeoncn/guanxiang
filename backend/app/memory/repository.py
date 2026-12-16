"""业务记忆的存储接缝。

当前实现直接读写系统库（`MEDIUMTEXT` 大字段）。未来接 Redis 时，新增一个
实现同一 `MemoryRepository` 协议的缓存层即可，业务代码不变；写入仍落 DB，
缓存只是读通道（`MEMORY_CACHE_TTL_SECONDS` 为 0 时完全不启用）。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from . import store


@runtime_checkable
class MemoryRepository(Protocol):
    """运行时读路径：注入上下文与用户端列表。"""

    def load_injection_rows(
        self, conn, *, user_id: int, domain_id: int
    ) -> tuple[list[dict], list[dict]]: ...

    def get_user_memory(self, conn, **kwargs) -> dict | None: ...

    def list_user_memories(self, conn, **kwargs) -> tuple[list[dict], int]: ...

    def list_globals(self, conn, **kwargs) -> tuple[list[dict], int]: ...


class DbMemoryRepository:
    """默认实现：全部委托给 `store`（SQL 只存在于 store）。"""

    def load_injection_rows(self, conn, *, user_id: int, domain_id: int):
        return store.load_injection_rows(
            conn, user_id=int(user_id), domain_id=int(domain_id)
        )

    def get_user_memory(self, conn, **kwargs):
        return store.get_user_memory(conn, **kwargs)

    def list_user_memories(self, conn, **kwargs):
        return store.list_user_memories(conn, **kwargs)

    def list_globals(self, conn, **kwargs):
        return store.list_globals(conn, **kwargs)


_default: MemoryRepository = DbMemoryRepository()


def get_repository() -> MemoryRepository:
    return _default


def set_repository(repository: MemoryRepository | None) -> None:
    """测试或未来缓存实现注入点。"""
    global _default
    _default = repository or DbMemoryRepository()
