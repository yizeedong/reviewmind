"use client";

import { useMemo, useState } from "react";
import { fmtCell, isNumericColumn } from "@/lib/format";
import type { Cell } from "@/lib/types";

type Props = { columns: string[]; rows: Cell[][] };

// 30 行手写排序：数据最多 50 行，装表格库是负收益
export default function ResultTable({ columns, rows }: Props) {
  const [sort, setSort] = useState<{ col: number; asc: boolean } | null>(null);

  const numeric = useMemo(
    () => columns.map((_, i) => isNumericColumn(rows, i)),
    [columns, rows],
  );

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const copy = [...rows];
    copy.sort((a, b) => {
      const x = a[sort.col];
      const y = b[sort.col];
      if (x === null || x === undefined || x === "") return 1;
      if (y === null || y === undefined || y === "") return -1;
      const nx = Number(x);
      const ny = Number(y);
      const cmp =
        !Number.isNaN(nx) && !Number.isNaN(ny)
          ? nx - ny
          : String(x).localeCompare(String(y), "zh-CN");
      return sort.asc ? cmp : -cmp;
    });
    return copy;
  }, [rows, sort]);

  function toggle(i: number) {
    setSort((s) =>
      s?.col === i ? { col: i, asc: !s.asc } : { col: i, asc: true },
    );
  }

  if (rows.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-zinc-200 px-4 py-6 text-center text-sm text-zinc-500">
        SQL 执行成功，但没有匹配的数据。
      </div>
    );
  }

  return (
    <div className="overflow-hidden rounded-lg border border-zinc-200">
      <div className="max-h-[420px] overflow-auto">
        <table className="w-full border-collapse text-sm">
          <thead className="sticky top-0 z-10 bg-zinc-50 text-zinc-600">
            <tr>
              {columns.map((c, i) => (
                <th
                  key={`${c}-${i}`}
                  onClick={() => toggle(i)}
                  title="点击排序"
                  className="cursor-pointer select-none whitespace-nowrap border-b border-zinc-200 px-3 py-2 text-left font-medium hover:text-zinc-900"
                >
                  {c}
                  <span className="ml-1 text-[10px] text-zinc-400">
                    {sort?.col === i ? (sort.asc ? "▲" : "▼") : "↕"}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sorted.map((row, ri) => (
              <tr
                key={ri}
                className="border-t border-zinc-100 even:bg-zinc-50/50 hover:bg-indigo-50/40"
              >
                {row.map((v, ci) => (
                  <td
                    key={ci}
                    className={`whitespace-nowrap px-3 py-2 ${
                      numeric[ci] ? "text-right tabular-nums" : ""
                    }`}
                  >
                    {fmtCell(v)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="border-t border-zinc-100 bg-zinc-50/60 px-3 py-1.5 text-[11px] text-zinc-500">
        共 {rows.length} 行 · 点表头可排序
      </div>
    </div>
  );
}
