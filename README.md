# JXC 进销存系统 · PSI 2.9.1

电脑网页、手机网页和 Android 客户端共用同一套单据与权限。电脑端访问服务首页，手机浏览器访问 `/m`。生产领料审核按实领数量扣减原料，生产入库审核只增加成品。详见[生产单据权限](docs/production-permissions-2.8.0.md)和[更新日志](CHANGELOG.md)。

## 从旧版升级

数据库将迁移至 **v32**。先备份原数据库、代码与配置，在独立副本按[升级与核对](docs/upgrade-2.9.1.md)验收。旧版无批次库存需要额外核对，禁止在运行中的生产库执行离线核对脚本。升级后网页和 App 需重新登录一次。

## 首次运行

使用 64 位 Python 3.11 或更新版本，在独立测试目录执行以下命令。使用 PostgreSQL 和 Redis 时请先阅读[容器部署说明](DOCKER.md)。

~~~sh
python -m pip install -r jxc_new/requirements.txt
python jxc_new/start_local.py
~~~

仓库包含已构建的网页。修改网页源码后运行 `python tools/build_assets.py`。默认使用 Python 计算，启用[可选加速模块](native/go/README.md)时才需要编译 Go 和 C 代码。

## Android 客户端

沿用 **0.3.1+10**，已安装该版本的用户无需重装。安装包使用调试证书签名，仅供内部测试。首次登录请填写服务器根地址。

- [Flutter 源码及构建说明](jxc_flutter/README.md)
- [下载 Android 0.3.1 APK](https://github.com/youthyoung2025/PSI/releases/download/v2.9.0/JXC-Flutter-0.3.1-android.apk) · [核对 SHA-256](releases/README.md)

本项目采用 [Apache-2.0 许可证](LICENSE)。第三方声明见 [NOTICE](NOTICE)。
