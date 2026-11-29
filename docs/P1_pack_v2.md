# P1 pack v2（口径证据独立 + 置信 + 版本 + 漂移检测）

> 日期：2026-11-29 ｜ 范围：进度表 P1 的「pack v2（evidence 独立、别名、置信、版本）」
> 代码：`semantic/pack.py`（加载/校验/渲染）、`scripts/build_pack.py`（打包）、`dbaccess/coldstart.py`（`to_pack_glossary` v2 导出）、`agent_v3.py`（`PACK_DIR` 接入）
> 产物：`pack/olist/`（7 个文件，17 条口径 / 7 条连接 / 94 题）、`tests/test_pack.py`

## 一、要解决的问题

v1 的包是没有的，口径直接躺在 `semantic/glossary.json` 里，有三个硬伤：

1. **证据没有位置**。`dbaccess/coldstart.to_glossary` 把 `evidence` 用
   `json.dumps(evidence, ensure_ascii=False)[:300]` 压进 `pitfall` 字段。提示词里就成了
   `坑：{"rows": 99441, "comment": "..."}`——既不像人话，也分不清哪句是规则、哪句是依据。
2. **没有置信**。实测得出的口径和启发式猜出来的候选长得一样，提示词无法表达
   「这条是踩过坑的」「这条要跟用户确认」。
3. **没有版本与校验**。schema 卡、口径、连接图散落在 `out/` 与 `semantic/` 下，改了一处
   不知道另一处是否过期；库里加一列，口径和提示词会静默失效。

pack v2 把「一个业务域回答一个问题需要的全部静态知识」打成一个可哈希、可校验、
可重建的目录，并把口径的「规则 / 坑 / 依据 / 置信」拆成四个字段。

## 二、包结构

| 文件 | 内容 | 谁写 |
|---|---|---|
| `pack.json` | 格式/版本/来源/统计/逐文件 sha256/`hashes.schema`/`hashes.glossary`/变更日志 | 机器 |
| `schema_card.json` | 表列结构与示例行（拷自 `out/olist/schema_card.json`） | 机器 |
| `glossary.json` | 口径 v2（见第三节） | 人写，或用 `to_pack_glossary` 半自动生成 |
| `join_graph.json` | 连接键 + 基数 + 扇出告警 + 推荐路径 | **连接键人写**，基数机器算 |
| `data_calendar.json` | 时间列逐月行数、缺月/断崖月、时区说明 | 机器 |
| `dialect_profile.json` | 方言能力探测（CTE/窗口/strftime/ILIKE…）与降级写法 | 机器 |
| `question_suite.json` | 题集（dev + 两套一次性留出集）与评分口径 | 机器（合并三份金标） |

人写的只有两件：口径内容、连接键。其余都能从数据库/画像卡/金标重算，
所以「重建」是幂等的——同样的输入连跑两次，`hashes` 与 `files` 逐字节相同（已验）。

## 三、口径 v2 字段

| 字段 | 说明 |
|---|---|
| `id` | 稳定标识，如 `gmv`、`delay_rate`；重复 id 直接抛错 |
| `metric` | 展示名，如「GMV / 销售额」 |
| `rule` | 一句话规则（怎么算） |
| `pitfall` | 业务坑（什么会算错），**不再塞证据** |
| `aliases` | 别名/口语说法，如「成交额、营收、流水」 |
| `evidence` | 证据列表，每项 `{kind, ref, at?}` |
| `confidence` | 0~1 浮点；`≥0.85` 高、`≥0.60` 中、其余低 |
| `version` | 口径版本，本包全部 `2.0` |
| `source` | `dev`/`common`/`doc`/`test`/`profile:heuristic`/`coldstart`… |

`evidence.kind` 只用五种：`column`（字段/枚举依据）、`measure`（实测数字）、
`doc`（文档来源）、`query`（历史 SQL）、`note`（其他）。

置信缺省按来源给：`profile:heuristic`/`coldstart` = 0.70，`test` = 0.80，
`dev`/`common`/`doc` = 0.95，其他 = 0.75；字符串 `high`/`medium`/`low`
（含中文「高/中/低」）也能吃。实测冷启动导出 70 条候选全部落在 0.5~0.85，
不会把启发式结果标成高置信。

## 四、渲染策略（提示词里怎么出现）

- **高置信不输出「置信」行**：17 条里 16 条是高置信，全标高置信等于没标（只有 `cancel` 是中置信）。
- 中/低置信才追加一行提醒，措辞带行动：
  `置信：中（结论里要说明你按哪条依据算的，必要时先向用户确认）`
- **每轮最多 3 条证据，每条最多 80 字**。证据是给模型对齐口径用的，不是给它背的。

实际渲染（`render_caliber`，逐字）：

```
【GMV / 销售额】规则：只统计已签收订单（order_status = 'delivered'），金额用 payment_value 汇总
坑：不能把 price + freight_value 当成交金额；不要把未签收、已取消订单算进来。这条已签收过滤只属于 GMV/销售额这类支付金额指标，订单数、件数、运费不要套用
依据：字段：order_metrics.payment_value（订单级支付总额）；实测：delivered 96,478 / 全部 99,441
```

```
【取消 / 未完成订单】规则：order_status 有 8 种取值，cancelled 与 unavailable 是两类不同的未完成
坑：“未完成状态”可以有多种定义（10% 与 18% 都成立），必须把定义写出来，不能只给一个数字
依据：实测：canceled 625 · unavailable 609 · 全部 99,441
置信：中（结论里要说明你按哪条依据算的，必要时先向用户确认）
```

## 五、哈希与漂移

**`schema_digest` 只取结构**：表名、对象类型、列名/类型/主键、外键。刻意不含行数、
空值率、样例——这些每天都在变，算进哈希就会天天报警，最后没人看。

类型先归一：只留首词并大写，`""`/`"NULL"`/`None` 都视为「未知」。画像卡把视图列的
未知类型写成 `"NULL"`，PRAGMA 给的是空串——不归一，漂移检查每次启动都在叫（这是
实现过程中踩到的第一个假阳性）。

**`glossary_digest` 只取决定答案对错的字段**：id/metric/rule/pitfall/aliases/
confidence/version，以及每项 evidence 的 `ref`。**`at`（证据采集时间）不进哈希**：
补一次采集时间不该触发整包重建；但改了依据来源就要重建。

**启动行为**：只有设了 `PACK_DIR` 才做校验。`pack.json` 的 schema_hash 与包内
schema_card 不一致 → 报「包被手改过，重新打包」；真库结构与包不一致 → 报
「库结构已变但 pack 未重建」。只打印、不阻断（演示时不能被一个哈希卡死），
但也绝不静默沿用旧包。

实测：`pack/olist` 对 `olist.db` 的 `check_schema_drift` 返回 `[]`；复制包后手改
`glossary.json`，`load_pack` 立刻报 issue；重建两次哈希与文件 sha256 完全相同。

## 六、join_graph：连接键人写，基数机器算

**外键必须人写**：`olist.db` 的 `PRAGMA foreign_key_list` 全为空，画像卡里的
`foreign_keys` 也是空——这两个数据源都给不出业务连接。目前 7 条边：

| 子表.列 → 父表.列 | 基数 | 每键子行数 | 说明 |
|---|---|---|---|
| `order_items.order_id → orders.order_id` | many_to_one | 1.14 | 一单多行商品；join 后金额按商品行数放大 |
| `order_items.product_id → products.product_id` | many_to_one | 3.42 | 商品维度 |
| `order_items.seller_id → sellers.seller_id` | many_to_one | 36.4 | 按卖家汇总运费/销量 |
| `order_payments.order_id → orders.order_id` | many_to_one | 1.04 | 一单可能多条支付；直接 sum 会与视图 `payment_value` 重复 |
| `reviews.order_id → orders.order_id` | many_to_one | 1.01 | 同一订单可能多条评价 |
| `orders.customer_id → customers.customer_id` | one_to_one | 1.0 | `customer_id` 一单一号，不等于真人；真人维度用 `customer_unique_id` |
| `products.product_category_name → category_translation.product_category_name` | many_to_one | 451.38 | 类目葡语→英语 |

**扇出判据**：父键唯一时 `rows_per_parent_key = 1`，说明连接方向没反；父键不唯一才
按「父键去重数」算行数放大。父→子放大用 `avg_children_per_key`，**超过 1.2 才告警**。
当前三条告警：`products → order_items` 3.42、`sellers → order_items` 36.4、
`category_translation → products` 451.38，文案统一为
「一个 X 平均挂 N 行 Y，先聚合再 join 才不会放大」。

1.14、1.04、1.01 这三条不告警（一对多是设计如此），但 `note` 里写清了
「join 后金额会放大」「直接 sum 会与视图重复」——告警阈值管「意外」，
备注管「已知陷阱」。

## 七、日历与方言

**日历**（`data_calendar.json`）：订单时间列覆盖 `2016-09 ~ 2018-10` 共 26 个月。
`2016-11` 整月 0 单；低于 `MIN_MONTH_ROWS=30` 的断崖月：`2016-09`（4 单）、
`2016-12`（1 单）、`2018-09`（16 单）、`2018-10`（4 单）。时区标注为
「库内时间戳未标注时区」，不做猜测。

**方言**（`dialect_profile.json`）：在真库上探能力，不靠猜。sqlite 下
`cte`/`window`/`strftime`/`json` 为 `true`，`ilike`/`date_trunc` 为 `false`
并给降级写法（`ILIKE` → `LOWER(col) LIKE LOWER(?)`，`date_trunc` →
`strftime('%Y-%m', col)`）。`None` 表示未探测，不冒充 `false`。

## 八、题集

`question_suite.json` 合并三份金标，共 94 题：

| split | 来源 | 数量 |
|---|---|---|
| dev | `eval/table_gold.json` | 54 |
| holdout1 | `eval/table_holdout.json` | 20（已作废，仅留档） |
| holdout2 | `eval/table_holdout2.json` | 20（现行一次性闸门） |

评分口径写死为 `table_exact`：预测的代表性表集合与 `gold_tables` 完全相等才算过。
`one_shot` 字段登记「holdout 一经运行即作废，禁止据结果回改检索词表后重跑」，
把评测纪律写进产物，而不是靠记性。

## 九、接进 Agent

`agent_v3.py` 只加了一个开关，默认行为逐字不变：

- **不设 `PACK_DIR`**：仍读 `semantic/glossary.json`（v1），仍用旧的两行式
  `【metric】规则：… / 坑：…` 渲染。
- **`PACK_DIR=pack/olist`**：读包，口径换成 v2（带证据/置信），
  `lookup_caliber` 与 `build_system_prompt` 的两处预检索统一走 `render_hits()`——
  以前这两处各写一遍格式化，改一处漏一处；现在只有一个渲染入口。

启动日志会打印包的自检与漂移结果：

```
[pack] 校验失败：glossary.json：sha256 不匹配（包被手改过）
[pack] 漂移告警：库结构已变但 pack 未重建：跑 python scripts/build_pack.py --pack <pack 目录>
[v3] 口径库 pack/olist：17 条；预检索=开；schema=sqlite
```

冒烟（`PACK_DIR=pack/olist`，问「2017 年每月 GMV 是多少」）：命中 `gmv`（1.0）、
`aov`（0.5）、`seller_freight`（0.5），前一条带「依据：字段…；实测…」两行。

新域冷启动可以直接产出 v2 口径：

```
python -m dbaccess.cli export-glossary --file out/jaffle/glossary_candidates.json \
    --out pack/jaffle/glossary.json --format v2
```

`--format` 缺省仍是 `v1`，旧调用与 `to_glossary` 的六字段输出完全不变。

## 十、测试与验收

`tests/test_pack.py` 26 项，覆盖四组：

1. **规范化**：缺省置信按来源、evidence 字符串→`note`、别名清洗、版本补齐、幂等、重复 id 抛错。
2. **置信档位**：高/中/低边界；高置信不刷「置信」行；中置信追加提醒。
3. **证据渲染**：最多 3 条、超长截断、kind 非法降级为 `note`。
4. **哈希与漂移**：类型归一后 `TEXT` vs `text(20)`、`None` vs `"NULL"` 相等；
   主键变化变哈希；`at` 不进哈希、`ref` 变则变、规则变则变；真包自检
   `issues=[]`、17 口径/7 连接/94 题；手改包内文件被抓；真库 `drift=[]`；
   库不存在给报警。

全量离线套件通过（`guards`/`hybrid`/`schema_inject`/`table_index`/`column_index`/
`web_metrics`/`stream`/`binding`/`dbaccess`/`pack`）。`tests/test_dbaccess.py`
新增 v2 导出断言：字段集合、版本、置信范围、`pitfall` 不以 `{` 开头、证据 kind 合法。

## 十一、边界与未做

1. **口径仍需人写**：`to_pack_glossary` 只做「证据搬位 + 置信映射 + 别名透传」，
   启发式给不出业务别名，别名还是要人补。
2. **两份口径并存**：`semantic/glossary.json`（v1）仍是默认路径的读法，
   `pack/olist/glossary.json` 是 v2。下一步把默认读法收敛到包，v1 只留作回归基线。
3. **题集只有表级金标**：没有期望结果、没有列级金标、没有答案级评分。
4. **join_graph 只 7 条**：覆盖 olist 主链路；「评价→商品」「订单→卖家」等二级路径未写。
5. **只验 sqlite**：pg/mysql 的方言探针与 `check_schema_drift` 未接线。
6. **没有签名/分发/回滚**：`pack.json` 里的 db 是绝对路径，换机器要重建；
   装包/升级/回滚是 L1 分发的事，不在本件。
7. **卡片域（jaffle）未打包**：本包只覆盖 olist 首域。

## 十二、复现

```bash
# 打包（人写 glossary.json + join_graph.json，其余重算）
python scripts/build_pack.py --pack pack/olist

# 自检 + 漂移
python -c "from semantic.pack import load_pack, check_schema_drift; \
p = load_pack('pack/olist'); print(p.ok, p.issues, check_schema_drift(p, 'olist.db'))"

# 单测
python tests/test_pack.py

# 接进 Agent 冒烟
PACK_DIR=pack/olist python -c "import agent_v3"
```

Windows 下用 `D:/Tools/miniconda3/envs/dsh-agent/python.exe` 并加
`PYTHONIOENCODING=utf-8`（控制台 cp936 打印中文会炸）。

## 十三、口径单源化（2026-11-29 晚）

**问题**：口径曾经有两份手写真源——`semantic/glossary.json`（v1，Agent 默认读）和
`pack/olist/glossary.json`（v2，pack 的资产）。两份已经漂了：delay_rate 的 v1 还写
「分母 96,470」，包里已改成「有签收时间的 96,476（已签收 96,478，2 单缺时间）」。
改一份不改另一份，Agent 就会用旧口径答题，而且没有任何报错。

**做法**（pack 为唯一真源，v1 降级为产物）：

| 件 | 作用 |
|---|---|
| `semantic/pack.py` `to_v1()` | v2 → v1 六字段投影（有损：丢 evidence/confidence/version，只做单向） |
| `scripts/sync_glossary.py` | 由包生成 `semantic/glossary.json` + `glossary_lean.json` + `glossary_common.json`；`--check` 只校验不写，退出码 1 表示漂 |
| `tests/test_pack.py` | 新增「v1 与包同步」检查：手改任一文件，单测立刻红 |
| `agent_v3.py` | 默认仍读 v1（`GLOSSARY` 未设时），`PACK_DIR` 仍是显式开关 |

**为什么不默认走 pack**：做了 33 题 A/B（`v4-pack-r1` vs 基线 `v4-ts-r13`）：

| 臂 | 通过 | 平均 token | 验收集 |
|---|---|---|---|
| 基线（v1 两行式渲染） | 32/33（97.0%） | 6,387 | 12/13 |
| 默认走 pack（带「依据：」行） | 31/33（93.9%） | 7,159（+12.1%） | 11/13 |

逐题看：中位每题 +766 token（证据行每一轮都随历史重发），C1 从过到不过（+4,926 token，
模型因多出的证据改了路径）；口径合规仍 20/20。单次运行、temp=0.1，C1 的回退可能沾一点
采样噪声，但 +766 的中位成本是系统性的。**证据行没有换来正确性，只换来成本**，所以默认
不渲染证据。包仍然值钱：它是真源、有哈希与漂移告警，`PACK_DIR=pack/olist` 时能把证据与
置信带进提示词，留给演示/审计场景。

**复现**：

```bash
python scripts/sync_glossary.py            # 改完包重生成 v1
python scripts/sync_glossary.py --check    # 查漂移（CI 用）
python tests/test_pack.py                  # 27 项
```
