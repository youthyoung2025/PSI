# 发版规范（每次更新必升版本号）

## 一、版本号规则（语义化 SemVer）
`主.次.修订`  例：2.4.0
| 位 | 何时 +1 | 例 |
|---|---|---|
| 主版本 | 不兼容大改（表结构破坏、接口不兼容） | 3.0.0 |
| 次版本 | 新增功能/模块 | 2.5.0 |
| 修订号 | Bug 修复/小优化 | 2.4.1 |

**唯一版本源**：`jxc_new/VERSION`（一行，如 `2.4.0`）。代码通过 `/api/version` 与页面标题 `v2.4.0` 展示；镜像 tag 用同一版本号。

## 二、发版流程（5 步）
```bash
# 1) 改版本号（唯一改动点）
echo 2.5.0 > jxc_new/VERSION

# 2) 本地自检（必须全绿）
cd jxc_new && ruff check . && pytest -q
cd ../e2e && node smoke2.js        # 期望 121/121

# 3) 构建带版本镜像（同时打 latest）
APP_VERSION=2.5.0 docker compose build
docker tag jxc-new:2.5.0 jxc-new:latest

# 4) 部署
APP_VERSION=2.5.0 docker compose up -d

# 5) 验证版本已生效
curl -s http://<host>:8899/api/version     # version 应为 2.5.0
```

## 三、部署到 YOUR_SERVER_IP（当前流程）
1. 上传：`VERSION` / 变更的 `*.py` / `static/index.html` / `static/index.src.html` / `static/dist/app.<hash>.js`
2. 服务器：`cd /opt/jxc && APP_VERSION=<ver> docker compose up -d --build`
3. 校验：`docker ps` 镜像 tag = 版本号；`/api/version` 一致；前端标题 `v<ver>`

## 四、回滚
- 镜像：`APP_VERSION=<旧版本> docker compose up -d`（旧镜像仍在本地）
- 数据：`docker compose exec db pg_restore ...`（见 DOCKER.md）

## 五、约定
- 前端 bundle 文件名带内容 hash（`app.<hash>.js`），无需改版本号也能防缓存；但**发布记录仍以 VERSION 为准**
- 每次发版在 `CHANGELOG.md` 追加一行：`## [2.5.0] 2026-11-18 变更摘要`
