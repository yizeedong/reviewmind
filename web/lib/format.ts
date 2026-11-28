import type { Cell } from "./types";

const nf = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

// 表格/结论里的数字统一格式化：SQLite 有时把数字当字符串返回
export function fmtCell(v: Cell): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return Number.isFinite(v) ? nf.format(v) : String(v);
  if (typeof v === "boolean") return v ? "是" : "否";
  const s = String(v);
  if (/^-?\d+(\.\d+)?$/.test(s)) return nf.format(Number(s));
  return s;
}

export function isNumericColumn(rows: Cell[][], i: number): boolean {
  const vals = rows.map((r) => r[i]).filter((v) => v !== null && v !== "");
  return (
    vals.length > 0 &&
    vals.every(
      (v) => typeof v === "number" || /^-?\d+(\.\d+)?$/.test(String(v)),
    )
  );
}

export function isMonthLike(values: Cell[]): boolean {
  return values.length > 0 && values.every((v) => /^\d{4}-\d{2}/.test(String(v)));
}

// 结论文本里常自带 Markdown 表格，表格已由组件渲染；去掉它避免重复
export function stripMarkdownTable(text: string): string {
  return text
    .split("\n")
    .filter((line) => !line.trim().startsWith("|"))
    .join("\n")
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

export function fmtDuration(ms: number): string {
  if (!ms || ms < 0) return "—";
  return `${(ms / 1000).toFixed(1)}s`;
}

export function fmtTokens(n: number): string {
  if (!n) return "0";
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

// 图表该画哪一列：结果里常同时有"订单数、GMV"，只画第一列数字会答非所问。
// 规则：列名被问题提到 > 问题问金额且列名像金额 > 问题问数量且列名像数量 > 靠后的数值列。
const MONEY_COL = /gmv|amount|value|price|revenue|sales|payment|freight|total/i;
const COUNT_COL = /count|orders|qty|quantity|num/i;
const MONEY_Q = /gmv|收入|金额|销售额|营业额|流水|客单价|价值/i;
const COUNT_Q = /多少单|订单数|单量|数量|次数|几单|笔数/i;

export function pickValueColumn(
  columns: string[],
  rows: Cell[][],
  question: string,
): number {
  const candidates = columns
    .map((_, i) => i)
    .filter((i) => i > 0 && isNumericColumn(rows, i));
  if (candidates.length === 0) return -1;

  let best = -1;
  let bestScore = -Infinity;
  for (const i of candidates) {
    const name = columns[i] ?? "";
    let score = i === candidates[candidates.length - 1] ? 0.5 : 0; // 聚合指标通常在后面
    if (name && question.toLowerCase().includes(name.toLowerCase())) score += 3;
    if (MONEY_Q.test(question) && MONEY_COL.test(name)) score += 2;
    if (COUNT_Q.test(question) && COUNT_COL.test(name)) score += 2;
    if (score >= bestScore) {
      bestScore = score;
      best = i;
    }
  }
  return best;
}
