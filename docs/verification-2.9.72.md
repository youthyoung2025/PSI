# PSI 2.9.72 盘点重复提交验证

2026-12-31，本地候选，接续 2.9.71。数据库 v34，网页资源 `2972`，Flutter 源码 `0.3.19+28`。仅使用本机临时账套和合成数据，未检查实际业务库。

## 复现与修复

账实相符时，盘点不写库存流水，选品时取得的 `count_version` 仍然有效。2.9.71 未识别盘点请求号，同一制单人从电脑、手机并发提交同一请求三次，可以生成三张待审核盘点单。**重复的是单据，不是库存扣减。** 移动平均、先进先出分别用明盘和盲盘验证，两库各复现 4 例。

| 两行均无差异，同一请求提交三次 | 2.9.71 | 2.9.72 |
| --- | --- | --- |
| 盘点单头、关联的 `purchase_orders` 记录、回冲记录 | 各 3 条 | 各 1 条 |
| 两套差异明细、库存流水 | 均为 0 条 | 均为 0 条 |
| 库存数量和金额 | 不变 | 不变 |

新版首次保存成功，另外两次返回原单号，手机待审核队列仅增加一张。主动用新请求号复盘仍可独立成单。混合盘点中，一行不变，另一行由 10 件、单价 5 分别盘至 0、8.5、12 件，期末金额分别为 0、42.5、60。只有差异行写入明细和流水，审核、反审不再次调整库存，删除符合条件的待审单后恢复原数量和金额。

## 核对规则

- `POST /api/check` 在同一事务保存请求号、单据和库存变动。新请求仍须逐行核对 `count_version`，过期返回 409。同一账号和请求号重试时核对原始提交，包括行序、无差异行和库存版本；内容不同返回 409。首次保存中途失败会一并回滚，不占用请求号。
- 电脑网页、手机网页和 Flutter 保存响应不明时，有开单和查询权限的制单人只查一次 `GET /api/check/receipt?request_id=...`，不自动重发。核对单号、类型、请求号、状态、仓库、日期、备注及逐行实盘数。结果未确认时先查原单，不能直接重填。只有开单权的人员仍可新建，不能回查。
- 含请求号的新单在原有回冲记录中保存制单人填写的商品和实盘数。回执不返回账面数、差异、成本或库存确认值。对照两套单据、明细、回冲记录与本单流水；原单删除或记录不符时拒绝确认，不补建。后续库存变动、审核或反审不妨碍核对原单，返回当前审核状态。已结账期间可以核对原单，不能新增。
- 旧客户端不传请求号时仍只返回单号，不提供防重。不同账号、不同请求号或重新填单不视为同一次提交。不自动处理历史单据。

## 本机验证

在 `jxc_new` 目录按下列范围分组运行，分别使用临时 SQLite 和本机 `pgserver` 独立测试库，每例使用新数据库。不要连接业务库。

```sh
python -m pytest -p no:cacheprovider -ra \
  tests/test_count_retry.py tests/test_inventory_sync.py \
  tests/test_stock_access.py tests/test_mobile_web.py tests/test_mobile_contract.py \
  tests/test_batch_dates.py tests/test_asset_cache.py \
  tests/test_flows.py tests/test_misc_retry.py tests/test_transfer_retry.py \
  tests/test_production_retry.py::test_concurrent_receipt_then_review_and_reverse \
  tests/test_reviewed_misc_retry.py::test_one_pending_document_and_posting_after_three_submissions \
  tests/test_issue_guard.py::test_delete_pending_documents \
  tests/test_period_integrity.py::test_shared_review_count_matches_open_documents_only
```

- SQLite 和 PostgreSQL 各 313 项通过，逐项名称相同，无失败或跳过。盘点与库存同步 62 项（新增 21 项），权限与移动端等 158 项，共用流程 93 项。包括修复前失败的 4 例，另测撤权、跨账号、关账、异常回滚及原始记录不一致。测试客户端有弃用警告。
- Edge + Playwright 在项目根目录运行 `node tools/test_entry_forms.cjs`，分别传 `--count-receipt`、`--count-review`、`--stock-read`、`--stock-report-scope`，四组通过。电脑端和手机端均覆盖保存成功但响应丢失、错误实盘数和无查询权。前两种情况只提交一次、查询一次；无查询权时只提交一次。另核对库存变化后的旧表单冲突，以及保存、打印、审核和反审。
- `jxc_flutter` 下运行 `flutter --no-version-check test --no-pub --reporter expanded`，85 项通过。模拟请求覆盖正常回执、行序及数量错误、无权、冲突和旧服务直接返回单号。`flutter --no-version-check analyze --no-pub` 无问题，Dart 格式、Ruff 和 JavaScript 语法检查通过。

## 升级与回退

两库均演练 2.9.71 → 2.9.72 → 重启 → 2.9.71 只读核对 → 2.9.72。逐次核对健康状态、版本、v34 和 18 张业务表摘要。旧盘点仍可查；旧报溢和新盘点使用相同请求号时各自核对原单。

先进先出下购入 4 件单价 10、6 件单价 20，共 10 件、金额 160。先保存无差异盘点，再保存含差异的盘点至 7 件、金额 130。审核、重启、旧版只读核对、再升级和反审后仍为 7 件、130。删除对应待审盘点后恢复 10 件、160，再用原请求号提交返回 409。

从 2.9.71 试升无需迁移。先停写，确认备份可恢复，核对结果未确认的盘点单及流水。统一切换服务和网页，刷新电脑和手机页面。旧 APK 不发送盘点请求号，试升时可用新版 `/m`。旧服务的回执查询返回 404，保存时忽略盘点请求号，不能混用写入节点，回退后不得直接重放。

未做后端全量回归、真实备份恢复、Docker 构建或 Android 真机联调。未提交、推送、上线、构建或发布 APK。
