"""把部署里既有的大模型环境变量登记成「启用中的大模型」（存量部署迁移入口）。

背景：早期版本的大模型完全由环境变量决定（有 `ANTHROPIC_*` 就走 Anthropic，
否则走 OpenAI 兼容端点），管理端看不到、也换不了。从
`20261117_create_llm_config.sql` 起，运行时**只认 `sys_llm_config` 里
`is_default = 1` 的那一行**。

本脚本把这最后一步做掉：按当前 `.env` 里已经在用的那套配置建一条登记行，
并把 `secret_ref` 指回既有的密钥变量（不为登记去改一台正在跑的机器的 .env）。

**不打印任何密钥**：只打印提供方、地址（去掉查询串的展示形态）、模型名、
密钥变量是否已配置。

用法（在 backend 目录下）：
  python scripts/register_llm_config.py --dry-run
  python scripts/register_llm_config.py
  python scripts/register_llm_config.py --code MAIN --name "主模型"
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import llm_config  # noqa: E402
from app.db import connect_sys  # noqa: E402

DEFAULT_CODE = "MAIN"
DEFAULT_NAME = "默认大模型"


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


def detect(*, secret_ref: str | None = None) -> dict:
    """按环境变量推断当前在用的那一套（只推断，不调用接口）。"""
    if _env("ANTHROPIC_API_KEY") or _env("ANTHROPIC_AUTH_TOKEN"):
        return {
            "provider": "anthropic",
            "base_url": _env("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
            "model": _env("LLM_MODEL") or _env("ANTHROPIC_MODEL", "claude-sonnet-5"),
            "secret_ref": secret_ref
            or ("ANTHROPIC_API_KEY"
                if _env("ANTHROPIC_API_KEY") else "ANTHROPIC_AUTH_TOKEN"),
        }
    return {
        "provider": "openai",
        "base_url": _env("LLM_BASE_URL", "https://api.deepseek.com"),
        "model": _env("LLM_MODEL", "deepseek-chat"),
        "secret_ref": secret_ref or "LLM_API_KEY",
    }


def _existing(conn, code: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute("SELECT id, code FROM sys_llm_config WHERE code = %s", (code,))
        row = cur.fetchone()
    return dict(row) if row else None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="把现有大模型环境变量登记为启用中的配置")
    parser.add_argument("--code", default=DEFAULT_CODE, help="编码（大写字母/数字/下划线）")
    parser.add_argument("--name", default=DEFAULT_NAME, help="显示名")
    parser.add_argument("--provider", choices=sorted(llm_config.PROVIDERS), default=None,
                        help="提供方（默认按环境变量推断）")
    parser.add_argument("--base-url", default=None, help="接口地址（默认按环境变量推断）")
    parser.add_argument("--model", default=None, help="模型名（默认按环境变量推断）")
    parser.add_argument("--secret-ref", default=None,
                        help="密钥所在的环境变量名（默认按环境变量推断，如 LLM_API_KEY）")
    parser.add_argument("--dry-run", action="store_true", help="只报告将要做什么")
    args = parser.parse_args(argv)

    code = llm_config.normalize_code(args.code)
    detected = detect(secret_ref=args.secret_ref)
    provider = args.provider or detected["provider"]
    base_url = args.base_url or detected["base_url"]
    model = args.model or detected["model"]
    secret_ref = detected["secret_ref"]
    secret_ok = bool(os.getenv(secret_ref, ""))

    print(f"将登记：code={code}  名称={args.name}")
    print(f"提供方={provider}  模型={model}")
    print(f"接口地址={base_url}")
    print(f"密钥环境变量 {secret_ref}：" + ("已配置" if secret_ok else "未配置（登记后 AI 仍不可用，先配上）"))

    if args.dry_run:
        print("（--dry-run：未写入数据库）")
        return 0

    conn = connect_sys()
    try:
        row = _existing(conn, code)
        if row is None:
            item = llm_config.create_config(
                conn,
                code=code,
                name=args.name,
                provider=provider,
                base_url=base_url,
                model=model,
                secret_ref=secret_ref,
            )
            print(f"[OK] 已登记大模型配置 id={item['id']}")
        else:
            item = row
            print(f"[..] 配置 {code} 已存在（id={item['id']}），沿用登记行（未改地址/模型）")

        llm_config.activate(conn, item["id"])
        print(f"[OK] 已启用：{code}（全局只会有一个启用项）")
        print("  可在「安全与审计 → 大模型」里修改或切换。")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
