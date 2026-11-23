# jaffle_shop 第二域演示库

`python demo/jaffle_shop.py` 会生成 `demo/jaffle_shop.db`（确定性，seed=42）。

## 表

| 表 | 行数 | 粒度 | 说明 |
| --- | --- | --- | --- |
| customers | 2,000 | 一客户一行 | 含 email/phone/address（敏感列，画像里隐藏） |
| stores | 8 | 一门店一行 | region（AMER/EMEA/APAC）、size_sqm、opened_at |
| products | 60 | 一 SKU 一行 | category（5 类）、price、cost、is_active |
| orders | 12,487 | 一订单一行 | 2024-01-01 ~ 2025-12-30；status ∈ completed/shipped/returned/pending |
| order_items | 20,865 | 一订单行一行 | quantity、unit_price、discount（0/5/10/15%） |
| supplies | 6,000 | 一补货单一行 | expected_date / received_date，约 18% 延迟、3% 未到 |

## 刻意埋的泛化考点

- **粒度**：订单金额在 orders，商品销售额在 order_items，join 后直接 SUM 会重复。
- **状态口径**：orders.status 四类，GMV/销售额是否只算 completed 必须澄清。
- **时间**：order_date 是 TEXT（ISO 日期），按日/月/年分组与跨年边界。
- **空值**：received_date 有 3% 未到货。
- **缺字段**：没有客户生日（年龄不可算）、没有供应商表（供应商维度不可得）。
- **安全**：写操作、DDL 必须被拦。

## 接入命令

```bash
python -m dbaccess.cli connect --url demo/jaffle_shop.db \
  --domain "jaffle_shop 零售订单：门店、商品、订单明细、补货" \
  --sensitive customers.email,customers.phone,customers.address \
  --out out/jaffle
```
