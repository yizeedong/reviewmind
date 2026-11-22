# -*- coding: utf-8 -*-
"""数据可用性预检：在算同比 / 全年 / 环比之前，先回答「基期到底有没有数据」。

三层判断（L4 口径不在这里，仍由 semantic.retrieve 的口径库负责）：
  L1 存在：这段时间有没有订单
  L2 完整：中间有没有缺月、有没有断崖式月份
  L3 同窗：两个周期能不能对齐到同一段日历

刻意只陈述事实 + 给出对齐窗口，不替模型下结论——
2016 年只有 3 个月，但 2016-09..10 与 2017-09..10 仍然可比。

用法：
    python coverage.py 2016 2017 2018           # 人工看
    python coverage.py "去年比前年增长了多少？"   # 走问题解析
    from coverage import calendar_block, precheck
"""
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema_utils import DB_PATH  # noqa: E402

# 一个月少于这么多单，视为「基本没数据」：2018-09 只有 16 单
MIN_ROWS = 30
# 对齐窗口少于这么多个月，不建议做同比（只 1-2 个月波动太大）
MIN_SPAN = 3

_cache = {}


def _monthly(table="order_metrics", time_col="order_purchase_timestamp"):
    """{ '2017-01': (n_orders, n_delivered) }，进程内缓存，只读。"""
    key = (table, time_col)
    if key in _cache:
        return _cache[key]
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA query_only = ON")
    try:
        rows = conn.execute(
            f"""
            SELECT strftime('%Y-%m', {time_col}) AS ym,
                   COUNT(*) AS n,
                   SUM(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END) AS nd
            FROM {table}
            WHERE {time_col} IS NOT NULL AND {time_col} <> ''
            GROUP BY ym
            ORDER BY ym
            """
        ).fetchall()
    finally:
        conn.close()
    out = {ym: (int(n), int(nd or 0)) for ym, n, nd in rows if ym}
    _cache[key] = out
    return out


def year_summary(year):
    """某一年的覆盖情况。status: ok / partial / empty"""
    cover = _monthly()
    months = {int(ym[5:7]): v for ym, v in cover.items() if ym[:4] == str(year)}
    if not months:
        return {"year": year, "status": "empty", "orders": 0,
                "months": {}, "missing": [], "thin": []}
    present = sorted(months)
    missing = [m for m in range(present[0], present[-1] + 1) if m not in months]
    thin = [m for m in present if months[m][0] < MIN_ROWS]
    status = "ok" if (len(present) >= 12 and not thin) else "partial"
    return {"year": year, "status": status,
            "orders": sum(v[0] for v in months.values()),
            "months": months, "missing": missing, "thin": thin}


def _ok_months(year):
    """这一年里「数据正常」的月份集合，用来求对齐窗口。"""
    s = year_summary(year)
    return {m for m, (n, _) in s["months"].items() if n >= MIN_ROWS}


def align(y1, y2):
    """两个年份能对齐的月份。返回 (common_months, note_or_None)"""
    a, b = _ok_months(y1), _ok_months(y2)
    common = sorted(a & b)
    if not common:
        return [], "两年没有共同的可比月份"
    lo, hi = common[0], common[-1]
    if common != list(range(lo, hi + 1)):
        return common, "对齐后中间仍有缺月，只能逐月比，不能做季度/全年汇总"
    return common, None


def _mnum(ms):
    """把月份列表压成 3 / 10 / 1-8 / 1/3/5 这样的短串。"""
    if not ms:
        return ""
    if len(ms) == 1:
        return str(ms[0])
    return f"{ms[0]}-{ms[-1]}" if ms == list(range(ms[0], ms[-1] + 1)) else "/".join(map(str, ms))


def _fmt_months(ms):
    return _mnum(ms) + " 月" if ms else "无"


def _year_line(s):
    y = s["year"]
    if s["status"] == "empty":
        return f"- {y}：整年没有任何订单"
    if s["status"] == "ok":
        return f"- {y}：12 个月完整，{s['orders']:,} 单"
    months = s["months"]
    normal = [m for m in sorted(months) if months[m][0] >= MIN_ROWS]
    bits = []
    if normal:
        bits.append(f"{_fmt_months(normal)}正常（{sum(months[m][0] for m in normal):,} 单）")
    if s["thin"]:
        bits.append("、".join(f"{m} 月 {months[m][0]} 单" for m in s["thin"]) + " 异常少")
    if s["missing"]:
        bits.append(f"缺 {_fmt_months(s['missing'])}")
    return f"- {y}：" + "，".join(bits)


_YEAR_RE = re.compile(r"(20\d{2})\s*年?")
_REL = (("今年", 0), ("去年", 1), ("上一年", 1), ("前年", 2), ("最近一年", 0), ("近一年", 0))
_CMP_WORDS = ("同比", "环比", "对比", "相比", "增长", "下降", "全年",
              "比去年", "比前年", "最近一年", "近一年")


def years_in(question):
    """从问题里取年份；取不到就按「去年/前年」推断到数据里最新的年份。"""
    ys = sorted({int(y) for y in _YEAR_RE.findall(question)})
    inferred = False
    if not ys:
        latest = max(int(ym[:4]) for ym in _monthly())
        for word, back in _REL:
            if word in question:
                ys.append(latest - back)
                inferred = True
        ys = sorted(set(ys))
    return ys, inferred


def calendar_block():
    """常驻提示词的一行事实。约 70 个 token，每道题都带。"""
    cover = _monthly()
    if not cover:
        return ""
    yms = sorted(cover)
    thin = [ym for ym in yms if cover[ym][0] < MIN_ROWS]
    head = f"【数据日历】订单覆盖 {yms[0]} ~ {yms[-1]}"
    tail = ""
    if thin:
        tail = "；" + "、".join(f"{ym} 仅 {cover[ym][0]} 单" for ym in thin)
    return head + tail + "。"


def precheck(question):
    """问题涉及多个年份 / 同比 / 全年时，返回一段预检文本；否则返回空串。"""
    ys, inferred = years_in(question)
    if not ys:
        return ""
    is_cmp = len(ys) >= 2 or any(w in question for w in _CMP_WORDS)
    if not is_cmp:
        return ""

    lines = ["【数据可用性预检（确定性查询，非模型推测）】"]
    summaries = [year_summary(y) for y in ys]
    lines.extend(_year_line(s) for s in summaries)

    if len(summaries) >= 2:
        a, b = summaries[0], summaries[1]
        common, note = align(a["year"], b["year"])
        if common and len(common) < MIN_SPAN:
            lines.append(
                f"- 对齐窗口只有 {len(common)} 个月（{_mnum(common)} 月），不足以代表年度同比，"
                "建议澄清对比时段或改用月度对比"
            )
        elif common:
            lines.append(
                f"- {a['year']} vs {b['year']} 的可比窗口：{a['year']} 年 {_mnum(common)} 月"
                f" 对 {b['year']} 年 {_mnum(common)} 月（各 {len(common)} 个月）"
            )
        if note:
            lines.append(f"- 注意：{note}")
        for s in summaries:
            if s["status"] == "empty":
                lines.append(f"- 结论：{s['year']} 在数据里没有任何订单，不能作为对比期。")
            elif s["status"] != "ok":
                tail = ("；要对比就用上面给出的对齐窗口，并写明窗口。"
                        if common and len(common) >= MIN_SPAN else "。")
                lines.append(f"- 结论：{s['year']} 不是完整年度，不能算「全年」或直接和完整年度同比" + tail)
    else:
        s = summaries[0]
        if s["status"] != "ok":
            lines.append(f"- 结论：{s['year']} 不是完整年度，说「全年」时必须注明实际覆盖窗口。")

    if inferred:
        hint = "、".join(str(y) for y in ys)
        if len(ys) == 1:
            cover = _monthly()
            last = max(cover) if cover else "最新月份"
            lines.append(
                f"- 注意：「最近一年」在本库有歧义（数据只到 {last}），不要自行认定为 {hint}；"
                "必须先调用 ask_clarification，问清是按「自然年」还是「滚动 12 个月」，再作答。"
            )
        else:
            lines.append(f"- 年份按「去年/前年」和最新数据推断为 {hint}；若与用户所指不同请先澄清。")
    return "\n".join(lines)


def main():
    args = sys.argv[1:]
    if not args:
        print(calendar_block())
        for y in sorted({ym[:4] for ym in _monthly()}):
            print(_year_line(year_summary(int(y))))
        return
    if len(args) == 1 and not args[0].isdigit():
        print(precheck(args[0]))
        return
    years = [int(a) for a in args if a.isdigit()]
    for s in (year_summary(y) for y in years):
        print(_year_line(s))
    if len(years) >= 2:
        common, note = align(years[0], years[1])
        print(f"对齐窗口 {years[0]} vs {years[1]}：{_fmt_months(common)}" + (f"（{note}）" if note else ""))


if __name__ == "__main__":
    main()