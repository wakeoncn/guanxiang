"""数据库驱动适配层。

每个驱动模块只负责「怎么连、怎么查元数据」，SQL 方言与上传差异分别在
`app.datasource.dialect` 与 `app.upload.dialects` 收口。
"""

from app.datasource.drivers.base import (
    DEFAULT_DRIVER,
    DRIVER_SPECS,
    DriverSpec,
    ParamSpec,
    UnsupportedDriverError,
    default_port,
    driver_of,
    get_spec,
    normalize_driver,
    normalize_params,
    quote_identifier,
    supported_drivers,
)

__all__ = [
    "DEFAULT_DRIVER",
    "DRIVER_SPECS",
    "DriverSpec",
    "ParamSpec",
    "UnsupportedDriverError",
    "default_port",
    "driver_of",
    "get_spec",
    "normalize_driver",
    "normalize_params",
    "quote_identifier",
    "supported_drivers",
]
