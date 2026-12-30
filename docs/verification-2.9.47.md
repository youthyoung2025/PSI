# PSI 2.9.47 本地候选验证记录

2026-12-30。基于 2.9.46，数据库 v34、Flutter 源码 `0.3.12+21` 不变。本地隔离验证，未推送、部署或打包 APK。

## 商品修改

旧版对一件已停用商品只提交必填项并修改名称，原进价 6.25、售价 9.75、库存下限 3 一并变为零，条码、备注被清空，商品重新出现在开单选项中。模拟旧表单时，未展示的会员价 8.3、安全库存 7、CAS 号也会丢失。SQLite 与 PostgreSQL 各复现两种情况。

- `PUT /api/products/{pid}` 按请求中明确提供的字段更新。编号、名称、拼音码、单位、类别仍需提供。新增商品的默认值和校验不变。
- 省略可选字段表示保留。显式提交 `price_sale: 0`、`stop: 0`、`memo: ""`、`supplier: ""` 仍可清零、启用、清空备注或解除供应商关联。未换供应商时保留原停用供应商，换成另一家时仍校验。
- 不重设期初。两个请求以相同必填信息分别提交价格和停用状态时，两者均保留。**这不是整张商品表单的版本校验**：如果旧页面明确送回旧价格或旧状态，仍可能覆盖另一人的修改。多人维护同一商品时应刷新核对，集成避免回传未改动的可选字段。

## 本机验证

本版商品专项在两库各通过 71 项，新增 4 项。覆盖必填字段、旧表单、完整表单、显式清除、并发改价与停用；检查期初仍为 3 件 15 元且只生成 1 条流水。

在[隔离环境](verification-2.9.8.md)的 `jxc_new` 下复现 2.9.44 至 2.9.47 四轮定向测试的并集：

```text
python -m pytest tests/test_api.py tests/test_catalog_guard.py tests/test_partner_integrity.py tests/test_precision_api.py tests/test_mobile_web.py tests/test_workflows.py tests/test_price_path.py tests/test_reset_integrity.py tests/test_reporting_performance.py tests/test_production_plan.py tests/test_report_http.py tests/test_throughput.py -k "test_csv_import or test_partner_import or test_product_ or test_bom_import or test_partner_integrity or test_precision_api or test_reject_phantom or test_access_refresh or test_order_conversion_preserves_agreed or test_price_path or test_ledger_matches or test_reset_integrity or test_mrp_web or test_mrp_delete or test_plan_delete or test_api or test_stock_and_pending or test_zero_stock or test_opening_inventory or test_stop_does or test_throughput"
```

- 按测试模块、函数和参数逐项去重，2.9.47 的 SQLite 和 PostgreSQL 各通过 213 项，零失败、零跳过。包含本版已通过的 71 项和另行补跑的 142 项；两库测试名单一致。用上面的命令核对选项，12 个模块共 384 项，171 项不在本次范围内。不是全项目回归。
- Edge 电脑和手机网页完整流程通过，116 张截图。另跑 `--product-fields`、`--product-opening`、`--catalog-csv`、`--customer-items`，分别 2、2、2、4 张截图。主表单及备用表单改名后，逐字段核对只有名称变化，商品仍不出现在开单列表。
- 两库各从 2.9.7、2.9.25、2.9.43、2.9.45、2.9.46、2.9.47 抽样升级或同版启动、重启、连续两次恢复。64 张表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。最后一次恢复后另测改名、停用品选品、显式清零和启用。

## 升级与回退

沿用[客户协议价和料号](verification-2.9.46.md)、[往来权限](verification-2.9.45.md)及[CSV 导入](verification-2.9.44.md)要求。停写、备份，在副本按原始商品档案或已知正确的历史备份复核进售价、条码、停用状态、安全库存和库存上下限。不会自动推测旧值。回退时暂停旧表单和部分字段更新，确认资料完整后再恢复写入。
