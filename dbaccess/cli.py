# -*- coding: utf-8 -*-
"""reviewmind-db：v4 接入层命令行。

一条命令完成「接入 → 只读探针 → 画像 → 冷启动」：

    python -m dbaccess.cli connect --url sqlite:///demo/jaffle_shop.db \
        --domain "jaffle_shop 零售订单" --sensitive customers.email,customers.phone \
        --out out/jaffle

产物：datasource.json / schema_card.json / schema_card.md /
      glossary_candidates.json / connect_report.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .coldstart import cold_start, confirm, to_glossary, to_pack_glossary
from .config import DataSource, RlsRule, dialect_of, normalize_url
from .connector import Connector
from .guard import UnsafeSql
from .profile import ProfileOptions, card_to_json, profile_database
from .prompt import render_schema_text


def _setup_console() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _parse_rls(items: list[str] | None) -> list[RlsRule]:
    rules: list[RlsRule] = []
    for raw in items or []:
        if "=" not in raw:
            raise SystemExit(f"--rls 需要 列=值 形式，收到：{raw}")
        col, val = raw.split("=", 1)
        if "|" in val:
            rules.append(RlsRule(column=col.strip(), values=[v.strip() for v in val.split("|") if v.strip()]))
        else:
            rules.append(RlsRule(column=col.strip(), value=val.strip()))
    return rules


def _build_source(args) -> DataSource:
    if getattr(args, "config", None):
        ds = DataSource.load(args.config)
        # 命令行可覆盖配置里的可选项
        if getattr(args, "domain", None):
            ds.domain = args.domain
        if getattr(args, "sensitive", None):
            ds.sensitive_columns = [x.strip() for x in args.sensitive.split(",") if x.strip()]
        if getattr(args, "sensitive_exclude", None):
            ds.sensitive_exclude = [x.strip() for x in args.sensitive_exclude.split(",") if x.strip()]
        if getattr(args, "allowlist", None):
            ds.schema_allowlist = [x.strip() for x in args.allowlist.split(",") if x.strip()]
        if getattr(args, "max_rows", None):
            ds.max_rows = args.max_rows
        if getattr(args, "timeout", None):
            ds.timeout_s = args.timeout
        if getattr(args, "rls", None):
            ds.rls = _parse_rls(args.rls)
        return ds
    if not getattr(args, "url", None):
        raise SystemExit("需要 --url 或 --config")
    return DataSource.from_inputs(
        url=args.url,
        domain=getattr(args, "domain", "") or "",
        name=getattr(args, "name", None),
        sensitive_columns=getattr(args, "sensitive", None),
        sensitive_exclude=getattr(args, "sensitive_exclude", None),
        schema_allowlist=getattr(args, "allowlist", None),
        rls=_parse_rls(getattr(args, "rls", None)),
        max_rows=args.max_rows or 10_000,
        timeout_s=args.timeout or 30.0,
    )


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_history(paths: list[str] | None) -> list[str]:
    out: list[str] = []
    for p in paths or []:
        text = Path(p).read_text(encoding="utf-8", errors="replace")
        if p.endswith(".json"):
            try:
                payload = json.loads(text)
                if isinstance(payload, list):
                    out.extend(str(x.get("sql") if isinstance(x, dict) else x) for x in payload)
                    continue
            except Exception:
                pass
        out.extend(line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("--"))
    return out


def cmd_check(args) -> int:
    ds = _build_source(args)
    started = time.perf_counter()
    with Connector(ds) as c:
        probe = c.probe()
    report = {
        "ok": probe.ok,
        "backend": probe.backend,
        "dialect": dialect_of(ds.url),
        "url": probe.details.get("url"),
        "write_blocked": probe.write_blocked,
        "message": probe.message,
        "table_count": probe.details.get("table_count"),
        "server_version": probe.server_version,
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if probe.ok else 2


def cmd_connect(args) -> int:
    started = time.perf_counter()
    ds = _build_source(args)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}

    report: dict = {
        "ok": False,
        "source": ds.to_public_dict(),
        "inputs": {
            "url": True,
            "domain": bool(ds.domain),
            "sensitive_columns": bool(ds.sensitive_columns),
            "count": 3,
        },
    }

    t = time.perf_counter()
    with Connector(ds) as c:
        probe = c.probe()
        timings["probe_ms"] = round((time.perf_counter() - t) * 1000)
        report["probe"] = {
            **probe.to_dict(),
            "dialect": c.dialect,
            "url": probe.details.get("url"),
            "table_count": probe.details.get("table_count"),
        }
        if not probe.ok:
            report["error"] = "只读探针失败，拒绝接入（fail-closed）"
            report["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
            _write_json(out_dir / "connect_report.json", report)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 2

        t = time.perf_counter()
        card = profile_database(
            c,
            ProfileOptions(
                sample=args.sample,
                row_cap=ds.profile_row_cap,
                random_sample_max_rows=ds.random_sample_max_rows,
                sensitive=ds.sensitive_columns,
                sensitive_exclude=ds.sensitive_exclude,
            ),
        )
        timings["profile_ms"] = round((time.perf_counter() - t) * 1000)

    _write_json(out_dir / "schema_card.json", card)
    (out_dir / "schema_card.md").write_text(card.get("text", ""), encoding="utf-8")

    t = time.perf_counter()
    history = _read_history(args.history)
    candidates = cold_start(card, history_sql=history, use_llm=args.llm, model=args.model)
    timings["coldstart_ms"] = round((time.perf_counter() - t) * 1000)
    _write_json(out_dir / "glossary_candidates.json", candidates)

    ds.save(out_dir / "datasource.json")
    timings["total_ms"] = round((time.perf_counter() - started) * 1000)
    report.update({
        "ok": True,
        "timings": timings,
        "outputs": {
            "datasource": str(out_dir / "datasource.json"),
            "schema_card_json": str(out_dir / "schema_card.json"),
            "schema_card_md": str(out_dir / "schema_card.md"),
            "glossary_candidates": str(out_dir / "glossary_candidates.json"),
        },
        "stats": card.get("stats"),
        "candidates": candidates.get("summary"),
        "warnings": candidates.get("warnings"),
        "elapsed_ms": timings["total_ms"],
    })
    _write_json(out_dir / "connect_report.json", report)

    if not args.quiet:
        print(f"接入成功：{card['source']['name']}（{card['source']['backend']}/{card['source']['dialect']}）")
        print(f"  表 {card['stats']['table_count']} / 视图 {card['stats']['view_count']}")
        print(f"  画像 {timings['profile_ms'] / 1000:.1f}s，冷启动 {timings['coldstart_ms'] / 1000:.1f}s，"
              f"合计 {timings['total_ms'] / 1000:.1f}s")
        s = candidates["summary"]
        print(f"  候选：指标 {s['metrics']} / 维度 {s['dimensions']} / 口径 {s['calibers']}（待确认 {s['needs_human']}）")
        print(f"  产物目录：{out_dir.resolve()}")
        if candidates.get("warnings"):
            for w in candidates["warnings"]:
                print(f"  ! {w}")
        print("\n下一步：")
        print(f"  python -m dbaccess.cli confirm --file {out_dir / 'glossary_candidates.json'} --all")
        print(f"  python -m dbaccess.cli export-glossary --file {out_dir / 'glossary_candidates.json'} "
              f"--out {out_dir / 'glossary.json'}")
    return 0


def cmd_query(args) -> int:
    ds = _build_source(args)
    sql = args.sql
    if args.file:
        sql = Path(args.file).read_text(encoding="utf-8")
    if not sql:
        raise SystemExit("需要 --sql 或 --file")
    with Connector(ds) as c:
        probe = c.probe()
        if not probe.ok:
            print(f"[拒绝] 只读探针失败：{probe.write_error}", file=sys.stderr)
            return 2
        try:
            result = c.execute(sql, rls=_parse_rls(args.rls) if args.rls else None)
        except UnsafeSql as exc:
            print(f"[拦截] {exc}", file=sys.stderr)
            return 3
    if args.json:
        print(json.dumps({
            "sql": result.executed_sql,
            "elapsed_ms": result.elapsed_ms,
            "truncated": result.truncated,
            "rows": result.df.to_dict(orient="records"),
        }, ensure_ascii=False, indent=2, default=str))
    else:
        print(result.df.to_string(index=False))
        print(f"\n[{len(result.df)} 行 / {result.elapsed_ms}ms / truncated={result.truncated}]")
        print(f"实际执行：{result.executed_sql}")
    return 0


def cmd_confirm(args) -> int:
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    ids = [x.strip() for x in (args.ids or "").split(",") if x.strip()]
    data = confirm(data, ids, all_items=args.all)
    out = Path(args.out) if args.out else Path(args.file)
    _write_json(out, data)
    s = data["summary"]
    print(f"已确认 {s['confirmed']} 条；写回 {out}")
    return 0


def cmd_export_glossary(args) -> int:
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    fmt = getattr(args, "format", "v1")
    build = to_pack_glossary if fmt == "v2" else to_glossary
    entries = build(data, name=args.name or "glossary", only_confirmed=not args.include_candidates)
    out = Path(args.out)
    _write_json(out, entries)
    print(f"导出 {len(entries)} 条口径（{fmt}）→ {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="reviewmind-db", description="ReviewMind v4 数据库接入")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_source(sp):
        sp.add_argument("--url", help="连接串；SQLite 也接受裸路径")
        sp.add_argument("--config", help="读取 datasource.json")
        sp.add_argument("--name")
        sp.add_argument("--domain", help="业务域一句话")
        sp.add_argument("--sensitive", help="敏感列，逗号分隔；留空则按列名自动识别")
        sp.add_argument("--sensitive-exclude", help="误判豁免列，逗号分隔（命中正则但不敏感）")
        sp.add_argument("--allowlist", help="只暴露这些表，逗号分隔")
        sp.add_argument("--rls", action="append", help="行级过滤 列=值 或 列=a|b，可重复")
        sp.add_argument("--max-rows", type=int)
        sp.add_argument("--timeout", type=float)

    sp = sub.add_parser("connect", help="接入 + 画像 + 冷启动")
    add_source(sp)
    sp.add_argument("--out", required=True, help="产物目录")
    sp.add_argument("--sample", type=int, default=5000)
    sp.add_argument("--history", nargs="*", help="历史 SQL 文件（.sql/.json）")
    sp.add_argument("--llm", action="store_true", help="额外调用 LLM 提议口径")
    sp.add_argument("--model", default="deepseek-chat")
    sp.add_argument("--quiet", action="store_true")
    sp.set_defaults(func=cmd_connect)

    sp = sub.add_parser("check", help="只做连接与只读探针")
    add_source(sp)
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("query", help="执行一条只读 SQL（过守卫/白名单/RLS/限行）")
    add_source(sp)
    sp.add_argument("--sql")
    sp.add_argument("--file")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_query)

    sp = sub.add_parser("confirm", help="人工确认候选口径")
    sp.add_argument("--file", required=True)
    sp.add_argument("--ids", help="逗号分隔的 id")
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--out")
    sp.set_defaults(func=cmd_confirm)

    sp = sub.add_parser("export-glossary", help="导出 glossary（v1 词表 / v2 包口径）")
    sp.add_argument("--file", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--name")
    sp.add_argument("--format", choices=("v1", "v2"), default="v1",
                    help="v1=v3.4 六字段词表（默认，旧调用不变）；v2=pack 口径（evidence 独立/置信/版本）")
    sp.add_argument("--include-candidates", action="store_true")
    sp.set_defaults(func=cmd_export_glossary)

    return p


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
