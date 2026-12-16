"""发布前配置体检（G5）：`python scripts/preflight.py --production`

对着当前进程的环境变量（含 backend/.env）逐项检查，退出码：
  0 —— 没有阻断项（可能有警告，警告不拦发布）；
  1 —— 有阻断项，别上线。

屏幕上只出现「配了没有」，永远不会打印配置值本身。
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.preflight import run_checks, summarize  # noqa: E402

_MARKS = {"pass": "[通过]", "warn": "[警告]", "block": "[阻断]"}
_CONCLUSIONS = {"ok": "通过", "warn": "有警告", "block": "不可上线"}


def _load_env(environ: Mapping[str, str] | None) -> dict[str, str]:
    """读取配置：脚本自己跑时补上 .env（与后端启动一致）；显式传入环境时只用它。

    「显式传入就只用它」是刻意的：调用方给的是一份完整的环境快照，
    再混进本机 .env 会让结论既不可复现，也容易把真机配置带进测试输出。
    """
    if environ is not None:
        return dict(environ)

    from dotenv import dotenv_values

    env_file = Path(__file__).resolve().parents[1] / ".env"
    env: dict[str, str] = {}
    if env_file.exists():
        env.update({key: value or "" for key, value in dotenv_values(env_file).items()})
    env.update(os.environ)
    return env


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    production: bool | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="观象问数 · 发布前配置体检")
    parser.add_argument(
        "--production", action="store_true",
        help="按生产标准检查（缺少会话密钥、生产 Web 地址不安全等直接判为阻断）",
    )
    args = parser.parse_args(argv)
    mode_production = args.production if production is None else production

    source = _load_env(env)
    checks = run_checks(source, production=mode_production)
    summary = summarize(checks)

    scope = "生产" if mode_production else "本地开发"
    print(f"观象问数 · 配置体检（{scope}模式）")
    print("-" * 64)
    for check in checks:
        print(f"{_MARKS[check.status]} {check.label}：{check.detail}")
        if check.status != "pass":
            print(f"       → {check.hint}")
    print("-" * 64)
    print(
        f"结论：{_CONCLUSIONS[summary['status']]}（阻断 {summary['blocks']} 项，"
        f"警告 {summary['warns']} 项，共 {summary['total']} 项）"
    )
    return 1 if summary["blocks"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
