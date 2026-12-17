import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';
import 'package:jxc_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

import 'client_test.dart' show loadFonts, screenshot, shots, size, tap;

const channel = MethodChannel('jxc/server');
const host = '10.1.2.3:8899';
const operator = 'operator01';
const secret = 'test-password-only';

class Device {
  Map<String, String> fields = {};
  String? session;
  bool offlineLogout = false, saveError = false, readError = false;
  int status = 200;
  String identity = operator;
  String business = 'stock';
  final calls = <String>[];
  final writes = <String>[];
  final headers = <String?>[];
  bool? clearedBeforeLogout;

  Future<dynamic> handle(MethodCall call) async {
    switch (call.method) {
      case 'loadInputs':
        return fields;
      case 'saveInputs':
        fields = Map<String, String>.from(call.arguments);
        writes.add(jsonEncode(fields));
      case 'loadSession':
        if (readError) throw PlatformException(code: 'invalid_session');
        return session;
      case 'saveSession':
        if (saveError) throw PlatformException(code: 'storage');
        session = call.arguments as String;
        writes.add(session!);
      case 'clearSession':
        session = null;
        readError = false;
    }
    return null;
  }

  Future<http.Response> respond(http.Request request) async {
    calls.add('${request.method} ${request.url}');
    headers.add(request.headers['Authorization']);
    http.Response ok(Data data) => http.Response(jsonEncode(data), 200);
    switch (request.url.path) {
      case '/api/login':
        return ok({
          'token': 'mw.session-test',
          'is_admin': 0,
          'perms': {'reports': false},
        });
      case '/api/mobile/workspace':
        if (status != 200) return http.Response('{}', status);
        return ok({
          'username': identity,
          'rights': {
            business: {'read': true},
            'check': {'read': true},
          },
          'tasks': [],
        });
      case '/api/logout':
        clearedBeforeLogout = session == null;
        if (offlineLogout) throw http.ClientException('offline');
        return ok({'ok': 1});
      default:
        fail('Unexpected request ${request.url.path}');
    }
  }

  Future<void> start(WidgetTester t) async {
    await t.pumpWidget(
      RepaintBoundary(
        key: const Key('preview'),
        child: JxcApp(
          key: UniqueKey(),
          font: shots.isEmpty ? null : 'Preview',
          connect: (address, expired) =>
              ServerApi(address, expired, client: MockClient(respond)),
        ),
      ),
    );
    await t.pumpAndSettle();
  }

  Future<void> enter(WidgetTester t) async {
    await start(t);
    await t.enterText(find.byKey(const Key('server')), host);
    await t.enterText(find.byKey(const Key('username')), operator);
    await t.enterText(find.byKey(const Key('password')), secret);
    await tap(t, '登录');
    expect(find.text('实时库存'), findsOneWidget);
  }
}

String field(WidgetTester t, String name) =>
    t.widget<TextField>(find.byKey(Key(name))).controller!.text;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  late Device device;
  setUp(() {
    device = Device();
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, device.handle);
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
  });

  testWidgets('旧版地址、未提交输入、退出示例和手动清空均可跨重启回填', (t) async {
    size(t, 390, 844);
    device.fields = {'server': 'http://$host'};
    await device.start(t);
    expect(field(t, 'server'), 'http://$host');
    expect(field(t, 'username'), isEmpty);
    await t.enterText(
      find.byKey(const Key('server')),
      'https://erp.example.org',
    );
    await t.enterText(find.byKey(const Key('username')), operator);
    await t.enterText(find.byKey(const Key('password')), secret);
    await device.start(t);
    expect(field(t, 'server'), 'https://erp.example.org');
    expect(field(t, 'username'), operator);
    expect(field(t, 'password'), isEmpty);
    await screenshot(t, 'remembered');
    await tap(t, '体验示例');
    await tap(t, '我的');
    await tap(t, '退出示例');
    expect(field(t, 'username'), operator);
    expect(device.session, isNull);
    await t.enterText(
      find.byKey(const Key('server')),
      'https://user:$secret@example.org',
    );
    expect(device.writes.join(), isNot(contains(secret)));
    await t.tap(find.byTooltip('清空地址'));
    await t.enterText(find.byKey(const Key('username')), '');
    await device.start(t);
    expect(field(t, 'server'), isEmpty);
    expect(field(t, 'username'), isEmpty);
    expect(device.calls, isEmpty);
  });

  testWidgets('重启只向原服务器验证会话，刷新权限，保留报表限制，退出后不再恢复', (t) async {
    size(t, 390, 844);
    await device.enter(t);
    expect(device.writes.join(), isNot(contains(secret)));
    expect(
      jsonDecode(device.session!).keys,
      unorderedEquals([
        'token',
        'origin',
        'username',
        'admin',
        'reportsDisabled',
      ]),
    );
    device.business = 'prod_out';
    device.fields['server'] = 'https://elsewhere.example.org';
    await device.start(t);
    expect(device.calls, [
      'POST http://$host/api/login',
      'GET http://$host/api/mobile/workspace',
      'GET http://$host/api/mobile/workspace',
    ]);
    expect(device.headers, [
      null,
      'Bearer mw.session-test',
      'Bearer mw.session-test',
    ]);
    expect(find.text('生产领料'), findsOneWidget);
    expect(find.text('实时库存'), findsNothing);
    expect(find.text(docs['check']!.label), findsNothing);
    await tap(t, '我的');
    expect(find.text('操作员'), findsOneWidget);
    await tap(t, '退出登录');
    expect(device.clearedBeforeLogout, isTrue);
    expect(device.session, isNull);
    await device.start(t);
    expect(field(t, 'server'), 'https://elsewhere.example.org');
    expect(field(t, 'username'), operator);
    expect(field(t, 'password'), isEmpty);
    expect(device.calls.last, 'POST http://$host/api/logout');
  });

  testWidgets('启动遇到临时故障或 403 保留会话，重试恢复，断网退出仍清除本机凭证', (t) async {
    size(t, 390, 844);
    await device.enter(t);
    final saved = device.session;
    device.status = 503;
    await device.start(t);
    expect(find.text('重试'), findsOneWidget);
    expect(find.text('服务器暂时不可用，请稍后重试'), findsOneWidget);
    expect(find.text('实时库存'), findsNothing);
    expect(device.session, saved);
    await screenshot(t, 'retry');
    device.status = 403;
    await tap(t, '重试');
    expect(device.session, saved);
    device.status = 200;
    await tap(t, '重试');
    expect(find.text('实时库存'), findsOneWidget);
    await tap(t, '我的');
    device.offlineLogout = true;
    await tap(t, '退出登录');
    expect(find.text('服务器未响应，本机已退出'), findsOneWidget);
    expect(device.clearedBeforeLogout, isTrue);
    await device.start(t);
    expect(field(t, 'username'), operator);
    expect(device.session, isNull);
    expect(device.calls.where((call) => call.endsWith('/login')), hasLength(1));
  });

  testWidgets('恢复失败时可以直接退出本机登录再切换账号', (t) async {
    size(t, 320, 640);
    await device.enter(t);
    device.status = 500;
    await device.start(t);
    await tap(t, '退出本机登录');
    await device.start(t);
    expect(device.session, isNull);
    expect(field(t, 'server'), host);
    expect(field(t, 'username'), operator);
    expect(field(t, 'password'), isEmpty);
  });

  for (final mode in ['停用或过期', '账号不一致', '密文损坏', '内容异常']) {
    testWidgets('$mode时清除会话，仍保留地址和账号', (t) async {
      size(t, 390, 844);
      await device.enter(t);
      switch (mode) {
        case '停用或过期':
          device.status = 401;
        case '账号不一致':
          device.identity = 'operator02';
        case '密文损坏':
          device.readError = true;
        case '内容异常':
          device.session = '{"token":"invalid"}';
      }
      await device.start(t);
      expect(device.session, isNull);
      expect(find.text('登录已过期，请重新登录'), findsOneWidget);
      expect(field(t, 'server'), host);
      expect(field(t, 'username'), operator);
      expect(field(t, 'password'), isEmpty);
      if (mode == '密文损坏' || mode == '内容异常') {
        expect(device.calls, hasLength(2));
      }
      final count = device.calls.length;
      await device.start(t);
      expect(device.calls.length, count);
    });
  }

  testWidgets('使用中遇到 401 后重启不再尝试恢复', (t) async {
    size(t, 390, 844);
    await device.enter(t);
    device.status = 401;
    await t.tap(find.byTooltip('刷新'));
    await t.pumpAndSettle();
    expect(device.session, isNull);
    device.status = 200;
    await device.start(t);
    expect(field(t, 'username'), operator);
    expect(find.text('登录'), findsOneWidget);
  });

  testWidgets('密钥无法写入时本次仍可使用并提示下次需登录', (t) async {
    size(t, 390, 844);
    device.saveError = true;
    await device.enter(t);
    expect(device.session, isNull);
    expect(find.text('本机无法保存登录状态，下次启动需重新登录'), findsOneWidget);
    await device.start(t);
    expect(field(t, 'username'), operator);
    expect(field(t, 'password'), isEmpty);
  });
}
