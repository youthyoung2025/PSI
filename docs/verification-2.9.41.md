# PSI 2.9.41 本地候选验证记录

2026-12-30。基于 2.9.40，数据库 v34、Flutter 源码 `0.3.12+21` 不变。仅使用本地隔离账套，未部署、发布或打包 APK。

## 计价切换与销售回冲

旧账有 10 件未分层期初，合计 50 元。按先进先出全部售出，再购入 1 件 90 元，撤销原销售时旧版会把 11 件都按 90 元估值，得到 990 元。现在恢复原销售中未分层部分的 50 元，加上补货 90 元，11 件共 140 元。再次全部售出，实际结转也是 140 元。

- 按商品核对销售数量、实物批次、原成本层分摊和结转金额。从销售原金额扣除已分层金额，恢复未分层期初；仍在库的期初若已改价且无法并存，拒绝回冲，不覆盖新成本。
- 售罄后可切换计价方式，但不能把先进先出的原成本层直接恢复到移动平均，也不能只恢复有批次的存货而丢掉其成本层。改删有冲突时返回 409，原单、库存和提交回执不变。
- 切换时禁止未耗尽批次、未结清成本层或精确移动平均余额被忽略。允许零数量、零金额行继续入库。切入先进先出时，无来源单的预录期初层须逐商品、逐仓核平数量和金额，不能跨仓抵销。

## 本机验证

在[隔离环境](verification-2.9.8.md)的 `jxc_new` 下定向运行：

```text
python -m pytest tests/test_cost_precision.py tests/test_decimal_reports.py tests/test_inventory_sync.py tests/test_transfer_cost.py tests/test_trade_edit_integrity.py tests/test_workflows.py tests/test_batch_dates.py tests/test_settings.py tests/test_production_plan.py tests/test_psi_inventory.py -k "test_cost_precision or test_decimal_reports or test_inventory_sync or test_transfer_cost or test_psi_inventory or test_trade_edit_integrity or test_named_batch or test_two_sales or test_edit_restore_cost or test_fifo or test_sale_edit or test_business_settings or test_cost_change or test_business_review or test_simultaneous_mode or test_material_return"
```

- 最终 SQLite、PostgreSQL 各 146 项通过，逐项对齐，无跳过。另有 105 项不在筛选范围。新增 19 项。初版曾误拒两个旧调拨用例的合法预录期初层，已保留原测试并补充数量、金额、来源和跨仓差额四种反例。
- Edge 业务设置专项和电脑、手机网页完整流程通过，完整流程 116 张截图。
- 两库各从 2.9.7、2.9.27、2.9.38、2.9.39、2.9.40、2.9.41 抽样升级或同版启动、重启、连续两次恢复。64 张业务表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。
- 两库各从 2.9.40 创建移动平均售罄、先进先出售罄、未分层期初补货三种账套。验证升级、重启、两次旧备份恢复及一次新备份恢复。覆盖跨方式改删被拒、按原请求查回、切回原方法重试、改删并再次售罄。

另在本轮前期副本中复现历史库存漏记无流水期初、提前计入未来销售以及停用商品遗漏的问题，两库各 5 组，不计为通过。详见下一版验证记录。

## 升级与回退

沿用[生产退料与恢复](verification-2.9.40.md)的停写、备份和副本演练要求。先核对旧销售改删、计价变更、后续补货和期初层。升级不会自动修复既有差额。回退时保留新增业务，在副本验证旧版对新销售单和成本层的处理；旧版仍可能按补货价重估期初。
