# BUILD_LOG

一天一条，记"今天交了什么、卡在哪、明天第一件事"。

## 2026-11-28

- 搭好 `web/` 骨架：Next.js 15 + Tailwind 3 + TypeScript，手写配置（不走 create-next-app，避免网络卡住）。
- 完成 `lib/types.ts` / `lib/api.ts`（含 SSE 解析、探活、示例）/ `lib/format.ts`。
- 完成 `app/page.tsx` 四态（空态、加载、错误、结果）+ 中止 + 秒表。
- 完成 `AnswerCard` / `ResultTable`（排序 + 格式化）/ `Chart`（ECharts，自动判断折线或柱状）。
- `npm install`（npmmirror，113 包）+ `npx tsc --noEmit` + `npm run build` 全部通过；Next 从 15.1.6 升到 15.5.29（15.1.6 有 CVE-2025-66478）。
- 真后端联调通过：`?q=` 自动提问「2017 年每月 GMV」，SSE 阶段流 → 12 行表格 → 折线图 → 结论，5–10s 返回；截图存 `screenshots/`。
- 修了一个真实 bug：图表原来取"第一个数值列"，结果画成了订单数；改成按问题关键词挑列（`pickValueColumn`），GMV 问题现在画 GMV（峰值 11 月 115 万）。
- 待办：部署（Vercel + 公网后端）、逐 token 流式（要改 `agent_v3` 的 `stream=True`）、多轮历史。
