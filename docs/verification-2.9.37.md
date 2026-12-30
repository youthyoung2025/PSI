# PSI 2.9.37 本地候选验证记录

2026-12-30。基于 2.9.36，数据库 v34 不变，Flutter 源码 `0.3.12+21`。只使用本地隔离账套，未部署、发布或打包 APK。

## 盘点与出入库冲突

2.9.36 入库 10 件，单价 5。盘点表载入后销售 3 件，按旧表保存 10 件，原来会把库存 7、金额 35 覆盖成 10、50。SQLite、PostgreSQL 各 4 组模拟请求复现，涉及移动平均、先进先出及两个客户端标识。

- 电脑 `GET /api/check/options?wid=1` 和手机 `GET /api/mobile/options/check/products?wid=1&kw=...` 为每行返回 `count_version`。无产品库存权限的盘点岗位仍能录入，`available` 为 `null`，不返回库存成本及流水编号。
- `POST /api/check` 各行按原值传回 `count_version`。先复查会话和权限，按商品顺序锁定库存，再核对账套、操作员、仓库、商品、数量、最新流水及库存可见性。缺失或过期返回 409 和 `X-JXC-Conflict: count-version`，整单不入账。编号必须为正整数，日期必须为有效日历日期。
- 发生冲突时记下实盘输入，查清期间的出入库，重新载入后再核对。不得后台自动替换确认值。保存后即按实盘数调整，审核和反审只变更单据状态。保存结果不明时先查盘点单和库存流水；没有差异的盘点不产生调整流水，本版没有为盘点提供独立的去重回执。

## 本机验证

在[隔离环境](verification-2.9.8.md)的 `jxc_new` 下定向运行：

```text
python -m pytest tests/test_inventory_sync.py tests/test_history_access.py tests/test_flows.py tests/test_stock_access.py tests/test_period_integrity.py tests/test_approval_integrity.py tests/test_issue_guard.py tests/test_workflows.py tests/test_precision_api.py tests/test_batch_dates.py tests/test_mobile_web.py tests/test_mobile_contract.py -k "test_inventory_sync or test_mobile_web or test_mobile_contract or test_batch_dates or test_precision_api or count or check or stocktake or stock_menu"
```

- SQLite、PostgreSQL 各 145 项通过，零跳过。207 项未被上述筛选条件选中。新增 16 项，包括手机与电脑登录、两种成本法、隐藏账面数、第二行失效整单回滚、同量出入库、两个请求同时提交不同实盘数、权限与账套变更、明确清零及无效编号和日期。
- Edge `--count-review` 和 `--stock-read` 专项各 2 张截图。电脑、手机打开 100 件的盘点，调整出库 3 件后旧表均拒绝，输入保留。电脑重新载入 97，改为 100，模拟保存成功但响应断开，双击仅发一次，按钮转为待核对。
- 另跑 Edge 电脑和手机网页完整流程通过，116 张截图。Flutter `flutter analyze --no-pub` 无问题，`flutter test --no-pub --reporter expanded` 73 项全部通过。未做真机安装验证。
- 两库分别从 2.9.7、2.9.23、2.9.35、2.9.36、2.9.37 各 5 组抽样升级或同版启动、重启、连续两次恢复。64 张业务表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。核对恢复前的盘点确认失效，受限操作员不能看到账面数。最后在恢复副本实盘至 7 件、金额 35，旧值再次提交被拒。

另在此版本的隔离账套上验证手工调整。两库各 6 项探查确认：设为旧数量会覆盖出库，重复增减会多记，旧调价窗口会覆盖新金额，以原单价保存也会丢失成本尾差，布尔值还可能被当作商品编号。这些是另行发现的问题，不属于盘点修复的通过数。

## 升级与回退

沿用[库存查询权限](verification-2.9.36.md)的升级要求。升级前核对所有尚未确认的盘点单及流水，备份并暂停写入，同步升级服务端、网页、盘点集成与 App。旧 APK 无法在新服务端新建盘点，过渡时使用配套 `/m`。新版 App 也不能从旧服务端获取盘点确认。升级及恢复后重新选品核对。回退将失去防覆盖校验，已有新业务时先保全记录，不要直接用旧备份覆盖。
