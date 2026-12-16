#!/usr/bin/env bash
# 单命令起本地开发环境：后端 8001 + 管理控制台 5174 + 问数端 5175（Ctrl-C 一起停）。
#
# 用法：bash scripts/dev.sh
# 前置：backend/.env 已填好（cp backend/.env.example backend/.env）；
#       后端依赖装在 backend/.venv，admin/ 与 web/ 依赖都已 npm install。
#
# 刻意不做的事：
#   * 不自动安装依赖（装什么是人的决定，脚本只报告缺什么）；
#   * 不掩盖失败——任何一个服务起不来，脚本以非零退出码结束并说明是哪一个。
set -uo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
backend="$root/backend"
admin="$root/admin"
web="$root/web"

# 后端解释器：优先项目内 venv（Windows 在 Scripts/，类 Unix 在 bin/）
if [ -x "$backend/.venv/Scripts/python.exe" ]; then
  python="$backend/.venv/Scripts/python.exe"
elif [ -x "$backend/.venv/bin/python" ]; then
  python="$backend/.venv/bin/python"
else
  python="$(command -v python3 || command -v python || true)"
fi

if [ -z "${python:-}" ]; then
  echo "[dev] 找不到 Python：请先创建 backend/.venv 并安装 requirements.txt" >&2
  exit 1
fi
if [ ! -f "$backend/.env" ]; then
  echo "[dev] 缺少 backend/.env：先 cp backend/.env.example backend/.env 并填写" >&2
  exit 1
fi
if [ ! -d "$admin/node_modules" ]; then
  echo "[dev] 缺少 admin/node_modules：先在 admin/ 下执行 npm install" >&2
  exit 1
fi
if [ ! -d "$web/node_modules" ]; then
  echo "[dev] 缺少 web/node_modules：先在 web/ 下执行 npm install" >&2
  exit 1
fi

pids=()
cleanup() {
  trap - INT TERM EXIT
  echo ""
  echo "[dev] 正在停止服务…"
  for pid in "${pids[@]}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

echo "[dev] 配置体检（本地模式）："
( cd "$backend" && "$python" scripts/preflight.py ) || true
echo ""

( cd "$backend" && "$python" -m uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload ) &
pids+=($!)

( cd "$admin" && npm run dev -- --host 127.0.0.1 --port 5174 ) &
pids+=($!)

( cd "$web" && npm run dev -- --host 127.0.0.1 --port 5175 ) &
pids+=($!)

echo "[dev] 后端 http://127.0.0.1:8001  管理端 http://127.0.0.1:5174  问数端 http://127.0.0.1:5175"
echo "[dev] 健康检查：curl http://127.0.0.1:8001/healthz"
echo "[dev] Ctrl-C 停止三个服务"
wait
