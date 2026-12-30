# PSI 2.9.61 本地候选验证记录

2026-12-30。基于 2.9.60，数据库 v34，Flutter 源码 `0.3.12+21`。仅本地验证，未推送、部署或打包 APK。

## 问题与处理

SQLite 和 PostgreSQL 各复现 16 项。均为人为构造的异常账套，不代表线上已有错账。

- 把同号银行流水的往来单位改错，销售和采购的直接审核、分级审批、修改、删除及月结都仍能成功。原流程可能覆盖或删除错误流水，无法再从原单核对。
- 把 1 月 31 日的流水挪至 2 月 1 日，1 月结账会把这笔款当成未入账户的历史款项。没有原单的空账户流水被排除在外，零金额流水没有凭证也可能通过。
- 现按单号查找，核对收付方向、账户、转入账户是否为空、正金额、往来单位、结算方式和业务日期。月结在同一次查询中读出两端字段，再从银行流水反查同号同方向的凭证。不按录入人判断是否同笔业务，允许其他有权人员修改原单。
- 错配返回 409 和待核单号，保留原账、回执、审批步骤与期间状态。撤回与反审仍按原权限执行。旧单无同号流水时仍按待核处理，不凭账户名推断已入账，也无法仅据此判断历史流水是否遗失。

## 本机验证

在[隔离环境](verification-2.9.8.md)执行。以下三组按完整用例名去重：

```text
node tools/test_entry_forms.cjs
cd jxc_new
python -m pytest tests/test_trade_edit_integrity.py::test_orphan_inline_bank_entry_needs_a_matching_voucher tests/test_trade_edit_integrity.py::test_cross_month_inline_mismatch_is_not_treated_as_legacy tests/test_trade_edit_integrity.py::test_inline_bank_mismatch_blocks_posting_without_rewriting_evidence tests/test_trade_edit_integrity.py::test_partial_payment_changes_need_confirmation_and_keep_all_ledgers tests/test_trade_edit_integrity.py::test_omitted_unposted_settlement_neither_charges_nor_clears tests/test_trade_edit_integrity.py::test_omitted_trade_amounts_do_not_reverse_cash_or_change_debt tests/test_trade_edit_integrity.py::test_settlement_edit_preserves_omitted_method_and_date_but_accepts_explicit_changes
python -m pytest tests/test_finance_integrity.py tests/test_precision_api.py tests/test_bank_retry.py::test_bank_close_rejects_changed_transfer tests/test_bank_retry.py::test_income_receipt_requires_original_and_matching_bank_entry tests/test_bank_retry.py::test_retry_auditable_funds_across_audit_close_and_delete
python -m pytest tests/test_approval_integrity.py tests/test_period_integrity.py::test_logging_failure_rolls_back_period_and_vouchers tests/test_period_integrity.py::test_closed_approval_pauses_without_restarting_flow tests/test_period_integrity.py::test_review_round_trip_preserves_other_month_and_matches_ledger tests/test_workflows.py::test_approval_sequence_and_recall tests/test_workflows.py::test_ledger_matches_partner_and_statement tests/test_workflows.py::test_period_close_race_and_income tests/test_trade_edit_integrity.py::test_only_one_concurrent_change_is_posted
```

- 两库各通过 119 项定向回归，名称及参数一致，零失败、零跳过。5 个入口各对采购、销售逐一模拟 8 种错配。修正测试数据后原操作成功。跨月错配拦截两个相关期间，不阻塞无关月份。Edge 电脑和手机网页完整流程通过，121 张截图。
- 两库各从 2.9.7、2.9.31、2.9.40、2.9.41、2.9.59、2.9.60、2.9.61 试升或同版启动、重启及恢复两次。64 张表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。
- 两库从 2.9.60 分别演练移动平均、先进先出，含重启、恢复旧备份两次及新备份一次。分别制造购销流水往来单位错配，修改、删除、审核、月结均拒绝，无残留凭证。恢复测试原值后月结平衡，可反结账。应付 20.5、应收 12.5、库存金额 34、账户 100，撤单后往来为零、库存金额 21、账户 100、流水清零。

## 范围与回退

按[部署说明](../DOCKER.md)停写、备份、试升。遇到冲突先对照原始凭证及历史备份；不要通过删流水或更改期间状态规避。回退须恢复对应程序和数据。

后续两库各复现 12 项明细问题，旧集成漏传批号、行折扣或备注可能改变出库分配和成交额，未计入本版通过数，处理前不建议上线。
