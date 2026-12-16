#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""签发「数据库分析技能」用的分析接口 API Key。

明文密钥只在签发响应里返回一次（库里只存 SHA-256 摘要，之后不可再取），
所以本脚本默认把它**直接写进 config.yaml**，不回显到屏幕 —— 避免密钥进入
shell 滚动记录、shell 历史或 AI 对话记录。

用法：
  # 写进当前目录的 config.yaml（不存在则从技能包示例复制一份）
  python scripts/issue_api_key.py --user-id 2 --name "AI助手-测试专员"

  # 指定配置文件位置
  python scripts/issue_api_key.py --user-id 2 --name "..." --config D:/work/config.yaml

  # 想亲眼看一次密钥（会打印到 shell；别复制到聊天窗口）
  python scripts/issue_api_key.py --user-id 2 --name "..." --show

绑定的 user_id 决定这把密钥的数据权限（域权限 + 行级权限都继承该用户）：
  id=1  本地管理员
  id=2  测试专员（有测试域权限）

前置条件：
  * 后端在跑；
  * 有一个能登录的管理员账号（本脚本用 POST /api/auth/login 换 JWT）。
    口令从环境变量 GUANXIANG_ADMIN_PASSWORD 读，不落 shell 历史；
  * 生产环境同样的接口，也可以直接用管理员登录后的控制台「API 密钥」页签发。
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

# 技能包内的配置示例：config.yaml 不存在时照抄它
SKILL_EXAMPLE = (
    Path(__file__).resolve().parent.parent.parent
    / "skills"
    / "db-analysis"
    / "config.example.yaml"
)

FALLBACK_CONFIG = 'base_url: http://127.0.0.1:8001\napi_key: ""\ntimeout_seconds: 90\n'

# 管理员口令的环境变量名（口令不进命令行，避免留在 shell 历史里）
PASSWORD_ENV = "GUANXIANG_ADMIN_PASSWORD"


def _fail(message: str) -> None:
    print(f"错误：{message}", file=sys.stderr)
    raise SystemExit(1)


def _request(url: str, *, payload: dict | None = None, token: str | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    if data:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _read_error(err: urllib.error.HTTPError) -> str:
    try:
        body = err.read().decode("utf-8", errors="replace")
        return json.loads(body).get("detail") or body[:200]
    except Exception:  # noqa: BLE001
        return "服务未返回错误详情"


def _mask(key: str) -> str:
    return f"{key[:4]}…（共 {len(key)} 字符，已隐藏）" if key else "(空)"


def write_key(path: Path, key: str) -> bool:
    """把密钥写进 config.yaml 的 api_key 字段。返回 True 表示命中了已有字段。"""
    if path.exists():
        text = path.read_text(encoding="utf-8")
    elif SKILL_EXAMPLE.exists():
        text = SKILL_EXAMPLE.read_text(encoding="utf-8")
    else:
        text = FALLBACK_CONFIG

    # token_urlsafe 只含 [A-Za-z0-9_-]，双引号包裹即可，无需转义
    new_text, count = re.subn(
        r"(?m)^(\s*api_key\s*:).*$", lambda m: f'{m.group(1)} "{key}"', text
    )
    if count == 0:  # 原文件没有 api_key 行，补一行
        if not new_text.endswith("\n"):
            new_text += "\n"
        new_text += f'api_key: "{key}"\n'

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_text, encoding="utf-8")
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return count > 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="issue_api_key.py", description="签发分析接口 API Key（默认直接写入 config.yaml）"
    )
    parser.add_argument("--user-id", type=int, required=True, help="密钥绑定的业务用户 id")
    parser.add_argument("--name", required=True, help='用途说明，如 "AI助手-测试专员"')
    parser.add_argument(
        "--base-url", default="http://127.0.0.1:8001", help="后端地址（默认本地 8001）"
    )
    parser.add_argument("--admin-user", default="admin", help="登录用的管理员用户名")
    parser.add_argument(
        "--password-env",
        default=PASSWORD_ENV,
        help=f"从该环境变量读管理员口令（默认 {PASSWORD_ENV}；未设置则交互输入）",
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="要写入的 config.yaml 路径（默认当前目录）",
    )
    parser.add_argument(
        "--show", action="store_true", help="额外把明文密钥打印到 shell（默认不显示）"
    )
    args = parser.parse_args(argv)

    base = args.base_url.rstrip("/")

    # 1) 用户名 + 口令换管理员 JWT
    password = os.getenv(args.password_env, "")
    if not password:
        if not sys.stdin.isatty():
            _fail(f"未设置环境变量 {args.password_env}，且当前不是交互 shell，无法输入口令")
        password = getpass.getpass(f"{args.admin_user} 的口令：")
    try:
        login = _request(
            f"{base}/api/auth/login",
            payload={"username": args.admin_user, "password": password},
        )
    except urllib.error.HTTPError as err:
        _fail(f"登录失败（HTTP {err.code}）：{_read_error(err)}")
    except urllib.error.URLError as err:
        _fail(f"连不上后端 {base}：{getattr(err, 'reason', err)}")

    token = login.get("token")
    if not token:
        _fail("登录未返回 token，请检查后端配置")

    # 2) 签发密钥
    try:
        result = _request(
            f"{base}/api/admin/api-keys",
            payload={"user_id": args.user_id, "name": args.name},
            token=token,
        )
    except urllib.error.HTTPError as err:
        _fail(f"签发失败（HTTP {err.code}）：{_read_error(err)}")
    except urllib.error.URLError as err:
        _fail(f"连不上后端 {base}：{getattr(err, 'reason', err)}")

    key = result.get("api_key")
    if not key:
        _fail("响应里没有 api_key，签发未成功")

    # 3) 默认直接写进 config.yaml，不回显明文
    path = Path(args.config).expanduser()
    hit = write_key(path, key)

    print(
        json.dumps(
            {
                "id": result.get("id"),
                "user_id": result.get("user_id"),
                "name": result.get("name"),
                "api_key": _mask(key),
                "written_to": str(path),
                "updated_existing_field": hit,
                "next_step": [
                    f"已把密钥写入 {path}（未回显明文）",
                    "运行：python <技能目录>/scripts/dq.py check 验证",
                ],
                "warning": "明文仅此一次返回，已写入文件；如丢失请吊销后重新签发。",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if args.show:
        print(f"\n明文密钥（仅本次显示，勿粘贴到聊天窗口）：{key}")


if __name__ == "__main__":
    main()
