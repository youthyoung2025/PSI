# Android 安装包

## PSI 2.9.99 测试版

- [下载 JXC-Flutter-0.3.30-android.apk](https://github.com/youthyoung2025/PSI/releases/download/v2.9.99/JXC-Flutter-0.3.30-android.apk) · [下载校验文件](https://github.com/youthyoung2025/PSI/releases/download/v2.9.99/JXC-Flutter-0.3.30-android.apk.sha256)
- App 版本：`0.3.30+39`，最低 Android 7.0（API 24），支持 arm64-v8a、armeabi-v7a 和 x86_64
- 包名：`com.jsh.jxc_mobile`，大小 53,979,807 字节
- APK SHA-256：`3184d38e1413d452c2bd991d5eb2011add42f4f805e56562c0b4223de5bc027e`
- 签名证书 SHA-256：`8091ce836eb8d3260c42792b5a8b68db491d74b3edb2735f5c89a7d666a5e4a9`

**仅供内部测试，未做真机验收。** 与 0.3.13 使用相同包名和调试证书，版本号由 22 升至 39。先处理未提交单据和结果未知的操作，在测试设备上覆盖安装。首次使用请填写测试服务器根地址，进入「我的」核对服务端 `2.9.99` 和客户端 `0.3.30`。请勿在仍需连接旧服务的生产设备上提前覆盖。

相比 0.3.13，新版在多类单据保存断线后核对回执，切回 App 时重新核对权限，并支持调拨经手人。旧服务不一定支持回执；连接 2.9.96 以前的服务时，调拨、盘点原单只读。未能确认保存结果时请先查单，不要重复提交。详见[客户端说明](../jxc_flutter/README.md)与[验证记录](../docs/verification-2.9.99.md)。

## PSI 2.9.64 测试版

- [下载 JXC-Flutter-0.3.13-android.apk](https://github.com/youthyoung2025/PSI/releases/download/v2.9.64/JXC-Flutter-0.3.13-android.apk) · [下载校验文件](https://github.com/youthyoung2025/PSI/releases/download/v2.9.64/JXC-Flutter-0.3.13-android.apk.sha256)
- App 版本：`0.3.13+22`，最低 Android 7.0（API 24），支持 arm64-v8a、armeabi-v7a 和 x86_64
- 包名：`com.jsh.jxc_mobile`，大小 53,766,815 字节
- APK SHA-256：`08a6ece043533164f4f57af16638a3f1a7231f4e7a13296eb57202cb6bb3bc3f`
- 签名证书 SHA-256：`8091ce836eb8d3260c42792b5a8b68db491d74b3edb2735f5c89a7d666a5e4a9`

新增单据返回定位及明细、审批记录、对账单高亮。与 0.3.12 使用相同的调试证书，仅限内部测试，未做 Android 真机验收。先处理未提交的单据，再覆盖安装并在「我的」核对服务器和版本。没有自动安装功能。0.3.12 仍可连接 PSI 2.9.64，不必为继续使用原功能强制升级。

## PSI 2.9.62 测试版

- [下载 JXC-Flutter-0.3.12-android.apk](https://github.com/youthyoung2025/PSI/releases/download/v2.9.62/JXC-Flutter-0.3.12-android.apk) · [下载校验文件](https://github.com/youthyoung2025/PSI/releases/download/v2.9.62/JXC-Flutter-0.3.12-android.apk.sha256)
- App 版本：`0.3.12+21`，最低 Android 7.0（API 24），支持 arm64-v8a、armeabi-v7a 和 x86_64
- 包名：`com.jsh.jxc_mobile`，大小 53,750,431 字节
- APK SHA-256：`7faaf4c611dfb1eb20586b956f9ffd59e8b74b2824e41db5b0410173a342fc45`
- 签名证书 SHA-256：`8091ce836eb8d3260c42792b5a8b68db491d74b3edb2735f5c89a7d666a5e4a9`

仅用于新版测试服务器。与 0.3.2 包名及调试证书相同，先处理未提交单据，再覆盖安装并在「我的」确认服务器和版本。没有自动安装功能。请勿在仍需连接旧服务端的生产设备上提前覆盖。Android 通常不允许直接降级安装。

## PSI 2.9.7 配套旧版

- [下载 JXC-Flutter-0.3.2-android.apk](https://github.com/youthyoung2025/PSI/releases/download/v2.9.7/JXC-Flutter-0.3.2-android.apk) · [下载校验文件](https://github.com/youthyoung2025/PSI/releases/download/v2.9.7/JXC-Flutter-0.3.2-android.apk.sha256)
- App 版本：`0.3.2+11`，最低 Android 7.0（API 24），支持 arm64-v8a、armeabi-v7a 和 x86_64
- 包名：`com.jsh.jxc_mobile`
- APK SHA-256：`229fc93b56d87613e562812a8b9f8d238ae9cf0bf381df982aa4339c1bbef701`
- 签名证书 SHA-256：`8091ce836eb8d3260c42792b5a8b68db491d74b3edb2735f5c89a7d666a5e4a9`

配合服务端 2.9.7 使用。手机上已安装[旧版 0.3.1+10](https://github.com/youthyoung2025/PSI/releases/download/v2.9.0/JXC-Flutter-0.3.1-android.apk) 的用户，可下载同签名新包覆盖安装，无需先卸载。升级前先处理未提交的表单，安装后在「我的」核对版本、服务器和账号。没有自动安装更新；签名不一致时请先向管理员核对安装来源。

新建采购入库、销售出库遇到断线时，有查询权的账号会尝试查找原单，不会自动重发开单请求。使用旧服务器或无法确认结果时，请人工核对原单。详见[升级说明](../docs/release-2.9.7.md)。

该 APK 当前使用开发机调试证书签名，仅适合内网测试和内部使用。正式对外发布前，应生成并长期保管正式 Android 发布密钥，再用同一密钥构建后续版本。

安装包不会内置服务器地址。首次打开 APP 后，在登录页填写实际服务器根地址，例如 `192.168.1.20:8899` 或 HTTPS 地址。
