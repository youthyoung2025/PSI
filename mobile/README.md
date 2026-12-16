# JXC 安卓领料 App（Flutter 版）

这是 Flutter 版车间领料 App 原型，包含登录、首页、领料申请、领料单列表、详情和流程推进。

## 技术栈

```text
Flutter + Dart
Material 3
Provider
http
```

## 现有页面

```text
登录
首页
新建领料申请
我的领料单
领料单详情
车间审批 / 仓库审核 / 拣料 / 交接 / 系统过账
```

## 运行

需要安装：

```text
Flutter SDK
JDK 17
Android Studio
Android SDK
```

在本目录执行：

```bash
flutter create . --platforms=android
flutter pub get
flutter run
```

然后用 Android Studio 或 Flutter CLI 构建 APK：

```bash
flutter build apk --debug
```

## 服务器地址

打开：

```text
lib/services/api_client.dart
```

修改：

```dart
ApiClient({this.baseUrl = 'http://YOUR_SERVER_IP:8899'});
```

## 后端接口

登录、产品、仓库、部门使用现有接口：

```text
POST /api/login
GET  /api/products
GET  /api/warehouses
GET  /api/departments
```

移动流程接口：

```text
GET  /api/mobile/requisitions
POST /api/mobile/requisitions
GET  /api/mobile/requisitions/{num}
POST /api/mobile/requisitions/{num}/workshop-approve
POST /api/mobile/requisitions/{num}/warehouse-review
POST /api/mobile/requisitions/{num}/pick
POST /api/mobile/requisitions/{num}/handover
POST /api/mobile/requisitions/{num}/post
```

点击登录页的「先看演示效果」可以不连接后端，先查看完整 UI 和流程。

最终过账成功后生成现有 `productions` 表中的生产领料单，库存只在过账时扣减。
