# -*- coding: utf-8 -*-
"""deploy/verify.py —— 部署能力自检（不买云、不装 Docker 也能跑的那部分全跑一遍）。

为什么有这个脚本：
    "能部署"不该靠嘴说。任何拿到仓库的人，跑这一条命令，就该知道
    环境、配置、数据、服务、接口、端到端、指标这 7 层里哪层断了。

用法（仓库根目录）：
    python deploy/verify.py                 # 静态检查 + 起服务 + 打接口 + 跑 1 道题
    python deploy/verify.py --static        # 只做静态检查（不联网、不起服务）
    python deploy/verify.py --base http://127.0.0.1:8000   # 服务已起，只打接口
    python deploy/verify.py --demo 3        # 额外跑 3 道示例题，输出 Markdown 表
    python deploy/verify.py --json out/verify.json         # 结果落盘（out/ 不入库）

退出码：0 = 无 FAIL（SKIP/WARN 不算失败）；1 = 有 FAIL。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PASS, FAIL, SKIP, WARN = "PASS", "FAIL", "SKIP", "WARN"
RESULTS: list[dict] = []


def add(area: str, name: str, status: str, detail: str = "") -> None:
    RESULTS.append({"area": area, "name": name, "status": status, "detail": detail})
    icon = {PASS: "✓", FAIL: "✗", SKIP: "-", WARN: "!"}[status]
    print(f"  [{icon}] {area:<6} {name:<28} {detail}")


# ---------------------------------------------------------------- 静态检查

def check_python() -> None:
    v = sys.version_info
    ok = (v.major, v.minor) >= (3, 10)
    add("环境", "Python 版本", PASS if ok else FAIL, f"{platform.python_version()} ({platform.system()})")


def check_deps() -> None:
    mods = ["fastapi", "uvicorn", "sqlalchemy", "sqlglot", "openai", "dotenv", "pandas"]
    missing = []
    for m in mods:
        try:
            __import__(m)
        except Exception:
            missing.append(m)
    add("环境", "运行时依赖", PASS if not missing else FAIL,
        "7/7 可导入" if not missing else "缺: " + ", ".join(missing))


def check_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        add("配置", ".env 存在", FAIL, "缺 .env（从 .env.example 复制后填 DEEPSEEK_API_KEY）")
        return
    add("配置", ".env 存在", PASS, ".env")
    text = env_file.read_text(encoding="utf-8", errors="replace")
    has_key = bool(re.search(r"^\s*DEEPSEEK_API_KEY\s*=\s*\S+", text, re.M))
    add("配置", "DEEPSEEK_API_KEY", PASS if has_key else FAIL, "已设置（不打印值）" if has_key else "未设置")


def check_db() -> None:
    db = ROOT / "olist.db"
    if not db.exists():
        add("数据", "olist.db", FAIL, "缺库：python import_olist.py 重建")
        return
    size_mb = db.stat().st_size / 1024 / 1024
    try:
        import sqlite3

        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        tables = [r[0] for r in con.execute(
            "select name from sqlite_master where type='table' order by name")]
        con.close()
    except Exception as e:  # noqa: BLE001
        add("数据", "olist.db", FAIL, f"{size_mb:.0f}MB 但打不开: {e}")
        return
    need = {"orders", "order_items", "order_payments", "reviews", "products", "customers"}
    missing = need - set(tables)
    add("数据", "olist.db", PASS if not missing else FAIL,
        f"{size_mb:.0f}MB，{len(tables)} 表" + ("" if not missing else f"，缺 {sorted(missing)}"))


def check_docker_static() -> None:
    dockerfile = ROOT / "Dockerfile"
    compose = ROOT / "docker-compose.yml"
    web_df = ROOT / "web" / "Dockerfile"
    if not all(p.exists() for p in (dockerfile, compose, web_df)):
        add("部署", "Docker 资产", FAIL, "Dockerfile / docker-compose.yml / web/Dockerfile 不全")
        return

    df = dockerfile.read_text(encoding="utf-8", errors="replace")
    checks = {
        "基础镜像": bool(re.search(r"^FROM\s+\S+", df, re.M)),
        "EXPOSE 8000": "EXPOSE 8000" in df,
        "HEALTHCHECK": "HEALTHCHECK" in df,
        "uvicorn CMD": "uvicorn" in df and "web_api:app" in df,
    }
    bad = [k for k, v in checks.items() if not v]
    add("部署", "Dockerfile 结构", PASS if not bad else FAIL,
        "4/4 关键项" if not bad else "缺 " + ", ".join(bad))

    yml = compose.read_text(encoding="utf-8", errors="replace")
    svc_api = "api:" in yml and "web_api" in yml or "build: ." in yml
    add("部署", "compose 服务定义", PASS if svc_api and "web:" in yml else WARN,
        "api + web 两服务" if svc_api and "web:" in yml else "服务定义可疑")

    docker = shutil_which("docker")
    add("部署", "本机 docker", PASS if docker else SKIP,
        docker or "未安装（镜像构建/容器起服务未在本机验证，只做了静态检查）")


def shutil_which(cmd: str) -> str:
    for d in os.environ.get("PATH", "").split(os.pathsep):
        p = Path(d) / (cmd + (".exe" if os.name == "nt" else ""))
        if p.exists():
            return str(p)
    return ""


def check_git_secrets() -> None:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=20).stdout
    except Exception as e:  # noqa: BLE001
        add("安全", "密钥未入库", SKIP, f"读不到 git: {e}")
        return
    leaked = [l for l in out.splitlines() if l.endswith("/.env") or l == ".env"]
    add("安全", "密钥未入库", PASS if not leaked else FAIL,
        "只在 .env.example 里留模板" if not leaked else f"仓库里有: {leaked}")


# ---------------------------------------------------------------- 服务与接口

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port: int) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("REVIEWMIND_METRICS", str(ROOT / "out" / "verify_metrics.jsonl"))
    (ROOT / "out").mkdir(exist_ok=True)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web_api:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    return proc


def http_json(url: str, method: str = "GET", body: dict | None = None, timeout: int = 240, headers: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def wait_health(base: str, timeout: float = 90.0) -> tuple[bool, str]:
    t0 = time.time()
    last = ""
    while time.time() - t0 < timeout:
        try:
            status, payload = http_json(base + "/api/health", timeout=5)
            if status == 200:
                return True, f"{int((time.time()-t0)*1000)}ms，agent_loaded={payload.get('agent_loaded')}"
            last = f"HTTP {status}"
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}"
        time.sleep(1.0)
    return False, f"{timeout:.0f}s 内未就绪（最后：{last}）"


def check_api(base: str, with_ask: bool) -> dict:
    try:
        status, health = http_json(base + "/api/health", timeout=10)
    except Exception as e:  # noqa: BLE001
        add("接口", "/api/health", FAIL, f"{type(e).__name__}: {e}")
        return {}
    add("接口", "/api/health", PASS if status == 200 else FAIL, f"HTTP {status}，agent_loaded={health.get('agent_loaded')}")

    try:
        status, ex = http_json(base + "/api/examples", timeout=10)
        n = len(ex.get("examples") or [])
        add("接口", "/api/examples", PASS if status == 200 and n else FAIL, f"{n} 条示例")
    except Exception as e:  # noqa: BLE001
        add("接口", "/api/examples", FAIL, f"{type(e).__name__}: {e}")

    out = {}
    if with_ask:
        q = "2017 年每月 GMV 是多少？"
        t0 = time.time()
        try:
            status, payload = http_json(base + "/api/ask", "POST", {"question": q}, timeout=300)
        except Exception as e:  # noqa: BLE001
            add("端到端", "/api/ask", FAIL, f"{type(e).__name__}: {e}")
            return out
        ms = int((time.time() - t0) * 1000)
        ok = bool(payload.get("ok")) and bool(payload.get("conclusion"))
        add("端到端", "/api/ask", PASS if ok else FAIL,
            f"{ms}ms，{payload.get('tokens')} token，{len(payload.get('rows') or [])} 行，SQL={'有' if payload.get('sql') else '无'}")
        out = payload
        # 懒加载：第一道题跑完后 agent 才真正就位，再探一次证明「模型链路是通的」
        try:
            _, h2 = http_json(base + "/api/health", timeout=10)
            add("端到端", "agent 已加载", PASS if h2.get("agent_loaded") else WARN,
                f"agent_loaded={h2.get('agent_loaded')}")
        except Exception:  # noqa: BLE001
            pass
    try:
        status, m = http_json(base + "/api/metrics?limit=50", timeout=10)
        n = (m.get("n") or 0) if isinstance(m, dict) else 0
        add("指标", "/api/metrics", PASS if status == 200 else FAIL, f"HTTP {status}，样本 {n}")
    except urllib.error.HTTPError as e:
        add("指标", "/api/metrics", WARN, f"HTTP {e.code}（设了 ACCESS_CODE 属正常）")
    except Exception as e:  # noqa: BLE001
        add("指标", "/api/metrics", WARN, f"{type(e).__name__}: {e}")
    return out


# ---------------------------------------------------------------- 演示

def demo(base: str, n: int) -> None:
    try:
        _, ex = http_json(base + "/api/examples", timeout=10)
        questions = (ex.get("examples") or [])[:n]
    except Exception:  # noqa: BLE001
        questions = []
    if not questions:
        print("  (没有示例题，跳过 demo)")
        return
    print("\n| # | 问题 | 结果 | 延迟 | token | 行数 |")
    print("|---|---|---|---|---|---|")
    for i, q in enumerate(questions, 1):
        t0 = time.time()
        try:
            _, p = http_json(base + "/api/ask", "POST", {"question": q}, timeout=300)
            ms = int((time.time() - t0) * 1000)
            ok = "✅" if p.get("ok") else "❌"
            print(f"| {i} | {q} | {ok} | {ms} ms | {p.get('tokens')} | {len(p.get('rows') or [])} |")
        except Exception as e:  # noqa: BLE001
            print(f"| {i} | {q} | ❌ {type(e).__name__} | - | - | - |")


# ---------------------------------------------------------------- 主流程

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="", help="已有服务地址；不给就自己起一个临时服务")
    ap.add_argument("--port", type=int, default=0, help="自己起服务时用这个端口")
    ap.add_argument("--static", action="store_true", help="只做静态检查")
    ap.add_argument("--no-ask", action="store_true", help="不打 /api/ask（省 token）")
    ap.add_argument("--demo", type=int, default=0, help="跑 N 道示例题并打印 Markdown 表")
    ap.add_argument("--json", default="", help="结果写 JSON 文件（建议放 out/）")
    args = ap.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    print(f"ReviewMind 部署自检 · {ROOT}")
    print(f"时间 {time.strftime('%Y-%m-%d %H:%M:%S')} · {platform.system()} {platform.release()}\n")

    check_python()
    check_deps()
    check_env()
    check_db()
    check_docker_static()
    check_git_secrets()

    proc = None
    base = args.base.rstrip("/")
    if not args.static:
        if not base:
            port = args.port or free_port()
            base = f"http://127.0.0.1:{port}"
            proc = start_server(port)
            ok, detail = wait_health(base, timeout=90)
            add("服务", "冷启动 + 探活", PASS if ok else FAIL, detail)
        if base:
            check_api(base, with_ask=not args.no_ask)
            if args.demo:
                demo(base, args.demo)
    else:
        add("服务", "起服务 + 打接口", SKIP, "--static：跳过")

    if proc:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:  # noqa: BLE001
            proc.kill()

    fails = [r for r in RESULTS if r["status"] == FAIL]
    counts = {s: sum(1 for r in RESULTS if r["status"] == s) for s in (PASS, FAIL, WARN, SKIP)}
    print(f"\n合计：{counts[PASS]} 通过 / {counts[FAIL]} 失败 / {counts[WARN]} 警告 / {counts[SKIP]} 跳过")
    if args.json:
        Path(args.json).write_text(json.dumps(
            {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "base": base, "results": RESULTS,
             "counts": counts}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结果已写入 {args.json}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
