# PSI 2.9.74 订单和报价防重验证

2026-12-31，本地候选，接续 2.9.73。数据库 v34，网页资源 `2974`，Flutter 源码 `0.3.20+29`。只在本机隔离账套测试，以下示例不代表实际业务数据。

## 问题与影响

2.9.73 已能阻止一张来源单被重复转单，但新建采购订单、销售订单和销售报价时忽略请求号。同一人从电脑和手机并发提交同一请求，生成了两张编号不同的来源单。**新建不记账；两张来源单分别转单后才会重复变动库存和往来。** 同一张来源单重复提交转单请求，仍只产生一张出入库单。

每个场景单独从库存 10 件、成本单价 5、金额 50 开始。订单或报价为 2 件，单价 9，合计 18。将每张来源单转一次，再重试同一转单请求。

| 业务 | 修复前：2 张来源单、2 笔流水 | 修复后：1 张来源单、1 笔流水 |
| --- | --- | --- |
| 采购订单转入库 | 14 件，库存金额 86，应付 36 | 12 件，库存金额 68，应付 18 |
| 销售订单转出库 | 6 件，库存金额 30，应收 36 | 8 件，库存金额 40，应收 18 |
| 销售报价转出库 | 6 件，库存金额 30，应收 36 | 8 件，库存金额 40，应收 18 |

另一项问题出在**转单回查**：请求通过首次身份检查后，若在读取回执前注销登录或切换账套，旧逻辑仍可能返回来源单号、目标单号和金额。两库均复现。此问题只影响查询，不会再过账。现已与新建回查一样，在同一只读快照核对登录、账套、账号及当前权限。

## 核对规则

| 来源 | 新建 `POST` | 新建回查 `GET` | 转单回查 `GET` |
| --- | --- | --- | --- |
| 采购订单 | `/api/porder/purchase` | `/api/porder/purchase/receipt` | `/api/order-receipt/purchase` |
| 销售订单 | `/api/porder/sale` | `/api/porder/sale/receipt` | `/api/order-receipt/sale` |
| 销售报价 | `/api/quote` | `/api/quote/receipt` | `/api/order-receipt/quote` |

- 新建请求体携带 `request_id`，回查用同名查询参数。请求号、原单和明细在同一事务提交。相同制单账号、来源类型、请求号及内容返回原单，再次确认带 `replayed: true`。新建与转单使用不同记录，互不替代。
- 请求号显式为空或格式不合规时返回 422。旧客户端省略请求号时保留原来的单号、总额返回格式，不提供新建防重。不同账号、不同类型、另填一张或重置后产生的新请求号均不合并。
- 回查或重试必须是原制单账号，仍有原单查询及新建权限，且销售业务仍在可接洽客户范围内。只具备新建权限可以首次保存。新建回查不要求目标出入库单权限，也不返回转单状态或目标单号。转单回查仍需具备来源及目标的操作和查询权限。
- 注销、撤权或客户范围收窄、账套变更分别按 401、403、409 拒绝，不返回原单信息。同号改内容、已删除原单或已存表头和明细与建单记录不符时返回 409，不补建。转单、撤销引起的状态变化不会使原单新建回执失效。
- 电脑、手机网页和 Flutter 对保存结果不明确的请求只在有权时查询一次，不自动重发。校验单号前缀、请求号、类型、往来单位、日期、仓库、经手人、备注、逐行商品、数量、单价及合计。旧服务的单号和合计只接受为直接响应，不能用作回查结果。
- 「已核实原单」说明原单已保存，不等于已转单。无法确认时请先按制单人、日期、往来单位、商品、数量和金额查单。无权查询请联系有权的同事。手机网页待核对时保留并锁定输入，页头提示不遮挡客户或单号。

## 本机验证

在 `jxc_new` 下使用临时 SQLite 和本机临时 PostgreSQL，每例独立账套。主要测试范围如下：

```sh
python -m pytest -p no:cacheprovider -ra \
  tests/test_order_retry.py tests/test_order_integrity.py tests/test_order_access.py \
  tests/test_trade_retry.py tests/test_trade_session.py tests/test_trade_edit_integrity.py \
  tests/test_trade_access.py tests/test_partner_integrity.py tests/test_return_retry.py \
  tests/test_workflows.py tests/test_mobile_web.py tests/test_mobile_contract.py tests/test_asset_cache.py \
  tests/test_matplan_retry.py::test_same_submission_yields_only_one_convertible_plan \
  tests/test_transfer_retry.py::test_transfer_one_posting_and_recovery_after_later_business \
  tests/test_count_retry.py::test_same_unchanged_count_only_creates_one_pending_document \
  tests/test_misc_retry.py::test_one_stock_adjustment \
  tests/test_reviewed_misc_retry.py::test_reviewed_misc_same_id_conflict_and_separate_batches \
  tests/test_outsource_retry.py::test_outsource_receipts_survive_later_business_and_period_close
```

- SQLite、PostgreSQL 各通过 **491 项**，用例名逐项一致，零失败、零跳过。按最后一次订单专项统计：新建及回查 29 项，既有转单和权限 47 项，共用库存回执 13 项，其他购销、往来、审批、移动端与资源缓存 402 项。修复前两库各有 3 项重复建单、2 项转单会话变化失败，修复后全部通过。测试客户端有一条警告。
- Edge + Playwright：项目根目录运行 `node tools/test_entry_forms.cjs`，分别传 `--order-receipt`、`--order-conversion`、`--entry-warehouse`、`--count-receipt`。四组通过。新建 14 个场景覆盖电脑和手机断线、明细不符、无查询权、误带出入库单号及旧服务简短响应；另验转单 6 个场景、18 个录入页的仓库选择及盘点回查。
- 手机旧服务用例初次把普通保存提示误当成页头回查提示，修正定位后通过。截图另发现临时提示会覆盖单号或客户，改用页头状态，补测待核对表单只读、无权时的提示及无重复浮层，复测通过。
- Flutter：`flutter test --no-pub` 共 88 项通过。修正新测试中两处大括号风格提示，订单及转单 6 项复测通过，`flutter analyze --no-pub` 无问题。未生成安装包。
- Ruff、JavaScript 语法及 63 项网页回执匹配检查通过。三个网页入口共 82 处本地脚本和样式均引用 `2974`，`app.1525928a.js` 与 32 段源码一致。

## 升级与回退

在两种数据库中演练 2.9.73 → 2.9.74 → 重启 → 2.9.73 只读核对 → 2.9.74。逐次检查版本、健康、v34 和 30 张业务表摘要。保留一张旧版报价和一张期初采购单。三类新来源共用同一请求号，分别转单后核对回执。

演练用采购单价 5、两笔销售单价各 9，各 2 件。库存由 10 件、金额 50 变为 8 件、金额 40，应收 36，应付 10，转单关联 3 条。重启及回退只读时业务记录不变。再次升级后按报价出库、订单出库、采购入库逆序删除关联待审单，恢复 10 件、金额 50，应收应付及关联数均为 0。删除对应来源后旧请求不能重建。

从 2.9.73 试升不需迁移。先停写，确认备份可恢复，核对结果不明的订单、报价、出入库流水和应收应付。统一切换服务和网页，刷新电脑端及 `/m`。回退 2.9.73 后仍能查询转单回执，但新建回查返回 404，不能据此判断原单未保存。旧服务忽略新建请求号，不能混用写入节点，回退后不得重放未确认请求。不会自动补造历史回执或清理旧单。

未做后端全量回归、实际业务数据核查、真实备份恢复、Docker 构建或 Android 真机联调。未提交、推送、上线、构建或发布 APK。
