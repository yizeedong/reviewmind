# -*- coding: utf-8 -*-
"""一条命令起演示：后端 web_api + 前端 Next，探活后打印入口。

用法（仓库根目录）：
    D:/Tools/miniconda3/envs/dsh-agent/python.exe start_demo.py
    ... start_demo.py --warm            # 预热一题（模型+SQLite 都热起来再录）
    ... start_demo.py --dev             # 强制开发模式（改前端时用）
    ... start_demo.py --prod            # 强制生产构建（默认：构建新鲜就用生产）

它会做四件事：
1. 8000 被占时自动换端口（前端同理），并把正确的 API 地址传给 Next；
2. 等后端 /api/health、前端首页都真返回 200 才打印"可以录了"；
3. Ctrl+C 一次停掉两个子进程（Windows 用 taskkill /T）；
4. 启动前检查 .env、olist.db、web/node_modules 是否齐。

不负责：打开录屏软件、摆窗口、念旁白 —— 那些是人的事。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
PY = sys.executable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

GREEN, YELLOW, RED, DIM, RESET = "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[0m"


def say(msg: str, color: str = "") -> None:
    print(f"{color}{msg}{RESET}", flush=True)


def port_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def pick_port(start: int, host: str = "127.0.0.1") -> int:
    for p in range(start, start + 30):
        if port_free(p, host):
            return p
    raise SystemExit(f"{RED}从 {start} 起 30 个端口都被占了，先清理一下再跑。{RESET}")


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def http_json(url: str, timeout: float = 2.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wait_until(pred, timeout: float, label: str, proc: subprocess.Popen | None = None) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc is not None and proc.poll() is not None:
            return False
        if pred():
            return True
        time.sleep(0.4)
    return False


def pump(prefix: str, proc: subprocess.Popen, color: str = DIM) -> threading.Thread:
    def _run():
        assert proc.stdout is not None
        for line in iter(proc.stdout.readline, ""):
            if line:
                print(f"{color}[{prefix}]{RESET} {line.rstrip()}", flush=True)
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def preflight() -> None:
    problems = []
    if not (ROOT / ".env").exists():
        problems.append(".env 不存在（DEEPSEEK_API_KEY）")
    elif "DEEPSEEK_API_KEY" not in (ROOT / ".env").read_text(encoding="utf-8", errors="ignore"):
        problems.append(".env 里没有 DEEPSEEK_API_KEY")
    if not (ROOT / "olist.db").exists():
        problems.append("olist.db 不存在")
    if not (WEB / "node_modules").exists():
        problems.append("web/node_modules 不存在，先 cd web && npm install")
    if problems:
        say("启动前检查没过：", RED)
        for p in problems:
            say(f"  - {p}", RED)
        raise SystemExit(1)
    say("启动前检查：.env / olist.db / node_modules 都在", DIM)


def build_fresh() -> bool:
    build_id = WEB / ".next" / "BUILD_ID"
    if not build_id.exists():
        return False
    built = build_id.stat().st_mtime
    for p in list((WEB / "app").rglob("*.tsx")) + list((WEB / "components").rglob("*.tsx")) + list((WEB / "lib").rglob("*.ts")):
        if p.stat().st_mtime > built:
            return False
    for name in ("package.json", "next.config.mjs", "tailwind.config.ts"):
        f = WEB / name
        if f.exists() and f.stat().st_mtime > built:
            return False
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend-port", type=int, default=8000)
    ap.add_argument("--frontend-port", type=int, default=3000)
    ap.add_argument("--dev", action="store_true", help="强制 next dev")
    ap.add_argument("--prod", action="store_true", help="强制 next start（必要时先 build）")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--warm", action="store_true", help="启动后先问一题预热（约 6k token）")
    ap.add_argument("--timeout", type=float, default=180.0)
    args = ap.parse_args()

    preflight()

    use_prod = args.prod or (not args.dev and build_fresh())
    if args.prod and not build_fresh():
        say("生产构建过期，先 build（约 40 秒）…", YELLOW)
        r = subprocess.run(["npm", "run", "build"], cwd=str(WEB), shell=(os.name == "nt"))
        if r.returncode != 0:
            raise SystemExit(f"{RED}npm run build 失败{RESET}")

    bport = pick_port(args.backend_port)
    if bport != args.backend_port:
        say(f"后端 {args.backend_port} 被占，改用 {bport}", YELLOW)
    if http_ok(f"http://127.0.0.1:{bport}/api/health"):
        say(f"检测到 {bport} 已有后端在跑，直接复用", YELLOW)
        backend = None
    else:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        backend = subprocess.Popen(
            [PY, "-m", "uvicorn", "web_api:app", "--host", "127.0.0.1", "--port", str(bport)],
            cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        pump("api", backend)
        say(f"后端启动中（:{bport}）…", DIM)
        if not wait_until(lambda: http_ok(f"http://127.0.0.1:{bport}/api/health"), args.timeout, "api", backend):
            raise SystemExit(f"{RED}后端 {args.timeout:.0f}s 内没起来，看上面的 [api] 日志{RESET}")
        say(f"{GREEN}后端就绪{RESET} http://127.0.0.1:{bport}/api/health")

    fport = pick_port(args.frontend_port)
    if fport != args.frontend_port:
        say(f"前端 {args.frontend_port} 被占，改用 {fport}", YELLOW)
    env = os.environ.copy()
    env["NEXT_PUBLIC_API_BASE"] = f"http://127.0.0.1:{bport}"
    env["NEXT_TELEMETRY_DISABLED"] = "1"
    npm = "npm.cmd" if os.name == "nt" else "npm"
    cmd = [npm, "run", "start" if use_prod else "dev", "--", "-p", str(fport)]
    front = subprocess.Popen(cmd, cwd=str(WEB), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", shell=(os.name == "nt"))
    pump("web", front)
    say(f"前端启动中（:{fport}，{'生产' if use_prod else '开发'}模式）…", DIM)
    if not wait_until(lambda: http_ok(f"http://127.0.0.1:{fport}/", 3), args.timeout, "web", front):
        raise SystemExit(f"{RED}前端 {args.timeout:.0f}s 内没起来，看上面的 [web] 日志{RESET}")

    if args.warm:
        say("预热一题（让模型与 SQLite 都进热态）…", DIM)
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{bport}/api/ask",
                data=json.dumps({"question": "2017 年每月 GMV 是多少？"}).encode(),
                headers={"Content-Type": "application/json"},
            )
            t0 = time.time()
            with urllib.request.urlopen(req, timeout=180) as r:
                payload = json.loads(r.read().decode())
            say(f"预热完成：{(time.time()-t0):.1f}s，{payload.get('tokens')} token，ok={payload.get('ok')}")
        except Exception as e:  # 预热失败不挡演示，但要喊出来
            say(f"预热失败（{e}）——先别录，查一下", RED)

    url = f"http://127.0.0.1:{fport}"
    say("")
    say("=" * 58, GREEN)
    say(f"  可以录了：{url}", GREEN)
    say(f"  示例题：{url}/?q=2017 年每月 GMV 是多少？", GREEN)
    say("  Ctrl+C 停止前后端", DIM)
    say("=" * 58, GREEN)

    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        while True:
            time.sleep(0.5)
            if backend is not None and backend.poll() is not None:
                say("后端退出了，停", RED)
                break
            if front.poll() is not None:
                say("前端退出了，停", RED)
                break
    except KeyboardInterrupt:
        say("\n收工，停子进程…", DIM)
    finally:
        for p in (front, backend):
            if p is None or p.poll() is not None:
                continue
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    p.terminate()
            except Exception:
                pass


if __name__ == "__main__":
    main()
