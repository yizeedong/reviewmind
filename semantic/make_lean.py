# -*- coding: utf-8 -*-
"""
semantic/make_lean.py —— 生成"无泄漏"知识库

背景：glossary.json 里有些口径是从验收集（test）的失败里总结出来的。
用它们去验收就等于开卷考试。这个脚本按 source 生成两份派生文件：

  glossary_lean.json    剔除 source == "test"（保留 common + dev），11 条
  glossary_common.json  只保留 source == "common"（纯领域常识），7 条

用法（在任意目录都行，用绝对路径）：
    python semantic/make_lean.py
"""

import json
import os
import sys
from pathlib import Path

VALID = {"common", "dev", "test"}

# (输出文件名, 保留的 source 集合)
VARIANTS = [
    ("glossary_lean.json", {"common", "dev"}),
    ("glossary_common.json", {"common"}),
]


def dump(items, dst: Path) -> None:
    # 固定用 \n 写，避免 Windows 下被转成 CRLF 导致整个文件都算改动
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(items, ensure_ascii=False, indent=2) + "\n")


def main() -> int:
    os.system("chcp 65001 > nul")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    here = Path(__file__).resolve().parent
    src = here / "glossary.json"

    items = json.loads(src.read_text(encoding="utf-8"))

    # 1. 先校验：每条都必须有合法的 source
    bad = [x.get("id", "?") for x in items if x.get("source") not in VALID]
    if bad:
        print(f"[FAIL] 这些条目的 source 缺失或不是 {sorted(VALID)}：{bad}")
        return 1

    # 2. 统计
    counts = {k: sum(1 for x in items if x["source"] == k) for k in ("common", "dev", "test")}
    print(f"全量        {len(items):2d} 条  (common {counts['common']} / dev {counts['dev']} / test {counts['test']})")

    # 3. 按来源写派生文件
    for name, keep in VARIANTS:
        kept = [x for x in items if x["source"] in keep]
        dump(kept, here / name)
        dropped = [x["id"] for x in items if x["source"] not in keep]
        print(f"{name:<20s} {len(kept):2d} 条  (剔除 {len(dropped)}: {', '.join(dropped)})")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
