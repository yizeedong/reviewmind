# -*- coding: utf-8 -*-
"""
semantic/make_lean.py —— 生成"无泄漏"知识库

背景：glossary.json 里有些口径是从验收集（test）的失败里总结出来的。
用它们去验收就等于开卷考试。这个脚本把 source == "test" 的条目剔除，
生成 glossary_lean.json，用来跑第二组成绩单（v3-lean）。

用法（在任意目录都行，用绝对路径）：
    & "C:\\Users\\董一泽\\Desktop\\sqlaudit\\.venv\\Scripts\\python.exe" "C:\\Users\\董一泽\\Desktop\\reviewmind\\semantic\\make_lean.py"
"""

import json
import os
import sys
from pathlib import Path

VALID = {"common", "dev", "test"}


def main() -> int:
    os.system("chcp 65001 > nul")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    here = Path(__file__).resolve().parent
    src = here / "glossary.json"
    dst = here / "glossary_lean.json"

    items = json.loads(src.read_text(encoding="utf-8"))

    # 1. 先校验：每条都必须有合法的 source
    bad = [x.get("id", "?") for x in items if x.get("source") not in VALID]
    if bad:
        print(f"[FAIL] 这些条目的 source 缺失或不是 {sorted(VALID)}：{bad}")
        return 1

    # 2. 统计
    counts = {k: sum(1 for x in items if x["source"] == k) for k in ("common", "dev", "test")}

    # 3. 剔除 test，写出 lean 版
    lean = [x for x in items if x["source"] != "test"]
    dst.write_text(json.dumps(lean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 4. 报告
    print(f"全量        {len(items):2d} 条  (common {counts['common']} / dev {counts['dev']} / test {counts['test']})")
    print(f"剔除 test 后 {len(lean):2d} 条  -> {dst.name}")
    print(f"被剔除的：{', '.join(x['id'] for x in items if x['source'] == 'test')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
