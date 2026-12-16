> 上游历史开发环境记录，其中的路径及辅助脚本不适用于本修订包。当前部署请看 [DOCKER.md](DOCKER.md)。

# C 阶段：数据库架构升级（SQLite → PostgreSQL）交付说明

## 结论
jxc_new 现已支持 **双引擎**，同一套代码、176 个路由零改动：
- 生产/推荐：**PostgreSQL 16**（本地便携版，端口 5433）
- 回退：SQLite（原 jxc_new.db，增强为 WAL + busy_timeout）

## 组成
| 文件 | 作用 |
|---|---|
| `jxc_new/dbcompat.py` | 兼容层：`?`→`%s`、`""`→`''`（保留 AS 别名）、strftime/datetime→to_char、PRAGMA→information_schema、AUTOINCREMENT→BIGSERIAL、rowid→id、last_insert_rowid()→lastval()、双形态行对象(下标+键) |
| `jxc_new/server.py` | `db()` 委托 dbcompat；新增 `/api/engine` 报告当前引擎 |
| `migrate_to_pg.py` | SQLite→PG：翻译建表 + 41 表 374 行数据拷贝 + 序列校正 |
| `start_pg.bat` | 自动拉起 PG(5433) 并以 PG 模式启动服务 |
| `start_sqlite.bat` | 回滚：不设 DSN，走 SQLite |
| `backup_db.bat` | 同时备份 PG(pg_dump -Fc) 与 SQLite 文件 |

## 部署路径
- PG 二进制：`D:\deepseek\pg\pgsql`（便携免安装）
- 数据目录：`D:\deepseek\pg\pgdata`
- 数据库：`jxc`（用户 postgres，trust 认证，仅本机 5433）
- 连接串：`host=127.0.0.1 port=5433 dbname=jxc user=postgres`

## 切换方式
```
启动PG模式:   双击 D:\deepseek\start_pg.bat
回滚SQLite:   双击 D:\deepseek\start_sqlite.bat
重新迁移:     python D:\deepseek\migrate_to_pg.py
备份:         双击 D:\deepseek\backup_db.bat
```

## 已验证
- `/api/engine` = postgresql
- 核心接口 25/25 通过（products/customers/suppliers/stock/stock2/purchase/sale/porder/quote/productions/misc/dict/report2 系列/finance 系列/dashboard2/miscq/moves/bom_query/users/sysconfig/syslog）
- 写操作：新增产品(序列id)/期初库存/采购单/库存调整 upsert/引用删除保护 全部正常
- 浏览器全站冒烟：**120/120 页面零报错（PG 模式）**
- precheck：24 JS / 120 菜单 / 30 数据源 全绿

## 待办（后续轮次）
- 定期备份计划任务（当前手动脚本）
- 生产化：独立用户密码、pg_hba 收敛、连接池、慢查询日志
- 大数据量压测（当前数据量小）
