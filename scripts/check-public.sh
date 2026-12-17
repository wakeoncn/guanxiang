#!/usr/bin/env sh
# 公开仓库发布前检查：禁止目录、禁止文件、客户/密钥/内网模式。
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

fail=0

for dir in landing seo docs-site docs/private; do
  if [ -e "$dir" ]; then
    echo "禁止目录：$dir"
    fail=1
  fi
done

for file in backend/demo/demo-databases.zip backend/dev/guanxiang_sys.sqlite; do
  if [ -e "$file" ]; then
    echo "禁止文件：$file"
    fail=1
  fi
done

PATTERN='guanxiangwenshu|D:\\code\\guanxiang[^o]|/d/code/guanxiang[^o]|192\.168\.|10\.[0-9]+\.[0-9]+\.[0-9]+|172\.(1[6-9]|2[0-9]|3[0-1])\.|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-|-----BEGIN .*PRIVATE KEY-----'

if grep -RInE "$PATTERN" . \
  --exclude-dir=.git \
  --exclude-dir=node_modules \
  --exclude-dir=assets \
  --exclude='package-lock.json' \
  --exclude='LICENSE' \
  --exclude='NOTICE' \
  --exclude='check-public.sh' \
  --exclude='PUBLIC_MANIFEST.md'; then
  echo "发现禁止内容，请先清理。"
  fail=1
fi

if [ "$fail" -ne 0 ]; then
  exit 1
fi

echo "public check ok"
