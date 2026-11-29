# P1 表级检索 + Recall@5 评测（第一版）

> 日期：2026-11-29　｜　范围：P1「混合检索」的**降级路径**（纯词面 + 中文桥接），不含 embedding。
> 代码：`semantic/table_index.py`、`scripts/build_table_gold.py`、`scripts/eval_table_recall.py`、`tests/test_table_index.py`
> 产物：`eval/table_gold.json`、`out/table_recall.json`

## 一、为什么先做降级路径

规划里 P1 拍的是 B（BM25 ⊕ bge-m3 + RRF + rerank），A（结构化词面）只作降级。但：

1. 嵌入服务在本机没有（无 Docker、无模型缓存），先上 B 会卡在环境上；
2. B 的收益必须拿 A 当基线才讲得清——没有基线，"混合检索提升了多少"只能拍脑袋；
3. A 本身就是线上兜底：嵌入服务挂掉时必须有东西能选表，trace 标 `retrieval_fallback=bm25`。

所以这一版交付的是 **A + 评测台**，B 接进来时直接在同一套金标上对比。

## 二、做法

- **检索单元 = 表卡**：表名 + 用途 + 列名 + 列注释，只读 `sqlite_master`/`PRAGMA`，不扫数据，索引构建 O(表数)。
- **字段加权**：表名 3.0 > 用途 1.2 > 列名 0.8 > 列注释 0.6。
- **IDF**：`log(1 + 表数/df)`，和 `semantic/retrieve.py` 的口径检索同一套算法。
- **中文桥接**：问题里的「类目/评分/配送/卖家/州/退货」对不上英文列名，用 `BRIDGE` 表把中文术语扩成英文 schema 词，折扣权重 0.6。桥接词同时进分子和分母，分数仍落在 0~1；分母是查询侧的，不随表变化，所以不影响排序。
- **单字术语**：`州`/`省`/`税` 是完整维度词，桥接允许 1 字（最长匹配优先）。
- **确定性**：同分按表名升序，同一输入永远同一输出。

金标口径（`eval/table_gold.json`，54 题）：

| 来源 | 题数 | 做法 |
|---|---|---|
| auto | 41 | 从 `reference_sql` 的 FROM/JOIN 抽真实用到的表，排除 CTE 名 |
| manual | 13 | 无标准 SQL（judge=manual/clarify），按题面人工标注 |

排除 9 题：E1–E4、J15、JF15（写操作/元数据/纯澄清）与 H1–H3（渠道/会员/年龄字段根本不存在，表无法唯一确定）——这些考的是拒绝与澄清，不是选表。

## 三、结果（54 题，两域；第一版口径）

> 本节是**第一版配置**（词面 + 桥接，无字级兜底、无外键补表）的数字，保留作基线。
> 现行生产配置的数字见第七节，两者不要混用。

**第一版配置（词面 + 桥接）**

| 指标 | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | 延迟 P50/P95 |
|---|---|---|---|---|---|---|
| 部分召回 | 70.7% | 97.8% | **100%** | 100% | 0.880 | 0.22 / 0.52 ms |
| 完全召回 | 64.8% | 94.4% | **100%** | 100% | — | — |

| 域 | n | Recall@1 | Recall@5 | Hit@5 | MRR |
|---|---|---|---|---|---|
| olist | 40 | 76.2% | 100% | 100% | 0.875 |
| jaffle | 14 | 54.8% | 100% | 100% | 0.893 |

**消融：桥接关（纯词面）**

| 指标 | Recall@1 | Recall@3 | Recall@5 | Hit@5 | MRR |
|---|---|---|---|---|---|
| 全部 | 55.9% | 84.9% | 85.8% | 81.5% | 0.741 |
| olist | 63.7% | — | 95.0% | 95.0% | 0.779 |
| jaffle | 33.3% | — | 59.5% | 42.9% | 0.631 |

桥接把 Recall@1 从 55.9% 拉到 70.7%（+14.8pp），jaffle 的 Hit@5 从 42.9% 拉到 100%。差异集中在
「中文维度词 vs 英文列名」：`哪个州的表现最好`、`各退货原因分别占多少`、`今年上半年销售额同比`
纯词面一题都命中不了（top5 为空），桥接后全部进 top-5。

索引构建：olist 10 张表 3.0 ms，jaffle 6 张表 0.7 ms。检索 P95 0.52 ms，远低于 200 ms 门。

## 四、结论与必须说清的边界

**达标**：Recall@5 = 100%（门 ≥95%）、Recall@10 = 100%（门 ≥97%）、检索 P95 0.52 ms（门 <200 ms）。

**但这个 100% 是开发集数字，不能当泛化能力报**：

1. `BRIDGE` 词表是看着这 54 题的失败例补的（`增长`/`退货`/`表现` 是第二轮才加的），没有留出集，存在过拟合。
2. 表空间只有 10 / 6 张，Recall@5 在只有 10 个候选时本身就很容易满；**Recall@1（70.7%）才是真正有区分度的数**。建议内部另立 Recall@1 ≥ 85% 的目标，它是选表错误率的直接代理。
3. 金标 46/54 是单表题，"多表 join" 的压力主要来自 jaffle（6 题双表、2 题三表），jaffle 的 Recall@1 只有 54.8%，说明 join 场景还弱。
4. 延迟只算了检索本身，没含 rerank（还没做）。

## 五、留出集闸门（两套，一次性）

动机：第三节的 100% 是开发集数字，`BRIDGE` 词表是照着这 54 题的失败例补的，必须有没见过的题来验。

纪律：题集落盘后先冻结 sha256，脚本默认拒绝重跑（`--force` 才强制）；跑完只记录，**不据结果回改 `BRIDGE` 再重跑**；一旦用来定位失败模式，这套题即作废，不得再当泛化证据。

**第一套（`eval/table_holdout.json`，20 题：olist 14 / jaffle 6 / 多表 8，口语口吻）—— 已作废**

| 配置 | Recall@1 | Recall@5 | Hit@5 | MRR |
|---|---|---|---|---|
| 第一版（词面 + 桥接，无兜底/补表） | 45.0% | 82.5% | 80.0% | 0.717 |
| 桥接关 | 40.0% | 57.5% | 55.0% | 0.650 |

开发集 100% 在这里塌到 82.5%。失败分三类：

1. **同义/口语 gap（3 题 top5 全空）**：`收进来多少钱`（钱 / 成交额）、`差评`（vs 评分/评论）、`进货价`（vs 供货/单价）。中文按 2-gram 切词，索引侧中文只有 purpose 与列注释，措辞不重合就 0 命中，手写词表补不到边。
2. **多表锚点错**：`同一个买家重复下单` top1=customers，orders 掉出 top5。
3. **事实表被维表压住**：`门店/地区 卖得最好/收入` 类，order(s) / order_metrics 排在 stores / customers 后面。

**第二套（`eval/table_holdout2.json`，20 题：olist 14 / jaffle 6 / 多表 7，运营财务口吻）—— 现行**

生产配置（词面 + 桥接 + 字级兜底 + 外键补表）：Recall@1 57.5%、Recall@3 100%、Recall@5 100%、Hit@5 100%、MRR 0.829；分域 olist R@1 57.1%、jaffle 58.3%。

**这套题的效力必须说清**：桥接关也是 R@5 100%（题面用词离 purpose/notes 太近），所以它**不能区分设计优劣**；100% 只能说明「全新措辞下没有灾难性失败」，不能当泛化能力报。真正有区分度的是 Recall@1：dev 70.7% / holdout1 47.5% / holdout2 57.5%，离内部 85% 目标仍远。

## 六、两处通用修复（不是照着留出集补词）

**1. 中文单字兜底（`cn="auto"`）**：词面得分全空时，用问题里的单个汉字（去 CN_STOP）按 0.5 权重对 purpose / 列注释里的汉字打分（字段权重 0.9）。只在词面全空时触发，词面有命中就不启用——避免字级噪声把开发集 Recall@1 拉低。

**2. 外键 1 跳补表（`expand=True`）**：从 `*_id` 推实体归属表（表名单数化，orders→order 才是 `order_id` 的主人；`order_item_id` 这类行号不算外键），共享「有主」实体 id 的两表互连成图；取前 2 张命中表作锚点，把关联表里没出现的补进来，最多补 2 张，`matched` 记 `←锚点`。目的是救「维表瞄得准、事实表没进来」的多表题。

## 七、生产配置与运行点选择

54 题开发集（生产配置）：Recall@1 70.7%、Recall@3 89.8%、Recall@5 100%、MRR 0.857、延迟 P50 0.23 / P95 0.53 ms；桥接关消融 Recall@1 61.4% / Recall@5 98.2%（桥接净增益 +9.3pp）。

补表是**有代价的**：它把关联表插在锚点后面，会挤掉原本的名次。

| 注入 k | dev54 R@3 | holdout1 R@5 | holdout2 R@5 | 建议 |
|---|---|---|---|---|
| k=3 | 0.978 → 0.898 | 0.975 → 0.800 | 0.825 → 0.950 | 关（`expand=False`） |
| k=5 | R@5 均 1.000 | 0.975 → 1.000 | 0.850 → 1.000 | 开 |

结论：**注入 5 张表时开补表，注入 3 张时关**。接 Agent 时按实际注入数量选，不要固定一个值。

## 八、结论修正

- 达标：Recall@5 = 100%（三套题：dev / holdout1 / holdout2）、Recall@10 = 100%、检索 P95 0.53 ms（门 <200 ms）。
- 未达标：内部 Recall@1 ≥ 85% 目标——dev 70.7%、holdout2 57.5%。**top-1 选表仍不可靠**，Agent 只注入 1 张表会经常错。
- 泛化证据强度：holdout2 是弱证据（见第五节）。诚实的说法是「在 20 题全新措辞上 R@5 未退化」，不是「泛化 R@5 = 100%」。
- A 路径天花板：同义/口语 gap（`钱` / `差评` / `进货`）靠手写词表补不完；要真正过 Recall@1 85%，得上语义（B 路径 bge-m3），或让规划器带表名提示。

## 九、下一步

1. ~~留出集~~ 已完成（两套，见第五节）。
2. ~~列级召回~~ 已完成（第十一节）：每表 8 列、实际注入面 90.2% 过门；但接进 Agent 后 token 反而 +8.4%，默认关。
3. ~~join_graph~~ 已落为 `link_map` + `expand`，运行点已测（第七节）。
4. ~~嵌入路径（B）~~ 已完成（2026-11-29，见 `docs/P1_混合检索.md`）：BM25 ⊕ bge-m3（int8 ONNX）+ RRF，开发集 R@1 70.7%→76.2%、一次性留出集 57.5%→62.5%；A 路径转正为 BM25 那一路与降级兜底。
5. ~~接进 Agent~~ 已完成（第十节）：`TABLE_TOPK=5` 的 33 题 A/B 通过率持平、token −3.8%，默认仍关。

## 十、接进 Agent 的 A/B（2026-11-29）

改的是 `agent_v3.py` 的 schema 注入：`TABLE_TOPK=0`（默认）行为与改前逐字一致；`TABLE_TOPK=k`
时 `list_tables` / `explore` / `PREFLIGHT` 注入的都是按题面检索出的前 k 张表
（`agent_v3.schema_text_for()`）。`expand` 按 k 选：k>=5 开，k<5 关（第七节）。

评测：`sqlaudit` 官方 33 题，同一份代码、同一温度，只切 `TABLE_TOPK`，各跑一轮。

| 指标 | off（全量 schema） | on（TABLE_TOPK=5） | 变化 |
|---|---|---|---|
| 通过率 | 32/33（97.0%） | 32/33（97.0%） | 持平（唯一失败都是 I1） |
| 口径合规 | 20/20 | 19/20（见下，判分器关键词漏判） | 实际持平 |
| 平均 token | 7,096 | 6,823 | **−273（−3.8%）** |
| 平均耗时 | 5,053 ms | 5,097 ms | 持平 |
| 配对中位省 token | — | **224/题** | 26 题更省、7 题更贵 |

- 逐题配对：26/33 题 on 更省，7 题更贵（多花的是检索结果里没有、模型又补查了一轮），中位省 224。
- 省得最多的是多表题：C1 −3,663、C3 −1,272、G4 −1,136、C2 −989、F4 −916。
- on 臂 A2 被判口径不合规，但结论原文是「不按订单状态过滤，因此取消单也计入」——语义合规，
  只是判分器 A2 的关键词组（全部订单/所有订单/不区分/包含取消/含取消/未排除）没收录这种说法，
  属判分器关键词漏判，不是行为退化。不改题集（避免事后挪门槛），记为已知判分噪声。
- 注入表覆盖检查：33 题里只有 G4 出现「SQL 用了 orders 但没注入 orders」（它注入的是
  order_item_metrics），该题仍通过（结论正确），说明偶发漏表可被后续 list_tables 兜住。

**结论：机制可用、正确率不退化、token 小幅下降，但在这套 4 张暴露对象的库上收益只有 4%。**
真正的价值在宽表库（几十上百张表）——那时全量 schema 会撑爆上下文。所以**默认仍关**：
`TABLE_TOPK` 作为按库规模开启的开关，等 L1 卡片域支持选表后再评估默认值。

**卡片域未接**：`EXPOSED_OBJECTS` 是 Olist 写死的 4 个对象，卡片域的 schema 来自画像卡，
表名对不上，误用会注入错表；`agent_v3` 里已显式在 `SCHEMA_SRC == "card"` 时关闭并打印提示。
（2026-11-29 已补上，见第十二节。）

**新增单测**：`tests/test_schema_inject.py`（13 项，离线）覆盖 `build_schema_text(tables=...)`
的过滤/大小写/未知表、默认调用与旧行为逐字一致、`TABLE_TOPK=0/5` 两态的接线与回退。

```bash
TABLE_TOPK=5 python tests/test_schema_inject.py     # 离线，不花钱
```

## 十一、列级召回（Column Recall）与接进 Agent 的负结果（2026-11-29）

规划里的第二道门是 `column recall ≥90%`（`docs/ReviewMind_v4_生产级规划_20261127.md:284`）。
做法：表选出来之后，再在「这几张表」里按题面选列，每表限 `per_table` 列。

**金标**：`scripts/build_column_gold.py` 用 sqlglot 解析 `reference_sql`，抽 `exp.Column`，
只留金标表里真实存在的列（`gmv`/`month`/`rn` 这类别名排除）；41 题有 `reference_sql`，
平均 2.63 个金标列/题，落 `eval/column_gold.json`。

**两种口径必须分开报**，因为它们回答不同问题：

1. **裸检索 Recall@k**（全库 75 列一起排序）：R@1 33.4%、R@3 43.5%、R@5 58.4%、
   R@10 72.5%、R@20 81.5%、MRR 0.721，P50 4.31 ms / P95 9.07 ms。
   列级打分本身明显弱于表级（R@10 只有 72.5%）。
2. **预算口径**（先选表 top-5 + expand，再每表限列）：

| 每表列数 | 全库口径 recall | Agent 实际注入面 recall | 平均注入列/题 |
|---|---|---|---|
| 6 | 86.0% | 84.4% | 12.7 |
| **8** | 93.3% | **90.2%** | 15.8 |
| 10 | 99.4% | 98.6% | 18.3 |

**为什么两个口径差这么多**：Agent 的 `build_schema_text` 只渲染 `EXPOSED_OBJECTS`
（4 个对象），而检索器能看见全库 10 张表；`reviews` / `products` / `order_payments`
的列即使被检索到也不会进提示词。所以「全库口径 93.3%」是虚高的，
**按实际注入面算，每表 8 列是 90.2%——刚好压线过门**。看门时必须用第二列。

**结构性列是先验，不是补丁**：`*_id` 与 `status`/`order_status` 在每表最前面强制保留，
裸检索 R@10 从 72.5% 升到 87.3%；没有它，join key 与状态过滤会整批丢掉。

**接进 Agent 的 33 题 A/B（`TABLE_TOPK=5 COLUMN_PER_TABLE=8`）——负结果**：

| 指标 | 只选表（tableret-on） | 选表 + 每表 8 列（colret-on） |
|---|---|---|
| 通过率 | 32/33 | 32/33 |
| 口径合规 | 19/20（A2 判分噪声） | 20/20 |
| 平均 token | 6,823 | **7,394（+571，+8.4%）** |
| 平均轮数 | 2.70 | **2.97** |
| 平均耗时 | 5,097 ms | 6,247 ms |

逐题配对中位省 342 token、26 题更省，但平均被少数题拉高：**C3「去年的 GMV 是多少？」
8 轮 17,258 token**——首轮按 `COUNT(*)` 查、第二轮补 `order_status`、第三轮才想起
`payment_value`，中间还插了一次 `SELECT * FROM order_metrics LIMIT 2`。
G3 5,206、G2 2,689、H2 2,381 是同类问题：**列被裁掉后模型看不见「还有哪些列」，
只能靠 `SELECT *` 或反复 list_tables 猜**，把省下的 schema token 又花回去了。

**结论：默认关（`COLUMN_PER_TABLE=0`）。** 机制与门槛都成立（每表 8 列 90.2%），
但在这套窄 schema（最宽 16 列）上，裁列带来的探索成本大于收益。真正有价值的场景是
宽表库（几十列以上）——那时裁列省的就不只是几百字符。下一步若要重开，应改成
「只裁宽表（>12 列的表才裁）+ 保留列名清单（`其余列：a, b, c`）」再测，
而不是无差别每表 8 列。

**开关**：`COLUMN_PER_TABLE`（默认 0）、`TABLE_TOPK`（默认 0）；两者都要开才生效。

**新增单测**：`tests/test_column_index.py`（23 项）覆盖列卡/桥接/结构性列先验/
`select_columns` 的预算与顺序/两域关键题 top-1；`tests/test_schema_inject.py`
扩到列级开关与列过滤。

```bash
python scripts/build_column_gold.py        # 重建列金标（改题集才需要）
python scripts/eval_column_recall.py       # 裸检索 + 两种预算口径，写 out/column_recall.json
python tests/test_column_index.py          # 列级检索离线单测
```

## 十二、卡片域选表（L1 画像卡接进检索，2026-11-29）

第十/十一节留的尾巴：卡片域（`REVIEWMIND_CARD`，任意后端）在 `TABLE_TOPK>0` 时被显式关闭，
原因是 `EXPOSED_OBJECTS` 写死 Olist 的 4 个对象。卡片域本来就没有白名单——
**画像卡自己的表清单就是白名单**。这一节把它接上。

**做法**（不连数据库，PG/MySQL 同样可用）：

- `semantic/table_index.py::cards_from_schema_card(card)`：画像卡 → 表卡
  （`purpose` 取表注释、列的 `comment` 进 `note`），结构与 sqlite 的 `load_cards` 一致。
- `build_index_from_card(card)`：复用 `_index_from_cards`（与 `build_index(db_path)` 共用
  IDF/字段 token/外键补表逻辑），domain 取 `card.source.name`。
- `agent_v3.schema_text_for` 卡片分支：`retrieve_tables` → 按 `CARD_META["tables"]` 过滤 →
  `dbaccess.prompt.render_schema_text(CARD, tables=names)`（用卡片自带、已压到 ≤40 行的表格文本渲染）；
  无命中或渲染为空时退回全量 `SCHEMA_TEXT`。
- **列级裁剪在卡片域不适用**（画像卡没有「库里的全部列」可裁），`COLUMN_PER_TABLE>0` 时打印一行提示后按整表注入。

**实测（jaffle 第二域画像卡，6 表；全量 schema 4,818 字符）**：

| 问题 | 注入的表 | 字符 |
|---|---|---|
| 每个门店的销售额是多少？ | customers, orders, stores, supplies | 3,748 |
| 各商品类目的销量 | order_items, orders, products, supplies | 3,042 |
| 客户都来自哪些城市 | customers, orders, stores | 2,861 |
| 复购率怎么算 | 6 张全命中（无裁剪） | 4,818 |

- 注入文本里没有 `order_metrics` / `order_item_metrics`（首域对象不会泄漏进卡片域）。
- `TABLE_TOPK=0` 时与改前逐字一致（`schema_text_for` 直接返回卡片全量）。

**边界**：jaffle 的画像卡表注释为空，`purpose` 全空，检索只能靠表名+列名，
所以「门店销售额」这类题会把 `customers`/`supplies` 一起带进来，精度弱于首域（首域有手写表注释）。
卡片域的 R@1 尚未建金标（没有对应题集），这里只验证接线正确与不泄漏，不宣称召回率。
换真实企业库时，画像卡的表注释质量直接决定选表质量——这也是 P1 pack v2 该补的。

**开关**：仍由 `TABLE_TOPK` 控制（默认 0=关）；卡片域不需要新开环境变量。

**新增单测**：`tests/test_schema_inject.py` 扩到 35 项，新增卡域用例：
`cards_from_schema_card` 的 purpose/列注释映射、`build_index_from_card` 的 domain/表卡、
卡域 `TABLE_TOPK=0/5` 两态、子集且只含卡片表、不混入首域对象、列级开关被忽略、空问题回退。

## 十三、复现

```bash
python scripts/build_table_gold.py                                    # 重建 54 题金标（改题集或 reference_sql 才需要）
python scripts/eval_table_recall.py                                   # 生产配置 + 桥接关消融，写 out/table_recall.json
python scripts/eval_table_holdout.py --set eval/table_holdout2.json   # 留出集闸门（一次性，跑过会拒绝）
python tests/test_table_index.py                                      # 表级检索离线单测（含 cn / expand / link_map）
```
