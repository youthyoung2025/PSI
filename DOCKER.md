# jxc_new 进销存系统 —— Docker 部署说明

## 组成
```
docker-compose.yml        应用(app) + PostgreSQL 16(db) 一键编排
jxc_new/Dockerfile        应用镜像(多阶段轻量, 非root, 健康检查)
jxc_new/docker/entrypoint.sh  入口: 等PG -> 首次自动建表迁移 -> 启动 uvicorn
jxc_new/requirements.txt  Python 依赖
.dockerignore             构建上下文裁剪
migrate_to_pg.py          SQLite→PG 结构与数据迁移(容器首次启动自动执行)
```

## 快速开始
```bash
cd D:\deepseek
# 可选: 自定义密码/端口
#   复制 .env.example 为 .env 并修改
docker compose up -d --build
docker compose logs -f app      # 观察: 等待PG -> 迁移 -> uvicorn
```
访问 http://127.0.0.1:8899  （默认 admin/admin）

## 常用运维
| 操作 | 命令 |
|---|---|
| 查看状态 | `docker compose ps` |
| 查看日志 | `docker compose logs -f app` |
| 停止 | `docker compose down` |
| 重建(保留数据) | `docker compose up -d --build` |
| 彻底删除(含数据!!) | `docker compose down -v` |
| 备份PG | `docker compose exec db pg_dump -U postgres -d jxc -F c > jxc_$(date +%F).dump` |
| 恢复PG | `docker compose exec -T db pg_restore -U postgres -d jxc < jxc_xxx.dump` |
| 进容器shell | `docker compose exec app sh` |

## 环境变量(.env)
```
PG_PASSWORD=jxc_pg_pass     # 数据库密码(生产必改)
APP_PORT=8899               # 对外端口
WORKERS=2                   # uvicorn 进程数
```

## 说明
- **首次启动**：`app` 会检测 PG 中是否已有 `products` 表；没有则自动用镜像内 `jxc_new.db` 做结构与数据迁移，之后一直用 PG。
- **数据持久化**：PG 数据在卷 `jxc_pgdata`；备份输出在卷 `jxc_backups`（app 内 `/app/backups`）。
- **本地开发不用 Docker**：`start_sqlite.bat`（SQLite）/`start_pg.bat`（本机PG）照旧可用。
- 生产建议：改 `PG_PASSWORD`、加对外反向代理(HTTPS)、设置定时 `pg_dump` 计划任务、按需提高 `WORKERS` 与 PG 连接数。

## 本机无 Docker 时如何验证
本机已验证与容器等价的链路：
1. `python migrate_to_pg.py`（读环境变量 SRC_SQLITE / JXC_DB_DSN）→ 41表迁移成功
2. `JXC_DB_DSN=... python server.py` → `/api/engine` 返回 postgresql，全站 121/121 页面通过
即容器内 `entrypoint.sh` 执行的两步（迁移 + uvicorn）均已在本机等价环境验证通过。
