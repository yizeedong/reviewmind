import type { AskResult, Health } from "./types";

// 部署后把 NEXT_PUBLIC_API_BASE 换成公网后端地址；末尾斜杠去掉，避免拼出 //
const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000"
).replace(/\/$/, "");

// 可选口令；NEXT_PUBLIC_ 变量会被打进浏览器，这里只放"门禁"，不放真实密钥
const ACCESS_CODE = process.env.NEXT_PUBLIC_ACCESS_CODE ?? "";

function buildHeaders(): Record<string, string> {
  const h: Record<string, string> = { "Content-Type": "application/json" };
  if (ACCESS_CODE) h["X-Access-Code"] = ACCESS_CODE;
  return h;
}

async function readError(res: Response): Promise<string> {
  const raw = await res.text();
  try {
    const data = JSON.parse(raw) as { detail?: unknown };
    if (typeof data.detail === "string") return data.detail;
  } catch {
    // 不是 JSON，就用原文
  }
  return raw.slice(0, 200);
}

async function post(
  path: string,
  question: string,
  signal?: AbortSignal,
): Promise<Response> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: buildHeaders(),
    body: JSON.stringify({ question }),
    signal,
  });
  if (!res.ok) {
    throw new Error(`后端 ${res.status}：${(await readError(res)) || "无返回内容"}`);
  }
  return res;
}

// 一次性返回：最简单，先保证这条链路通
export async function askOnce(
  question: string,
  signal?: AbortSignal,
): Promise<AskResult> {
  const res = await post("/api/ask", question, signal);
  return (await res.json()) as AskResult;
}

// 阶段流：后端用 SSE 推 stage → token → result → done。
// 不用 EventSource，因为它只能发 GET，而提问必须 POST。
// onToken 收到的是模型正文增量（真首 token），前端可以边收边显示。
export async function askStream(
  question: string,
  onStage: (text: string) => void,
  signal?: AbortSignal,
  onToken?: (text: string) => void,
): Promise<AskResult> {
  const res = await post("/api/ask/stream", question, signal);
  if (!res.body) throw new Error("当前浏览器不支持流式读取");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result: AskResult | null = null;

  const consume = (chunk: string) => {
    let event = "message";
    let data = "";
    for (const line of chunk.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data += line.slice(5).trim();
    }
    if (!data) return;
    const payload = JSON.parse(data) as Record<string, unknown>;
    if (event === "stage") onStage(String(payload.text ?? ""));
    else if (event === "token") onToken?.(String(payload.text ?? ""));
    else if (event === "result") result = payload as unknown as AskResult;
    else if (event === "error") throw new Error(String(payload.message ?? "后端错误"));
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // SSE 事件以空行分隔；最后一段可能不完整，留在 buffer 等下一块
    const parts = buffer.split(/\r?\n\r?\n/);
    buffer = parts.pop() ?? "";
    for (const part of parts) consume(part);
  }
  if (buffer.trim()) consume(buffer);
  if (!result) throw new Error("连接结束了，但没有收到结果");
  return result;
}

export async function getExamples(): Promise<string[]> {
  try {
    const res = await fetch(`${API_BASE}/api/examples`, {
      headers: buildHeaders(),
      cache: "no-store",
    });
    if (!res.ok) return [];
    const data = (await res.json()) as { examples?: string[] };
    return data.examples ?? [];
  } catch {
    return []; // 后端没起也不该让页面白屏
  }
}

export async function getHealth(): Promise<Health | null> {
  try {
    const res = await fetch(`${API_BASE}/api/health`, {
      headers: buildHeaders(),
      cache: "no-store",
    });
    if (!res.ok) return null;
    return (await res.json()) as Health;
  } catch {
    return null;
  }
}

export const apiBase = API_BASE;
