# ReviewMind Web

ReviewMind 的前端：输入一句业务问题，看它生成 SQL、执行、给出口径与结论。

- 技术栈：Next.js 15（App Router）+ React 19 + TypeScript + Tailwind CSS 3 + ECharts
- 后端：仓库根目录 `../web_api.py`（FastAPI 包装 `agent_v3.ask_agent`）
- 当前范围：单轮问答、阶段流、可中止、表格排序、按结果自动出图

## 跑起来

```bash
# 1) 先起后端（仓库根目录）
D:/Tools/miniconda3/envs/dsh-agent/python.exe -m uvicorn web_api:app --port 8000

# 2) 再起前端
cd web
npm install
npm run dev
```

打开 http://localhost:3000 。

分享链接：`/?q=2017 年每月 GMV 是多少？` 打开即自动提问（演示/录屏用）。

## 长什么样

| 空态 | 加载（阶段流 + 秒表） | 结果（SQL / 表格 / 图 / 结论） |
|---|---|---|
| ![空态](screenshots/home.png) | ![加载](screenshots/loading.png) | ![结果](screenshots/result.png) |

后端地址在 `.env.local`：

```
NEXT_PUBLIC_API_BASE=http://127.0.0.1:8000
```

改完 `.env.local` 必须重启 `npm run dev`。部署到 Vercel 时，这个变量填公网后端地址；同时把前端域名加进后端的 `CORS_ORIGINS`。

## 目录

```
app/
  layout.tsx       # 标题、语言、全局样式
  page.tsx         # 页面：状态机（idle/loading/done/error）、请求、中止
  globals.css      # Tailwind 入口
components/
  AnswerCard.tsx   # 一张回答卡：元信息、SQL、表格、图、结论、护栏
  ResultTable.tsx  # 可排序表格 + 数字格式化
  Chart.tsx        # ECharts（点击表头排序之外的"看得懂"）
lib/
  types.ts         # 与后端的契约，字段变了只改这里
  api.ts           # fetch / SSE 解析 / 探活 / 示例
  format.ts        # 数字、月份判断、Markdown 表格清理
  mock.ts          # 假数据，接真后端后页面不再引用
```

## 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/health` | 探活，页头圆点 |
| GET | `/api/examples` | 空态示例问题 |
| POST | `/api/ask` | 一次性返回（`askOnce`，备用） |
| POST | `/api/ask/stream` | SSE：`stage` → `result` → `done` |

SSE 用 `fetch` + `ReadableStream` 手写解析，不用 `EventSource`——后者只能发 GET。

## 四个常见坑

1. **CORS**：前端 3000、后端 8000，浏览器拦响应。修后端 `CORS_ORIGINS`，不要关浏览器安全策略。
2. **流被缓冲**：部署后一次全出，检查反向代理是否 `X-Accel-Buffering: no`（后端已加）。
3. **`npm run dev` 行、`npm run build` 挂**：通常是类型错；`npx tsc --noEmit` 先过一遍。
4. **ECharts 在服务端报 `window is not defined`**：必须 `dynamic(..., { ssr: false })`，且只能在客户端组件里用。

## 验收

- 提问后能看到阶段文字和秒表，10–15 秒出结果；
- 点表头能升/降序，金额有千分位并右对齐；
- 月度数据出折线，类目出柱状；
- 中途点"停止"回到可提问状态；
- 关掉后端再提问，显示错误卡而不是白屏。
