# PSI 2.9.43 本地候选验证记录

2026-12-30。基于 2.9.42，数据库 v34、Flutter 源码 `0.3.12+21` 不变。本地隔离验证，未部署、发布或打包 APK。

## 商品档案与期初

旧版中，停用库存权限的账号仍可通过商品建档写入 3 件、15 元期初库存，流水操作员显示“系统”。将仓库编号写成 `true` 或 `"1"` 也会进 1 号仓。商品被删除后，旧页面提交修改可能返回成功。

- 新增、修改、删除、维护图片要求产品模块和产品资料菜单，导入还需数据导入菜单。写入前在同一事务重新核对账号、登录、权限及账套。产品资料菜单关闭但保留产品模块时，开单仍可选品。本次未改动通用商品列表的读取范围。
- 电脑录入期初额外要求库存模块和产品库存菜单。手机网页可以按授权建档，但不能携带非零期初数量。新建时原有期初字段可省略。`init_wid` 仅接受非负 JSON 整数，有数量时需为有效的正整数仓库编号。零数量不能填非零期初成本。已结账时可单独建档但不能登记当期期初。
- 新期初记录使用同一业务日期和实际用户名。库存、批次、成本层、流水随商品一并提交。相同编码并发新增时仅一人写入成功。修改时不允许重设期初数量或成本，原商品不存在返回 404。
- 网页按权限隐藏期初与导入入口，排除停用仓库。提交中阻止重复保存；通用导入切换资料类型时清空文件，导入期间锁定类型和文件。商品导入按实际写入行统计重复和无效记录；金额不合规整批回滚。

## 本机验证

在[隔离环境](verification-2.9.8.md)的 `jxc_new` 下定向运行：

```text
python -m pytest tests/test_catalog_guard.py tests/test_workflows.py tests/test_partner_integrity.py tests/test_flows.py tests/test_report_http.py tests/test_reporting_performance.py tests/test_price_path.py tests/test_mobile_web.py tests/test_api.py tests/test_throughput.py -k "test_product_ or test_api or test_reject_phantom or test_bom_import or test_price_path or test_default_supplier or test_stock_and_pending or test_zero_stock or test_bom_material or test_opening_inventory or test_missing_new_opening or test_290_opening or test_stop_does or test_direct_issue_menu or test_throughput"
```

- SQLite、PostgreSQL 各 68 项通过，逐项对齐，另有 201 项不在筛选范围。新增 16 项。首次 SQLite 把超精度文本金额的错误码误写为 400，按服务端现有约定更正为 422，保留整批回滚断言后重跑。
- Edge 电脑和手机网页完整流程通过，116 张截图。另有 `--product-opening` 专项两张截图：受限账号不提交期初，授权账号录入 3 件、5 元单价后仅入库一次，编辑无期初栏。另核对导入类型、重复编码和提交锁定。
- 两库各从 2.9.7、2.9.25、2.9.37、2.9.41、2.9.42、2.9.43 抽样升级或同版启动、重启、连续两次恢复。64 张表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。末次恢复后核对受限账号与开单选品、仓库类型、重复建档、实际操作员及 3 件 15 元期初。

另在本版发现两个 CSV 入口对调序表头和带逗号名称处理不同，可能导入错误价格。客户和供应商批量导入在写入前失去权限、退出登录、账套变化后仍可能写入，两库各复现 6 项，不计入通过数。上述问题未在本版解决。

## 升级与回退

沿用[历史库存与停用商品](verification-2.9.42.md)的要求。停写、备份，核对旧 `QC` 期初流水、批次与库存，检查同编码重复请求。历史流水不会补写实际操作员。回退时旧接口仍可能越权录入期初，需限制建档和导入权限，并在副本核对新旧单据。
