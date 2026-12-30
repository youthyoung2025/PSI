# PSI 2.9.45 本地候选验证记录

2026-12-30。基于 2.9.44，数据库 v34、Flutter 源码 `0.3.12+21` 不变。本地隔离验证，未部署、发布或打包 APK。

## 往来资料与客户专项权限

旧版在登录校验和实际写入之间撤销菜单，仍可从电脑或手机新建含 16 元余额的客户及供应商、改名或删除。协议价与料号同样可在撤权后新增、覆盖或删除。`pid: true` 会命中 1 号商品，能把该商品的 6 元协议价改为 0。两个数据库各复现 16 项旧行为。

- `customers`、`suppliers`、`custprice`、`partno` 的写入在同一事务先复核账号、会话和账套，再按当前模块、菜单和可接洽客户范围检查。登录失效或账号停用返回 401，撤权返回 403，账套发生变化返回 409。范围外的原记录仍按未找到处理。
- `POST /api/custprice` 和 `POST /api/partno` 的 `pid` 限定为正的 64 位有符号 JSON 整数，不能用布尔、文本或浮点数代替。支持明确的零元协议价。
- 保留开单选择、手机新增、制单后余额和历史关联检查。没有自动改写客户、供应商或历史价格。

## 本机验证

在[隔离环境](verification-2.9.8.md)的 `jxc_new` 下定向运行：

```text
python -m pytest tests/test_partner_integrity.py tests/test_catalog_guard.py tests/test_mobile_web.py tests/test_workflows.py tests/test_price_path.py -k "test_partner_integrity or test_reject_phantom or test_partner_import or test_csv_import_rechecks or test_access_refresh or test_order_conversion_preserves_agreed or test_price_path or test_ledger_matches"
```

- SQLite、PostgreSQL 各 127 项通过，逐项一致，无跳过。新增 48 项，另 101 项未选中。检查撤权、停用、退出单一登录、切换账套、管理员降权、客户范围与编号类型，以及首次开单与改名竞争、往来余额和转单价格。
- Edge 电脑和手机网页完整流程通过，116 张截图，包括同时开单与编辑资料、受限账号、零元协议价与打印。
- 两库各从 2.9.7、2.9.24、2.9.41、2.9.43、2.9.44、2.9.45 抽样升级或同版启动、重启并连续恢复两次。64 张表摘要一致，库存 8、金额 40、应收 18.375、应付 57、现金 11、预收 2。首次 SQLite 演练误用已停用的 R1 做成功用例，实际被拒；保留停用拒绝检查，另用在用商品验证协议价与料号保存和删除。补测两种往来资料带 16 元余额时能改电话、不能清零或删除。

本版另在 Edge 各复现协议价和料号的空白保存、旧页面覆盖新值、确认删除时误删新值，共 6 项。未计入通过数，仍需单独修复。

## 升级与回退

沿用[CSV 与往来资料导入](verification-2.9.44.md)的要求。停写、备份，抽查撤权前后的资料、往来余额及 1 号商品的协议价和料号。检查集成的编号类型。回退时暂停资料维护，核实是否存在在途请求，防止旧权限再次生效。
