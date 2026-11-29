# -*- coding: utf-8 -*-
"""把 pack 里的口径投影回 v1 文件，保证「口径只有一个真源」。

背景：`semantic/glossary.json`（v1，17 条）是 agent_v3 的默认口径库，
`pack/olist/glossary.json`（v2）是 pack 的资产。两份手写迟早漂——实际已经漂过：
delay_rate 的 v1 写「分母 96,470」，包里已改成「有签收时间的 96,476」。

现在约定：**口径只改 pack/<域>/glossary.json**，然后：

    python scripts/sync_glossary.py            # 重新生成 v1 + lean/common
    python scripts/sync_glossary.py --check    # 只校验（测试/CI 用），不一致退出 1

生成物（不要手改）：
    semantic/glossary.json         v1 六字段全量
    semantic/glossary_lean.json    source ∈ {common, dev}
    semantic/glossary_common.json  source == common
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic import make_lean  # noqa: E402
from semantic.pack import load_pack, to_v1  # noqa: E402

SEM = ROOT / "semantic"


def render(pack_dir: Path) -> dict[str, str]:
    """返回 {相对路径: 期望文件内容}，内容固定 LF + 2 空格缩进。"""
    pack = load_pack(pack_dir)
    if not pack.ok:
        raise SystemExit(f"包自检不过，拒绝同步：{pack.issues}")
    items = to_v1(pack.glossary)

    out: dict[str, str] = {}

    def dump(obj) -> str:
        return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"

    out["semantic/glossary.json"] = dump_v1(items)
    for name, keep in make_lean.VARIANTS:
        out[f"semantic/{name}"] = dump([x for x in items if x["source"] in keep])
    return out


def dump_v1(items: list[dict]) -> str:
    """v1 沿用手写时的格式：aliases 单行。这样改一条口径只 diff 那一条。"""
    out = ["["]
    for i, x in enumerate(items):
        comma = "," if i < len(items) - 1 else ""
        q = lambda v: json.dumps(v, ensure_ascii=False)  # noqa: E731
        out += [
            "  {",
            f'    "id": {q(x["id"])},',
            f'    "metric": {q(x["metric"])},',
            f'    "rule": {q(x["rule"])},',
            f'    "pitfall": {q(x["pitfall"])},',
            f'    "aliases": {q(x["aliases"])},',
            f'    "source": {q(x["source"])}',
            "  }" + comma,
        ]
    out.append("]")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default=str(ROOT / "pack" / "olist"))
    ap.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = ap.parse_args()

    want = render(Path(args.pack))
    diff = []
    for rel, text in want.items():
        p = ROOT / rel
        cur = p.read_bytes().decode("utf-8") if p.exists() else None
        if cur == text:
            continue
        if cur is None:
            diff.append(f"{rel}: 缺文件")
            continue
        a = json.loads(cur)
        b = json.loads(text)
        bad = [x["id"] for x, y in zip(a, b) if x != y] if len(a) == len(b) else []
        diff.append(f"{rel}: {len(bad)} 条不一致 {bad[:5]}" if bad else f"{rel}: 文件内容有差异")

    if args.check:
        for d in diff:
            print(f"[DRIFT] {d}")
        print("口径已单源" if not diff else f"口径漂了 {len(diff)} 个文件：跑 python scripts/sync_glossary.py")
        return 0 if not diff else 1

    for rel, text in want.items():
        (ROOT / rel).write_bytes(text.encode("utf-8"))
        print(f"写入 {rel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
