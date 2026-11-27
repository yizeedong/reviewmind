# ReviewMind 前端小手册

### —— 5 个晚上、10 小时，从 Streamlit 到"能发给别人点开"的网页

> 配套：`ReviewMind_前端部署学习与交付路线_20261127.md`（8 周版路线图）、`ReviewMind_v4_生产级规划_20261127.md` 第 4 节 L9
> 定位：8 周版是**给未来的自己看的计划**，这份是**给今晚的自己看的施工图**。
> 已配套后端：仓库根目录 `web_api.py`（FastAPI 包装 `agent_v3.ask_agent`，已实测通过）

---

## 0 先止疼

### 0.1 为什么那份 8 周计划看着头疼

因为它回答的是"这件事值不值得做、要怎么排期"，不是"我现在敲什么"。574 行里真正需要你动手的不到 80 行，其余是论证、简历话术和风险预案——**读它是决策，不是学习**。决策已经做完了（你自己拍的板：要做），现在缺的是施工图。

### 0.2 你其实不是从零开始

你的 Agent 已经跑通 32/33，`agent_v3.ask_agent()` 一次调用就能返回：结论、SQL、结果行列、耗时、token。前端只做三件事：

1. **收**一个问题（一个输入框）；
2. **显示**它在干活（一行进度文字）；
3. **摆**出结果（SQL、表格、图、结论）。

**大脑已经写完了，只差一张脸。** 这张脸不需要懂算法、不需要懂后端、不需要懂部署原理——需要的是"知道每个零件放在哪个文件里"。

### 0.3 砍掉了什么

| 8 周版 | 本手册 | 为什么 |
|---|---|---|
| 8 周 / 48–64 小时 | **5 晚 / 10 小时** | 先跑通闭环，剩下的在真实使用里补 |
| shadcn/ui | 不装，纯 Tailwind | 多一层 CLI + 配置，这个项目不值 |
| TanStack Table | 30 行手写排序 | 你的表最多 50 行，装库是负收益 |
| Redux / Zustand | 不装 | 一个页面一个 `useState` 够用 |
| SSR / RSC 原理 | 只会写 `"use client"` | 不影响交付，面试也不问这个层次 |
| 自定义域名 / 鉴权 / 多轮历史 | 放到"做完之后" | 先有能点的 URL，再谈硬化 |
| 单元测试 / CI | 不做 | 这个阶段测试的是"能不能用"，不是"代码覆盖率" |

### 0.4 三条规矩

1. **不看完教程再动手**。每个概念只在"今晚要交的东西"里出现一次，出现完就往下走。
2. **每晚 2 小时硬停**。没做完就记进 BUILD_LOG，第二天接着做——不熬夜，熬夜会让第二天什么都不想碰。
3. **代码可以让 AI 写，但你要能指着每一行说出它在干嘛**。做不到就删了重写，写到能说为止（第 6 节有三个提问模板）。

---

## 1 开工前只会这 8 件事（20 分钟）

> 读完这节就够写第一版，剩下的遇到再查。

**① 组件 = 一个返回界面的函数**

```tsx
function Hello() {
  return <h1>你好</h1>;
}
```

文件名大写开头（`AnswerCard.tsx`），用的时候写成 `<AnswerCard />`。就这么简单。

**② JSX = 在 JS 里写"长得像 HTML"的东西**

区别只有三处：`class` 写成 `className`；`{ }` 里可以塞任何 JS 表达式；标签必须闭合（`<br />`）。

**③ props = 传进去的参数，只读**

```tsx
function Card({ title }: { title: string }) {
  return <div>{title}</div>;
}
<Card title="结论" />
```

父组件给什么，子组件显示什么。子组件**不能改** props——要改就往上找。

**④ state = 组件自己的记忆，改了会自动重画**

```tsx
const [question, setQuestion] = useState("");
// 读：question    写：setQuestion("新值")
```

`useState` 一改，整个组件函数重新执行一遍，界面跟着变。**你不需要手动操作 DOM**，这是 React 唯一真正反直觉、也唯一必须记住的事。

**⑤ 事件 = "点了之后干什么"**

```tsx
<button onClick={() => setQuestion("")}>清空</button>
<form onSubmit={handleSubmit}>   // 记得 e.preventDefault()
```

**⑥ 条件渲染和列表，就是普通 JS**

```tsx
{loading && <p>加载中…</p>}                       // 条件
{status === "error" ? <Error /> : <Result />}      // 二选一
{rows.map((r, i) => <tr key={i}>…</tr>)}           // 列表，key 别省
```

**⑦ fetch = 发一个 HTTP 请求（异步）**

```tsx
const res = await fetch("/api/ask", { method: "POST", body: JSON.stringify({ question }) });
const data = await res.json();
```

前端所有"和后端说话"的动作，都是这一句的变体。

**⑧ 组件树 = 你的文件结构；`"use client"` = 这个文件要用 state**

```
app/page.tsx            页面（管状态、发请求）
components/AnswerCard    一张回答卡（只负责显示）
components/ResultTable   表格
lib/api.ts               所有 fetch 都在这
lib/types.ts             和后端约定的数据结构
```

只有用到 `useState` / `useEffect` / `onClick` 的文件，第一行才写 `"use client";`。其他文件什么都不用加。

---

## 2 五个晚上

| 晚 | 主题 | 2 小时后你拥有 | 新概念 |
|---|---|---|---|
| **D1** | 跑起来 + 上线 | 一个公网 URL，输入框能打字 | 命令行、`npm run dev`、Vercel |
| **D2** | 假数据画出问答卡 | 点"提问"出现完整回答卡（假数据） | 组件拆分、props、state、Tailwind |
| **D3** | 接真后端 | 真问题 → 真 SQL → 真表格（约 11 秒） | fetch、环境变量、三态、CORS |
| **D4** | 流式 + 表格 + 图 | 有进度、能排序、能出图 | SSE、排序、ECharts |
| **D5** | 打磨 + 发布 | 手机能看、后端上公网、60 秒录屏 | 边界状态、隧道、部署 |

**每晚结束时必须做的一件事**：`git add -A && git commit -m "feat(ui): ..."` + BUILD_LOG 一条。这两样比代码本身值钱（见 8 周版 E2/E3）。

---

## 3 晚 1：让它在网上存在（2h）

> 目标：`localhost:3000` 能打开，并且有一个别人点得开的 URL。**今晚不写业务代码。**

### 3.1 检查环境（5 分钟）

```bash
node -v     # 需要 ≥ 20.9；你现在是 v26，够
npm -v
```

### 3.2 创建项目（20 分钟）

```bash
cd D:/工作区/03_代码项目
npx create-next-app@latest reviewmind-web
```

交互选项只改这三项，其余一路回车：

| 问题 | 选 |
|---|---|
| Would you like to use TypeScript? | **Yes** |
| Would you like to use Tailwind CSS? | **Yes** |
| Would you like to use `src/` directory? | **No** |

```bash
cd reviewmind-web
npm run dev
```

浏览器打开 `http://localhost:3000`，看到 Next.js 的欢迎页 = 环境通了。

### 3.3 改第一版页面（20 分钟）

把 `app/page.tsx` 整个替换成：

```tsx
"use client";

import { useState } from "react";

export default function Home() {
  const [question, setQuestion] = useState("");
  const [echo, setEcho] = useState("");

  return (
    <main className="mx-auto w-full max-w-2xl px-4 py-16">
      <h1 className="text-2xl font-semibold">ReviewMind</h1>
      <p className="mt-2 text-sm text-zinc-500">
        用自然语言问数：自动生成 SQL、执行、给出口径与结论。
      </p>

      <form
        className="mt-8 flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setEcho(question);
        }}
      >
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="例如：2017 年每月 GMV 是多少？"
          className="h-11 flex-1 rounded-lg border border-zinc-300 px-3 text-sm outline-none focus:border-indigo-500"
        />
        <button className="h-11 rounded-lg bg-indigo-600 px-4 text-sm text-white">提问</button>
      </form>

      {echo && <p className="mt-6 text-sm text-zinc-600">你问的是：{echo}</p>}
    </main>
  );
}
```

顺手改 `app/layout.tsx` 里的两处（**别的别动**）：

```tsx
export const metadata: Metadata = {
  title: "ReviewMind · 问数 Agent",
  description: "用自然语言问数，自动生成并执行 SQL",
};
// <html lang="zh-CN" ...>
```

保存，浏览器会自动刷新。**这就是前端的开发循环：改文件 → 存盘 → 浏览器变。**

### 3.4 上线（40 分钟）

```bash
git init
git add -A
git commit -m "feat(ui): 初始化 Next.js 骨架"
```

在 GitHub 建一个空仓库 `reviewmind-web`（不要勾 README），然后：

```bash
git remote add origin https://github.com/<你的用户名>/reviewmind-web.git
git branch -M main
git push -u origin main
```

打开 [vercel.com/new](https://vercel.com/new) → 用 GitHub 登录 → 选 `reviewmind-web` → 全部默认 → Deploy。2 分钟后你会拿到 `https://reviewmind-web-xxx.vercel.app`。

**验收**：手机用 4G（不是 WiFi）打开这个 URL，输入框能打字、点提问能回显。**今晚到此为止。**

### 3.5 卡住时

| 现象 | 原因 | 解法 |
|---|---|---|
| `npm install` 卡住超过 5 分钟 | 默认源慢 | `npm config set registry https://registry.npmmirror.com`，删掉 `node_modules` 重来 |
| 构建时报 `Failed to fetch font` / 卡在字体 | `next/font/google` 要访问 Google | 删掉 `layout.tsx` 里的 Geist 两行 import 和 `className={...variable}`，`globals.css` 里 `font-family` 改成 `system-ui, -apple-system, "Microsoft YaHei", sans-serif` |
| `Port 3000 is in use` | 旧进程没退 | `npm run dev -- -p 3001` |
| Vercel 构建失败 | 看它给的日志第一行 | 90% 是本地没提交全（`git status` 看有没有漏文件） |

**BUILD_LOG 第一条**：

```markdown
## D1 2026-11-28
做：Next.js 骨架 + Vercel 上线，拿到第一个 URL
坑：npm install 卡在 4 分钟没动静
解：换 npmmirror 源，删 node_modules 重装
```

---

## 4 晚 2：用假数据画出"一次问答"（2h）

> 目标：不连后端，点提问就出现一张完整的回答卡。**先把"长什么样"定下来，再接数据。**

### 4.1 十五分钟概念

- **拆组件**：一张卡里同时有 SQL、表格、结论——先整体写，超过 80 行再拆。别一上来就设计目录。
- **props 传数据**：`<AnswerCard result={data} />`，卡片只负责摆，不负责取。
- **state 管状态**：`question`（输入框）、`result`（结果）、`status`（在干嘛）。
- **Tailwind 只记 12 个类**（够用一整晚）：

| 类 | 作用 | 类 | 作用 |
|---|---|---|---|
| `flex` `grid` | 布局 | `p-4` `px-3` `py-2` | 内边距 |
| `gap-2` | 子元素间距 | `m-4` `mx-auto` | 外边距/居中 |
| `items-center` | 交叉轴居中 | `max-w-2xl` | 最大宽度 |
| `rounded-lg` | 圆角 | `border border-zinc-200` | 边框 |
| `text-sm` `text-zinc-500` | 字号/颜色 | `bg-white` `bg-zinc-50` | 背景 |
| `space-y-4` | 子元素纵向间距 | `hover:` `disabled:` | 状态前缀 |

宽度断点：`md:grid-cols-2` = 屏幕 ≥768px 时两列。**不需要写 CSS 文件。**

### 4.2 建四个文件

`lib/types.ts` —— 和后端的契约，**以后只改这里**：

```ts
export type Cell = string | number | boolean | null;

export type AskResult = {
  ok: boolean;
  question: string;
  conclusion: string;
  sql: string | null;
  columns: string[];
  rows: Cell[][];
  latency_ms: number;
  tokens: number;
  rounds: number;
  error: string | null;
  guard_notes: string[];
};
```

`lib/mock.ts` —— 抄一段真结果进来（跑一次 `curl` 就有）：

```ts
import type { AskResult } from "./types";

export const mockResult: AskResult = {
  ok: true,
  question: "2017 年每月 GMV 是多少？",
  conclusion:
    "口径：GMV 指已签收订单的 payment_value 汇总，按购买时间归入月份。\n\n" +
    "2017 年整体上升，11 月因黑五达到峰值 115.4 万 BRL，1 月最低。",
  sql: "SELECT strftime('%Y-%m', order_purchase_timestamp) AS ym,\n       SUM(payment_value) AS gmv\nFROM order_metrics\nWHERE order_status = 'delivered'\nGROUP BY ym",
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
```

`components/AnswerCard.tsx` —— 第一版只摆 SQL、表格、结论：

```tsx
"use client";

import type { AskResult } from "@/lib/types";

export default function AnswerCard({ result }: { result: AskResult }) {
  return (
    <article className="space-y-4 rounded-xl border border-zinc-200 bg-white p-5 shadow-sm">
      <div className="flex gap-2 text-xs text-zinc-500">
        <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-indigo-600">已执行</span>
        <span>{(result.latency_ms / 1000).toFixed(1)}s</span>
        <span>·</span>
        <span>{result.tokens} tokens</span>
        <span>·</span>
        <span>{result.rounds} 轮工具调用</span>
      </div>

      {result.sql && (
        <details className="rounded-lg bg-zinc-900 text-zinc-100">
          <summary className="cursor-pointer px-4 py-2 text-xs text-zinc-400">查看生成的 SQL</summary>
          <pre className="overflow-x-auto p-4 text-xs leading-relaxed">{result.sql}</pre>
        </details>
      )}

      <div className="overflow-x-auto rounded-lg border border-zinc-200">
        <table className="w-full text-sm">
          <thead className="bg-zinc-50 text-zinc-600">
            <tr>
              {result.columns.map((c) => (
                <th key={c} className="px-3 py-2 text-left font-medium">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.rows.map((row, ri) => (
              <tr key={ri} className="border-t border-zinc-100">
                {row.map((v, ci) => (
                  <td key={ci} className="px-3 py-2">{v === null ? "—" : String(v)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="whitespace-pre-wrap text-sm leading-7 text-zinc-800">{result.conclusion}</p>
    </article>
  );
}
```

`app/page.tsx` —— 换成"有状态"的版本：

```tsx
"use client";

import { useState } from "react";
import AnswerCard from "@/components/AnswerCard";
import { mockResult } from "@/lib/mock";
import type { AskResult } from "@/lib/types";

export default function Home() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResult | null>(null);

  function run(q: string) {
    if (!q.trim()) return;
    setResult({ ...mockResult, question: q });   // 假数据：这一行第 3 晚换掉
  }

  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-6 px-4 py-10">
      <header>
        <h1 className="text-xl font-semibold">ReviewMind</h1>
        <p className="mt-1 text-sm text-zinc-500">用自然语言问数：自动生成 SQL、执行、给出口径与结论。</p>
      </header>

      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); run(question); }}>
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="例如：2017 年每月 GMV 是多少？"
          className="h-11 flex-1 rounded-lg border border-zinc-300 bg-white px-3 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
        />
        <button className="h-11 rounded-lg bg-indigo-600 px-4 text-sm font-medium text-white">提问</button>
      </form>

      {!result && (
        <section className="rounded-xl border border-dashed border-zinc-300 p-5 text-sm text-zinc-500">
          还没有问答。输入一个问题，或点下面的示例。
        </section>
      )}
      {result && <AnswerCard result={result} />}
    </main>
  );
}
```

### 4.3 验收

输入"2017 年每月 GMV 是多少？"→ 出现一张卡：耗时角标、可展开的 SQL、4 行表格、结论。**截图发给同学，不解释，看他能不能看懂。**看不懂就调字号、加留白，别加功能。

### 4.4 卡住时

| 现象 | 原因 |
|---|---|
| `useState only works in Client Component` | 文件第一行漏了 `"use client";` |
| `Module not found: @/lib/...` | 路径别名只在 `tsconfig.json` 的 `@/*` 下生效，确认文件真的在 `lib/` |
| 样式全部没生效 | `className` 拼错，或 `globals.css` 里的 `@import "tailwindcss"` 被删了 |
| 控制台 `Each child in a list should have a unique key` | `map` 里的 `key` 漏了 |

---

## 5 晚 3：接上真后端（2h）

> 目标：真问题 → 真 SQL → 真表格。今晚第一次"前后端握手"。

### 5.1 先把后端起起来（20 分钟）

后端已经写好了：`D:/工作区/03_代码项目/reviewmind/web_api.py`（FastAPI 包 `agent_v3.ask_agent`）。

```bash
cd D:/工作区/03_代码项目/reviewmind
D:/Tools/miniconda3/envs/dsh-agent/python.exe -m pip install fastapi "uvicorn[standard]"
D:/Tools/miniconda3/envs/dsh-agent/python.exe -m uvicorn web_api:app --reload --port 8000
```

另开一个终端验证：

```bash
curl http://127.0.0.1:8000/api/health
# {"ok":true,"agent_loaded":false,...}    ← agent_loaded=false 正常，第一次提问才加载

curl -X POST http://127.0.0.1:8000/api/ask -H "Content-Type: application/json" -d "{\"question\":\"2017 年每月 GMV 是多少？\"}"
# 10~15 秒后返回 {"ok":true,"conclusion":"口径：...","sql":"...","columns":[...],"rows":[...]}
```

**curl 通了，前端才有得接。** 这一步不要跳过——它把"前端的错"和"后端的错"分开。

### 5.2 告诉前端后端在哪（5 分钟）

`reviewmind-web/.env.local`：

```
NEXT_PUBLIC_API_BASE=http://127.0.0.1:8000
```

> `NEXT_PUBLIC_` 前缀 = 这个变量会被打进浏览器代码，**只能放地址，不能放密钥**。
> 改完 `.env.local` 必须重启 `npm run dev`。

### 5.3 写 `lib/api.ts`（20 分钟）

```ts
import type { AskResult } from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

async function post(path: string, question: string, signal?: AbortSignal) {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
    signal,
  });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(`后端 ${res.status}：${detail.slice(0, 120)}`);
  }
  return res;
}

export async function askOnce(question: string, signal?: AbortSignal): Promise<AskResult> {
  const res = await post("/api/ask", question, signal);
  return (await res.json()) as AskResult;
}

export async function getExamples(): Promise<string[]> {
  try {
    const res = await fetch(`${API_BASE}/api/examples`);
    if (!res.ok) return [];
    const data = await res.json();
    return data.examples ?? [];
  } catch {
    return [];     // 后端没起也不该让页面白屏
  }
}
```

### 5.4 把假数据换成真请求（25 分钟）

`app/page.tsx` 里改三处：顶部的 import 换成 `import { useEffect, useState } from "react";`，加 `status` / `error` / `examples` 三个 state，把 `run()` 换掉。

```tsx
const [status, setStatus] = useState<"idle" | "loading" | "done" | "error">("idle");
const [error, setError] = useState("");
const [examples, setExamples] = useState<string[]>([]);

useEffect(() => { getExamples().then(setExamples); }, []);

async function run(q: string) {
  const text = q.trim();
  if (!text || status === "loading") return;
  setQuestion(text);
  setStatus("loading");
  setError("");
  setResult(null);
  try {
    const data = await askOnce(text);
    setResult(data);
    setStatus("done");
  } catch (err) {
    setError((err as Error).message || "请求失败");
    setStatus("error");
  }
}
```

再把界面上的三个状态补出来（这是**产品感**的来源，不是装饰）：

```tsx
{status === "idle" && (
  <section className="rounded-xl border border-dashed border-zinc-300 p-5">
    <p className="text-sm text-zinc-500">试试这些问题：</p>
    <div className="mt-3 flex flex-wrap gap-2">
      {examples.map((x) => (
        <button key={x} onClick={() => run(x)}
          className="rounded-full border border-zinc-200 bg-white px-3 py-1.5 text-xs text-zinc-600 hover:border-indigo-300 hover:text-indigo-600">
          {x}
        </button>
      ))}
    </div>
  </section>
)}

{status === "loading" && (
  <section className="space-y-3 rounded-xl border border-zinc-200 bg-white p-5">
    <p className="text-sm text-zinc-600">正在理解问题、生成 SQL…</p>
    <div className="h-3 w-2/3 animate-pulse rounded bg-zinc-100" />
    <div className="h-3 w-1/2 animate-pulse rounded bg-zinc-100" />
    <div className="h-24 animate-pulse rounded-lg bg-zinc-100" />
  </section>
)}

{status === "error" && (
  <section className="rounded-xl border border-red-200 bg-red-50 p-5">
    <p className="text-sm font-medium text-red-700">这次没跑通</p>
    <p className="mt-1 break-all text-xs text-red-600">{error}</p>
    <p className="mt-2 text-xs text-red-500">常见原因：后端没启动 / 端口不对 / CORS</p>
    <button onClick={() => run(question)} className="mt-3 rounded-lg bg-red-600 px-3 py-1.5 text-xs text-white">重试</button>
  </section>
)}
```

### 5.5 第一次握手会遇到的 CORS（15 分钟）

浏览器控制台大概率出现这段红字：

```
Access to fetch at 'http://127.0.0.1:8000/api/ask' from origin 'http://localhost:3000'
has been blocked by CORS policy: No 'Access-Control-Allow-Origin' header is present
on the requested resource.
```

**这不是你写错了，是浏览器的同源策略。** 前端在 3000、后端在 8000，浏览器默认禁止跨端口读响应。修法在后端，不在前端：

```python
# web_api.py 已经写好了，只需确认 3000 在列表里
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
```

> 常见误区：去 Chrome 加 `--disable-web-security`。那只是把问题藏起来，部署后照样炸。

### 5.6 验收

- 真问题 10–15 秒出结果，表格数字和 SQL 都来自数据库；
- **把后端 Ctrl+C 关掉**，再点提问 → 界面显示"后端连不上"，而不是白屏或无限转圈；
- 手机连同一个 WiFi，用 `http://<你的内网IP>:3000` 打开也能用（可选，需 `npm run dev -- -H 0.0.0.0`）。

---

## 6 晚 4：让它"像产品"（2h）

> 目标：用户知道它在干活、结果能看、能排序、能出图。**今晚是"演示效果"提升最大的一晚。**

### 6.1 SSE：为什么不用 `EventSource`（10 分钟）

`EventSource` 只能发 GET，而我们要 POST 一个问题。所以用 `fetch` + `ReadableStream` 自己解析——听着吓人，其实就 30 行。

后端 `web_api.py` 的 `/api/ask/stream` 返回的是标准 SSE：

```
event: stage
data: {"text": "正在理解问题、匹配口径…", "elapsed_ms": 0}

event: result
data: {"ok": true, "conclusion": "...", ...}

event: done
data: {"elapsed_ms": 11000}
```

> 诚实说明：当前 agent 是"一次性算完"，所以这里的流是**阶段流**（每 2 秒告诉你"还在跑、用了多久"），不是逐 token。要逐 token 得改 `agent_v3` 里的 `stream=True`，那是下一步的事，不影响今晚。

### 6.2 在 `lib/api.ts` 追加（20 分钟）

```ts
export async function askStream(
  question: string,
  onStage: (text: string) => void,
  signal?: AbortSignal
): Promise<AskResult> {
  const res = await post("/api/ask/stream", question, signal);
  if (!res.body) throw new Error("浏览器不支持流式读取");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result: AskResult | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // SSE 用空行分隔事件；最后一段可能不完整，留在 buffer 里等下一块
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() ?? "";

    for (const chunk of chunks) {
      let event = "message";
      let data = "";
      for (const line of chunk.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (!data) continue;
      const payload = JSON.parse(data);
      if (event === "stage") onStage(payload.text);
      else if (event === "result") result = payload as AskResult;
      else if (event === "error") throw new Error(payload.message);
    }
  }
  if (!result) throw new Error("连接结束了，但没有收到结果");
  return result;
}
```

### 6.3 页面改成流式 + 能中止（15 分钟）

```tsx
import { useRef, useState } from "react";
const [stage, setStage] = useState("");
const controller = useRef<AbortController | null>(null);

async function run(q: string) {
  const text = q.trim();
  if (!text || status === "loading") return;
  controller.current = new AbortController();
  setQuestion(text);
  setStatus("loading");
  setStage("正在连接后端…");
  setError("");
  setResult(null);
  try {
    const data = await askStream(text, setStage, controller.current.signal);
    setResult(data);
    setStatus("done");
  } catch (err) {
    if ((err as Error).name === "AbortError") { setStatus("idle"); return; }
    setError((err as Error).message || "请求失败");
    setStatus("error");
  }
}
```

按钮：加载中把"提问"换成"停止"：

```tsx
{status === "loading" ? (
  <button type="button" onClick={() => controller.current?.abort()}
    className="h-11 rounded-lg bg-zinc-900 px-4 text-sm text-white">停止</button>
) : (
  <button className="h-11 rounded-lg bg-indigo-600 px-4 text-sm font-medium text-white disabled:opacity-40"
    disabled={!question.trim()}>提问</button>
)}
```

加载卡里的文字换成 `{stage}`。**"已用时 6s"比转圈圈有用得多**——用户怕的不是慢，是不知道还要等多久。

### 6.4 表格排序 + 数字格式化（30 分钟）

新增 `lib/format.ts`：

```ts
import type { Cell } from "./types";

const nf = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

export function fmtCell(v: Cell): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return nf.format(v);
  if (typeof v === "boolean") return v ? "是" : "否";
  const s = String(v);
  if (/^-?\d+(\.\d+)?$/.test(s)) return nf.format(Number(s));   // SQLite 有时返回字符串
  return s;
}

export function isNumericColumn(rows: Cell[][], i: number): boolean {
  const vals = rows.map((r) => r[i]).filter((v) => v !== null && v !== "");
  return vals.length > 0 && vals.every((v) => typeof v === "number" || /^-?\d+(\.\d+)?$/.test(String(v)));
}

export function isMonthLike(values: Cell[]): boolean {
  return values.length > 0 && values.every((v) => /^\d{4}-\d{2}/.test(String(v)));
}

// 结论文本里自带 Markdown 表格，但表格已经用组件渲染了；去掉它，避免重复
export function stripMarkdownTable(text: string): string {
  return text
    .split("\n")
    .filter((line) => !line.trim().startsWith("|"))
    .join("\n")
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}
```

新增 `components/ResultTable.tsx`：

```tsx
"use client";

import { useMemo, useState } from "react";
import { fmtCell, isNumericColumn } from "@/lib/format";
import type { Cell } from "@/lib/types";

export default function ResultTable({ columns, rows }: { columns: string[]; rows: Cell[][] }) {
  const [sort, setSort] = useState<{ col: number; asc: boolean } | null>(null);

  const numeric = useMemo(() => columns.map((_, i) => isNumericColumn(rows, i)), [columns, rows]);

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const copy = [...rows];
    copy.sort((a, b) => {
      const x = a[sort.col], y = b[sort.col];
      if (x === null) return 1;
      if (y === null) return -1;
      const nx = Number(x), ny = Number(y);
      const cmp = !Number.isNaN(nx) && !Number.isNaN(ny)
        ? nx - ny
        : String(x).localeCompare(String(y), "zh-CN");
      return sort.asc ? cmp : -cmp;
    });
    return copy;
  }, [rows, sort]);

  function toggle(i: number) {
    setSort((s) => (s?.col === i ? { col: i, asc: !s.asc } : { col: i, asc: true }));
  }

  return (
    <div className="overflow-x-auto rounded-lg border border-zinc-200">
      <table className="w-full text-sm">
        <thead className="bg-zinc-50 text-zinc-600">
          <tr>
            {columns.map((c, i) => (
              <th key={c} onClick={() => toggle(i)}
                className="cursor-pointer whitespace-nowrap px-3 py-2 text-left font-medium hover:text-zinc-900">
                {c}{sort?.col === i ? (sort.asc ? " ↑" : " ↓") : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((row, ri) => (
            <tr key={ri} className="border-t border-zinc-100 hover:bg-zinc-50">
              {row.map((v, ci) => (
                <td key={ci} className={`px-3 py-2 ${numeric[ci] ? "text-right tabular-nums" : ""}`}>
                  {fmtCell(v)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
```

然后 `AnswerCard.tsx` 里的 `<table>…</table>` 整段换成 `<ResultTable columns={result.columns} rows={result.rows} />`。

### 6.5 加图（25 分钟，可跳过）

```bash
npm i echarts
```

`components/Chart.tsx`：

```tsx
"use client";

import { useEffect, useRef } from "react";
import * as echarts from "echarts";

type Props = { categories: string[]; values: number[]; kind: "bar" | "line" };

export default function Chart({ categories, values, kind }: Props) {
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!box.current) return;
    const chart = echarts.init(box.current);
    chart.setOption({
      grid: { left: 12, right: 20, top: 24, bottom: 8, containLabel: true },
      tooltip: { trigger: "axis" },
      xAxis: { type: "category", data: categories, axisLabel: { rotate: categories.length > 8 ? 30 : 0 } },
      yAxis: { type: "value" },
      series: [{ type: kind, data: values, smooth: kind === "line",
                 areaStyle: kind === "line" ? { opacity: 0.12 } : undefined }],
    });
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => { window.removeEventListener("resize", onResize); chart.dispose(); };
  }, [categories, values, kind]);

  return <div ref={box} className="h-72 w-full" />;
}
```

`AnswerCard.tsx` 顶部加：

```tsx
import dynamic from "next/dynamic";
const Chart = dynamic(() => import("./Chart"), {
  ssr: false,
  loading: () => <div className="h-72 animate-pulse rounded-lg bg-zinc-100" />,
});
```

组件里加一段"什么时候画图"的判断（**只画能看的**）。顶部记得补 import：`import { useMemo } from "react";`、`import { isMonthLike, isNumericColumn } from "@/lib/format";`

```tsx
const chart = useMemo(() => {
  const { columns, rows } = result;
  if (rows.length < 2 || rows.length > 50 || columns.length < 2) return null;
  const v = columns.findIndex((_, i) => i > 0 && isNumericColumn(rows, i));
  if (v < 0) return null;
  const categories = rows.map((r) => String(r[0] ?? ""));
  return {
    categories,
    values: rows.map((r) => Number(r[v]) || 0),
    kind: (isMonthLike(rows.map((r) => r[0])) ? "line" : "bar") as "line" | "bar",
  };
}, [result]);

{chart && <Chart categories={chart.categories} values={chart.values} kind={chart.kind} />}
```

> 坑：`dynamic(..., { ssr: false })` 只能在**客户端组件**里用。`AnswerCard` 第一行有 `"use client"`，所以可以。

### 6.6 验收

- 提问后先看到"正在理解…"，再看到"已用时 4s…"，最后出结果；
- 点表头能升/降序，金额有千分位并右对齐；
- 月度数据出折线图，类目出柱状图；
- 中途点"停止"，不报错、界面回到可提问状态。

---

## 7 晚 5：打磨 + 发布（2h）

### 7.1 五个状态逐个过一遍（25 分钟）

| 状态 | 怎么触发 | 应该看到 |
|---|---|---|
| 空 | 刚打开 | 示例问题按钮，不是空白页 |
| 载入 | 提一个复杂问题 | 进度文字 + 骨架屏，知道没卡死 |
| 错误 | 关掉后端再提问 | 红色卡片写清原因 + 重试按钮 |
| 重试 | 点"重试" | 重新跑，不需要重新输入 |
| 中止 | 加载中点"停止" | 立刻停下，回到可提问 |

**这五个状态比多一个图表值钱得多**，面试里最好讲。

### 7.2 后端上公网（30 分钟）

前端在 Vercel，后端还在你笔记本上，别人打不开。最便宜的方案是 Cloudflare 隧道（免费、不用买服务器）：

```bash
winget install --id Cloudflare.cloudflared
cloudflared tunnel --url http://127.0.0.1:8000
# 输出里找 https://xxxx-xxxx.trycloudflare.com
```

然后重启后端时带上两个环境变量：

```bash
CORS_ORIGINS=https://your-app.vercel.app ACCESS_CODE=换成你的口令 uvicorn web_api:app --port 8000
```

> 上面是 bash 写法。如果你用 PowerShell：先 `$env:CORS_ORIGINS="https://your-app.vercel.app"`、`$env:ACCESS_CODE="你的口令"`，再 `uvicorn web_api:app --port 8000`。

- `CORS_ORIGINS` 必须写**前端的公网域名**（`https://` 开头，不要带斜杠）；
- `ACCESS_CODE` 设了之后，前端请求要带 `X-Access-Code` 头（在 `lib/api.ts` 的 `post()` 里加一行 `"X-Access-Code": process.env.NEXT_PUBLIC_ACCESS_CODE ?? ""`）；
- 隧道地址每次重启都会变，**变了要同步改 Vercel 的 `NEXT_PUBLIC_API_BASE` 并重新部署**。

> 更稳的方案是买台 2C2G 云主机 + nginx，那是下一步（8 周版 W6）。今晚先让 URL 能打开。

### 7.3 Vercel 环境变量（10 分钟）

Project → Settings → Environment Variables：

```
NEXT_PUBLIC_API_BASE = https://xxxx.trycloudflare.com
NEXT_PUBLIC_ACCESS_CODE = 你的口令
```

改完 **Deployments → Redeploy**（`NEXT_PUBLIC_*` 是构建期注入的，不重新构建不生效）。

### 7.4 录屏 + 文档（30 分钟）

60 秒脚本（照着念都行）：

1. 0–10s：打开 URL，"这是我自己写的问数 Agent 前端，后端是我原来的 Python agent。"
2. 10–30s：点一个示例问题 → 进度 → 结果，"它在 11 秒内生成了 SQL 并执行，结果可以直接排序。"
3. 30–45s：展开 SQL，"每一步都能看见，这是这个产品跟黑盒 Chat 的区别。"
4. 45–60s：点"停止"/故意关后端展示错误态，"异常也有设计。"

然后：

- 录屏放 README 顶部；
- `BUILD_LOG.md` 把 5 条补齐；
- 每周一个 tag：`git tag d1 && git push --tags`。

### 7.5 验收清单

- [ ] 手机 4G 打开公网 URL，能完整跑一次问答
- [ ] 五个状态都亲手触发过
- [ ] README 有一段"这是什么/怎么跑/截图"
- [ ] BUILD_LOG 有 5 条真实记录（不是"今天学了 React"）
- [ ] commit 历史能看出 5 天的推进

---

## 8 四个必踩的坑（提前看，踩的时候不慌）

### 8.1 CORS

**报错**：`has been blocked by CORS policy: No 'Access-Control-Allow-Origin' header`
**本质**：浏览器同源策略，端口不同就是不同源。
**修法**：后端加 `CORSMiddleware` + 白名单（`web_api.py` 已有）。**不要**关浏览器安全策略。
**验证**：`curl -i -X OPTIONS http://127.0.0.1:8000/api/ask -H "Origin: http://localhost:3000" -H "Access-Control-Request-Method: POST"`，看响应头有没有 `access-control-allow-origin`。

### 8.2 SSE 线上变成"一次性全出"

**现象**：本地逐条出现，部署后等 10 秒然后突然全部出现。
**原因**：反向代理/压缩缓冲了响应；或 route 被静态化。
**修法**：响应头 `X-Accel-Buffering: no`（后端已加）、`Cache-Control: no-cache`；前端不要用 `res.text()`，必须 `getReader()` 逐块读。
**定位**：`curl -N` 看是不是逐条；逐条 = 后端没问题，问题在代理或前端。

### 8.3 本地 dev 能跑，`npm run build` 挂

**报错**：`Type error: ... is not assignable to type ...` 或 `Module not found: Can't resolve '@/...'`
**原因**：dev 模式对类型很宽松，build 会全量检查。
**修法**：`npx tsc --noEmit` 先看全量类型错误；别名问题看 `tsconfig.json` 的 `paths`。**每次 push 前跑一次 `npm run build`**，别让 Vercel 替你发现。

### 8.4 字体/网络导致构建卡住

**报错**：`Failed to fetch 'Geist' from Google Fonts` 或构建卡在 "Creating an optimized production build"。
**修法**：删掉 `next/font/google`，用系统字体（3.5 节已给）。国内网络下这一步能省掉一半构建失败。

---

## 9 API 契约（贴给 AI 或存进 README）

**POST `/api/ask`**，body：`{"question": "..."}`

| 字段 | 类型 | 说明 |
|---|---|---|
| `ok` | boolean | 是否成功 |
| `conclusion` | string | 结论（含"口径：…"开头，可能带 Markdown 表格） |
| `sql` | string \| null | 实际执行的 SQL |
| `columns` | string[] | 列名 |
| `rows` | (string\|number\|null)[][] | 行数据 |
| `latency_ms` | number | 后端耗时 |
| `tokens` | number | 本次总 token |
| `rounds` | number | 工具调用轮次 |
| `error` | string \| null | 错误码（`no_client` / `max_rounds` / `no_tool_call` / `exception: X`） |
| `guard_notes` | string[] | 护栏拦截记录 |

**POST `/api/ask/stream`** 返回 SSE：`stage`（进度文字）→ `result`（完整对象）→ `done`。

**GET `/api/examples`** → `{"examples": [...]}`；**GET `/api/health`** → `{"ok": true, "agent_loaded": bool}`。

**错误码**：400 问题为空；401 口令不对；500 后端不可用（看 `detail`）。

---

## 10 用 AI 的规矩

**允许用，但每行要能解释。** 三个模板：

**① 让它讲，而不是让它写**

> 逐行解释这段代码：哪些是 React 的 API、哪些是这个项目的业务逻辑、哪些可以删。最后出 3 道题考我，我答完你再判。

**② 报错时给上下文，不要让它重写**

> 报错原文：`……`。相关文件：`……`。先判断是环境/类型/网络哪一类，再给最小修复；不要给我完整文件，给 diff。

**③ 加功能时先要方案**

> 在现有代码上实现"XX"，列出两种做法和各自代价，我选完你再写，改动不超过 30 行。

**禁止**：整页生成 → 直接粘贴 → 跑通 → 说不清。这样八周后你只有一堆代码，没有能力。

---

## 11 一页速查

**命令**

```bash
npm run dev            # 开发（改代码自动刷新）
npm run build          # 上线前必跑
npx tsc --noEmit       # 只查类型
git add -A && git commit -m "feat(ui): ..."
git push               # Vercel 自动部署
```

**React 五个坑**

1. `map` 必须给 `key`；
2. `setState` 之后立刻读 state 拿到的是旧值（下一次渲染才变）；
3. 用 `useState`/`onClick` 的文件第一行必须 `"use client";`；
4. `useEffect` 的依赖数组漏了变量 → 闭包拿到旧值；
5. `<input value={x}>` 必须同时给 `onChange`，否则输入不了。

**调试顺序**（从外到内，别跳）

1. 浏览器 Console 有没有红字（多半是 CORS / 语法）；
2. Network 里那条请求：状态码？响应体对不对？
3. `curl` 同一个接口：通 → 前端问题；不通 → 后端问题；
4. 后端终端有没有 traceback。

**Tailwind 记不住就查**：[tailwindcss.com/docs](https://tailwindcss.com/docs) 右上角搜索类名，比问 AI 快。

---

## 12 做完之后

**简历一行**（放在项目名下面）：

> 独立完成 ReviewMind 问数 Agent 的 Web 端：Next.js + TypeScript + Tailwind，SSE 阶段流式、SQL 透明展示、结果表格排序与 ECharts 可视化，覆盖空/载/错/重试/中止五态，Vercel 上线（10 小时，从零学起）。

**90 秒讲法**（压缩版）：

> "这个产品原来只有 Streamlit 和命令行。我想让非技术的人也能用，就自己把前端做了——之前没写过。
> 我给自己定的规矩是每晚必须上线一个能点的版本，第一晚只有一个输入框。
> 中间踩了三个坑：跨域、SSE 在线上被缓冲、本地能跑但 build 失败。印象最深的是第一个，我以为要改前端，其实修的是后端的 CORS 白名单。
> 最大的收获不是学会 React，是知道了一个不会的东西大概要多久能学会。"

**下一步（按性价比排）**

1. 多轮历史（localStorage + 左侧列表，3 小时）；
2. 逐 token 流式（改 `agent_v3` 的 `stream=True`，4 小时，面试加分）；
3. 反馈按钮（👍/👎 写回后端，2 小时，直接接 v4 的 L8）；
4. 云主机 + nginx + 域名（半天）；
5. 登录鉴权（Supabase Auth，一天）。

**先不做**：组件库、状态管理、动画、国际化、单元测试、Monorepo。等有人天天用再说。

---

## 附：文件清单（做完应该是这样）

```
reviewmind-web/
├─ app/
│  ├─ page.tsx          # 页面：状态、请求、三态
│  ├─ layout.tsx        # 标题、语言、字体
│  └─ globals.css       # Tailwind 入口（基本不用改）
├─ components/
│  ├─ AnswerCard.tsx    # 一张回答卡
│  ├─ ResultTable.tsx   # 可排序表格
│  └─ Chart.tsx         # ECharts（可选）
├─ lib/
│  ├─ types.ts          # 与后端契约
│  ├─ api.ts            # 所有 fetch / SSE 解析
│  ├─ format.ts         # 数字、表格、Markdown 清理
│  └─ mock.ts           # 假数据（接真后端后可删）
├─ .env.local           # NEXT_PUBLIC_API_BASE（不进 git）
└─ BUILD_LOG.md         # 每天一条
```

**每晚 commit message**：`feat(ui): D1 骨架上线` / `feat(ui): D2 回答卡` / `feat(api): D3 接后端` / `feat(ui): D4 流式+表格+图` / `chore: D5 部署与文档`。
