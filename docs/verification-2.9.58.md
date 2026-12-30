# PSI 2.9.58 本地候选验证记录

2026-12-30。基于 2.9.57，数据库 v34，Flutter 源码 `0.3.12+21`。仅本地验证，未推送、部署或打包 APK。

## 问题与处理

两库各复现 6 项。先按 5 元入库 A 并售出，再按 9 元入库 B 并售出，之后撤销 A 的销售。此时 B 的售价从 12 改到 15 元，本应保留成本 9、毛利 6。旧流程却改取 A 批，移动平均成本变成 7、先进先出变成 5。只改折扣也会发生。

- 日期、客户、仓库及逐行商品、数量和批号不变时，改售价或行折扣沿用原出库分配。按原行次核对销售明细、单头金额与每条出库流水，逐行修改成交价、折扣、金额、备注及相关流水价格。保留库存、出库顺序、明细行号、批次及成本分摊。
- 同一商品可以分行计价。变价仍核对客户信用、发票、随单收付、约定零价和旧窗口确认。流水缺失、原价、数量、方向、行金额或单头合计不符时拒绝变价，失败不消耗回执，前面已经更新的行也会回滚。
- 采购改价仍要重记存货成本。真实换批、改仓、改数量及日期变更仍按原流程执行。

## 本机验证

在[隔离环境](verification-2.9.8.md)执行：

```text
node tools/test_entry_forms.cjs
cd jxc_new
python -m pytest tests/test_trade_edit_integrity.py tests/test_workflows.py tests/test_price_path.py tests/test_profit_reports.py tests/test_precision_api.py tests/test_approval_integrity.py tests/test_batch_dates.py tests/test_order_integrity.py::test_agreed_gifts_do_not_make_extra_units_free_on_edit tests/test_transfer_cost.py::test_undone_sale_no_longer_blocks_transfer_reversal tests/test_cost_precision.py::test_sale_memo_preserves_posted_cost_and_allocation tests/test_cost_precision.py::test_sale_price_stays_on_document_and_movement_not_stock
```

- SQLite、PostgreSQL 各通过 198 项定向回归。名称及参数一致，零失败、零跳过。Edge 电脑和手机网页通过，119 张截图。
- 同商品两行销售后补货，第二行改为 18.0000000002 元、五折，第一行仍为 10 元。应收合计 19.0000000001，库存金额 100，原两行成本分别为移动平均 6、6 或先进先出 4、8。另核对单行改价后的毛利报表、看板及月结成本凭证。
- 两库各从 2.9.7、2.9.31、2.9.40、2.9.41、2.9.56、2.9.57、2.9.58 试升或同版启动、重启及恢复两次。64 张表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。
- 从 2.9.57 分别演练移动平均和先进先出。售价修改为 18 元、折扣 75%，应收 13.50 元、成本 9 元、毛利 4.50 元，原出库批号不变。两库重启、两次旧备份恢复及一次新备份恢复后均验证，撤销全部单据后库存金额及往来清零。

## 范围与回退

不修写历史账目。按[部署说明](../DOCKER.md)停写备份，在副本试升。回退时还原对应程序和数据。

后续 Edge 另复现 4 项，接口在两库各复现 6 项：旧单改备注后，未传的结算方式会变为现金、收付日期可能被清空或替换成业务日期。未计入上述通过数，处理前不建议上线。
