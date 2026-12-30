# Docker 与群晖 Container Manager 部署

在项目根目录使用支持 Compose v2 的 Docker 环境。默认方案有应用、PostgreSQL 16、Redis 7、队列工作进程和定时任务五个服务。分离方案额外使用 Nginx。

## 首次部署

在解压后的项目根目录运行 `sh init-env.sh` 即可创建权限为 600 的 `.env`。脚本依赖 OpenSSL，生成三个独立的 48 位十六进制随机密码，不覆盖已有配置。生成后跳过下面的手工复制步骤。

如果手动配置，先复制配置样例，分别填写三个随机密码。可连续运行三次 `openssl rand -hex 24`，每次取一个独立结果。管理员初始密码长度为 6 至 256 个字符。

```sh
cp .env.example .env
chmod 600 .env
```

- `PG_PASSWORD` 用于 PostgreSQL。已有卷需保留原数据库密码，修改环境变量不会自动更新库内密码。
- `REDIS_PASSWORD` 用于 Redis，入口脚本负责把密码编码到 Redis 连接地址中。
- `JXC_ADMIN_PASSWORD` 用于首次创建管理员或升级原默认管理员。已修改过的管理员密码不因编辑环境文件而重置。
- `APP_PORT` 默认为 8899，分离部署的 `WEB_PORT` 默认为 8080。新部署默认使用 `WORKERS=auto`，按资源选择 1 或 2 个 Web 进程。已有配置继续优先，升级不会改写 .env。连接预算见下文的多进程预算。

保存配置后执行以下命令。不要将含有明文密码的完整 Compose 配置或环境文件发给别人。

```sh
docker compose config --quiet
docker compose build app
docker compose up -d
docker compose ps
```

管理员用户名为 `admin`，新库初始密码是本地 `.env` 中的 `JXC_ADMIN_PASSWORD`。登录后修改密码并重新登录。浏览器访问 `http://服务器IP:8899/`，移动端访问 `/m`。限制主机端口只允许可信网段访问，跨网访问使用 VPN 或 HTTPS 反向代理。首次启动直接创建基础表并升级结构，无需提供 SQLite 文件。应用就绪后才启动队列和调度器。检查 `/api/health` 返回 HTTP 200，登录后核对产品、仓库、库存及一笔测试单据。

分离部署请将命令中的 `docker compose` 换成 `docker compose -f docker-compose.split.yml`，构建时执行 `build api web`。仅选择一种部署方式。标准版端口为 8899，分离版只向外提供 8080。需要本机构建镜像，准备好 Docker 镜像仓库、Debian 软件仓库和 PyPI 的网络访问。

## 数据和升级

群晖可将完整项目放入持久共享文件夹，在 Container Manager 项目中使用项目根目录与对应 Compose 文件。若界面无法读取环境文件，请在该目录通过 SSH 使用 Compose。保持项目名稳定，避免误用其他项目的空卷。数据库、Redis 和应用备份分别使用命名卷 `jxc_pgdata`、`jxc_redisdata` 和 `jxc_backups`。若改为目录挂载，需保证容器内应用用户 UID 10001 可写备份目录。

### 多进程预算

当使用 PostgreSQL、Redis 和 JXC_DB_LOCK=0 且 WORKERS=auto 时，服务启动会按可用逻辑 CPU、可见内存和连接预算共同选择 Web 进程数。默认 Web 总预算 64，另需给任务进程、调度器、备份、数据库维护和其他应用留足连接。源码包默认使用 Python 计算，保留 Go 模块源码，可在构建镜像前为目标平台编译。

### 从 2.9.7 试升至 2.9.8 本地候选

2.9.7 和 2.9.8 都是 v34。首次启动 2.9.8 时在 `settings` 中建立内部任务标识。升级前核对所有在途领料请求和后台任务，保存需要保留的报表。旧任务不能续跑，旧链接不能再下载。升级不需要系统初始化。见[2.9.8 本地验证与限制](docs/verification-2.9.8.md)。

2.9.6 为 v32，跨版本升级依次增加 `periods.revision`（v33）和 `trade_requests`（v34）。先看[2.9.7 升级说明](docs/release-2.9.7.md)和[分轮实测、财务口径及风险](docs/verification-2.9.7.md)。更早版本还需阅读[2.9.6 升级说明](docs/release-2.9.6.md)。演练用独立项目名、容器、端口、数据库副本、备份目录和空队列，不要复用业务数据卷、Redis 地址或导出目录。

以后正式切换前需明确授权，并由财务确认「采购退货价差」科目及是否需要人工处理历史差异。升级不改旧凭证，反结账后重新月结会按新规则计算。先记录排队、运行中及失败的任务号，核对期间及执行结果。不要让旧工作进程接收新任务；旧无身份或修订号的任务不会续跑，旧导出链接需要重新生成。队列配置错误或提交未确认时不会自动改为同步执行。

1. 记录旧项目名、实际数据卷名和原始配置，保留旧代码。使用原项目的 `docker compose ps` 和 `docker volume ls` 进行核实。新版目录名发生变化时，使用 `docker compose -p 原项目名` 或保持目录名和项目名不变。默认方案设有固定容器名，在同一宿主机进行独立试升时需要调整这些名称和端口。
2. 暂停开单并等队列完成。先在旧版界面导出数据及备份，停用应用、工作进程和定时器。保留数据库服务。额外保存一份 PostgreSQL 自定义归档到受保护的目录，并在隔离空库中验证可以恢复。旧备份可能含有旧版明文凭据，请加密保管。
3. 在独立数据库副本先演练一次升级。升级时不要运行 `init-env.sh`。沿用副本的 `PG_PASSWORD`，补全 `REDIS_PASSWORD` 和 `JXC_ADMIN_PASSWORD`，三者须不同。若旧配置曾让 Redis 和数据库共用密码，请保留数据库原密码并更换 Redis 密码。检查旧 `APP_VERSION` 覆盖项，候选构建标签为 `2.9.8`。升级前后均执行[库存只读核对](docs/upgrade-2.9.1.md)。旧的 `verify_legacy_stock.sql` 仅限特定 v32 副本，不能用于 v33 或 v34。
4. 在维护窗口更新代码并重建应用。以下示例按默认部署方式给出。第一组命令在旧项目目录执行，第二组在新代码所在的同一 Compose 项目下执行。停机前确认有足够空间保存备份和重写成本列。PostgreSQL 若需要转换旧的单精度字段，迁移会暂时锁表。

```sh
umask 077
docker compose stop scheduler worker app
mkdir -p backups
dump="backups/before-upgrade-$(date +%Y%m%d_%H%M%S).dump"
docker compose exec -T db pg_dump -U postgres -d jxc -Fc > "$dump" &&
  docker compose exec -T db pg_restore --list < "$dump" >/dev/null
```

任何一步失败请停止升级，保留原数据。归档目录可读只说明文件格式可识别，仍需验证完整还原。

```sh
docker compose config --quiet
docker compose build app
docker compose up -d --no-deps --wait app worker scheduler
docker compose ps
```

以上命令假定数据库和 Redis 已使用目标配置正常运行。若旧版需要增加 Redis 或变更其凭据，先单独核对原卷与连接配置，按新版配置启动 Redis 并确认健康，再启动应用和任务进程。

5. 确认 `/api/health` 为 200，`/api/version` 为 `2.9.8`，迁移记录最新为 v34。复核商品数、各仓数量、批次余额、库存金额、最近月结凭证、应收应付和一笔测试导出。升级后先生成一份新版本备份。正式恢复写入前，核对用户与权限。重新登录时，已自定义管理员密码保持有效，旧版默认管理员使用新初始密码。普通用户若沿用旧共享初始密码或空密码，需要管理员重置。
6. 若无法通过核对，保持停写，保留失败现场。用旧代码、旧配置和升级前已验证的副本恢复。不要执行 `docker compose down -v`，它会删除卷。旧版程序不能验证升级后的 Argon2id 密码。

## 备份与恢复

- 在新版项目目录执行 `sh backup.sh` 可额外生成 `backups/*.dump`，脚本检查归档目录并保留旧文件。分离版使用 `COMPOSE_FILE=docker-compose.split.yml sh backup.sh`。请自行安排异机复制、定期恢复和空间管理。
- 系统生成的 `jxc_full_*.sql.gz` 保存在 `/app/backups`。定期复制到另一台设备，核验完整性，并在同版本的独立数据库演练恢复。
- 网页恢复仅接受与服务器受信备份目录同名、内容一致且数据库迁移记录完全匹配的 PostgreSQL 系统全库备份。迁移记录不同的旧备份需先在独立环境恢复并升级至目标版本（2.9.8 为 v34），再创建新版备份。跨机器时先由管理员核验来源与校验和，再将原文件复制到该目录。压缩文件上限 1 GiB，解压后上限 8 GiB。分离部署的 Nginx 限制整个请求为 64 MiB，其他代理也可能更低。大文件优先使用离线恢复。
- 2.9.8 网页恢复 PostgreSQL 成功时会同时注销旧登录并更换任务标识。使用系统生成的 SQLite 快照离线恢复时，首次启动会生成新标识。手工恢复 `.dump`、直接复制数据库或回滚数据卷可能一并还原旧标识及会话，不能依靠此保护。请停写、停止工作进程与定时器，隔离旧队列及导出目录，核查会话和任务后再开放。失效链接不会删除磁盘上的文件。
- 还原到旧时间点不会保留该时间点之后的单据和开单回执。停写时一并停止工作进程，隔离旧队列和导出文件，记录所有在途请求并人工核对；不要直接重放。
- 恢复前暂停业务并保留回退副本，恢复后重新登录，核对库存、单据和余额。自定义格式的 `.dump` 需用 PostgreSQL 工具在独立空库还原，不能作为网页恢复文件。

## 可选的手动 SQLite 迁移

仅对可信 JXC 数据库使用。停写后先取得 SQLite 一致性备份。预先创建独立的空 PostgreSQL 数据库，配置 `JXC_DB_DSN` 和 `PGPASSWORD`，并将 `SRC_SQLITE` 指向该备份。安装后端依赖后在项目根目录执行 `python migrate_to_pg.py`。脚本只读打开源文件，校验表和行数，复制显式索引、视图并校准序列，遇到目标库已有表或源库含自定义触发器时终止。完成后再将应用指向该数据库，启动并核对数据。


## Windows 本机试用

使用 Python 3.11 或更高版本，双击 `jxc_new/启动服务端.bat`，优先复用已有虚拟环境。首次运行需能安装依赖。新库请按提示输入两次密码。默认通过 `http://127.0.0.1:8899` 在本机使用，手工备份位于 `jxc_new/backups`。恢复 SQLite 前停止服务，保留原数据库和相应的 WAL、SHM，先将快照单独放入一个干净的试用目录进行核对，避免与旧日志文件混用。
