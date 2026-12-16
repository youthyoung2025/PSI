> 本文存档上游 2.7.0 发布历史。本地修订版请按 [部署文档](../DOCKER.md) 操作。

# JXC v2.7.0 开源发布说明

发布日期：2026-12-16

## 项目定位

JXC 是面向中小制造与商贸企业的进销存系统（JXC），使用 Python FastAPI + PostgreSQL + Redis 构建，提供 Web 工作台和移动 Web 工作台 `/m`。

本次开源发布将仓库从私有仓库切换为公开仓库，并补充：

- 开源 README
- Apache License 2.0
- 系统截图
- 数据脱敏说明
- 版本与部署说明

## 功能范围

| 模块 | 能力 |
|---|---|
| 基础资料 | 产品、产品类别、BOM、客户、供应商、仓库、部门、银行账户 |
| 采购 | 采购订单、采购入库、采购退货、其它入库 |
| 销售 | 销售报价、销售订单、销售出库、销售退货 |
| 生产 | 生产入库、生产领料、材料领用计划、生产退料、MRP、委外加工 |
| 库存 | 产品库存、出入库明细、调拨、报损、报溢、盘点 |
| 财务 | 应收应付、收付款、发票、往来对账、月结、凭证 |
| 报表 | 销售、采购、库存、利润、客户/供应商对账 |
| 系统 | 用户、权限、打印模板、公司信息、数据备份 |

## 核心流程

### 生产领料计划

1. 建立材料领用计划，保存当时的 BOM 和仓库快照
2. 生产领料、生产退料、生产入库、退料按计划关联
3. 系统按计划累计已领数量、已入库成品数量
4. 计算理论用量和实际耗料差异，刷新计划状态

### 库存与成本

- 多仓库库存
- 批次库存
- FIFO / 移动加权成本
- 审核/反审联动库存流水和成本层
- 库存盘点、调拨、报损、报溢
- 库存校验，避免负库存

### 财务往来

- 客户应收、供应商应付
- 收付款单、预收、预付
- 客户/供应商对账单
- 发票、月结、凭证
- 业务、库存、财务账一致

## 技术架构

```text
浏览器 / 手机 Web
        │
        ▼
FastAPI (server.py) ── Redis (队列/缓存)
        │
        ├── RQ Worker
        ├── Scheduler
        │
        ▼
PostgreSQL 16（开发可用 SQLite）
```

## 目录结构

```text
jxc_new/
  server.py
  migrations.py
  dbcompat.py
  redisx.py
  scheduler.py
  mobile_access.py
  trade_ledger.py
  production_plan.py
  static/
  tests/
docker-compose.yml
docker-compose.split.yml
.env.example
docs/
  production-2.7.0.md
  workflows-2.5.3.md
  workspace-2.6.3.md
  forms-2.6.2.md
  mobile-2.6.0.md
  screenshots/
```

## 部署

```bash
cp .env.example .env
# 修改 PG_PASSWORD、REDIS_PASSWORD
docker compose build
docker compose up -d
```

访问：

```text
电脑端：http://YOUR_SERVER_IP:8899
手机端：http://YOUR_SERVER_IP:8899/m
```

2.7.1 本地修订版的初始密码见 [部署文档](../DOCKER.md)。

## 数据脱敏

开源仓库不包含：

```text
真实业务数据库
数据库备份
.env 实际配置
真实服务器地址
真实账号密码
导入导出临时文件
```

文档中的服务器地址使用 `YOUR_SERVER_IP` 占位符。

## 开源许可

Apache License 2.0。

允许个人和企业免费使用、修改、二次开发和商业部署，请保留 LICENSE 和 NOTICE 文件。
