# 通用用法示例

## 趋势

```sql
SELECT year, month, SUM(amount) AS amount
FROM sales_detail
WHERE year = 2026
GROUP BY year, month
ORDER BY year, month
```

## TOP-N

```sql
SELECT entity_name, SUM(amount) AS amount
FROM sales_detail
WHERE year = 2026
GROUP BY entity_name
ORDER BY amount DESC
LIMIT 10
```

## 同比

```sql
SELECT year, SUM(amount) AS amount
FROM sales_detail
WHERE year IN (2025, 2026)
GROUP BY year
ORDER BY year
```

## 占比

```sql
SELECT category, SUM(amount) AS amount
FROM sales_detail
WHERE year = 2026
GROUP BY category
ORDER BY amount DESC
```

> 表名/列名以 `dq.py schema --domain <id>` 返回的已登记元数据为准；
> 不要引用未登记的表或列。
