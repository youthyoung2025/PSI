# 本地修订版的构建和验收

本包为 PSI 2.7.1-local。上游基线是 `a60038d62950030e0de24993f9f9bb07ef649c65`。应用显示版本 2.7.1，数据库迁移版本 30，默认 Docker 镜像标签 2.7.1-local。

## 文件完整性

解压后在项目根目录运行 `sha256sum --quiet -c SHA256SUMS.txt`。该清单覆盖源码、前端资源、文档和脚本，清单本身除外。应在修改任何文件之前运行。

## 测试环境

在没有业务数据的独立目录使用 Python 3.11 或更高版本，以下为 Linux 命令。测试按用例创建临时库，不应指向正式服务。请使用干净的终端，移除自定义数据库、备份与队列环境变量。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r jxc_new/requirements.txt -r jxc_new/requirements-dev.txt
unset JXC_DB_DSN REDIS_URL BACKUP_DIR EXPORT_DIR JXC_TEST_TEMP_PG
python tools/build_assets.py
ruff check --config jxc_new/pyproject.toml .
(cd jxc_new && python -m pytest -o addopts= -q -rs)
python tools/benchmark_reports.py
```

仅复测初次检查的六个问题，可在 `jxc_new` 目录执行 `python -m pytest -q tests/test_psi_inventory.py`。只改脚本后运行 `python tools/build_assets.py`，它从现有打包文件读取脚本顺序并生成新摘要。请保留旧包直至脚本完成。需要更新浏览器资源版本时使用 `--version` 参数。

### 临时 PostgreSQL

在支持 pgserver 临时实例的环境使用非 root 账号执行。实际恢复测试需要匹配的 `pg_dump` 和 `psql` 位于 PATH。若环境限制 Unix 套接字，可在独立测试机使用本地 TCP 测试实例。正式部署不依赖 pgserver。

```sh
python -m pip install pgserver==0.1.4
export PATH="$(python -c 'import pgserver,pathlib; print(pathlib.Path(pgserver.__file__).parent / "pginstall/bin")'):$PATH"
(cd jxc_new && JXC_TEST_TEMP_PG=1 python -m pytest -o addopts= -q -rs)
python tools/benchmark_reports.py --postgres
```

### 性能对照

如果另有干净的上游 2.7.0 源码目录，可通过 `python tools/benchmark_reports.py --root ../PSI-2.7.0` 使用同一脚本测原版。增加 `--postgres` 测 PostgreSQL。每轮检查全部商品的期初、收入、发出和期末，输出 JSON 包括轮次、业务查询计数和耗时中位数。

## 部署前

- 在隔离库演练升级与恢复，确认数据库迁移、商品、库存、利润、往来、月结、用户权限及最近备份。
- 检查两份 Compose 文件的配置。仅部署实际选择的一种，按 [DOCKER.md](DOCKER.md) 操作。
- 核对电脑与手机端的登录、销售单批号、自动分批、导出、注销，以及修改密码后的重新登录。
- 修改版本后同步更新应用版本、项目元数据、静态资源版本、镜像标签、文档和校验和。不要将运行时数据库、日志、导出文件、环境密码和备份放入发行包。
