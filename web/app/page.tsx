"use client";

import { useEffect, useRef, useState } from "react";
import AnswerCard from "@/components/AnswerCard";
import { askStream, getExamples, getHealth } from "@/lib/api";
import type { AskResult } from "@/lib/types";

const FALLBACK_EXAMPLES = [
  "2017 年每月 GMV 是多少？",
  "收入最高的 10 个商品类目？",
  "1 星订单的订单状态分布？",
  "2017 年每个月的订单数是多少？",
  "各州的客户数是多少？",
];

type Status = "idle" | "loading" | "done" | "error";

export default function Home() {
  const [question, setQuestion] = useState("");
  const [status, setStatus] = useState<Status>("idle");
  const [result, setResult] = useState<AskResult | null>(null);
  const [stage, setStage] = useState("");
  const [draft, setDraft] = useState("");
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState("");
  const [examples, setExamples] = useState<string[]>(FALLBACK_EXAMPLES);
  const [online, setOnline] = useState<boolean | null>(null);

  const controller = useRef<AbortController | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // 页面打开时探活 + 取示例；后端没起也不该白屏
  useEffect(() => {
    let alive = true;
    getExamples().then((xs) => {
      if (alive && xs.length > 0) setExamples(xs);
    });
    getHealth().then((h) => {
      if (alive) setOnline(Boolean(h?.ok));
    });
    // 支持分享链接：/?q=2017 年每月 GMV 是多少？ 打开即自动提问
    const preset = new URLSearchParams(window.location.search).get("q");
    if (preset) run(preset);
    return () => {
      alive = false;
      controller.current?.abort();
    };
  }, []);

  // 加载中的秒表：用户怕的不是慢，是不知道还要等多久
  useEffect(() => {
    if (status !== "loading") return;
    const t0 = Date.now();
    setElapsed(0);
    const timer = window.setInterval(() => {
      setElapsed(Math.floor((Date.now() - t0) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [status]);

  async function run(raw: string) {
    const text = raw.trim();
    if (!text || status === "loading") return;

    controller.current?.abort();
    const ctrl = new AbortController();
    controller.current = ctrl;

    setQuestion(text);
    setStatus("loading");
    setStage("正在连接后端…");
    setDraft("");
    setError("");
    setResult(null);

    try {
      const data = await askStream(
        text,
        setStage,
        ctrl.signal,
        (piece) => setDraft((prev) => prev + piece),
      );
      if (ctrl.signal.aborted) return;
      setResult(data);
      setDraft("");
      setStatus("done");
    } catch (err) {
      if (ctrl.signal.aborted || (err as Error).name === "AbortError") {
        setStatus("idle");
        return;
      }
      setError((err as Error).message || "请求失败");
      setStatus("error");
    }
  }

  function stop() {
    controller.current?.abort();
    setStatus("idle");
    setStage("");
  }

  function reset() {
    setStatus("idle");
    setResult(null);
    setQuestion("");
    setError("");
    inputRef.current?.focus();
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-20 border-b border-zinc-200/80 bg-white/80 backdrop-blur">
        <div className="mx-auto flex w-full max-w-3xl items-center justify-between px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-violet-600 text-sm font-semibold text-white shadow-sm">
              R
            </div>
            <div>
              <p className="text-sm font-semibold leading-none tracking-tight">
                ReviewMind
              </p>
              <p className="mt-1 text-[11px] leading-none text-zinc-500">
                自然语言问数 · Demo
              </p>
            </div>
          </div>
          <span className="flex items-center gap-1.5 text-[11px] text-zinc-500">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                online === null
                  ? "bg-zinc-300"
                  : online
                    ? "bg-emerald-500"
                    : "bg-red-400"
              }`}
            />
            {online === null ? "检测中…" : online ? "后端在线" : "后端离线"}
          </span>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-6 px-4 py-8 sm:py-10">
        <section>
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
            问一句，看到数
          </h1>
          <p className="mt-2 max-w-xl text-sm leading-6 text-zinc-500">
            自动生成 SQL、执行、给出口径与结论。当前为单轮问答，示例数据是巴西电商
            Olist。
          </p>
        </section>

        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            run(question);
          }}
        >
          <input
            ref={inputRef}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="例如：2017 年每月 GMV 是多少？"
            aria-label="输入你的问题"
            autoFocus
            className="h-12 flex-1 rounded-xl border border-zinc-300 bg-white px-4 text-sm shadow-sm outline-none transition placeholder:text-zinc-400 focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100"
          />
          {status === "loading" ? (
            <button
              type="button"
              onClick={stop}
              className="h-12 shrink-0 rounded-xl bg-zinc-900 px-5 text-sm font-medium text-white transition hover:bg-zinc-800"
            >
              停止
            </button>
          ) : (
            <button
              type="submit"
              disabled={!question.trim()}
              className="h-12 shrink-0 rounded-xl bg-indigo-600 px-5 text-sm font-medium text-white shadow-sm transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-40"
            >
              提问
            </button>
          )}
        </form>

        {status === "idle" && (
          <section className="rounded-2xl border border-dashed border-zinc-300 bg-white/50 p-5">
            <p className="text-sm text-zinc-500">还没问过。试试这些：</p>
            <div className="mt-3 flex flex-wrap gap-2">
              {examples.map((x) => (
                <button
                  key={x}
                  type="button"
                  onClick={() => run(x)}
                  className="rounded-full border border-zinc-200 bg-white px-3 py-1.5 text-xs text-zinc-600 transition hover:border-indigo-300 hover:text-indigo-600"
                >
                  {x}
                </button>
              ))}
            </div>
            <p className="mt-4 text-[11px] leading-5 text-zinc-400">
              一次提问通常 10–15 秒：先生成 SQL，再查库，最后组织结论。
            </p>
          </section>
        )}

        {status === "loading" && (
          <section
            aria-live="polite"
            className="space-y-4 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm"
          >
            <div className="flex items-center justify-between gap-4">
              <p className="flex items-center gap-2 text-sm text-zinc-600">
                <span className="inline-block h-3.5 w-3.5 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-600" />
                {stage || "正在处理…"}
              </p>
              <span className="shrink-0 font-mono text-xs tabular-nums text-zinc-400">
                {elapsed}s
              </span>
            </div>
            {draft ? (
              <p className="whitespace-pre-wrap text-sm leading-7 text-zinc-700">
                {draft}
                <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-zinc-400 align-middle" />
              </p>
            ) : (
              <>
                <div className="space-y-2">
                  <div className="h-3 w-2/3 animate-pulse rounded bg-zinc-100" />
                  <div className="h-3 w-1/2 animate-pulse rounded bg-zinc-100" />
                </div>
                <div className="h-24 animate-pulse rounded-lg bg-zinc-100" />
              </>
            )}
          </section>
        )}

        {status === "error" && (
          <section className="rounded-2xl border border-red-200 bg-red-50 p-5">
            <p className="text-sm font-medium text-red-700">这次没跑通</p>
            <p className="mt-1 break-all text-xs leading-5 text-red-600">
              {error}
            </p>
            <p className="mt-2 text-[11px] leading-5 text-red-500">
              常见原因：后端没启动 / 端口不对 / CORS。先访问{" "}
              <code className="rounded bg-red-100 px-1">
                http://127.0.0.1:8000/api/health
              </code>{" "}
              确认后端活着。
            </p>
            <button
              type="button"
              onClick={() => run(question)}
              className="mt-3 rounded-lg bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-700"
            >
              重试
            </button>
          </section>
        )}

        {status === "done" && result && (
          <>
            <AnswerCard result={result} />
            <div className="flex justify-center">
              <button
                type="button"
                onClick={reset}
                className="rounded-full border border-zinc-200 bg-white px-4 py-1.5 text-xs text-zinc-500 transition hover:border-zinc-300 hover:text-zinc-700"
              >
                再问一个
              </button>
            </div>
          </>
        )}
      </main>

      <footer className="mx-auto w-full max-w-3xl px-4 pb-8 text-center text-[11px] text-zinc-400">
        ReviewMind v0.1 · 单轮问数 · 口径与护栏由后端负责
      </footer>
    </div>
  );
}
