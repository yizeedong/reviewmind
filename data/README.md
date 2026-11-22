# 数据准备

本仓库**不包含数据集**（原始 CSV 约 130 MB，数据库约 95 MB）。请按下面步骤自行获取。

## 1. 下载 Olist 巴西电商公开数据集

来源：Kaggle - *Brazilian E-Commerce Public Dataset by Olist*

<https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce>

解压后，把以下 8 个 CSV 放到本目录下的 `raw/` 中（即 `data/raw/`）：

```
olist_customers_dataset.csv
olist_orders_dataset.csv
olist_order_items_dataset.csv
olist_order_payments_dataset.csv
olist_order_reviews_dataset.csv
olist_products_dataset.csv
olist_sellers_dataset.csv
product_category_name_translation.csv
```

## 2. 建库

在仓库根目录执行：

```bash
python import_olist.py
```

它会：

- 把 8 个 CSV 导入 `olist.db`（8 张表）
- 建 7 个索引
- 建 2 个分析视图：`order_metrics`（订单粒度）、`order_item_metrics`（订单商品粒度）
- 打印数据库对象清单，便于核对

> 说明：`olist_geolocation_dataset.csv` 本版本未使用，可以不下载。

## 为什么用视图而不是直接查原始表

订单表和商品明细表粒度不同。直接 join 后 `SUM(payment_value)` 会因为一行订单对应多行商品而被重复累加——这是自然语言问数里最常见、也最难被察觉的错误。

所以本项目在建模层就把粒度固定下来：

- `order_metrics`：一行 = 一个订单，`payment_value` 已按订单预先聚合
- `order_item_metrics`：一行 = 一个商品明细行，用于类目、商品、卖家、价格、运费

Agent 只能看到这两个视图，看不到原始表，从结构上堵住跨粒度聚合。
