# PSI 2.9.73 材料领用计划防重验证

2026-12-31，本地候选，接续 2.9.72。数据库 v34，网页资源 `2973`，Flutter 源码维持 `0.3.19+28`。以下结果来自本机隔离账套，未核查实际业务数据。

## 问题与影响

2.9.72 的「材料领用计划单」会拦截正在保存时的连续点击，但服务端不识别新建计划的请求号。同一账号并发提交相同请求两次，可以得到两张不同的 `JH` 计划。每张都能各转一张待审领料单。**建计划和转单都不会扣料；两张领料单分别审核后，才会多扣一份原料。** 同一计划不能重复转单的限制仍然生效。

两库各做两组实验：原料 4 件单价 10、6 件单价 20，共 10 件、金额 160。成品计划量 1.5，BOM 单耗 2，应领 3 件。将生成的每张计划分别转给不同领料人，再逐张审核。

| 阶段 | 2.9.72 | 2.9.73 |
| --- | --- | --- |
| 重复提交、转领料 | 2 张计划、2 张领料单 | 1 张计划、1 张领料单 |
| 领料审核前 | 10 件、160 | 10 件、160 |
| 审核后，移动平均 | 4 件、64 | 7 件、112 |
| 审核后，先进先出 | 4 件、80 | 7 件、130 |
| 逆序反审后 | 10 件、160 | 10 件、160 |

对于有意分批、使用不同请求号的两张计划，仍可分别保存。领料日期、部门、领料人、仓库、物料和数量均相同且在近期窗口内，第二次转领料仍会要求确认。该提示不能代替计划创建时的防重。

## 核对规则

- `POST /api/matplan` 使用现有 `trade_requests`，请求号、计划头、用料明细同一事务提交。失败时回滚，不占请求号。相同制单账号、类型、请求号和内容只返回原计划；改日期、成品、仓库、生产数量或备注再提交，返回 409。
- `GET /api/matplan/receipt?request_id=...` 只核对本人新建的计划。回查和重复提交都要有当前的计划开单、查询权限，并核对登录及账套。只有开单权仍可以新建。回执不含建单库存、关联单号或删除确认值。共享计划列表和原有的[制单人、删除及库存权限](verification-2.9.33.md)不变。
- 核对已保存的计划头和用料明细，不按当前 BOM 或库存重新计算。转领料、审核、入库和反审改变计划状态，不改变建单回执。原计划已删除、明细缺失或不符时返回 409，不补建。
- 电脑网页保存响应不明时，有权的制单人只查一次回执。核对计划号、类型、请求号、仓库、日期、成品、生产数量和备注，并校验材料种数为正整数。保存成功显示原计划号；未确认时显示「待核对」。两种情况都锁定本次输入，不自动重发，列表仍按权限操作。确认是新批次再「重置」。
- 旧客户端不传请求号时沿用原返回格式，不提供防重。不同账号、重新填单或新请求号不自动合并。计划新建仍在电脑端办理；手机网页与 Flutter 继续选用已有计划。

## 本机验证

在 `jxc_new` 下分别使用临时 SQLite 和本机 `pgserver`，每例使用独立测试库。以下是三组定向回归范围，不要连接业务库。

```sh
python -m pytest -p no:cacheprovider -ra \
  tests/test_matplan_retry.py \
  tests/test_production_plan.py tests/test_issue_guard.py \
  tests/test_production_numbers.py tests/test_production_permissions.py \
  tests/test_stock_access.py tests/test_mobile_web.py tests/test_mobile_contract.py tests/test_asset_cache.py \
  tests/test_catalog_guard.py::test_bom_validates_both_products_and_quantities \
  tests/test_catalog_guard.py::test_restricted_bom_cannot_remove_plan_requirement_or_change_demand \
  tests/test_reporting_performance.py::test_mrp_stopped_material_blocks_new_results_and_keeps_history \
  tests/test_reporting_performance.py::test_mrp_web_requires_original_result_and_retains_history
```

- SQLite、PostgreSQL 各 248 项通过，逐名一致，无失败或跳过。新建回执 17 项，生产计划、权限与转单等 98 项，库存权限、移动端、BOM 等 133 项。含修复前两项失败用例，以及保存中途失败、操作中撤权、注销和账套切换。测试客户端有弃用警告。
- Edge + Playwright 在项目根目录运行 `node tools/test_entry_forms.cjs`，分别传 `--plan-review`、`--plan-receipt`、`--entry-warehouse`、`--production-receipt`、`--count-receipt`，五组通过。双击后丢失响应只发一次保存、一次查询。另测数量不符、无查询权、错误单号、旧版简短响应和重置后独立建单。由核实后的计划转领料，库存 100 → 审核 97 → 反审 100。更正无效数量后，旧错误提示随下一次提交清除。
- 新浏览器用例初次准备合成商品时缺少必填拼音码，补齐后通过。Ruff、JavaScript 语法检查通过。

## 升级与回退

两库均演练 2.9.72 → 2.9.73 → 重启 → 2.9.72 只读核对 → 2.9.73。逐次检查版本、健康状态、v34 与 19 张业务表摘要。旧计划仍可读，旧盘点和新计划使用相同请求号时不会混单。

先进先出下，领料审核扣 3 件，原料剩 7 件、金额 130。成品入库 1.5 件后不再扣原料。重启、回退只读和再升级均保持数量及金额。先反审领料返回 409；先反审入库再反审领料，恢复原料 10 件、160，成品 0。删除待审业务单及计划后，原请求号不能重建计划。

从 2.9.72 试升无需迁移。先停写，确认备份可恢复，核对结果未确认的计划、关联领料单和库存流水。统一切换服务与网页并刷新。旧服务忽略计划新建请求号，回查返回 404，不可混用写入节点，回退后不得直接重放。升级不会自动清理历史重单。

未做后端全量回归、真实备份恢复、Docker 构建、Flutter 测试或 Android 真机联调。未提交、推送、上线、构建或发布 APK。
