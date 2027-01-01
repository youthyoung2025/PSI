# PSI 2.9.69 委外加工单据验证记录

2026-12-31，本地候选，接续 2.9.68。数据库 v34，网页资源 `2969`。本次仅在本机临时账套上测试，不代表实际业务数据已发生重复过账。

## 复现与结果

委外加工领料、退料、入库保存即变动库存。2.9.68 接收请求号，但没有用它判断委外单据是否已保存。模拟同一人、同一请求号并发提交三次，SQLite 和 PostgreSQL 均复现。

每项独立测试。期初购入 4 件单价 10、6 件单价 20，共 10 件、金额 160。委外单分两行录入 1 件单价 7、2 件单价 9，单据金额为 25。

| 单据 | 计价方式 | 修复前库存与金额 | 修复后库存与金额 |
| --- | --- | --- | --- |
| 委外领料 | 移动平均 | 1 件，16 | 7 件，112 |
| 委外领料 | 先进先出 | 1 件，20 | 7 件，130 |
| 委外退料 | 两种方式 | 19 件，235 | 13 件，185 |
| 委外入库 | 两种方式 | 19 件，235 | 13 件，185 |

修复后，三次相同提交只有一张单、两条明细对应的两条库存流水，另两次返回原单。撤销测试单后均恢复 10 件、金额 160。回执按录入单价核对，不把领料单的录入金额当成库存结转成本。

## 处理规则

- 电脑端新建 `POST /api/misc/{btype}` 支持 `wailiao`（WL）、`watui`（WT）、`wairu`（WR）。请求号与单据、库存、批次、成本和回执同一事务提交。库存不足时不占用请求号。相同账号、单据类型和请求号下，换加工厂、改仓库或调换行次返回 409；真正分批办理用新请求号。
- 未收到明确保存结果时，电脑端只查询一次 `GET /api/misc/{btype}/receipt?request_id=...`，不自动重发。仅原制单人且目前仍有新建和查询权限时允许回查。只有制单权限的操作员可新建，遇到断线应请有查询权限的人员核对原单及库存流水。
- 回查验证单号前缀、类型、请求号、日期、仓库、经手人、加工厂、状态、明细和金额。无法确认时显示「待核对」并锁定保存。原单修改或删除后，旧回执不能用于确认，也不会补建一张单。后续库存变动或结账不影响核对未修改的原单。
- 只处理电脑端新建委外单据。手机网页和 Flutter 不新增委外菜单，手机会话不能调用这些新建和回查接口。其它入库、其它出库仍按待审流程办理。未传请求号的旧客户端仍会独立开单。

## 验证

- SQLite 和独立 PostgreSQL 各 83 项专项通过，用例名逐项一致，0 失败、0 跳过。包括委外回执 14、其它即时过账回执 18、库存权限 27、单据标识及业务日期 16、手机网页 7、来源单据查询权限 1。测试客户端有弃用警告。
- 本机 Edge + Playwright 执行 `node tools/test_entry_forms.cjs --misc-receipt`。模拟服务已保存而响应丢失，三类委外单据均只有一次提交、一次查询，原单号与库存正确。回执中的加工厂、单号前缀或类型错误时不能再次保存；无查询权时只有一次提交。另检验生产退料、报溢、报损的电脑和手机网页。Ruff、JavaScript 语法、三套网页入口的本地资源版本、静态包摘要和 Git 空白检查均通过。
- 两库均演练 2.9.68 → 2.9.69 → 重启 → 2.9.68 只读 → 2.9.69。每次切换核对服务版本、健康状态、v34 和 15 张表。原报溢回执与三类委外回执同号不串单，旧委外领料单可查。在先进先出下，原商品 9 件、金额 150，新领 3 件、退 1 件、入 2 件后仍为 9 件、金额 145；重启与回退保持不变，再升级并逆序撤销三张新单后恢复 9 件、金额 150。

后端专项在 `jxc_new` 运行。默认使用临时 SQLite，另设置 `JXC_TEST_TEMP_PG=1` 并通过 `pgserver` 建立独立 PostgreSQL 测试库，不连接业务库。

```sh
python -m pytest -p no:cacheprovider -ra \
  tests/test_outsource_retry.py tests/test_misc_retry.py tests/test_mobile_web.py \
  tests/test_history_access.py::test_source_query_required_for_stock_documents \
  tests/test_stock_access.py::test_outsourcing_obeys_entry_and_query_menu \
  tests/test_stock_access.py::test_inventory_creation_rechecks_entry_before_numbering \
  tests/test_stock_access.py::test_inventory_edit_rechecks_query_before_undo \
  tests/test_stock_access.py::test_waiting_inventory_request_cannot_change_identity_or_book \
  tests/test_batch_dates.py::test_document_identity_and_calendar_day_before_posting
```

## 升级与回退

从 2.9.68 试升无需迁移。先确认备份可恢复，停写并核对所有结果不明的单据，再统一切换服务与网页并刷新缓存。旧网页不会发送这三类请求号，旧服务也不会检查它们；禁止混用旧写入节点或在回退后直接重放请求。升级不会重写历史库存或补发旧回执。

本轮未做后端全量回归、真实备份恢复、Docker 构建或真机测试。Flutter 源码未变，仍为 `0.3.16+25`，未重跑 Flutter 测试，未构建或发布 APK。未提交、推送或上线。
