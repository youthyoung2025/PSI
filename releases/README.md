# Android 安装包

当前安装包：

- [下载 JXC-Flutter-0.3.2-android.apk](https://github.com/youthyoung2025/PSI/releases/download/v2.9.7/JXC-Flutter-0.3.2-android.apk) · [下载校验文件](https://github.com/youthyoung2025/PSI/releases/download/v2.9.7/JXC-Flutter-0.3.2-android.apk.sha256)
- App 版本：`0.3.2+11`，最低 Android 7.0（API 24），支持 arm64-v8a、armeabi-v7a 和 x86_64
- 包名：`com.jsh.jxc_mobile`
- APK SHA-256：`229fc93b56d87613e562812a8b9f8d238ae9cf0bf381df982aa4339c1bbef701`
- 签名证书 SHA-256：`8091ce836eb8d3260c42792b5a8b68db491d74b3edb2735f5c89a7d666a5e4a9`

配合服务端 2.9.7 使用。手机上已安装[旧版 0.3.1+10](https://github.com/youthyoung2025/PSI/releases/download/v2.9.0/JXC-Flutter-0.3.1-android.apk) 的用户，可下载同签名新包覆盖安装，无需先卸载。升级前先处理未提交的表单，安装后在「我的」核对版本、服务器和账号。没有自动安装更新；签名不一致时请先向管理员核对安装来源。

新建采购入库、销售出库遇到断线时，有查询权的账号会尝试查找原单，不会自动重发开单请求。使用旧服务器或无法确认结果时，请人工核对原单。详见[升级说明](../docs/release-2.9.7.md)。

该 APK 当前使用开发机调试证书签名，仅适合内网测试和内部使用。正式对外发布前，应生成并长期保管正式 Android 发布密钥，再用同一密钥构建后续版本。

安装包不会内置服务器地址。首次打开 APP 后，在登录页填写实际服务器根地址，例如 `192.168.1.20:8899` 或 HTTPS 地址。
