"use client";

import dynamic from "next/dynamic";
import { useMemo, useState } from "react";
import ResultTable from "./ResultTable";
import {
  fmtDuration,
  fmtTokens,
  isMonthLike,
  pickValueColumn,
  stripMarkdownTable,
} from "@/lib/format";
import type { AskResult } from "@/lib/types";

// ECharts 只能用浏览器 API，必须关掉服务端渲染
const Chart = dynamic(() => import("./Chart"), {
  ssr: false,
  loading: () => <div className="h-72 animate-pulse rounded-lg bg-zinc-100" />,
});

export default function AnswerCard({ result }: { result: AskResult }) {
  const [copied, setCopied] = useState(false);
  const conclusion = useMemo(
    () => stripMarkdownTable(result.conclusion || ""),
    [result.conclusion],
  );

  // 只在"能看"的时候画图：2–50 行、第一列当维度、按问题挑一条数值列
  const chart = useMemo(() => {
    const { columns, rows } = result;
    if (rows.length < 2 || rows.length > 50 || columns.length < 2) return null;
    const v = pickValueColumn(columns, rows, result.question);
    if (v < 0) return null;
    return {
      categories: rows.map((r) => String(r[0] ?? "")),
      values: rows.map((r) => Number(r[v]) || 0),
      kind: (isMonthLike(rows.map((r) => r[0])) ? "line" : "bar") as
        | "line"
        | "bar",
      name: columns[v],
    };
  }, [result]);

  async function copySql() {
    if (!result.sql) return;
    try {
      await navigator.clipboard.writeText(result.sql);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // 非 https / 浏览器不给权限时静默失败，用户可以手动选中
    }
  }

  return (
    <article className="space-y-5 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm sm:p-6">
      <header className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-zinc-500">
        <span
          className={`rounded-full px-2 py-0.5 font-medium ${
            result.ok
              ? "bg-emerald-50 text-emerald-700"
              : "bg-red-50 text-red-700"
          }`}
        >
          {result.ok ? "已执行" : "未完成"}
        </span>
        <span>{fmtDuration(result.latency_ms)}</span>
        <span className="text-zinc-300">·</span>
        <span>{fmtTokens(result.tokens)} tokens</span>
        <span className="text-zinc-300">·</span>
        <span>{result.rounds} 轮工具调用</span>
      </header>

      {!result.ok && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3">
          <p className="text-sm font-medium text-red-700">这次没跑通</p>
          <p className="mt-1 break-all text-xs leading-5 text-red-600">
            {result.error || "未知错误"}
          </p>
        </div>
      )}

      {result.guard_notes.length > 0 && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3">
          <p className="text-sm font-medium text-amber-800">护栏提示</p>
          <ul className="mt-1 list-inside list-disc space-y-1 text-xs leading-5 text-amber-700">
            {result.guard_notes.map((note, i) => (
              <li key={i}>{note}</li>
            ))}
          </ul>
        </div>
      )}

      {result.sql && (
        <details className="group overflow-hidden rounded-lg bg-zinc-900">
          <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-2.5 text-xs text-zinc-400 [&::-webkit-details-marker]:hidden">
            <span>查看生成的 SQL</span>
            <span className="text-zinc-600 transition group-open:rotate-180">▾</span>
          </summary>
          <div className="relative border-t border-zinc-800">
            <button
              type="button"
              onClick={copySql}
              className="absolute right-3 top-3 rounded-md bg-zinc-800 px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-700"
            >
              {copied ? "已复制" : "复制"}
            </button>
            <pre className="overflow-x-auto p-4 pr-16 text-xs leading-6 text-zinc-100">
              <code>{result.sql}</code>
            </pre>
          </div>
        </details>
      )}

      {(result.columns.length > 0 || result.rows.length > 0) && (
        <ResultTable columns={result.columns} rows={result.rows} />
      )}

      {chart && <Chart {...chart} />}

      {conclusion && (
        <section>
          <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-zinc-400">
            结论
          </h2>
          <p className="whitespace-pre-wrap text-sm leading-7 text-zinc-800">
            {conclusion}
          </p>
        </section>
      )}
    </article>
  );
}
