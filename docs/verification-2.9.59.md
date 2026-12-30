# PSI 2.9.59 本地候选验证记录

2026-12-30。基于 2.9.58，数据库 v34，Flutter 源码 `0.3.12+21`。仅本地验证，未推送、部署或打包 APK。

## 问题与处理

Edge 复现 4 项：采购、销售分别以银行转账并留空收付日期、支票并指定收付日期开单。只改备注，单据与银行流水的结算方式都被改成现金，留空的日期还会被填成业务日期。两库接口各复现 6 项：省略 `paytype`、`pay_date` 或两者时，原字段被请求默认值覆盖。

- 网页打开原单时回填结算方式和收付日期，原空值仍留空。新单仍默认现金。
- 修改接口在核对原单后分别保留未提交的两个字段，显式提交新值或空字符串仍有效。银行流水仍以业务日期记账。此处不代表所有字段均可省略。

## 本机验证

在[隔离环境](verification-2.9.8.md)执行：

```text
node tools/test_entry_forms.cjs --trade-terms
node tools/test_entry_forms.cjs
cd jxc_new
python -m pytest tests/test_trade_edit_integrity.py::test_settlement_edit_preserves_omitted_method_and_date_but_accepts_explicit_changes tests/test_trade_edit_integrity.py::test_paid_memo_edit_keeps_bank_invoice_and_checked_lines_together tests/test_trade_edit_integrity.py::test_failed_change_preserves_paid_linked_trade_and_batches tests/test_trade_edit_integrity.py::test_repeated_memo_edit_never_revives_confirmations_or_receipts tests/test_trade_edit_integrity.py::test_sale_repricing_preserves_issued_lot_profit_and_month_end_cost tests/test_finance_integrity.py::test_inline_paid_moves_bank_once_through_edit_reopen_and_delete tests/test_finance_integrity.py::test_inline_insufficient_funds_and_failed_reversal_restore_all tests/test_finance_integrity.py::test_unposted_legacy_inline_amount_is_not_moved_on_edit_or_delete tests/test_finance_integrity.py::test_inline_payment_requires_funds_access tests/test_asset_cache.py tests/test_workflows.py::test_trade_warehouse_and_price_checks_apply_to_edits_and_conversions tests/test_trade_retry.py::test_trade_receipt_recovers_lost_response_once
```

- SQLite、PostgreSQL 各通过 34 项定向回归，名称及参数一致，零失败、零跳过。Edge 电脑和手机网页通过，完整流程 121 张截图。
- 两库各从 2.9.7、2.9.31、2.9.40、2.9.41、2.9.57、2.9.58、2.9.59 试升或同版启动、重启及恢复两次。64 张表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。
- 从 2.9.58 分别演练移动平均和先进先出。采购 4 件各 5 元、转账付 2 元；另一商品期初 3 件各 7 元，销售 1 件 12 元、支票收 2 元。重启、两次旧备份恢复及一次新备份恢复后，改单均保留原日期和方式，应付 18、应收 10、库存金额 34、账户余额 100，共 2 笔流水。删销售后余额 98、库存金额 41、应收清零；再删采购后余额 100、库存金额 21、应付清零、无流水。

## 范围与回退

网页和接口同步升级，刷新旧页面后重新打开原单。旧版已覆盖的字段需对照原始凭证，不批量修写历史账目。按[部署说明](../DOCKER.md)停写备份，在副本试升。回退时还原对应程序和数据。
