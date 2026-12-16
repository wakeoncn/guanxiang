"""业务记忆的中文业务异常（路由层映射为 HTTP 状态码）。"""

from __future__ import annotations


class MemoryError(Exception):
    status = 400
    default_message = "业务记忆操作失败"

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail or self.default_message
        super().__init__(self.detail)


class MemoryValidationError(MemoryError):
    status = 422
    default_message = "业务记忆内容不合法"


class MemoryNotFound(MemoryError):
    status = 404
    default_message = "业务记忆不存在"


class MemoryConflict(MemoryError):
    status = 409
    default_message = "业务记忆状态冲突"


class MemoryDisabled(MemoryError):
    status = 503
    default_message = "业务记忆功能未启用"
