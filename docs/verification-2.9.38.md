# PSI 2.9.38 本地候选验证记录

2026-12-30。基于 2.9.37，数据库 v34、Flutter 源码 `0.3.12+21` 不变。只使用本地隔离账套，未部署、发布或打包 APK。

## 手工调账与成本

在 2.9.37 的 SQLite 与 PostgreSQL 隔离账套上各做了 6 项探查。入库 10 件单价 5，原窗口在销售 3 件后仍能把 7 件设回 10 件，两种计价方式均复现。重复提交减 2 会少 4 件。另入库 10 件单价 9 后，旧窗口还能用单价 5 把总金额从 140 改成 100。库存 3 件总金额 5，原样提交截断的均价也会丢掉成本尾差。布尔值还可能被当作编号 1。

- 电脑打开调整窗口时，按所选商品和仓库请求 `GET /api/stock/adjust?pid=1&wid=1`，核对商品、仓库、位置、数量、进价、成本和金额。列表已变化时重新查询。普通库存列表、共享缓存不携带个人确认值，手机不开放手工调整。
- `POST /api/stock/adjust`、`/api/stock/adjcost`、`/api/stock/adjpos` 均须把上一步的 `expected` 原样放在唯一的 `X-JXC-Expected` 请求头。后台复核写入会话及权限，锁定仓库、商品与库存，核对操作人、账套、计价方法、最新库存流水和当前记录。缺失或不一致返回 409 和 `X-JXC-Conflict: stock-version`。商品、仓库编号必须为正整数。
- 增减、设为、调价、调整库位沿用原记账规则。调价未改变移动平均单价时保留结存金额。先进先出尚有有效成本层时仍不允许直接改价。数量输入默认留空，明确设为 0 表示清零。页面保留冲突或断线时的输入，关闭后重新查询。确认值不代替独立记账回执；结果不明时先核对库存、流水、成本和库位，不自动重发。

## 本机验证

在[隔离环境](verification-2.9.8.md)的 `jxc_new` 下定向运行：

```text
python -m pytest tests/test_inventory_sync.py tests/test_history_access.py tests/test_flows.py tests/test_stock_access.py tests/test_workflows.py tests/test_precision_api.py tests/test_snapshot_http.py tests/test_report_http.py tests/test_throughput.py -k "test_inventory_sync or test_history_access or test_precision_api or test_snapshot_http or test_report_http or test_throughput or adjustment or stock_and_pending or zero_stock or fifo_purchase_undo or opening"
```

- SQLite 104 项通过。PostgreSQL 103 项通过，跳过 1 项 SQLite 专用的 `test_catalog_and_stock_cache_see_external_commits_and_revocation`，该项在 SQLite 通过。152 项未被上述条件选中。新增 10 项覆盖双人并发首次建行、旧表、同量出入库、成本尾差、目标与操作员不符、档案变动和账套切换。保留原撤权、负库存和已结账月份的断言。
- Edge `--stock-adjust` 通过。初始 100，减少 3 后旧表设为 100 被拒，重新打开减 2，双击并模拟提交成功后断线，库存为 95。另核对空值、成本价、库位、列表过期和旧版库存页。`--count-review`、`--stock-read` 专项通过，三组各 2 张截图。
- 另跑电脑和手机网页完整流程通过，116 张截图。后台 Ruff、网页脚本语法和构建一致性检查通过。
- 两库分别从 2.9.7、2.9.23、2.9.36、2.9.37、2.9.38 各 5 组抽样升级或同版启动、重启、连续两次恢复。64 张业务表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。旧调整确认在恢复后失效。最后在隔离副本盘点至 7 件、金额 35，旧调整被拒；重新核对后增 2，重复提交被拒，库存 9、金额 45。

另在本版两库各复现 9 组编号异常。采购、销售、两类退货、调拨和报损可以把布尔编号作为 1 并写入含时间的业务日期，库存实际变化；两类订单和报价也接受布尔编号。此项不计入上述通过数，外部系统应检查编号类型和业务日期。

## 升级与回退

沿用[盘点并发与恢复](verification-2.9.37.md)的升级要求。暂停调整并核对未确认结果，备份后同步升级后台、网页及集成，透传确认和冲突响应头。旧网页、未适配的接口不能再直接调整库存。回退会失去调整保护；已有新业务须先保全记录，不要用旧备份覆盖。
