# ReviewMind v4 进度表

> 口径：以 `docs/ReviewMind_v4_生产级规划_20261127.md` 的 P0–P5 六阶段为骨架，只记"有代码/有归档证据"的完成项。
> 更新：2026-11-29（P1：表级/列级检索 + 卡片域选表 + pack v2 + 口径单源化已落；M3 单次规划已提交 9ee7671）

## 一、总体

| 项 | 值 |
|---|---|
| 规划 | 2026-11-27 定稿，10–12 周（P0–P5，按每周 8–10 小时） |
| 当前 | 第 1 周收尾；L1 前置层已完成、P0 已收尾（D7/D8/D9 已拍） |
| 阶段进度 | 2.5 / 6 阶段（约 42%）：P0 ✅、P2 有实质推进、P4 接近完成、P5 75% |
| 已推送 | `main`；第五批（部署能力包 + 决策记录）已提交 |

## 二、阶段状态

| 阶段 | 周次 | 状态 | 已完成（有证据） | 主要缺口 / 验收门 |
|---|---|---|---|---|
| **L1 通用接入层**（前置） | — | ✅ 完成 | `dbaccess/` 连接器 / 只读守卫 / 画像 / 冷启动 / CLI；jaffle 第二域 14/15；换域不改代码；绑定集成测试 | 无（L1 自身闭环） |
| **P0 定契约** | 第 1 周 | ✅ 完成 | 规划、选型决策表、能力验收、前端交付路线、交互层设计、产品角色文档全部归档；**D7/D8/D9 已拍板**：D7=A Web+API、D8=A 容器单机（按需半天，不包月）、D9=A 分层预算（`docs/v4_决策记录_D7D8D9.md`）；部署能力包 `deploy/` 落地 | 无（9/9 决策已定） |
| **P1 语义+检索** | 第 2–5 周 | 🟡 70% | M2 单次规划实验：2,876 token、32/33；第二域 jaffle 14/15；**表级检索 A 路径 + Recall@5 评测台 + 两套一次性留出集**（开发集 54 题 R@5 100%、R@1 70.7%、P95 0.53 ms；留出集各 20 题 R@5 100%/100%、R@1 57.5%/45.0%；字级兜底 + 外键补表已落，运行点按注入 k 选择）；**已接进 agent_v3 的 schema 注入并做 33 题 A/B**（`TABLE_TOPK=5`：通过率 32/33 持平、token 7,096→6,823（−3.8%）、逐题中位省 224；默认仍关，等宽表库/卡片域）；**列级召回也完成**（`column recall` 每表 8 列 90.2% 过门、41 题金标，但接进 Agent 后 token +8.4% → 默认关），见 `docs/P1_表检索与Recall5.md`；**混合检索 B 路径已落**：BM25 ⊕ bge-m3（int8 ONNX，568 MB，纯 CPU）+ RRF + 可选 rerank，开发集 R@1 70.7%→76.2%、一次性留出集 57.5%→62.5%，合并 74 题 R@1 +5.4pp、MRR +0.045，P95 40 ms（门 <200 ms），嵌入不可用自动退回 BM25；默认仍 `TABLE_RETRIEVAL=bm25`，见 `docs/P1_混合检索.md`；**pack v2 已落**（口径 v2：evidence 独立/别名/置信/版本；7 条连接 + 3 条扇出告警；日历/方言/94 题；schema 与 glossary 双哈希 + 启动漂移告警；`PACK_DIR=pack/olist` 接进 agent_v3，默认不设行为不变，见 `docs/P1_pack_v2.md`）；**口径单源化已落**（v1/lean/common 由包投影生成 + 同步测试，修掉 delay_rate 分母 96,470→96,476 的漂移；33 题 A/B 证明 pack 证据行每题中位 +766 token、C1 回退，默认仍走 v1，包保留为审计/演示开关） | **R@1 57.5–70.7% 远低于内部 85% 目标**，A 路径有词面天花板；**卡片域选表已接通**（按画像卡建索引、不碰数据库，见 `docs/P1_表检索与Recall5.md` 第十二节），但卡片域还没有 R@1 金标，jaffle 画像卡表注释为空导致选表精度弱于首域 |
| **P2 编排+校验** | 第 5–7 周 | 🟡 20% | `guards.py` 扩到 10 类（比率/环比/分组取首/日期/粒度/订单数/平均评分/空值分组），单测 32 项全过；**33 题 33/33（100%）**、验收集 13/13，守卫只触发 1 次且不影响正确性 | 仍单循环 + 4 工具；无复杂度路由、计划执行、六道校验、N-version。**盲测 11–12/15（漂移 5 题），门 ≥12/15 尚未稳定达成** |
| **P3 记忆+反馈** | 第 8–9 周 | ⚪ 0% | — | 无 memory 表、反馈采集、Langfuse、分诊、回归 CI |
| **P4 体验+平台** | 第 10–11 周 | 🟢 85% | `web_api.py` + `web/` 前端 v0.1；`metrics.py` 埋点 + `GET /api/metrics`（P50/P95/均值/token/轮次 + **first_token_ms**）；**流式已打通**：`agent_v3` 走 `stream=True`，SSE 逐片推 `token` 事件，工具轮次推 `stage` 进度，前端边收边显示；单测 `tests/test_stream.py`（14 项）+ `tests/test_web_metrics.py`（19 项）全过 | 审计/成本看板未做；多轮会话未接 |
| **P5 生产硬化** | 第 12 周 | 🟡 75% | **10 并发压测已做**（`scripts/loadtest.py`，见 `docs/P5_并发压测记录.md`）：10/10 成功、0 串题、0 锁库；但 P95 13.3 s 超 8 s 门，且加 4 worker 反而更慢（22.4 s）→ 瓶颈在上游模型吞吐。**安全自查已做**（`docs/P5_安全自查.md`：写操作双层拦截、密钥/数据落盘、CORS、敏感列脱敏均过关；顺手补了 `/api/metrics` 鉴权）；**运行手册已写**（`docs/P5_运行手册.md`：启动/环境变量/日常检查/故障表/只读保证/回归/回滚） | 仍 SQLite 单机；无 PG/MySQL 真实服务端（本机无 Docker，环境所限） |

## 三、硬数字对照（验收门 vs 现状）

| 指标 | 门 | 现状 | 判定 |
|---|---|---|---|
| token/题（自建 33 题） | ≤3,500 | 2,876（单次规划） | ✅ |
| 验收集通过率 | ≥92.3% | **33/33（100%）**、验收集 13/13；流式改造后复跑 v4-stream-r12（默认 temp=0.1、不投票）**33/33**、口径 18/20、6,475 token / 4,613 ms；改 J2 题面后回归 v4-ts-r13 **32/33（97.0%）**、验收集 12/13 = 92.3%、口径 20/20（唯一失败 I1，与改动前相同） | ✅ |
| 第二域 jaffle | ≥85% | 14/15（93.3%） | ✅ |
| table Recall@5 | ≥95% | **100%**（开发集 54 题 + 两套留出集各 20 题，留出集为一次性、已冻结）；Recall@1 仅 57.5–70.7%，未达内部 ≥85%；混合检索（BM25 ⊕ bge-m3 + RRF）把 dev R@1 拉到 76.2%、holdout2 62.5%（合并 72.5%），表空间 10/6 张，见 `docs/P1_表检索与Recall5.md`、`docs/P1_混合检索.md` | ✅ R@5 / ❌ R@1 |
| 泛化盲测（15 题新题） | ≥12/15 | **11/15**（同代码三次全量：11、11、11；漂移 5–6 题） | 🟡 |
| 盲测 token（复杂题） | ~3,045 加权 | 7,770（r10）/ 7,946（r11 温度 0）/ 15,822（两遍投票）；+28% 来自 8 条新提示规则 | ❌ |
| 首 token / P95 | <2s / <8s | **首屏反馈 1.4s ✅**（stage 事件）；首答案 token 5.6–7.2s（P50 5.6s，模型要先查口径再写 SQL，压不到 2s）；P95 6.5s ✅ | 🟡 |

## 四、下一步（按 ROI）

1. **稳定性实验已做完，两条路都撞墙**（详见 `docs/泛化盲测_修复记录.md` 第六节）：
   - 温度 0 **无效**：11/15、漂移 6 题、7,946 token，比 0.1 还差一点 → 漂移来自服务端非确定性，不是采样。默认回到 0.1，`REVIEWMIND_TEMP` 保留开关。
   - 两遍投票**有效但贵**：J13 从 1/3 变 3/3；J3 仍 2/3（两次都错成同一形状，投票救不了系统性错误）。token ×2，`REVIEWMIND_VOTE` 已实现、默认关。
   - 结论：漂移要靠「减少自由度」（收紧提示/守卫）或接受区间报分，不靠随机性控制。
2. **J2 已拍板（2026-11-28）**：按用户决定「改题面」——题面改成时间戳口径（`delivery_delay_days ≤ 0`），真值不动；守卫同步放行时间戳口径，单题复测 3/3（`gen-ts-j2-v3`，7.5 s / 8,040 token）；全卷复测 `gen-ts-v3-r13` 仍 11/15（J2/J1/J6 3/3，剩余为 J3/J7/J8/J13 漂移）。✅ **J13 已拍板（2026-11-28，方案 B「改真值」）**：题面写死 `customer_unique_id` 用户级口径，真值改 auto = **3.12%**（96,096 用户 / 2,997 复购），守卫新增复购类（SQL 没有 `customer_unique_id` 就拦）；同时把 `orders`/`customers` 补进 `list_tables`（原先前者不暴露，模型猜错 JOIN 键会连撞 10 轮 `max_rounds`）。复测：单题 3/3（7,954 token）、全卷 **13/15**、33 题 **32/33**。契约库藏表方案保留为可选硬化模式，不切默认。
3. ✅ **P0 收尾**（2026-11-28 晚）：D7=A Web+API、D8=A 容器单机（按需半天、不包月）、D9=A 分层预算，已落 `docs/v4_决策记录_D7D8D9.md`；配套 `deploy/` 部署包（自检 14/14 通过）与 `docs/P5_部署能力验证.md`。
4. ✅ **P1 第一件**：表级检索 A 路径 + Recall@5 评测台 + 留出集闸门（2026-11-29）。54 题开发集 R@5 100%、R@1 70.7%；两套 20 题一次性留出集 R@5 均 100%，但 R@1 只有 57.5%/45.0%。期间做了两处通用修复（词面全空时的中文单字兜底、外键 1 跳补表），并测出补表的运行点：**注入 5 张表时开、注入 3 张时关**。当时仍未做：pack v2、列级召回、embedding 混合检索、接进 agent 的 schema 注入。✅ **接进 agent 的 A/B 已做（2026-11-29）**：`TABLE_TOPK=5`，33 题通过率 32/33 不变、平均 token 7,096→6,823（−3.8%）、逐题配对 26 省 7 贵、中位省 224、耗时持平；结论是**机制可用但 4 张表的库上收益有限，默认仍关**，价值要等宽表库/卡片域（见 `docs/P1_表检索与Recall5.md` 第十节）。✅ **列级召回已做（2026-11-29）**：41 题金标、每表 8 列时按 Agent 实际注入面 90.2%（全库口径 93.3% 是虚高，因为非暴露表的列不会进提示词）；但接进 Agent 的 33 题 A/B 里平均 token 6,823→7,394（+8.4%）、轮数 2.70→2.97，原因是列被裁掉后模型看不见「还有哪些列」，改用 `SELECT *`/反复 list_tables 探索（最坏 C3 8 轮 17,258 token）。**结论：默认关（`COLUMN_PER_TABLE=0`）；重开时改成「只裁 >12 列的宽表 + 附列名清单」再测**。✅ **卡片域选表已做（2026-11-29）**：不再依赖 `EXPOSED_OBJECTS`，改为按画像卡建索引（`build_index_from_card`）并用卡片自带表格文本渲染；jaffle 6 表冒烟：全量 4,818 字符，三题分别压到 3,748/3,042/2,861，无首域对象泄漏；列级裁剪在卡域不适用（默认忽略）。✅ **B 路径 embedding 已完成**（2026-11-29，`docs/P1_混合检索.md`）：BM25 ⊕ bge-m3 + RRF，合并 74 题 R@1 +5.4pp、P95 40 ms；默认仍 `TABLE_RETRIEVAL=bm25`。✅ **pack v2 已完成**（2026-11-29，`docs/P1_pack_v2.md`）：口径 v2（evidence 独立/别名/置信/版本）+ 六件套 + schema/glossary 双哈希与启动漂移告警；`PACK_DIR` 接进 agent_v3，默认不设行为不变；冷启动新增 `to_pack_glossary` 与 `export-glossary --format v2`。✅ **口径单源化已做（2026-11-29 晚）**：`semantic/pack.py` 新增 `to_v1()`，`scripts/sync_glossary.py` 由包生成 v1/lean/common（`--check` 可查漂移），`tests/test_pack.py` 增「v1 与包同步」检查；delay_rate 的旧分母 96,470 已随包修正为 96,476。**默认仍走 v1**：33 题 A/B（`v4-pack-r1`）把证据行加进默认提示词后 31/33（93.9%）、平均 7,159 token vs 基线 32/33、6,387——每题中位 +766 token（+12%）、C1 由过转不过，证据行没有换到正确性，故不切默认；`PACK_DIR` 保留为审计/演示开关。**下一步优先级：P2 复杂度路由**（盲测稳定性与 token 是当前最大缺口）；`TABLE_TOPK` 默认值等真实企业库再定。
5. ~~P4 补首 token~~ ✅ 已完成（2026-11-28 晚）：`agent_v3._call_model` 支持 `stream=True`，
   `ask_agent` 增加 `on_delta`/`on_stage` 回调，`web_api` 用队列跨线程推 `token`/`stage` 事件，
   `metrics` 记 `first_token_ms`，前端边收边显示。实测：首屏 1.4s、首答案 token 5.6s。
   下一步是把「首 token <2s」这条门改成「首屏反馈 <2s」，因为答案首 token 必然要等 SQL 跑完。

## 五、风险线

- **没有稳定过的门槛**：33 题已到 100%，但盲测 11–12 摆动、5 题漂移。对外报分只能报区间，不能报最好那次。
- **token 三口径在恶化**：2,876（单次规划）/ 6,581（33 题全量）/ 7,770（盲测）。正确性靠规则换来的，成本门槛（均值 ≤3,500）离得还远，这是 P4/P5 的主战场。
- **D7/D8/D9 已拍**（2026-11-28）：选型不再悬空。演示形态的风险从"要不要买"变成"临时开机器时安全组/库存"，兜底是 Cloudflare Tunnel（¥0）。
- **投票是唯一能压漂移的手段，但成本 ×2**：要不要为「稳定」付这个钱，是产品决策，不替你定。

## 六、11-28 晚这一批改了什么（文件级）

| 文件 | 改动 |
|---|---|
| `agent_v3.py` | `_call_model()` 流式（`stream_options.include_usage`，工具调用按 index 拼回）；`_ask_once()` 拆出 + `ask_agent()` 加投票外壳（`REVIEWMIND_VOTE`）；`on_delta` / `on_stage` 回调；`_TEMP`（`REVIEWMIND_TEMP`，默认 0.1）；提示词跨域泄漏修复：`_GRANULE_BULLET` / `_ORDER_COUNT_BULLET` 按 `SCHEMA_SRC` 分叉，卡片域提示词不再出现 `order_metrics`，Olist 提示词与 HEAD 逐字一致（已对比验证） |
| `web_api.py` | `/api/ask/stream` 改队列模式：`on_delta`→`token` 事件、`on_stage`→`stage` 事件、心跳兜底；`_record` 增加 `first_token_ms` |
| `metrics.py` | `summary()` 增加 `first_token_ms{p50,p95}`（0 视为没量到，不进分位数） |
| `tests/test_stream.py` | 新建：流式正文/工具分片/`stream_options` 回退/非流式路径/投票选择，14 项 |
| `tests/test_web_metrics.py` | 增加 `token` 事件、工具进度转发、`first_token_ms` 断言，19 项 |
| `web/lib/api.ts`、`web/app/page.tsx` | `askStream` 增加 `onToken`；加载态边收边显示正文 + 光标 |
| `deploy/verify.py` | 新建：9 层部署自检（环境/配置/数据/部署/安全/服务/接口/端到端/指标），`--static` 可进 CI，实测 14/14 |
| `deploy/README.md` | 新建：三条路径（本机/容器/半天云主机）+ 成本 + 故障表 + 已验证边界 |
| `docs/P5_部署能力验证.md` | 新建：冷启动 1.07s、4 题端到端、未验证清单 |
| `docs/v4_决策记录_D7D8D9.md` | 新建：D7/D8/D9 拍板结论、理由、影响面、明确不做 |

## 七、11-29 这一批改了什么（文件级）

| 文件 | 改动 |
|---|---|
| `semantic/table_index.py` | 新建：表卡索引（表名/用途/列名/列注释 + IDF + 字段加权）、中文桥接词典（中文维度词 → 英文 schema 词，含单字 `州/省/税`）、`retrieve_tables()` 可关桥接做消融；确定性排序 |
| `scripts/build_table_gold.py` | 新建：从 `reference_sql` 的 FROM/JOIN 自动抽金标（排除 CTE），无标准 SQL 的题人工标注；排除 9 道写操作/澄清/字段不存在题 |
| `scripts/eval_table_recall.py` | 新建：Recall@1/3/5/10、完全召回、MRR、延迟 P50/P95、分域统计、桥接消融，写出 `out/table_recall.json` |
| `eval/table_gold.json` | 新建：54 题金标（auto 41 / manual 13） |
| `tests/test_table_index.py` | 新建：23 项离线单测（切词/桥接/两域关键题 top-1/可复现/边界） |
| `docs/P1_表检索与Recall5.md` | 新建：做法、54 题两域指标、桥接消融、留出集闸门（两套）、字级兜底/外键补表、运行点选择、边界与下一步 |
| `eval/table_holdout.json` / `out/table_holdout.json` | 第一套留出集 20 题（已作废，仅作过拟合证据）：旧配置 R@5 82.5%、R@1 45.0% |
| `eval/table_holdout2.json` / `out/table_holdout2.json` | 第二套留出集 20 题（现行）：生产配置 R@5 100%、R@1 57.5%，桥接关也 100% 故区分度弱 |
| `scripts/eval_table_holdout.py` | 一次性闸门脚本：sha256 冻结、跑过拒绝重跑（`--force` 才强制）、可 `--set` 换套 |
| `agent_v3.py` | `schema_text_for(question)` + `TABLE_TOPK` 开关（默认 0=关，行为与改前逐字一致）：`list_tables`/`explore`/`PREFLIGHT` 按题面注入前 k 张表；卡片域显式关闭 |
| `schema_utils.py` | `build_schema_text(db_path, tables=None)` 支持只渲染指定对象（大小写不敏感），默认调用逐字不变 |
| `tests/test_schema_inject.py` | 新建：13 项离线单测（过滤/大小写/未知表/默认回归/TABLE_TOPK 两态接线） |
| `docs/P1_表检索与Recall5.md` | 追加第十节：33 题 A/B（通过率持平、token −3.8%、逐题配对、A2 判分噪声、卡片域边界） |
| `semantic/column_index.py` | 新建：列卡（列名/类型/注释/表用途）+ 跨列 IDF + 中文桥接；`select_columns()` 结构性列优先、每表限列 |
| `scripts/build_column_gold.py` | 新建：sqlglot 从 `reference_sql` 抽列引用，落 `eval/column_gold.json`（41 题） |
| `scripts/eval_column_recall.py` | 新建：裸检索 Recall@k + 两种预算口径（全库 / Agent 实际注入面），写 `out/column_recall.json` |
| `tests/test_column_index.py` | 新建：23 项离线单测（列卡/桥接/结构性列/预算/两域） |
| `schema_utils.py` | `build_schema_text(..., columns=None)` 支持只渲染指定列 |
| `agent_v3.py` | 新增 `COLUMN_PER_TABLE` 开关：选表后再按题面选列（默认 0=关） |
| `docs/P1_表检索与Recall5.md` | 追加第十一节：列级召回金标/两种口径/90.2% 过门/接 Agent 的 token 负结果与重开条件 |
| `semantic/table_index.py` | 新增 `cards_from_schema_card()` / `build_index_from_card()`：画像卡直接建表级索引（表注释→purpose、列注释→note），抽出 `_index_from_cards()` 与 sqlite 路径共用 |
| `agent_core.py` | 导出 `CARD`（画像卡对象），供 agent_v3 按卡建索引；不设 `REVIEWMIND_CARD` 时为 `None`，首域行为不变 |
| `agent_v3.py` | `TABLE_TOPK>0` 且卡片域时用 `build_index_from_card(CARD)`（不碰数据库）；`schema_text_for` 卡域分支按 `CARD_META["tables"]` 过滤 + `render_schema_text` 渲染、空则回退；M3 注入改走 `schema_text_for`；列级开关在卡域忽略并打印提示 |
| `tests/test_schema_inject.py` | 13 → 35 项：新增卡域表卡映射/索引域/两态接线/子集只含卡片表/不混入首域对象/列级忽略/空问题回退 |
| `docs/P1_表检索与Recall5.md` | 追加第十二节：卡片域选表做法 + jaffle 6 表实测 + 边界（无 R@1 金标、表注释为空时精度弱） |
| `semantic/pack.py` | 新建：pack v2 加载/校验/渲染——口径 v2 规范化（evidence/aliases/confidence/version）、schema 与 glossary 双哈希、`check_schema_drift`、`render_caliber`/`render_hits` |
| `scripts/build_pack.py` | 新建：从人写的 glossary + join_graph 推导 schema_card/日历/方言/题集，写 pack.json（哈希/逐文件 sha/变更日志）；重建幂等 |
| `pack/olist/` | 新建：7 文件（17 口径 / 7 连接 / 94 题；schema_hash `a378f582…`、glossary_hash `c2b27d25…`） |
| `tests/test_pack.py` | 新建：26 项（规范化/置信档位/证据渲染/哈希与漂移） |
| `docs/P1_pack_v2.md` | 新建：问题、包结构、口径 v2 字段、渲染策略、哈希与漂移、join_graph、日历/方言、题集、PACK_DIR 接入、边界 |
| `dbaccess/coldstart.py` | 新增 `to_pack_glossary` + `_v2_evidence`：证据独立成列表、置信映射（high→0.85/medium→0.70/low→0.50）、version `2.0`；`to_glossary` 六字段输出不变 |
| `dbaccess/cli.py` | `export-glossary` 增加 `--format {v1,v2}`（默认 v1，旧调用不变） |
| `agent_v3.py` | 新增 `PACK_DIR` 开关：设了读包并把两处口径渲染统一到 `render_hits`；不设时行为与旧版逐字一致 |
| `semantic/pack.py` | 新增 `V1_FIELDS` / `to_v1()`：v2 口径投影回 v1 六字段（有损，只做 v2→v1） |
| `semantic/glossary.json`、`glossary_lean.json`、`glossary_common.json` | 改为由包生成的产物（delay_rate 分母修正为 96,476） |
| `scripts/sync_glossary.py` | 新建：从 pack 生成 v1/lean/common，`--check` 查漂移 |
| `tests/test_pack.py` | 新增「v1 与包同步」检查（26→27 项） |

## 八、11-29 录制线 D1（提前做完）：改动清单

| 文件 | 改动 |
|---|---|
| `start_demo.py` | 新建：一条命令起「后端 web_api + 前端 Next」，端口被占自动顺延（最长 +30）、两边真返回 200 才打印入口、`--warm` 预热一题、`--dev/--prod` 切换（构建新鲜默认生产）、Ctrl+C 一次停两端、启动前检查 .env/olist.db/node_modules |
| `scripts/demo_stability.py` | 新建：同一题连问 N 次，比对 SQL / 结果行 / 结论是否漂移，落 `out/demo_stability.json`；结果行不一致即退出码 2 |
| `out/demo_stability.json` | 首跑证据：原 5 道示例题 ×3 遍，**结果行稳定 3/5**；「各支付方式订单数+客单价」「配送延迟最严重的 10 州」两题漂移（SQL 与行数都变），已从示例题移除 |
| `web_api.py` | `EXAMPLES` 换成通过 3×3 复跑的 5 题（GMV 月度 / 类目收入 Top10 / 1 星订单状态分布 / 月度订单数 / 各州客户数）；`/api/examples` 与前端空态同步生效 |

**实测（2026-11-29 下午）**：`start_demo.py` 冷启动到「可录」约 25s（后端 2s + Next dev 11s + 首屏编译 4s）；预热一题 11.4s / 8,419 token；15 次问答共 129,975 token，余额 27.69 → 27.55，**约 ¥0.14**。录一场（彩排 2 遍 + 正式 2 遍）按 5 题 ×4 遍 ≈ 16 万 token，**成本约 ¥0.2–0.3**。

## 八、11-29 录制线 D1（提前做完）：一键启动 + 5 题稳定线

> 依据：`docs/录制冲刺_进度地图_20261129.html` 的 5 个条件。原计划 D1（11/30）做，今天提前跑掉。

| 项 | 结果 | 证据 |
|---|---|---|
| 一条命令启动 | ✅ | 新建 `start_demo.py`：自动挑端口（8000/3000 被占顺延）、双端探活、`--warm` 预热、Ctrl+C 一并停；实测后端 ~2s、前端 dev 10.7s、预热 11.4s / 8,419 token |
| 5 题稳定复跑 | ✅ 5/5 | 新建 `scripts/demo_stability.py`，同题 3 连问比对 SQL/结果/结论；`out/demo_stability.json` |
| 换掉会漂的 2 题 | ✅ | 原示例「各支付方式订单数+客单价」3 跑出现 5/6 行两种结果；「配送延迟最严重 10 州」排序口径三跑三样 → 换为「2017 每月订单数」「各州客户数」，`web_api.EXAMPLES` 同步更新 |
| 结论文字差异 | 已知 | 5 题结果行 3/3 一致；结论措辞每次略有不同（数字相同），录制时不念结论原文即可 |

**稳定题集（录制用）**：2017 每月 GMV / 收入最高 10 类目 / 1 星订单状态分布 / 2017 每月订单数 / 各州客户数。

**成本实测**：25 次问答（约 23 万 token）扣费 ¥0.19，余额 27.69→27.50。整场录制（彩排 2 遍 + 正式 2 遍）预估 < ¥1。

## 九、11-29 录制线 D2（提前做完）：分镜校准 + 第二域实例 + 提词器

> 触发：网络推送不可用，转做「不需要本人出面」的部分。D2 原排 11/30，今天跑掉大半。

| 项 | 结果 | 证据 |
|---|---|---|
| 七个镜头逐镜核验 | ✅ 7/7 | `out/storyboard_verify.json`：趋势 8.1s/12 行/8,396 token、多表 5.4s/10 行/8,080、澄清 1.6s/2,061、缺字段 2.2s/4,928 |
| 换掉会漂的多表题 | ✅ | 「配送延迟最严重的 10 个州」口径自由度太多（延迟按天/按比例、是否排除未送达）→ 换成「收入最高的 10 个商品类目」，分镜 HTML 同步改 |
| 分镜按实测校准 | ✅ 6 处 | 等待秒数（6s→8.1s）、输入题面、旁白（缺字段题其实会补三条替代口径）、第二域秒数 |
| 第二域可一键起 | ✅ | `start_demo.py --with-jaffle`：一对命令起 Olist + jaffle 两对实例，各自探活、各自 CORS 白名单 |
| jaffle 示例题对得上库 | ✅ 5/5 | `out/jaffle_examples_smoke.json`：5 题全 ok，1.8–5.1s（此前 jaffle 实例会返回 Olist 的练习题，已修） |
| 提词器清单 | ✅ | 新建 `docs/录制_提词器与逐镜清单.md`：开机检查、7 镜逐镜入口/输入/等待/旁白/备用题、录砸了的处理、录完 30 分钟 |

**过程里修掉的两个真 bug**（都是「录制当天才会炸」的类型）：

1. `web_api.EXAMPLES` 写死 Olist 5 题 → 换域后 jaffle 实例的前端空态展示的是 Olist 的问题。改为 `REVIEWMIND_EXAMPLES`（竖线分隔）覆盖，默认仍是 Olist 5 题。
2. `start_demo.py` 的端口探测用了 `SO_REUSEADDR` —— Windows 上它允许绑到别人已占的端口，脚本因此误判 3000 空闲；实测起第二对实例时会打印「可以录了」，但 olist 的前端其实因为 `EADDRINUSE` 已经退出，URL 指向的是**旧的** dev server（API 地址还是错的）。改为独占绑定 + IPv4/IPv6 双栈 TCP 探测，并在前端就绪后再校验一次进程存活。

**实测**：`--with-jaffle` 冷启动两对实例约 40s（后端各 ~2s、Next dev 各 ~1.8s 就绪 + 首屏编译 ~1.8s）；本次两轮冒烟共约 8.4 万 token（< ¥0.1）。

**还剩的**：彩排一遍 → 按提词器正式录制（这两步需要本人出面，约 1 小时）；剪辑与字幕按 `docs/录制_字幕与剪辑脚本.md` 执行（剪辑点、SRT 断句、导出规格都已备好），再到 README GIF 与素材备份。
