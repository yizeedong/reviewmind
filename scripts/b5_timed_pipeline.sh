#!/usr/bin/env bash
# B5：从「只给连接串」到「出 15 题成绩单」的端到端计时（Windows 临时目录）
set -u
PY="D:/Tools/miniconda3/envs/dsh-agent/python.exe"
RM="D:/工作区/03_代码项目/reviewmind"
SQ="D:/工作区/03_代码项目/sqlaudit"
W="C:/Users/Administrator/AppData/Local/Temp/b5"
rm -rf "$W"; mkdir -p "$W"
cp "$RM/demo/jaffle_shop.db" "$W/jaffle.db"
export PYTHONIOENCODING=utf-8

T0=$(date +%s)
cd "$RM" || exit 1

echo "--- 1) connect（连接 + 只读探针 + 画像 + 冷启动候选）---"
"$PY" -m dbaccess.cli connect --url "$W/jaffle.db" --out "$W/out" \
  --domain "jaffle_shop 零售订单：门店、商品、订单明细、补货" --quiet
T1=$(date +%s); echo "connect_sec=$((T1-T0))"

echo "--- 2) 人审确认（--all 模拟一键确认）---"
"$PY" -m dbaccess.cli confirm --file "$W/out/glossary_candidates.json" --all
T2=$(date +%s); echo "confirm_sec=$((T2-T1))"

echo "--- 3) 导出 v3.4 glossary ---"
"$PY" -m dbaccess.cli export-glossary --file "$W/out/glossary_candidates.json" --out "$W/out/glossary.json"
T3=$(date +%s); echo "export_sec=$((T3-T2))"

echo "--- 4) Agent 跑 15 题 ---"
cd "$SQ" || exit 1
REVIEWMIND_DATASOURCE="$W/out/datasource.json" \
REVIEWMIND_CARD="$W/out/schema_card.json" \
GLOSSARY="$W/out/glossary.json" \
REVIEWMIND_CURRENCY="美元 USD" \
"$PY" scripts/run_eval.py --system jaffle-b5 --agent agent_v3 --questions eval/questions_jaffle.json --sleep 0.3
T4=$(date +%s); echo "eval_sec=$((T4-T3))"

echo "--- 5) 判分 ---"
"$PY" scripts/judge.py --system jaffle-b5 --questions eval/questions_jaffle.json \
  --truth eval/truth_jaffle.json --db "$W/jaffle.db" --no-fail | head -8
T5=$(date +%s); echo "judge_sec=$((T5-T4))"

echo "TOTAL_SEC=$((T5-T0))  (约 $(( (T5-T0)/60 )) 分 $(( (T5-T0)%60 )) 秒)"
