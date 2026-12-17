# JXC 进销存系统（脱敏代码包）

当前系统版本为 **2.8.0**。生产领料审核扣原料，生产入库审核只增加成品。领料、退料和入库通过材料领用计划核对。请先阅读[生产单据权限说明](docs/production-permissions-2.8.0.md)，在操作员管理中指定审核员。原有[网页工作区说明](docs/workspace-2.6.3.md)和[表单说明](docs/forms-2.6.2.md)仍然适用。

电脑打开服务首页，手机在同一地址后加 `/m` 打开工作台。Android 配套版本为 0.3.0，单独分发。详见 [手机操作说明](docs/mobile-2.6.0.md) 和 [生产流程升级说明](docs/production-2.7.0.md)。

升级前请备份数据库、应用和配置。业务变更及历史单据处理范围见 [2.5.3 升级说明](docs/workflows-2.5.3.md)。

本包是从现有 JXC 项目整理出的代码包，已移除本地数据库、备份、导入导出临时文件、运行日志和真实环境地址/口令。

## 重要说明

- 本包不包含 `jxc_new/jxc_new.db` 等业务数据文件
- 不包含 `.env`，只保留 `.env.example`
- 部署前请从 `.env.example` 复制生成 `.env`，并设置新的数据库/Redis 密码
- 默认应用账号/初始化数据由程序首次启动时创建，请在生产环境立即修改

## Docker 部署

```bash
cp .env.example .env
# 编辑 .env，至少修改 PG_PASSWORD、REDIS_PASSWORD
docker compose build
docker compose up -d
```

访问：

```text
http://YOUR_SERVER_IP:8899
```

## 上传到 GitHub 私有仓库

### 方式一：GitHub 网页创建

1. 登录 GitHub
2. 点击 `New repository`
3. 仓库名填写 `jxc-new`
4. 选择 `Private`
5. 不要勾选初始化 README
6. 创建后按页面提示执行：

```bash
cd jxc_code_sanitized_20261126
git init
git add .
git commit -m "init sanitized JXC code"
git branch -M main
git remote add origin https://github.com/YOUR_GITHUB_USERNAME/jxc-new.git
git push -u origin main
```

### 方式二：使用 GitHub CLI

```bash
gh repo create jxc-new --private --source=. --remote=origin --push
```

### 认证

推荐使用 GitHub Personal Access Token 或 SSH Key，不要把 token 写进代码或 `.env`。

## 生产领料

电脑端进入「生产管理 → 生产领料单」，手机端进入「开单 → 生产领料」。两端共用同一张单据，保存后待审核，审核时扣减库存。

## 更新日志

完整更新日志见：

```text
docs/JXC系统更新日志_20261129.md
```

## 安全注意

- 不要提交 `.env`
- 不要提交 `*.db`、`backups/`、`pg/`、导入导出表和日志
- 首次部署后修改默认管理员密码
- GitHub 仓库务必设置为 Private
