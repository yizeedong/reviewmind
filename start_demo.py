# -*- coding: utf-8 -*-
"""一条命令起演示：后端 web_api + 前端 Next，探活后打印入口。

用法（仓库根目录）：
    D:/Tools/miniconda3/envs/dsh-agent/python.exe start_demo.py
    ... start_demo.py --warm            # 预热一题（模型+SQLite 都热起来再录）
    ... start_demo.py --dev             # 强制开发模式（改前端时用）
    ... start_demo.py --prod            # 强制生产构建（默认：构建新鲜就用生产）
    ... start_demo.py --with-jaffle     # 再起一对第二域实例（jaffle :8001/:3001）

它会做四件事：
1. 端口被占就让开（前后端各一套，IPv4/IPv6 都算占），并把正确的 API 地址传给 Next；
2. 等后端 /api/health、前端首页都真返回 200，且都是**本进程起的**，才打印"可以录了"；
3. Ctrl+C 一次停掉所有子进程（Windows 用 taskkill /T）；
4. 启动前检查 .env、olist.db、web/node_modules 是否齐。

第二域实例只换配置包（db / schema_card / glossary / metrics / examples 全走环境变量），
一行代码都不改——这就是分镜里「换域」那一镜要证明的事。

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

# 第二域的示例题：必须和库对得上，否则前端空态会展示别域的题。
# 5 题按 Olist 那 5 题的同一套路挑（趋势 / 多表榜 / 分布 / 粒度 / 分组）。
JAFFLE_EXAMPLES = [
    "2024 年各月销售额是多少？",
    "各商品类目的销售额排名？",
    "各门店的订单数是多少？",
    "各地区的客户数是多少？",
    "各订单状态的订单数分布？",
]

OLIST_EXAMPLES = [
    "2017 年每月 GMV 是多少？",
    "收入最高的 10 个商品类目？",
    "1 星订单的订单状态分布？",
    "2017 年每个月的订单数是多少？",
    "各州的客户数是多少？",
]

# 第二域要用的文件：缺一个就不起，免得录到一半发现是空实例。
JAFFLE_FILES = [
    "demo/jaffle_shop.db",
    "out/jaffle/schema_card.json",
    "out/jaffle/glossary.json",
]


def say(msg: str, color: str = "") -> None:
    print(f"{color}{msg}{RESET}", flush=True)


def port_busy(port: int) -> bool:
    """端口是否被占：先试独占绑定，再试 TCP 连一下（防止只监听 IPv6 的进程漏判）。

    注意不能用 SO_REUSEADDR —— Windows 上它允许绑到别人已占的端口，
    会让脚本以为端口空着，实际 Next 起不来（录制时表现为"点了没反应"）。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return True
        except OSError:
            pass
    return False


def pick_port(start: int) -> int:
    for p in range(start, start + 30):
        if not port_busy(p):
            return p
    raise SystemExit(f"{RED}从 {start} 起 30 个端口都被占了，先清理一下再跑。{RESET}")


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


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


def preflight(with_jaffle: bool) -> None:
    problems = []
    if not (ROOT / ".env").exists():
        problems.append(".env 不存在（DEEPSEEK_API_KEY）")
    elif "DEEPSEEK_API_KEY" not in (ROOT / ".env").read_text(encoding="utf-8", errors="ignore"):
        problems.append(".env 里没有 DEEPSEEK_API_KEY")
    if not (ROOT / "olist.db").exists():
        problems.append("olist.db 不存在")
    if not (WEB / "node_modules").exists():
        problems.append("web/node_modules 不存在，先 cd web && npm install")
    if with_jaffle:
        for rel in JAFFLE_FILES:
            if not (ROOT / rel).exists():
                problems.append(f"{rel} 不存在，第二域实例起不来")
    if problems:
        say("启动前检查没过：", RED)
        for p in problems:
            say(f"  - {p}", RED)
        raise SystemExit(1)
    checked = [".env", "olist.db", "node_modules"] + (["jaffle 配置包"] if with_jaffle else [])
    say("启动前检查：" + " / ".join(checked) + " 都在", DIM)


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


def boot(tag: str, bport_req: int, fport_req: int, api_env: dict, args,
         use_prod: bool, warm_question: str | None) -> dict:
    """起一对 后端+前端。api_env 只放这个域特有的变量；"cors_for_fport" 表示按前端端口生成白名单。"""
    api_env = dict(api_env)
    want_cors = bool(api_env.pop("cors_for_fport", False))

    # 前端端口先定：后端跨域白名单要知道放行哪个来源
    fport = pick_port(fport_req)
    if fport != fport_req:
        say(f"[{tag}] 前端 {fport_req} 被占，改用 {fport}", YELLOW)
    if want_cors:
        api_env["CORS_ORIGINS"] = f"http://localhost:{fport},http://127.0.0.1:{fport}"

    bport = pick_port(bport_req)
    if bport != bport_req:
        say(f"[{tag}] 后端 {bport_req} 被占，改用 {bport}", YELLOW)
    env = os.environ.copy()
    env.update(api_env)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "web_api:app", "--host", "127.0.0.1", "--port", str(bport)],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    pump(tag, backend)
    say(f"[{tag}] 后端启动中（:{bport}）…", DIM)
    if not wait_until(lambda: http_ok(f"http://127.0.0.1:{bport}/api/health"), args.timeout, tag, backend):
        raise SystemExit(f"{RED}[{tag}] 后端 {args.timeout:.0f}s 内没起来，看上面的 [{tag}] 日志{RESET}")
    say(f"{GREEN}[{tag}] 后端就绪{RESET} http://127.0.0.1:{bport}/api/health")

    fenv = os.environ.copy()
    fenv["NEXT_PUBLIC_API_BASE"] = f"http://127.0.0.1:{bport}"
    fenv["NEXT_TELEMETRY_DISABLED"] = "1"
    npm = "npm.cmd" if os.name == "nt" else "npm"
    cmd = [npm, "run", "start" if use_prod else "dev", "--", "-p", str(fport)]
    front = subprocess.Popen(cmd, cwd=str(WEB), env=fenv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", shell=(os.name == "nt"))
    pump(f"{tag}-web", front)
    say(f"[{tag}] 前端启动中（:{fport}，{'生产' if use_prod else '开发'}模式）…", DIM)
    if not wait_until(lambda: http_ok(f"http://127.0.0.1:{fport}/", 3), args.timeout, f"{tag}-web", front):
        raise SystemExit(f"{RED}[{tag}] 前端 {args.timeout:.0f}s 内没起来，看上面的 [{tag}-web] 日志{RESET}")
    if front.poll() is not None:
        raise SystemExit(f"{RED}[{tag}] 前端进程刚起来就退了（端口冲突？），看上面的 [{tag}-web] 日志{RESET}")
    say(f"{GREEN}[{tag}] 前端就绪{RESET} http://127.0.0.1:{fport}")

    if warm_question:
        say(f"[{tag}] 预热一题（让模型与 SQLite 都进热态）…", DIM)
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{bport}/api/ask",
                data=json.dumps({"question": warm_question}).encode(),
                headers={"Content-Type": "application/json"},
            )
            t0 = time.time()
            with urllib.request.urlopen(req, timeout=180) as r:
                payload = json.loads(r.read().decode())
            say(f"[{tag}] 预热完成：{(time.time()-t0):.1f}s，{payload.get('tokens')} token，ok={payload.get('ok')}")
        except Exception as e:  # 预热失败不挡演示，但要喊出来
            say(f"[{tag}] 预热失败（{e}）——先别录，查一下", RED)

    return {"tag": tag, "bport": bport, "fport": fport,
            "url": f"http://127.0.0.1:{fport}", "backend": backend, "front": front}


def stop_all(insts: list) -> None:
    for i in insts:
        for p in (i["front"], i["backend"]):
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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend-port", type=int, default=8000)
    ap.add_argument("--frontend-port", type=int, default=3000)
    ap.add_argument("--dev", action="store_true", help="强制 next dev")
    ap.add_argument("--prod", action="store_true", help="强制 next start（必要时先 build）")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--warm", action="store_true", help="启动后先问一题预热（约 6k token/域）")
    ap.add_argument("--with-jaffle", action="store_true", help="再起第二域 jaffle 实例（:8001/:3001）")
    ap.add_argument("--timeout", type=float, default=180.0)
    args = ap.parse_args()

    preflight(args.with_jaffle)

    use_prod = args.prod or (not args.dev and build_fresh())
    if args.prod and not build_fresh():
        say("生产构建过期，先 build（约 40 秒）…", YELLOW)
        r = subprocess.run(["npm", "run", "build"], cwd=str(WEB), shell=(os.name == "nt"))
        if r.returncode != 0:
            raise SystemExit(f"{RED}npm run build 失败{RESET}")

    insts: list = []
    try:
        insts.append(boot("olist", args.backend_port, args.frontend_port, {}, args, use_prod,
                          "2017 年每月 GMV 是多少？" if args.warm else None))

        if args.with_jaffle:
            jaffle_env = {
                "REVIEWMIND_DB": "demo/jaffle_shop.db",
                "REVIEWMIND_CARD": "out/jaffle/schema_card.json",
                "GLOSSARY": "out/jaffle/glossary.json",
                "REVIEWMIND_METRICS": "out/metrics_jaffle.jsonl",
                "REVIEWMIND_EXAMPLES": "|".join(JAFFLE_EXAMPLES),
                "cors_for_fport": True,
            }
            insts.append(boot("jaffle", 8001, 3001, jaffle_env, args, use_prod,
                              "2024 年各月销售额是多少？" if args.warm else None))
    except BaseException:
        stop_all(insts)
        raise

    say("")
    say("=" * 58, GREEN)
    say("  可以录了", GREEN)
    for i in insts:
        extra = "   ← 换域镜头切这里" if i["tag"] == "jaffle" else ""
        say(f"  {i['tag']:<6} {i['url']}{extra}", GREEN)
    say(f"  示例题：{insts[0]['url']}/?q=2017 年每月 GMV 是多少？", GREEN)
    say("  Ctrl+C 停止全部前后端", DIM)
    say("=" * 58, GREEN)

    if not args.no_browser:
        try:
            webbrowser.open(insts[0]["url"])
        except Exception:
            pass

    try:
        while True:
            time.sleep(0.5)
            for i in insts:
                if i["front"].poll() is not None:
                    say(f"[{i['tag']}] 前端退出了，停", RED)
                    raise KeyboardInterrupt
                if i["backend"] is not None and i["backend"].poll() is not None:
                    say(f"[{i['tag']}] 后端退出了，停", RED)
                    raise KeyboardInterrupt
    except KeyboardInterrupt:
        say("\n收工，停子进程…", DIM)
    finally:
        stop_all(insts)


if __name__ == "__main__":
    main()
