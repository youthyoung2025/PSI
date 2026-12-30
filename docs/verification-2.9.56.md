# PSI 2.9.56 本地候选验证记录

2026-12-30。基于 2.9.55，数据库 v34，Flutter 源码 `0.3.12+21`。本地隔离验证，未推送、部署或打包 APK。

## 问题与处理

两库各复现 8 项。商品档案进价 4.25 元，采购单价 7 元或 0 元，删除后再生产入库 2 件，不填成本时曾带出 14 元或 0 元，正确值为 8.50 元。仓库库存价恢复并不代表档案进价也恢复。

- 新采购记录商品原进价，按实际过账顺序跨仓核对有效采购。不同仓库的采购乱序撤回、订单转采购后修改、同一商品多行及零价均按这套规则处理。改仓、换商品或失败回滚时同时核对原单和新单涉及的商品。
- 手工更改进价留下分界，即使先改走再改回相同数值，也不让更早的采购覆盖人工设置。相关旧采购全部撤销后清理标记。并发撤销按商品排序加锁；缺失仍有效的前笔跨仓流水时拒绝回冲。
- 启动时补充 `idx_latest_purchase_price`，没有新增表或列。旧采购未记录档案原价时不进行推断。

## 本机验证

在[隔离环境](verification-2.9.8.md)运行网页和接口定向测试：

```text
node tools/test_entry_forms.cjs
cd jxc_new
python -m pytest tests/test_cost_precision.py tests/test_production_reversal.py tests/test_go_posting.py tests/test_inventory_sync.py tests/test_transfer_cost.py tests/test_trade_retry.py tests/test_trade_edit_integrity.py tests/test_order_integrity.py tests/test_catalog_guard.py::test_product_stale_browser_never_reopens_or_removes_changed_goods tests/test_catalog_guard.py::test_product_competing_full_forms tests/test_catalog_guard.py::test_product_update_preserves_omitted_fields_and_accepts_explicit_clears tests/test_catalog_guard.py::test_product_disjoint_edits_preserve_stock_and_each_other
```

- SQLite、PostgreSQL 各通过 246 项，名称和参数逐项一致，无失败或跳过。Edge 电脑与手机网页流程通过，保留 119 张截图。
- 两库各从 2.9.7、2.9.31、2.9.40、2.9.41、2.9.54、2.9.55、2.9.56 抽样试升或同版启动、重启和连续两次恢复。64 张表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。
- 两库另分别验证移动平均与先进先出。从 2.9.55 旧采购价 5 开始，升级后采购价 7，人工改成 3.25 再改回 7，另一仓采购价 9。重启、旧备份恢复两次、新备份恢复一次，按不同顺序撤回，最终档案进价 7、应付 0、生产入库 2 件总额 14。

## 范围与回退

按[部署说明](../DOCKER.md)停写并备份，使用副本试升。备份须保留采购记录与人工改价标记；回退程序时一并恢复匹配的备份，不得混写。

后续两库另各复现 8 项：只修改购销单备注也会重记库存，改变采购先后顺序、商品进价、出库批号和已结转成本。不计入上述通过数，修复前不建议上线。
