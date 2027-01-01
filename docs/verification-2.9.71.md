# PSI 2.9.71 其它出入库重复提交验证

2026-12-31，本地候选，接续 2.9.70。数据库 v34，网页资源 `2971`，Flutter 源码 `0.3.18+27`。所有数据来自本机临时账套，未检查实际业务库，以下结果不表示线上已经出现重单。

## 问题和结果

2.9.70 的其它入库、其它出库会接收但忽略新建请求号。同一制单账号从电脑和手机并发提交同一请求三次，原来会生成三张待审单。**保存时库存仍然正确；如果审核员逐张审核，才会产生三次库存变动。**

每组独立购入 4 件单价 10、6 件单价 20，期初共 10 件、金额 160。单据分两行录入同一商品，1 件单价 7、2 件单价 9，合计 3 件、录入金额 25。SQLite 和 PostgreSQL 均复现以下结果。

| 单据和计价方法 | 旧版审核全部三张后 | 新版审核唯一一张后 | 新版反审后 |
| --- | --- | --- | --- |
| 其它入库，移动平均或先进先出 | 19 件，235 | 13 件，185 | 10 件，160 |
| 其它出库，移动平均 | 1 件，16 | 7 件，112 | 10 件，160 |
| 其它出库，先进先出 | 1 件，20 | 7 件，130 | 10 件，160 |

新版一次保存、两次返回原单。审核一次产生两条明细对应的两条库存流水、一条审核记录。出库的库存成本由计价方法决定，不是单据录入金额。

## 核对规则

- `POST /api/misc/{btype}` 的 `misc_in`（QTR）和 `misc_out`（QTC）使用现有 `trade_requests`，请求号与单据在同一事务提交。首次失败不占号。同账号、类型和请求号重试时只核对原单；改变仓库、单位、经手人或明细等返回 409。不同请求号仍能分批开单。
- 电脑网页、手机网页及 Flutter 新建时生成 `request_id`。保存响应不明确时，有新建和查询权限的制单人只查一次 `GET /api/misc/{btype}/receipt?request_id=...`，不自动重发。核对类型、单号、请求号、日期、仓库、单位、经手人、逐行明细和合计。未确认时锁住重复保存。只有开单权的人员仍可新建，不能回查，需请有权人员查单。
- 回执只核对本次创建，**「已核实原单」不等于「已审核」**。待审时验证没有库存或成本记录，已审时核对库存流水与回冲记录。审核、反审不会改变原始开单内容。只返回首次保存的 `expected`（若当时有查询权），不提供新的操作确认值。另一端审核或反审后，须重新核对详情才能继续操作。
- 原单修改、删除、回执不完整或库存流水不匹配时拒绝确认，不补建单据。已结账时可以核对未变更的原单，不能新建。无请求号的旧客户端、重新填单或改用新请求号不在防重范围内，不自动合并历史单据。

## 本机验证

在 `jxc_new` 下分别用临时 SQLite 和独立 PostgreSQL 测试库执行。PostgreSQL 使用项目测试夹具及本机 `pgserver`，每例使用独立数据库。不要连接业务库。

```sh
python -m pytest -p no:cacheprovider -ra \
  tests/test_reviewed_misc_retry.py tests/test_misc_retry.py tests/test_outsource_retry.py \
  tests/test_stock_access.py tests/test_mobile_web.py tests/test_flows.py \
  tests/test_batch_dates.py tests/test_asset_cache.py tests/test_mobile_contract.py \
  tests/test_issue_guard.py::test_delete_pending_documents \
  tests/test_period_integrity.py::test_shared_review_count_matches_open_documents_only \
  tests/test_period_integrity.py::test_shared_pending_is_not_cut_off_by_history_limit \
  tests/test_history_access.py::test_source_query_required_for_stock_documents \
  tests/test_history_access.py::test_misc_export_matches_report_columns_and_filtered_rows \
  tests/test_history_access.py::test_movements_live_menu_export_and_production_scope
```

- 首轮修复时 PostgreSQL 有 5 项失败：已审回执在只读事务中用了审核写入的行锁。改用同一只读快照核对流水和回冲记录，保留写操作的原有锁。补测缺失回冲记录和回执确认值损坏。
- 最终 SQLite、PostgreSQL 各 270 项通过，逐项名称相同，无失败或跳过，含修复前失败的 4 个并发场景。回执 50 项（本次新增 18 项）、库存权限与流程等 191 项、待办与删除等 29 项。包括关账和重开、5,001 张待审单、手机删除和查询权限。测试客户端有弃用警告。
- Edge + Playwright 在项目根目录运行 `node tools/test_entry_forms.cjs`，分别传 `--reviewed-misc-receipt`、`--misc-version` 和 `--misc-receipt`，三组均通过。验证保存成功但响应丢失时一次提交、一次查询，无查询权时只提交；错误回执不能再次保存。回查前已审核或已审核又反审时，电脑原页面禁用保存、审核和反审。另测修改、打印、删除、审批冲突和六类即时过账单据。网页核对逻辑另用旧版直返、十位小数金额、行序和错误字段进行检查。
- `jxc_flutter` 运行 `flutter --no-version-check test --no-pub --reporter expanded`，84 项通过，含其它入库、其它出库的模拟请求、返回错误、旧服务直返及无查询权限。`flutter --no-version-check analyze --no-pub` 无问题，Dart 格式检查通过。
- Ruff 和 JavaScript 语法检查通过。三个网页入口共 82 处本地脚本及样式引用均为 `2971`，电脑端 `app.aaf6123b.js` 文件名与摘要一致。

## 升级和回退

两库均演练 2.9.70 → 2.9.71 → 重启 → 2.9.70 只读核对 → 2.9.71。逐次核对服务版本、健康状态、v34 和 16 张业务表摘要。旧待审入库仍可查，旧报溢与新出入库使用同一请求号仍能区分。两张新单保存后仍为 10 件、金额 160；先进先出下先审核入库 2 件至 12 件、金额 178，再审核出库 3 件至 9 件、金额 148。重启、旧版只读核对均不改变业务表，再升级并逆序反审后恢复 10 件、金额 160。

从 2.9.70 试升无需迁移。先停写，确认备份可恢复，核对未确认的待审单、审核记录和库存流水。统一切换服务和网页，刷新电脑和手机页面。旧 APK 没有这两类请求号保护，试升时可使用新版 `/m`。旧服务不识别这两类请求号，不能混用写入节点，回退后不得直接重放。

未做后端全量回归、真实备份恢复、Docker 构建或 Android 真机联调。未提交、推送、上线、构建或发布 APK。
