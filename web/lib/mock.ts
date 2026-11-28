import type { AskResult } from "./types";

// 假数据：第 2 晚用来画界面，接上真后端后页面不再引用它。
// 保留它是因为后端没起时，改一行 import 就能继续调样式。
export const mockResult: AskResult = {
  ok: true,
  question: "2017 年每月 GMV 是多少？",
  conclusion:
    "口径：GMV 指已签收订单的 payment_value 汇总，按购买时间归入月份。\n\n" +
    "2017 年整体上升，11 月因黑五达到峰值 115.4 万 BRL，1 月最低。",
  sql:
    "SELECT strftime('%Y-%m', order_purchase_timestamp) AS ym,\n" +
    "       SUM(payment_value) AS gmv\n" +
    "FROM order_metrics\n" +
    "WHERE order_status = 'delivered'\n" +
    "GROUP BY ym",
  columns: ["ym", "orders", "gmv"],
  rows: [
    ["2017-01", 750, 127545.67],
    ["2017-02", 1653, 271298.65],
    ["2017-03", 2546, 414369.39],
    ["2017-04", 2303, 390952.18],
  ],
  latency_ms: 11000,
  tokens: 4594,
  rounds: 3,
  error: null,
  guard_notes: [],
};
