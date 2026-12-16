"""重建组织树闭包（sys_org_closure）。

组织节点新增、移动或停用后运行一次；幂等。发现环会中止，不写半套数据。

用法（在 backend 目录下）：
    python scripts/rebuild_org_closure.py
    python scripts/rebuild_org_closure.py --dry-run
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import connect_sys  # noqa: E402
from app.permission import tree  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="重建组织树闭包")
    parser.add_argument("--dry-run", action="store_true", help="只校验，不写库")
    args = parser.parse_args()

    conn = connect_sys()
    try:
        if args.dry_run:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM sys_org_node WHERE status = 1")
                row = cur.fetchone()
            count = int((row or {}).get("n") or 0)
            print(f"[dry-run] 将按 {count} 个启用节点重建闭包（未写入）")
            return 0
        written = tree.rebuild_closure(conn)
        conn.commit()
        print(f"闭包已重建：{written} 条（含自身 depth=0）")
        return 0
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print(f"重建失败（已回滚）：{exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
