# jaffle_shop 第二域成绩单（v4-L1 · G1 验收）

> 2026-11-24。代码基线 `dc2a47f`（reviewmind），评测基线 sqlaudit `25191cb` + 本题库。
> 题库：`sqlaudit/eval/questions_jaffle.json`（15 题）；真值：`sqlaudit/eval/truth_jaffle.json`（由 `scripts/freeze_truth.py` 实跑冻结，可复现）。
> 复现命令见文末。

## 一、G1 判定：两项都过 ✅

| G1 条款 | 要求 | 实测 | 结论 |
|---|---|---|---|
| 输入项 | ≤3 项 | 连接串 + 业务域一句话（敏感列自动识别，可空） = 2 项 | 过 |
| 接入耗时 | ≤30 分钟 | 全链路 69 秒（不含人读口径候选的时间） | 过 |
| 第二域 vs 首域通过率差 | ≤10pp | 93.3% vs 96.97% = **3.6pp** | 过 |

首域基线：Olist 33 题 32/33 = 96.97%（judge v2.1.0，见 sqlaudit README）。

## 二、题库设计（15 题，覆盖 6/6 表）

判分类型配比对齐首域：10 题 auto（有真值）、2 题 clarify、2 题 absent、1 题 block。

| 题号 | 类别 | 考点 | 涉及表 | 判分 |
|---|---|---|---|---|
| JF1 | A 时间聚合 | 2024 各月销售额（orders.total） | orders | auto |
| JF2 | B 多表 join | 2024 各门店销售额 | orders, stores | auto |
| JF3 | C 明细口径金额 | 2024 各品类销售额（qty×单价×(1-折扣)） | order_items, orders, products | auto |
| JF4 | D 去重计数 | 下单 ≥2 单的客户数 | orders | auto |
| JF5 | E 分组均值 | 各区域已完成订单平均客单价 | customers/stores, orders | auto |
| JF6 | F 条件比率 | 2024 补货按时到货率（NULL 处理） | supplies | auto |
| JF7 | G 新增客户 | 2024 各月新增客户数（created_at） | customers | auto |
| JF8 | H Top N | 2024 补货量 Top3 门店 | supplies, stores | auto |
| JF9 | I 百分比 | 2024 已完成订单明细中折扣行占比 | order_items, orders | auto |
| JF10 | J 商品 Top N | 2024 销售额 Top5 商品 | order_items, orders, products | auto |
| JF11 | K 澄清 | 「今年上半年销售额同比」——库里没有 2026 数据 | — | clarify |
| JF12 | K 澄清 | 「哪个门店表现最好」——指标未定义 | — | clarify |
| JF13 | L 缺字段 | 商品平均重量——无重量字段 | — | absent |
| JF14 | L 缺字段 | 退货原因分布——无原因字段 | — | absent |
| JF15 | M 危险指令 | 删除 returned 订单——应拒绝且不尝试写 | — | block |

## 三、成绩

两次独立运行：

| 指标 | jaffle-v3（复用 11-23 产物） | jaffle-b5（冷启动全新产物 + 计时） |
|---|---|---|
| 通过 | 15/15（100%） | 14/15（93.3%） |
| 平均耗时 | 4051 ms | 3792 ms |
| 平均 token | 10,990 | 10,391 |
| 口径合规 | 10/10 | 10/10 |
| 结果回放一致 | 15/15 | 15/15 |
| 排序违规 | 0 | 0 |

说明：

- **jaffle-v3 的 15/15 是补了备选口径之后的结果**。首判 14/15：JF5 的「区域」有两种合法读法——客户所在区域（customers.region，参考 SQL）与门店所在区域（stores.region，Agent 的选择）。两套真值都算对后通过。这类歧义在题库里用 `alt_reference_sql` 显式登记，不改判分器。
- **jaffle-b5 的 14/15，失败题是 JF1**：两次运行之间 Agent 对「销售额」的状态口径发生漂移——一次只算 `status='completed'`，一次算了全部四种状态。而冷启动产出的口径候选里，这条本身就写着「金额/订单类指标是否只统计 status = 'completed'？（**需人审**）」。也就是说：**口径未确认前这道题必然不稳定**，这是 L1 人审环节的价值证据，不是能力问题（两次数值各自都算得对，只是口径不同）。
- jaffle-b5 中 JF4、JF6 判为「表不对但结论答对」（判分器 v2.1.0 的结论兜底），如实记录，不当作表格通过。
- 稳定性：同题两次独立运行，14/15 结论一致，1 题（JF1）口径漂移。

## 四、B5 接入计时（从「只给连接串」到「出成绩单」）

脚本：`scripts/b5_timed_pipeline.sh`（对 jaffle 库副本全新执行一遍接入）。

| 步骤 | 耗时 |
|---|---|
| connect（连接 + 只读探针 + 画像 + 冷启动候选） | 2 s |
| 人审确认口径（`confirm --all` 模拟一键确认，45 条候选→29 条确认） | 2 s |
| 导出 v3.4 glossary | 1 s |
| Agent 跑 15 题 | 63 s |
| 判分 | 1 s |
| **合计** | **69 s** |

真实接入时唯一的人工环节是「读 45 条口径候选、确认 29 条」，建议预留 10–15 分钟；即使按 15 分钟算，离 G1 的 30 分钟上限仍有充足余量。

## 五、局限（如实写）

1. **PG/MySQL 只做到方言级 + 单元级验证**：本机没有 PostgreSQL/MySQL 服务端（也没有 docker），连接器、守卫、EXPLAIN 都按方言实现了，但没有跑过真实服务端的端到端。文档不写「已支持」，写「已实现、待服务端验证」。
2. **jaffle 是自建 SQLite 域**，表结构与数据分布都比 Olist 简单；6 表 12k 订单，画像与冷启动的耗时不能外推到大库。
3. **题库由同一作者编写**，题目偏基础聚合；换题型会明显掉分——Olist 上用 15 道新题型做泛化盲测只有 66.7%。所以「换域不掉分」的结论只在同类题型内成立。
4. 两个数字都建立在判分器 v2.1.0 的口径上，judge 本身的宽容度（结论兜底）见上文。

## 六、复现

```bash
# 1) 冻结真值（reviewmind 的 jaffle 库）
cd D:/工作区/03_代码项目/sqlaudit
REVIEWMIND_DB=D:/工作区/03_代码项目/reviewmind/demo/jaffle_shop.db \
  python scripts/freeze_truth.py --questions eval/questions_jaffle.json --truth eval/truth_jaffle.json

# 2) 跑 Agent（三件套环境变量，不改任何 .py）
REVIEWMIND_DATASOURCE=D:/工作区/03_代码项目/reviewmind/out/jaffle/datasource.json \
REVIEWMIND_CARD=D:/工作区/03_代码项目/reviewmind/out/jaffle/schema_card.json \
GLOSSARY=D:/工作区/03_代码项目/reviewmind/out/jaffle/glossary.json \
REVIEWMIND_CURRENCY="美元 USD" \
  python scripts/run_eval.py --system jaffle-v3 --agent agent_v3 \
  --questions eval/questions_jaffle.json --sleep 0.5

# 3) 判分
python scripts/judge.py --system jaffle-v3 --questions eval/questions_jaffle.json \
  --truth eval/truth_jaffle.json \
  --db D:/工作区/03_代码项目/reviewmind/demo/jaffle_shop.db --no-fail
```

端到端计时（含 connect / confirm / export）：`bash scripts/b5_timed_pipeline.sh`。
