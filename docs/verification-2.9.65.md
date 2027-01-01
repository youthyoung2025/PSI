# PSI 2.9.65 材料计划验证记录

2026-12-31，本地候选，基线为 2.9.64。以下均使用本机临时数据库及合成数据。异常明细由测试构造，不代表实际账套发生过相同问题。未修改网页资源、Android `0.3.13+22`、权限或数据库结构 v34。

## 本轮修复

| 场景 | 修复前 | 2.9.65 |
| --- | --- | --- |
| 管理员补关联，计划号前后带空格 | 校验成功，却将原字符串写入领料单和日志，正式计划汇总不到该单 | 以锁定的计划号写入两处。空白或不存在的计划号仍拒绝，不重复扣料 |
| 计划快照中同一材料重复 | 按材料汇总时只保留一行，转领料却会生成两行 | 计划明细和转领料返回 409，不生成领料单、不占用请求号。实际领退料单仍允许同料分行 |
| 已过账材料在计划中缺失 | 汇总找不到材料，入库审核只返回无提示意义的错误 | 返回 409，明确要求核对原计划 |
| 退料单所有明细缺失、仅少一行，或领料流水数量错误 | 可能算出错误的净领料，仍允许通过成品入库审核 | 核对已审核且已过账的领退料与库存流水。冲突时返回 409，保留原待审单、库存及审核记录 |

计划明细与状态刷新按单号分批查询流水，每批最多 300 个单号，逐单核对业务类型、材料、仓库、方向、数量及相同行的次数。只查汇总时不加载成本快照。退料成本仍按实际过账顺序核算。入库审核不按 BOM 再扣原料；计划理论用量与实际用量仍可有差异。

## 验证结果

SQLite 和 PostgreSQL 各通过 **142 项**，按用例名及参数核对一致，无失败、无跳过。新增 7 项，覆盖两种计价方式的补关联、重复计划材料及四类不完整数据。测试客户端有依赖弃用警告。修改的三个 Python 文件通过项目 Ruff 检查。

- **领退料闭环**：购入原料 40 件，单价 4 元。同料分两行领出 20 和 11 件，补关联后库存 9 件、36 元。原计划不可删除或再次转领料。退回 1 件后成品入库，净领料 30 件，原料维持 10 件、40 元。反审入库、撤销退料、反审领料后原料恢复 40 件、160 元，成品为 0。移动加权和先进先出结果一致。
- **全退和损坏记录**：实领 2 件，分两行各退回 1 件。在临时库中分别移除一行、全部退料明细，旧逻辑均可通过入库审核。候选版均拒绝，未新增成品流水。另验证领料流水数量与明细不符、原计划缺少对应材料时，同样保留待审单。
- **分批与旧单核对**：另在两库用 301 个模拟单号验证流水核对，全部匹配时通过，仅第 301 张数量不一致时返回 409。文末两条只读查询均已在临时表验证，空值和空字符串形式的未关联单不误报。
- **跨版本演练**：在 2.9.64 先领 7 件、退 1 件，计划生产 2 件，已入库 1 件，另有 1 件待审核。在同一临时数据库上依次切换到 2.9.65、重启、切回 2.9.64。每次启动核对健康状态、版本和 v34，并在继续操作前比对上一步的 13 张业务表，内容均一致。新版完成第二张单的审核，重复审核只保留一笔成品流水；成品为 2 件，原料维持 34 件、136 元。

复跑专项时，在隔离副本 `jxc_new` 目录运行以下用例。默认用临时 SQLite；另用 `JXC_TEST_TEMP_PG=1` 和 `pgserver` 为 PostgreSQL 创建独立临时实例。不要指向业务数据库。此次 Windows 测试将数据库数据目录放在独立的可写临时路径下。

```sh
python -m pytest -p no:cacheprovider -ra \
  tests/test_production_plan.py tests/test_issue_guard.py tests/test_production_reversal.py \
  tests/test_production_numbers.py tests/test_production_permissions.py tests/test_mobile_web.py \
  tests/test_production_commit.py::test_link_respects_closed_issue_month \
  tests/test_production_commit.py::test_link_checks_identity_and_admin_after_lock \
  tests/test_production_commit.py::test_plan_issue_rejects_malformed_day_before_claiming_request \
  tests/test_catalog_guard.py::test_restricted_bom_cannot_remove_plan_requirement_or_change_demand \
  tests/test_catalog_guard.py::test_production_catalog_queries_are_batched \
  tests/test_inventory_sync.py::test_returns_price_cost_and_undo
```

## 升级与旧单

从 2.9.64 试升不需要数据迁移或新 APK。**不会自动改写旧单据。** 先备份，在授权的数据库副本执行下列只读查询。第一条列出已有计划号但找不到对应计划的领料单；第二条列出同一材料重复的计划。正常未选计划的领料单不在第一条结果中。

```sql
SELECT DISTINCT pr.num, pr.plan_num
FROM productions pr LEFT JOIN material_plans mp ON mp.num = pr.plan_num
WHERE pr.ptype = '生产领料' AND COALESCE(pr.plan_num, '') <> '' AND mp.num IS NULL
ORDER BY pr.num, pr.plan_num;

SELECT num, pid, COUNT(*) AS line_count
FROM material_plan_items
GROUP BY num, pid HAVING COUNT(*) > 1
ORDER BY num, pid;
```

查询结果只是核对线索，不替代流水对账。遇到冲突先暂停对应计划的流转，按原单、关联日志、出入库流水和退料记录核实，不要直接去空格批改、补开领料或重审。回退时停写、保留新增数据并切回同版服务和任务进程；旧版不具备上述保护。

本轮未进行全量服务端回归、真实业务数据核对、容器构建、备份恢复或 Android 真机验收。上述应用版本切换不能替代业务副本的升级和恢复演练。
