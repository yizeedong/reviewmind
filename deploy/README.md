# 部署包（deploy/）

这个目录只回答一个问题：**换一台机器、换一个人，凭什么能在 30 分钟内把它跑起来，并且证明跑对了。**

不是"设计上能部署"，是"跑一条命令就能看见哪层断了"。

```
deploy/
├── verify.py    # 部署自检：环境/配置/数据/部署/安全/服务/接口/端到端/指标，9 层一次跑完
└── README.md    # 本文件：三条部署路径 + 证据清单 + 成本 + 故障表
```

---

## 0. 三条路径，按场景选

| 场景 | 路径 | 成本 | 上手时间 | 验证程度 |
|---|---|---|---|---|
| 自己开发 / 本地演示 | **A. 本机 Python** | ¥0 | ~5 分钟 | 已实测（见 `docs/P5_部署能力验证.md`） |
| 给别人复现 / 交付 | **B. Docker Compose** | ¥0 | ~15 分钟 | 静态检查通过；本机无 Docker，未实机构建 |
| 对外演示 / 录视频 | **C. 半天按量云主机** 或 **Cloudflare Tunnel** | ¥0–3 | ~30 分钟 | 未实机（不下单也能证明能力，理由见第 5 节） |

> 结论先说：**目标是"证明有能力"，不是"长期挂着跑"**。所以不买包月、不签年付；
> 真要对外演示，按量开半天、录完就释放，成本个位数。

---

## 1. 路径 A：本机（Windows / macOS / Linux 同一套命令）

```bash
# 1) 依赖
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2) 配置（.env 不入库）
cp .env.example .env        # 填入 DEEPSEEK_API_KEY

# 3) 数据（仓库不带 91MB 的 olist.db）
#    把 Kaggle Olist 的 9 个 CSV 放到 data/raw/，然后：
python import_olist.py

# 4) 一条命令自检（会自己起服务、打接口、跑一道题、读指标，跑完关掉）
python deploy/verify.py

# 5) 正式起服务
python -m uvicorn web_api:app --host 127.0.0.1 --port 8000
# 前端（可选）
cd web && npm ci && npm run dev     # http://127.0.0.1:3000
```

自检通过的样子（本机实测）：

```
[✓] 环境  Python 版本        3.12.16 (Windows)
[✓] 环境  运行时依赖          7/7 可导入
[✓] 配置  .env 存在          .env
[✓] 配置  DEEPSEEK_API_KEY   已设置（不打印值）
[✓] 数据  olist.db          91MB，8 表
[✓] 部署  Dockerfile 结构    4/4 关键项
[✓] 部署  compose 服务定义    api + web 两服务
[✓] 安全  密钥未入库          只在 .env.example 里留模板
[✓] 服务  冷启动 + 探活       1071ms
[✓] 接口  /api/health        HTTP 200
[✓] 接口  /api/examples      5 条示例
[✓] 端到端 /api/ask          9310ms，7716 token，12 行，SQL=有
[✓] 指标  /api/metrics       HTTP 200
合计：13 通过 / 0 失败 / 0 警告 / 1 跳过
```

---

## 2. 路径 B：Docker Compose

前置：装 Docker Desktop（Windows）或 docker + compose 插件（Linux）。

```bash
# 根目录准备好 .env（DEEPSEEK_API_KEY；对外演示再加 ACCESS_CODE）
docker compose up -d --build

curl http://127.0.0.1:8000/api/health     # {"ok":true,...}
open http://127.0.0.1:3000                # 前端
docker compose logs -f api                # 看日志
docker compose down                       # 收工
```

镜像里已经带了三样东西，避免"换台机器就起不来"：

- `HEALTHCHECK` 打 `/api/health`（30s 一次，20s 宽限），容器状态能直接看出死活；
- `olist.db` 挂卷只读，换库不用重建镜像；
- `out/` 挂卷，指标落盘不随容器重建丢失。

`.dockerignore` 已排除 `web/node_modules`、`data/raw`、`*.db` 等大件。

> ⚠️ 本机没有 Docker，**镜像构建与容器启动未实机验证**，只做了 Dockerfile/compose 静态检查（4/4 关键项、api+web 两服务）。
> 这点写在 `docs/P5_部署能力验证.md` 的"未验证"里，不冒充。

---

## 3. 路径 C：半天按量云主机（真要对外演示时）

**成本（2026-11 口径，以控制台实时价为准）**

| 方案 | 单价 | 半天 | 一天 | 说明 |
|---|---|---|---|---|
| 阿里云 ECS 经济型 e，2C4G，按量 | ¥0.225/小时 | **≈ ¥2.7** | ≈ ¥5.4 | 演示够用 |
| 阿里云 通用算力 u1，2C4G，按量 | ¥0.351/小时 | ≈ ¥4.2 | ≈ ¥8.4 | 稍贵 |
| 腾讯云轻量 2C2G 包月 | ¥48/月 | — | — | 只有"长期活着"才值 |
| **Cloudflare Tunnel + 本机** | ¥0 | **¥0** | ¥0 | 公网 HTTPS 直通本机，不买服务器 |

步骤（路径 C1，云主机）：

1. 控制台开一台 2C4G 按量实例，**用完释放**（不是关机，关机也算盘钱）；
2. 安全组只放 22 和自己要用的端口（80/443 或 8000），别开全网；
3. `git clone` → `cp .env.example .env` 填 key → 设 `ACCESS_CODE`（公网必设）；
4. `docker compose up -d --build`（或路径 A 的命令 + systemd/screen 兜底）；
5. `curl /api/health` 通过后，`python deploy/verify.py --base http://<公网IP>:8000` 复核；
6. 演示完 `docker compose down` + 释放实例。

路径 C2（零成本，公网 HTTPS 但不买服务器）：

```bash
# 本机起服务后
cloudflared tunnel --url http://127.0.0.1:8000
# 得到 https://xxx.trycloudflare.com，浏览器可直接开
```

适合录视频/临时给一个人看；缺点是域名随机、依赖本机不断网。

---

## 4. 自检脚本覆盖什么

`deploy/verify.py` 按"部署真会断的地方"分层，任何一层红，就知道该修哪：

| 层 | 检查 | 失败时最可能的原因 |
|---|---|---|
| 环境 | Python ≥3.10；7 个依赖可导入 | 没建 venv / 少装 `uvicorn[standard]` |
| 配置 | `.env` 存在；`DEEPSEEK_API_KEY` 非空（只判存在，不打印） | 忘了 copy / key 是占位符 |
| 数据 | `olist.db` 存在、可只读打开、8 张表齐 | 没跑 `import_olist.py` |
| 部署 | Dockerfile 4 项结构、compose 两服务、本机 docker 是否存在 | 改了 compose 没同步 |
| 安全 | `git ls-files` 里没有 `.env` | 误把密钥提交了 |
| 服务 | 冷启动 + `/api/health` 探活（默认 90s 上限） | 端口占用 / 依赖装错 |
| 接口 | `/api/health`、`/api/examples` | 路由被改 |
| 端到端 | `/api/ask` 跑一道真题：ok、SQL、行数、token、agent 懒加载后就位 | key 无效 / 上游超时 / 口径库坏 |
| 指标 | `/api/metrics` 可读（设了口令则 401 也算正常） | 指标文件不可写 |

常用参数：

```bash
python deploy/verify.py --static                  # 不联网、不起服务（CI 里跑这个）
python deploy/verify.py --base http://ip:8000     # 服务已起，只打接口
python deploy/verify.py --no-ask                  # 省 token，不跑题
python deploy/verify.py --demo 5                  # 跑 5 道示例题，输出 Markdown 表
python deploy/verify.py --json out/verify.json    # 结果落盘，给验收留证据
```

退出码：`0` = 无 FAIL（SKIP/WARN 不算失败），`1` = 有 FAIL。可以直接进 CI。

---

## 5. 已验证 / 未验证（诚实边界）

**已实测**（证据见 `docs/P5_部署能力验证.md`）：

- 本机冷启动 1.07 s 探活成功；`/api/health`、`/api/examples` 200；
- `/api/ask` 端到端 3 题全对：5.07 s / 5.42 s / 5.40 s，7.3–7.7k token，结果行数 12/10/5；
- 10 并发压测 10/10 成功、0 串题、0 锁库（`docs/P5_并发压测记录.md`）；
- 密钥未入库、写操作双层拦截、CORS 白名单、指标接口鉴权（`docs/P5_安全自查.md`）。

**未验证**（环境所限，写清楚不装）：

- `docker build` / `docker compose up` 实机（本机无 Docker）；
- 云主机实机与公网 HTTPS（不下单；路径 C 已给到可执行步骤）；
- PostgreSQL / MySQL 真实服务端（只做了方言与单测级验证）；
- 多副本 / 反向代理 / 域名备案（当前形态不需要）。

---

## 6. 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| `/api/health` 返回 `agent_loaded:false` 但 `ok:true` | 懒加载，还没人问过问题 | 正常；问一道题后变 true |
| `500 后端不可用` | `.env` 没 key / 口径库 JSON 坏 | 看 `import_error` 字段原文 |
| `database is locked` | 有人在写库（应只读） | 确认只挂只读连接；`verify.py` 会用 `mode=ro` 打开 |
| 前端请求被 CORS 拦 | 部署域名没进白名单 | 设 `CORS_ORIGINS=https://你的域名` |
| 端口被占 | 上次 uvicorn 没退 | `netstat -ano | findstr :8000` 后 kill |
| 首次请求特别慢 | 冷启动 + 模型首包 | 预热一次 `/api/ask` 再演示 |
