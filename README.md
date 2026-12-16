# JXC 进销存系统（开源版）

> 一个面向中小制造与商贸企业的轻量级 JXC（进销存）系统，覆盖基础资料、采购、销售、库存、生产、BOM、MRP、材料领用计划与财务往来。

当前版本为 **2.7.1 本地修订版**

基于 [youthyoung2025/PSI](https://github.com/youthyoung2025/PSI/tree/a60038d62950030e0de24993f9f9bb07ef649c65) 的 v2.7.0 源码制作，包名为 `PSI-2.7.1-local`。上游未发布此修订版。请先阅读 [修复清单与测试记录](docs/修复与测试.md)。

[![Python](https://img.shields.io/badge/Python-3.11-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-web%20framework-009688.svg)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791.svg)](https://www.postgresql.org/)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)

## 项目简介

JXC 是一套经过实际生产业务打磨、现已开源的进销存管理系统。系统以单据驱动物流和资金流，支持多仓库、多批次、成本核算、生产领用计划、BOM、MRP 和往来对账，提供电脑 Web 工作台和手机 Web 工作台 `/m`。

项目从真实使用场景整理开源，代码中不包含生产数据库、备份、真实环境地址、账号密码或导入导出临时文件。

## 系统截图

### 登录页

![登录页](docs/screenshots/01-login.png)

### 工作台

![工作台](docs/screenshots/02-workspace.png)

### 产品资料

![产品资料](docs/screenshots/03-products.png)

## 功能模块

### 基础资料

- 公司信息、仓库设置、综合信息设置、产品类别
- 产品资料、产品 BOM、BOM 查询、客户类别、客户资料、客户资料授权
- 客户协议价、客户料号维护、供应商类别、供应商资料
- 银行账户、部门人员、快递设置、数据导入

### 采购管理

- 采购订单、采购订单查询
- 采购入库单、采购入库查询
- 采购退货单、采购退货查询
- 其它入库单、其它入库查询

### 销售管理

- 销售报价单、销售报价查询
- 销售订单、销售订单查询
- 销售出库单、销售出库查询
- 销售退货单、销售退货查询

### 生产管理

- 生产入库单、生产入库查询
- 生产领料单、生产领料查询
- 材料领用计划单、材料领用计划查询
- 生产退料单、生产退料查询
- MRP 运算、MRP 运算查询
- 委外加工入库、委外加工领料、委外加工退料

### 库存管理

- 产品库存、出入库明细
- 库存调拨、库存报损、库存报溢、库存盘点
- 批次跟踪、库存成本、FIFO 成本层

### 财务管理

- 供应商付款、预付款、应付账单、应付余额表
- 客户收款、预收款、应收账款汇总、客户对账
- 客户/供应商发票、收入管理、费用、银行账户流水
- 月结、凭证、往来账务

### 报表中心

- 销售报表、采购报表、库存报表
- 产品排名、利润、客户对账、供应商对账

### 系统管理

- 用户、权限、部门人员
- 打印模板、公司信息
- 数据备份、系统设置

### 移动 Web 工作台

- 手机访问服务器同一地址后加 `/m`
- 支持移动端查询、新建业务单据、审批和仓库操作

## 核心特性

- **库存一致性**：审核/反审、库存流水、批次、成本层联动；支持库存校验，避免负库存
- **生产管理**：多级 BOM、BOM 快照、材料领用计划、实际耗料差异、生产领料/退料/入库
- **成本核算**：支持 FIFO 和移动加权成本，成本层、批次和销售成本联动
- **财务往来**：应收应付、客户/供应商对账、收付款、发票、月结与凭证
- **多级审批**：支持单据审核/反审和材料领用审批
- **多仓库**：原料仓、中间体（周转仓）、包装仓等多仓库管理
- **可部署**：Docker Compose 一键部署，支持 PostgreSQL 16 + Redis 7

## 技术栈

| 层次 | 技术 |
|---|---|
| 后端 | Python 3.11、FastAPI、Pydantic |
| 数据库 | PostgreSQL 16（通过 dbcompat 兼容 SQLite） |
| 缓存/队列 | Redis 7、RQ Worker、Scheduler |
| 前端 | Vue 3 组件 + 静态 JS 页面 |
| 移动端 | 移动 Web `/m` |
| 部署 | Docker、Docker Compose |

## 目录结构

```text
jxc_new/
  server.py             FastAPI 服务入口与主要 API
  migrations.py         数据库迁移
  transfer_cost.py      调拨入账、回冲与估值
  inventory_reports.py  库存汇总及物料需求
  profit_reports.py     利润和经营趋势
  credential_store.py   密码与会话凭据
  dbcompat.py           SQLite/PostgreSQL 兼容层
  redisx.py             Redis 封装
  scheduler.py          定时任务
  mobile_access.py      移动 Web 接口
  trade_ledger.py       往来账
  production_plan.py    材料领用计划
  static/               前端静态文件和页面
  static/mobile/        移动 Web 页面
  tests/                新增回归测试

docker-compose.yml
docker-compose.split.yml
.env.example
CHANGELOG.md
docs/
  production-2.7.0.md
  workflows-2.5.3.md
  workspace-2.6.3.md
  forms-2.6.2.md
  mobile-2.6.0.md
  screenshots/
```

## 全新安装

在解压目录中打开终端，使用 Docker Compose v2。需要能下载基础镜像和 Python 依赖。ZIP 提供源码和构建文件。

```sh
sh init-env.sh
docker compose config --quiet
docker compose build app
docker compose up -d
docker compose ps
```

打开 `http://服务器IP:8899/` 或手机端 `http://服务器IP:8899/m`。管理员账号是 `admin`，首次密码保存在本机 `.env` 的 `JXC_ADMIN_PASSWORD`。请改密并重新登录。已有配置时脚本会保留原文件并退出。

Windows 本机试用可安装 Python 3.11 或更高版本，双击 `jxc_new/启动服务端.bat`。首次会安装依赖，设置密码时不显示输入字符。本机浏览器访问 `http://127.0.0.1:8899/`。默认 SQLite 数据库位于 `jxc_new/jxc_new.db`。请先备份再更换目录。此模式默认仅本机可访问，没有独立任务调度器。

## 从旧版升级

请先读 [DOCKER.md](DOCKER.md)。保留原项目名、数据卷和数据库密码，先备份并在副本试升。补全三个独立的密码配置，停止写入后升级。应用自动迁移至数据库版本 30，用户须重新登录。历史金额偏差需根据原始单据独立核对。调拨回冲只适用于新记录且要求后续库存业务未改动。

## 文档

- [群晖、Docker 部署与旧库升级](DOCKER.md)
- [本版测试、性能和已知限制](docs/修复与测试.md)
- [复测和重新构建](RELEASE.md)
- [生产流程升级说明](docs/production-2.7.0.md)
- [工作区说明](docs/workspace-2.6.3.md)
- [表单说明](docs/forms-2.6.2.md)
- [手机操作说明](docs/mobile-2.6.0.md)
- [业务流程修复说明](docs/workflows-2.5.3.md)
- [系统更新日志](docs/JXC系统更新日志_20261129.md)

## 版本

当前版本为 **2.7.1 本地修订版**

主要版本线：

```text
2.5.3  库存、审批、财务、移动领料业务修复
2.6.x  工作台、表单、移动 Web 优化
2.7.0  生产计划、领料计划、退料与供应链闭环
2.7.1  本地修订，库存调拨、利润、批次、报表、备份及性能
```

完整记录见 [CHANGELOG.md](CHANGELOG.md)。

## 开源许可

本项目采用 [Apache License 2.0](LICENSE) 开源协议。

允许个人和企业免费使用、修改、二次开发和商业部署；请保留原项目版权声明和 LICENSE 文件。

## 安全与数据

- 仓库不包含真实数据库、备份文件、`.env` 或真实环境账号密码
- 不提交 `.env`、`*.db`、`backups/`、`pg/`、导入导出表和运行日志
- 数据库、Redis 和管理员使用独立密码，首次登录后修改管理员密码
- 建议通过 HTTPS 反向代理访问，并做好数据库备份

## 贡献

欢迎提交 Issue、Pull Request 或文档改进。提交前请确保不包含真实客户资料、账号密码、服务器地址和数据库备份。

## 免责声明

本系统按“现状”提供开源代码，使用前请在测试环境验证；生产部署、数据备份、安全配置由使用者自行负责。
