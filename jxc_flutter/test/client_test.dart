import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';
import 'package:jxc_mobile/demo.dart';
import 'package:jxc_mobile/main.dart';

const shots = String.fromEnvironment('PREVIEW_DIR');
const fonts = String.fromEnvironment('ICON_FILE');
const chinese = String.fromEnvironment('FONT_FILE');

Future<void> loadFonts() async {
  if (shots.isEmpty) return;
  for (final e in {
    'Roboto': chinese,
    'Preview': chinese,
    'MaterialIcons': fonts,
  }.entries) {
    final data = File(e.value).readAsBytesSync();
    await (FontLoader(
      e.key,
    )..addFont(Future.value(ByteData.sublistView(data)))).load();
  }
}

Future<void> screenshot(WidgetTester tester, String name) async {
  if (shots.isEmpty) return;
  await tester.pumpAndSettle();
  final boundary = tester.renderObject<RenderRepaintBoundary>(
    find.byKey(const Key('preview')),
  );
  await tester.runAsync(() async {
    final image = await boundary.toImage(pixelRatio: 2);
    final png = await image.toByteData(format: ui.ImageByteFormat.png);
    await File('$shots/$name.png').writeAsBytes(png!.buffer.asUint8List());
    image.dispose();
  });
}

void size(WidgetTester t, double width, double height) {
  t.view.devicePixelRatio = 1;
  t.view.physicalSize = Size(width, height);
  addTearDown(t.view.resetPhysicalSize);
  addTearDown(t.view.resetDevicePixelRatio);
}

Future<void> tap(WidgetTester t, String title) async {
  expect(find.text(title), findsWidgets, reason: title);
  final f = find.text(title).first;
  await t.ensureVisible(f);
  await t.pumpAndSettle();
  await t.tap(f);
  await t.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() {
    const channel = MethodChannel('jxc/server');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (call) async => null);
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
  });
  test('自定义服务器地址与协议', () {
    expect(serverOrigin(' 192.168.2.8:9900/ '), 'http://192.168.2.8:9900');
    expect(serverOrigin('http://10.5.2.7:8088'), 'http://10.5.2.7:8088');
    expect(serverOrigin('172.16.9.2'), 'http://172.16.9.2');
    expect(serverOrigin('172.31.9.2:443/'), 'https://172.31.9.2');
    expect(serverOrigin('https://10.0.0.1:8443/'), 'https://10.0.0.1:8443');
    expect(
      serverOrigin('stock.example.org:9443'),
      'https://stock.example.org:9443',
    );
    expect(
      serverOrigin('https://stock.example.org/'),
      'https://stock.example.org',
    );
    expect(serverOrigin('[fd00::8]:8899'), 'http://[fd00::8]:8899');
    for (final source in [
      '',
      '  ',
      'http://',
      'http://other.invalid',
      'http://172.32.1.2',
      'https://admin@other.invalid',
      'https://other.invalid/m',
      '10.1.0.5:0',
      '10.0.0.256:8899',
      '10.0.0.1:90000',
      '10.0.0.1:',
      '10.0.0.1:abc',
      'https://example.org?q=1',
      'https://example.org#section',
      'ftp://example.org',
    ]) {
      expect(
        () => serverOrigin(source),
        throwsA(isA<Problem>()),
        reason: source,
      );
    }
  });
  test('识别布尔权限和旧版整数权限，缺失值和其他格式均拒绝', () {
    final api = ServerApi('https://example.org', () {});
    addTearDown(api.close);
    for (final value in [
      true,
      1,
      false,
      0,
      null,
      -1,
      2,
      '1',
      'true',
      'false',
    ]) {
      api.user = {
        'rights': {
          'prod_out': {'read': value, 'write': value},
          'c_sum': {'statement': value},
        },
      };
      final allowed = value == true || value == 1;
      expect(api.can('prod_out'), allowed);
      expect(api.can('prod_out', 'write'), allowed);
      expect(api.can('c_sum', 'statement'), allowed);
      expect(api.can('c_sum', 'write'), isFalse);
      expect(api.can('stock'), isFalse);
    }
    for (final rights in [
      null,
      1,
      {'prod_out': true},
    ]) {
      api.user = {'rights': rights};
      expect(api.can('prod_out'), isFalse);
    }
  });
  test('盘点回执必须是盘点单号，未确认时不重发', () async {
    final replies = [
      '{}',
      '{"num":"CG20261230001"}',
      '{"num":"PD20261230001"}',
    ];
    var calls = 0;
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        expect(req.url.path, '/api/check');
        expect(req.method, 'POST');
        return http.Response(replies[calls++], 200);
      }),
    );
    for (var i = 0; i < 2; i++) {
      await expectLater(
        api.post('check', {}),
        throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
      );
      expect(calls, i + 1);
    }
    expect((await api.post('check', {}))['num'], 'PD20261230001');
  });
  test('盘点断线只核对本人整单实盘数，无权或回执不符不重发', () async {
    const first = {'pid': 5, 'qty': 0};
    const second = {'pid': 7, 'qty': 1.5};
    final body = {
      'wid': 1,
      'mdate': '2026-12-31',
      'memo': '复盘',
      'items': [
        {...first, 'count_version': 'a' * 64},
        {...second, 'count_version': 'b' * 64},
      ],
    };
    final rights = {'read': true, 'write': true};
    final calls = <String>[];
    final ids = <String>{};
    late String id;
    Data changes = {};
    var status = 502;
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        calls.add('${req.method} ${req.url.path}');
        if (req.method == 'POST') {
          final sent = jsonDecode(utf8.decode(req.bodyBytes));
          id = sent['request_id'];
          expect(id, matches(RegExp(r'^[A-Za-z0-9_-]{22}$')));
          expect(ids.add(id), isTrue);
          expect(sent, {...body, 'request_id': id});
          if (status != 200) return http.Response('{}', status);
        } else {
          expect(req.url.queryParameters, {'request_id': id});
        }
        return http.Response.bytes(
          utf8.encode(
            jsonEncode({
              ...body,
              'num': 'PD20261231001',
              'kind': 'check',
              'request_id': id,
              'audit': '待审核',
              'items': [first, second],
              if (req.method == 'GET') 'replayed': true,
              ...changes,
            }),
          ),
          200,
        );
      }),
    );
    addTearDown(api.close);
    api.user = {
      'rights': {'check': rights},
    };
    Future<void> submit({bool ok = false, bool lookup = true}) async {
      calls.clear();
      if (ok) {
        expect((await api.post('check', body))['num'], 'PD20261231001');
      } else {
        await expectLater(
          api.post('check', body),
          throwsA(
            isA<Problem>().having(
              (e) => e.uncertain,
              'uncertain',
              status != 409,
            ),
          ),
        );
      }
      expect(calls, ['POST /api/check', if (lookup) 'GET /api/check/receipt']);
    }

    await submit(ok: true);
    changes = {'audit': '已审核'};
    await submit(ok: true);
    for (final bad in <Data>[
      {'request_id': 'other'},
      {'kind': 'transfer'},
      {'num': 'DB20261231001'},
      {'audit': '未知'},
      {'replayed': false},
      {'wid': 2},
      {'mdate': '2026-12-30'},
      {'memo': '其他'},
      {
        'items': [second],
      },
      {
        'items': [second, first],
      },
      {
        'items': [
          {...first, 'qty': 1},
          second,
        ],
      },
      {
        'items': [
          first,
          {...second, 'pid': 6},
        ],
      },
    ]) {
      changes = bad;
      await submit();
    }
    changes = {};
    for (final key in rights.keys) {
      rights[key] = false;
      await submit(lookup: false);
      rights[key] = true;
    }
    status = 409;
    await submit(lookup: false);
    status = 200;
    await submit(ok: true, lookup: false);
  });
  test('盘点使用选品时的确认信息，兼容隐藏库存与实盘为零', () async {
    final api = DemoApi(), doc = docs['check']!;
    final f = Draft(doc, await api.options(doc), api.user);
    f.fields['wid'] = 1;
    f.add({...api.goods.first, 'available': null});
    f.items.first['qty'] = '0';
    for (final stamp in [null, '', 'old']) {
      f.items.first['count_version'] = stamp;
      expect(f.build, throwsA(isA<Problem>()));
    }
    f.items.first['count_version'] = 'a' * 64;
    expect(f.build()['items'], [
      {'pid': api.goods.first['id'], 'qty': 0, 'count_version': 'a' * 64},
    ]);
  });
  test('重复提交保护', () async {
    var calls = 0;
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        calls++;
        return http.Response('bad gateway', 502);
      }),
    );
    await expectLater(
      api.post('sale', {}),
      throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
    );
    expect(calls, 1);
  });
  for (final kind in ['purchase', 'sale']) {
    test('$kind 只许新建时按明细小计核实保存，异常回包不发起查询', () async {
      final number = kind == 'sale' ? 'XS20270101001' : 'CG20270101001';
      final body = <String, dynamic>{
        'items': <Data>[
          {
            'pid': 1,
            'qty': 2,
            'price': 5,
            'discont': kind == 'sale' ? 90 : 100,
          },
        ],
        'freight': 1,
      };
      final total = kind == 'sale' ? 9 : 10;
      final replies = <Data>[
        {},
        {'num': 'XS1'},
        {'num': kind == 'sale' ? 'CG20270101001' : 'XS20270101001'},
        {'total': total + 1},
        {'total': '$total'},
        {'kind': 'other'},
        {'audit': 'other'},
        {'billnum': 'other'},
        {'request_id': 'other'},
      ];
      var calls = 0;
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          expect(req.method, 'POST');
          expect(req.url.path, '/api/$kind');
          final correction = replies[calls++];
          return http.Response(
            jsonEncode({'num': number, 'total': total, ...correction}),
            200,
          );
        }),
      );
      addTearDown(api.close);
      api.user = {
        'rights': {
          kind: {'read': false, 'write': true},
        },
      };
      expect((await api.post(kind, body))['num'], number);
      for (var i = 1; i < replies.length; i++) {
        await expectLater(
          api.post(kind, body),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      expect(calls, replies.length);
    });

    test('$kind 保存断线后只查自己的回执，不重发，不接受错号或未查到', () async {
      final number = kind == 'sale' ? 'XS20270101001' : 'CG20270101001';
      final body = <String, dynamic>{
        'items': <Data>[
          {'pid': 1, 'qty': 2, 'price': 5},
        ],
      };
      final ids = <String>[];
      final calls = <String>[];
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          calls.add(req.method);
          if (req.method == 'POST') {
            expect(req.url.path, '/api/$kind');
            final id = jsonDecode(req.body)['request_id'] as String;
            expect(id, matches(RegExp(r'^[A-Za-z0-9_-]{22}$')));
            ids.add(id);
            return http.Response('bad gateway', 502);
          }
          expect(req.url.path, '/api/trade-receipt/$kind');
          expect(req.url.queryParameters['request_id'], ids.last);
          if (ids.length == 3) return http.Response('{}', 404);
          return http.Response(
            jsonEncode({
              'request_id': ids.length == 1 ? ids.last : 'other',
              'num': number,
              'total': 10,
              'replayed': true,
            }),
            200,
          );
        }),
      );
      addTearDown(api.close);
      api.user = {
        'rights': {
          kind: {'read': true, 'write': true},
        },
      };
      expect((await api.post(kind, body))['num'], number);
      for (var i = 0; i < 2; i++) {
        await expectLater(
          api.post(kind, body),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      expect(ids.toSet(), hasLength(3));
      expect(calls, ['POST', 'GET', 'POST', 'GET', 'POST', 'GET']);
    });
  }
  for (final d in catalog.where((d) => d.funds && d.type != 'invoice')) {
    test('${d.label}断线只核对本次资金回执，拒绝不匹配结果或越权查询', () async {
      final ids = <String>[];
      final requests = <http.Request>[];
      final body = {
        (d.type == 'expense' ? 'ietype' : 'btype'): d.kind,
        'amount': 15.25,
      };
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          requests.add(req);
          if (req.method == 'POST') {
            ids.add(jsonDecode(utf8.decode(req.bodyBytes))['request_id']);
            if (ids.length == 2) return http.Response('{}', 200);
            if (ids.length == 3) return http.Response('{}', 408);
            return http.Response('bad gateway', 502);
          }
          if (ids.length == 6) return http.Response('{}', 404);
          return http.Response.bytes(
            utf8.encode(
              jsonEncode({
                'request_id': ids.length == 2 ? 'other' : ids.last,
                'btype': ids.length == 3 ? 'other' : d.kind,
                'amount': ids.length == 4 ? 15 : 15.25,
                'num': ids.length == 5 ? ' ' : 'saved',
                'replayed': true,
              }),
            ),
            200,
          );
        }),
      );
      addTearDown(api.close);
      final rights = {'read': true, 'write': true};
      api.user = {
        'rights': {d.key: rights},
      };
      expect((await api.post(d.path, body))['num'], 'saved');
      for (var i = 2; i <= 8; i++) {
        rights['read'] = i != 7;
        rights['write'] = i != 8;
        await expectLater(
          api.post(d.path, body),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      expect(ids.toSet(), hasLength(8));
      expect(requests, hasLength(14));
      for (var i = 0; i < 8; i++) {
        final post = requests[i < 6 ? i * 2 : 6 + i];
        expect(post.method, 'POST');
        expect(post.url.path, '/api/${d.path}');
        expect(ids[i], matches(RegExp(r'^[A-Za-z0-9_-]{22}$')));
        if (i >= 6) continue;
        final get = requests[i * 2 + 1];
        expect(get.method, 'GET');
        expect(get.url.path, '/api/bank/receipt');
        expect(get.url.queryParameters, {
          'request_id': ids[i],
          'btype': d.kind,
        });
      }
    });
  }
  test('报表模块停用时限制四个报表查询，保留单独授予的开单权限', () async {
    for (final admin in [0, 1]) {
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient(
          (req) async => http.Response.bytes(
            utf8.encode(
              jsonEncode(
                req.url.path == '/api/login'
                    ? {
                        'token': 'mw.test',
                        'is_admin': admin,
                        'perms': {'reports': false},
                      }
                    : DemoApi().user,
              ),
            ),
            200,
          ),
        ),
      );
      addTearDown(api.close);
      await api.login('operator', 'test');
      await api.refresh();
      expect(api.accountType, admin == 1 ? '管理员' : '操作员');
      for (final k in ['check', 'transfer', 'baoyi', 'baosun']) {
        expect(api.can(k), admin == 1);
        expect(api.can(k, 'write'), isTrue);
      }
      expect(api.can('stock'), isTrue);
    }
  });

  test('库存查询随工作台撤权和恢复，重启后不沿用登录时的旧限制', () async {
    const keys = ['check', 'transfer', 'baoyi', 'baosun'];
    var enabled = false;
    ServerApi connect() {
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          if (req.url.path == '/api/login') {
            return http.Response(
              '{"token":"mw.test","is_admin":0,"perms":{"reports":false}}',
              200,
            );
          }
          expect(req.url.path, '/api/mobile/workspace');
          return http.Response(
            jsonEncode({
              'username': 'maker',
              'stock_report_scope_applied': true,
              'rights': {
                for (final key in keys)
                  key: {'read': enabled && key != 'baosun', 'write': true},
              },
            }),
            200,
          );
        }),
      );
      addTearDown(api.close);
      return api;
    }

    final api = connect();
    await api.login('maker', 'test');
    final saved = SavedSession.decode(api.exportSession());
    expect(keys.where(api.can), isEmpty);
    enabled = true;
    await api.refresh();
    expect(keys.where(api.can), ['check', 'transfer', 'baoyi']);
    final resumed = connect();
    await resumed.resume(saved);
    expect(keys.where(resumed.can), ['check', 'transfer', 'baoyi']);
    enabled = false;
    await resumed.refresh();
    expect(keys.where(resumed.can), isEmpty);
    expect(keys.every((key) => resumed.can(key, 'write')), isTrue);
  });

  testWidgets('生产工作台、按权限筛选、隐藏菜单保留待办与账号隔离', (t) async {
    size(t, 390, 844);
    const channel = MethodChannel('jxc/server');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final saved = <String, List<String>>{};
    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'loadHidden') return saved[call.arguments];
      if (call.method == 'saveHidden') {
        saved[call.arguments['scope']] = List<String>.from(
          call.arguments['hidden'],
        );
      }
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    var username = 'operator01';
    Data access = {
      'prod_out': {'read': true, 'write': true},
      'prod_in': {'read': true, 'write': true},
      'scrt': {'read': true, 'write': true},
    };
    await t.pumpWidget(
      RepaintBoundary(
        key: const Key('preview'),
        child: JxcApp(
          font: shots == '' ? null : 'Preview',
          connect: (host, expire) => ServerApi(
            host,
            expire,
            client: MockClient((req) async {
              http.Response ok(dynamic data) =>
                  http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
              switch (req.url.path) {
                case '/api/login':
                  return ok({'token': 'mw.test', 'is_admin': 0});
                case '/api/mobile/workspace':
                  return ok({
                    'username': username,
                    'realname': '林晓',
                    'version': '2.7.1',
                    'rights': access,
                    'tasks': [
                      {'key': 'sale', 'num': 'XS-UNAUTHORIZED'},
                    ],
                  });
                case '/api/mobile/queue':
                  return ok([
                    {'key': 'prod_out', 'count': 2, 'status': '待审核'},
                    {'key': 'sale', 'count': 14, 'status': '待审核'},
                  ]);
                case '/api/logout':
                  return ok({'ok': 1});
                default:
                  fail(req.url.path);
              }
            }),
          ),
        ),
      ),
    );
    await t.pumpAndSettle();
    Future<void> enter(String server) async {
      await t.enterText(find.byKey(const Key('server')), server);
      await t.enterText(find.byKey(const Key('username')), username);
      await t.enterText(find.byKey(const Key('password')), 'test');
      await tap(t, '登录');
    }

    await enter('192.168.2.8:8899');
    expect(find.text('生产领料'), findsOneWidget);
    expect(find.text('销售出库'), findsNothing);
    expect(find.text('我的审批'), findsNothing);
    expect(find.byType(TextField), findsNothing);
    await screenshot(t, 'production');
    await tap(t, '我的');
    expect(find.text('操作员'), findsOneWidget);
    expect(find.text('0.3.29'), findsOneWidget);
    expect(find.text('共享 2 笔'), findsOneWidget);
    await screenshot(t, 'profile');
    await tap(t, '菜单显示');
    expect(find.byType(SwitchListTile), findsNWidgets(3));
    await tap(t, '生产领料');
    await screenshot(t, 'production-menus');
    await tap(t, '保存显示设置');
    expect(saved, {
      'http://192.168.2.8:8899\noperator01': ['prod_out'],
    });
    expect(find.text('已隐藏 1 项'), findsOneWidget);
    await tap(t, '开单');
    expect(find.text('生产领料'), findsNothing);
    await tap(t, '工作台');
    expect(find.text('生产领料'), findsNothing);
    await tap(t, '待办');
    expect(find.text('生产领料'), findsOneWidget);
    expect(find.text('销售出库'), findsNothing);
    expect(find.text('XS-UNAUTHORIZED'), findsNothing);
    for (final record in [
      ('operator02', '192.168.2.8:8899', true),
      ('operator01', '192.168.2.9:8899', true),
      ('operator01', '192.168.2.8:8899', false),
    ]) {
      await tap(t, '我的');
      await tap(t, '退出登录');
      username = record.$1;
      await enter(record.$2);
      expect(find.text('生产领料'), record.$3 ? findsOneWidget : findsNothing);
    }
    await tap(t, '开单');
    access = {
      'stock': {'read': true, 'write': false},
    };
    await t.tap(find.byTooltip('刷新'));
    await t.pumpAndSettle();
    expect(find.text('开单'), findsNothing);
    expect(find.text('待办'), findsNothing);
    expect(find.text('实时库存'), findsOneWidget);
    expect(find.text('生产入库'), findsNothing);
    await tap(t, '我的');
    await tap(t, '菜单显示');
    expect(find.text('仅查询'), findsOneWidget);
    expect(find.text('生产领料'), findsNothing);
    await tap(t, '全部隐藏');
    await tap(t, '保存显示设置');
    await tap(t, '工作台');
    expect(find.text('业务菜单已全部隐藏'), findsOneWidget);
    await tap(t, '菜单显示');
    await tap(t, '全部显示');
    await tap(t, '保存显示设置');
    expect(find.text('实时库存'), findsOneWidget);
    expect(find.text('生产领料'), findsNothing);
    access = {
      'prod_in': {'read': false, 'write': true},
    };
    await tap(t, '我的');
    await tap(t, '菜单显示');
    expect(find.text('仅新建'), findsOneWidget);
    expect(find.text('实时库存'), findsNothing);
    await tap(t, '保存显示设置');
    expect(find.text('开单'), findsOneWidget);
    expect(find.text('待办'), findsNothing);
  });

  testWidgets('跨月待审分组、制单人无审核权限时仍可查询、完整单号恢复查询', (t) async {
    size(t, 360, 780);
    var audit = false;
    const mine = 'SCQ20000101991';
    const other = 'SCQ20000101992';
    final queries = <Map<String, String>>[];
    final queues = <Map<String, String>>[];
    final api = ServerApi(
      'http://127.0.0.1',
      () {},
      client: MockClient((req) async {
        http.Response ok(dynamic data) =>
            http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
        final q = req.url.queryParameters;
        switch (req.url.path) {
          case '/api/login':
            return ok({'token': 'mw.test', 'is_admin': 0});
          case '/api/mobile/workspace':
            return ok({
              'username': 'maker',
              'realname': '制单员',
              'version': '2.9.0',
              'production_views': true,
              'rights': {
                'prod_out': {'read': true, 'write': false},
              },
              'production': {
                'prod_out': {'audit': audit, 'self_audit': false},
              },
            });
          case '/api/mobile/queue':
            queues.add(q);
            return ok([
              {'key': 'prod_out', 'status': '待审核', 'mine': true, 'count': 1},
              if (audit) {'key': 'prod_out', 'status': '待审核', 'count': 1},
            ]);
          case '/api/productions':
            queries.add(q);
            return ok([
              {
                'num': mine,
                'operator': 'maker',
                'mdate': '2026-11-30',
                'receiver': '领料甲',
                'audit': '待审核',
                'actions': [],
              },
              {
                'num': other,
                'operator': 'peer',
                'mdate': '2026-11-30',
                'receiver': '领料乙',
                'audit': '待审核',
                'actions': ['audit'],
              },
            ]);
          default:
            fail(req.url.path);
        }
      }),
    );
    await api.refresh();
    await t.pumpWidget(
      RepaintBoundary(
        key: const Key('preview'),
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: ThemeData(fontFamily: shots == '' ? null : 'Preview'),
          home: Home(api, () async {}),
        ),
      ),
    );
    await t.pumpAndSettle();
    await tap(t, '待办');
    expect(find.text('待我审核'), findsNothing);
    expect(find.text('我制单的待审单据'), findsOneWidget);
    await tap(t, '生产领料');
    expect(queries.last['mine'], '1');
    expect(queries.last.containsKey('d1'), isFalse);
    expect(find.textContaining(mine), findsOneWidget);
    expect(find.textContaining(other), findsNothing);
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    audit = true;
    await t.tap(find.byTooltip('刷新'));
    await t.pumpAndSettle();
    expect(find.text('待我审核'), findsOneWidget);
    await screenshot(t, 'production-tasks');
    await tap(t, '生产领料');
    expect(queries.last['pending'], '1');
    expect(find.textContaining(mine), findsNothing);
    expect(find.textContaining(other), findsOneWidget);
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    await tap(t, '工作台');
    await tap(t, '生产领料');
    await t.enterText(find.byType(TextField), mine.toLowerCase());
    await t.pumpAndSettle();
    expect(queries.last['num'], mine);
    expect(queries.last.containsKey('d1'), isFalse);
    await screenshot(t, 'production-search');
    expect(find.textContaining(mine), findsOneWidget);
    expect(find.textContaining(other), findsNothing);
    await t.enterText(find.byType(TextField), '');
    await t.pumpAndSettle();
    expect(queries.last.containsKey('num'), isFalse);
    expect(find.textContaining(other), findsOneWidget);
    expect(queues, isNotEmpty);
    expect(queues.map((q) => q['include_created']), everyElement('1'));
    expect(queries.map((q) => q['ptype']), everyElement('生产领料'));
  });

  test('共享审核请求只保留未结账的待审核原单，不改变订单和报价查询', () async {
    final requests = <Uri>[];
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        requests.add(req.url);
        final data = [
          {'num': 'open', 'audit': '待审核'},
          {'num': 'closed', 'audit': '待审核', 'period_closed': true},
          {'num': 'done', 'audit': '已审核'},
        ];
        return http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
      }),
    );
    addTearDown(api.close);
    final shared = catalog.where((d) => d.review && d.type != 'production');
    expect(shared, hasLength(10));
    api.user = {
      'rights': {
        for (final d in shared) d.key: {'read': true, 'write': true},
      },
    };
    for (final d in shared) {
      final result = await api.list(d, pending: true);
      expect(requests.last.queryParameters['pending'], '1');
      for (final arg in Uri.parse(d.query).queryParameters.entries) {
        expect(requests.last.queryParameters[arg.key], arg.value);
      }
      expect(result.single['num'], 'open');
      expect(await api.list(d), hasLength(3));
      expect(requests.last.queryParameters, isNot(contains('pending')));
      if (d.reviewedMisc) {
        final count = requests.length;
        api.user['rights'][d.key]['write'] = false;
        expect(await api.list(d, pending: true), isEmpty);
        expect(requests, hasLength(count));
        expect(await api.list(d), hasLength(3));
      }
    }
    for (final d in catalog.where((d) => d.type == 'order')) {
      expect(await api.list(d, pending: true), hasLength(3));
      expect(requests.last.queryParameters, isNot(contains('pending')));
    }
  });

  test('已结账生产单保留制单和历史查询，忽略旧动作', () async {
    final d = docs['prod_out']!;
    final head = <String, dynamic>{
      'num': 'SCQ20261130001',
      'operator': 'maker',
      'audit': '待审核',
      'period_closed': true,
      'unposted': true,
      'actions': ['edit', 'delete', 'audit', 'reverse'],
    };
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        expect(req.method, 'GET');
        return http.Response.bytes(utf8.encode(jsonEncode([head, head])), 200);
      }),
    );
    addTearDown(api.close);
    api.user = {
      'username': 'maker',
      'production_views': true,
      'rights': {
        d.key: {'read': true, 'write': true},
      },
      'delete_impact': {d.key: '删除'},
    };
    expect(await api.list(d, pending: true), isEmpty);
    expect((await api.list(d, mine: true)).single['period_closed'], true);
    expect((await api.list(d, awaiting: true)).single['num'], head['num']);
    expect(api.deleteImpact(d, head), isEmpty);
    for (final action in ['edit', 'delete', 'audit', 'reverse']) {
      expect(api.canAct(d, head, action), isFalse);
      expect(
        () => api.action(d, {'head': head}, action),
        throwsA(isA<Problem>()),
      );
    }
  });

  testWidgets('已结账销售单保留审批记录，恢复后只开放当前步骤', (t) async {
    size(t, 320, 680);
    final d = docs['sale']!;
    const num = 'XS20261130001';
    var closed = true;
    var audit = '审批中';
    final step = {
      'id': 21,
      'level': 2,
      'num': num,
      'billnum': num,
      'btype': '销售单',
      'key': d.key,
      'status': '待审批',
    };
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        expect(req.method, 'GET');
        final head = {
          'num': num,
          'audit': audit,
          'period_closed': closed,
          'operator': 'maker',
        };
        final data = switch (req.url.path) {
          '/api/mobile/workspace' => {
            'username': 'maker',
            'rights': {
              d.key: {'read': true, 'write': true},
              'c_sum': {'read': true},
            },
            'tasks': [if (audit == '审批中') step],
          },
          '/api/sale' => [head],
          '/api/sale/$num' => {
            'head': head,
            'items': [
              {'num': num, 'qty': 1, 'price': 10},
            ],
            'review': closed
                ? null
                : {'action': 'recall', 'status': '待审核', 'expected': 'a' * 64},
            'steps': [if (audit == '审批中') step],
            'logs': [],
          },
          _ => throw StateError(req.url.toString()),
        };
        return http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
      }),
    );
    addTearDown(api.close);
    await t.pumpWidget(MaterialApp(home: Records(api, d)));
    await t.pumpAndSettle();
    expect(find.text('已结账'), findsOneWidget);
    await tap(t, '审批中');
    expect(find.text('已结账 · 原单只读'), findsOneWidget);
    expect(find.text('第 2 级审批通过'), findsNothing);
    expect(find.text('撤回审批'), findsNothing);
    expect(find.textContaining('待审批'), findsWidgets);
    await t.pageBack();
    await t.pumpAndSettle();
    closed = false;
    await tap(t, '审批中');
    expect(find.text('已结账 · 原单只读'), findsNothing);
    expect(find.text('第 2 级审批通过'), findsOneWidget);
    expect(find.text('撤回审批'), findsOneWidget);
    await t.pageBack();
    await t.pumpAndSettle();
    closed = true;
    audit = '已审核';
    await tap(t, '审批中');
    expect(find.text('查看往来'), findsOneWidget);
    expect(find.text('已结账 · 原单只读'), findsOneWidget);
  });

  for (final key in ['sale', 'purchase']) {
    final d = docs[key]!;
    final num = '${key == 'sale' ? 'XS' : 'CG'}20261229001';
    final submit = {'action': 'audit', 'status': '已审核', 'expected': 'a' * 64};
    final recall = {'action': 'recall', 'status': '待审核', 'expected': 'b' * 64};
    test('${d.label}删除只认当前详情中的独立删除确认', () async {
      var writes = 0;
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          writes++;
          expect(req.method, 'DELETE');
          expect(req.url.path, '/api/mobile/document/$key/$num');
          expect(req.headers['X-JXC-Expected'], 'd' * 64);
          expect(req.bodyBytes, isEmpty);
          return http.Response('{"ok":1}', 200);
        }),
      );
      addTearDown(api.close);
      final rights = {'read': true, 'write': true};
      api.user = {
        'rights': {key: rights},
        'delete_impact': {key: '回冲库存和往来。'},
      };
      final head = <String, dynamic>{'num': num, 'audit': '待审核'};
      final detail = <String, dynamic>{'head': head, 'review': submit};
      for (final bad in [
        null,
        {'edit': 'e' * 64},
        {'delete': 'wrong'},
        {'delete': 42},
        submit,
      ]) {
        detail['changes'] = bad;
        expect(api.deleteImpact(d, head, changes: bad), isEmpty);
        expect(() => api.action(d, detail, 'delete'), throwsA(isA<Problem>()));
      }
      detail['changes'] = {'delete': 'd' * 64, 'edit': 'e' * 64};
      rights['write'] = false;
      expect(() => api.action(d, detail, 'delete'), throwsA(isA<Problem>()));
      rights['write'] = true;
      head['period_closed'] = true;
      expect(() => api.action(d, detail, 'delete'), throwsA(isA<Problem>()));
      head['period_closed'] = false;
      expect((await api.action(d, detail, 'delete'))['ok'], 1);
      expect(writes, 1);
    });
    testWidgets('${d.label}删除冲突刷新明细；丢失回包时禁止重试', (t) async {
      size(t, 320, 680);
      var reads = 0;
      final sent = <String?>[];
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          http.Response reply(dynamic body, [int status = 200]) =>
              http.Response.bytes(utf8.encode(jsonEncode(body)), status);
          if (req.method == 'DELETE') {
            expect(req.url.path, '/api/mobile/document/$key/$num');
            sent.add(req.headers['X-JXC-Expected']);
            return sent.length == 1
                ? reply({'detail': '单据已变更，请重新核对'}, 409)
                : reply({}, 502);
          }
          if (req.url.path == '/api/mobile/workspace') {
            return reply({
              'username': 'maker',
              'rights': {
                key: {'read': true, 'write': true},
              },
              'delete_impact': {key: '将回冲库存。'},
            });
          }
          expect(req.url.path, '/api/$key/$num');
          reads++;
          return reply({
            'head': {'num': num, 'audit': '待审核', 'total': reads * 10},
            'review': submit,
            if (reads > 1) 'changes': {'delete': (reads == 2 ? 'd' : 'e') * 64},
            'items': [
              {'num': num, 'qty': reads, 'price': 10},
            ],
            'logs': [],
            'steps': [],
          });
        }),
      );
      addTearDown(api.close);
      await t.pumpWidget(MaterialApp(home: Detail(api, d, {'num': num})));
      await t.pumpAndSettle();
      expect(reads, 1);
      expect(find.text('提交审核'), findsOneWidget);
      expect(find.text('删除单据'), findsNothing);
      await t.tap(find.byTooltip('刷新'));
      await t.pumpAndSettle();
      await tap(t, '删除单据');
      expect(find.textContaining('将回冲库存'), findsOneWidget);
      await tap(t, '取消');
      expect(sent, isEmpty);
      await tap(t, '删除单据');
      await tap(t, '确认删除');
      expect(sent, ['d' * 64]);
      expect(reads, 3);
      await tap(t, '删除单据');
      await tap(t, '确认删除');
      expect(find.text('删除单据'), findsNothing);
      expect(find.text('结果未确认，请返回查单，避免重复提交。'), findsOneWidget);
      expect(sent, ['d' * 64, 'e' * 64]);
      expect(reads, 3);
    });
    test('${d.label}只发送原单确认，拒绝不匹配、缺失、反审及过期权限', () async {
      final sent = <Data>[];
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          expect(req.url.path, '/api/$key/$num/audit');
          expect(req.method, 'POST');
          sent.add(jsonDecode(utf8.decode(req.bodyBytes)));
          if (sent.length == 3) return http.Response('{}', 409);
          if (sent.length == 4) return http.Response('{}', 502);
          if (sent.length == 5) return http.Response('{}', 200);
          return http.Response.bytes(
            utf8.encode(
              jsonEncode({'ok': 1, 'status': sent.length == 1 ? '审批中' : '待审核'}),
            ),
            200,
          );
        }),
      );
      addTearDown(api.close);
      final rights = {'read': true, 'write': true};
      api.user = {
        'rights': {key: rights},
      };
      final head = <String, dynamic>{'num': num, 'audit': '待审核'};
      final detail = <String, dynamic>{'head': head, 'review': submit};
      expect((await api.action(d, detail, 'audit'))['status'], '审批中');
      head['audit'] = '审批中';
      for (final bad in [
        null,
        {},
        submit,
        {...recall, 'expected': ''},
        {...recall, 'status': '已审核'},
      ]) {
        detail['review'] = bad;
        expect(() => api.action(d, detail, 'recall'), throwsA(isA<Problem>()));
      }
      detail['review'] = recall;
      expect(() => api.action(d, detail, 'reverse'), throwsA(isA<Problem>()));
      rights['write'] = false;
      expect(() => api.action(d, detail, 'recall'), throwsA(isA<Problem>()));
      rights['write'] = true;
      expect((await api.action(d, detail, 'recall'))['status'], '待审核');
      for (final uncertain in [false, true, true]) {
        await expectLater(
          api.action(d, detail, 'recall'),
          throwsA(
            isA<Problem>().having((p) => p.uncertain, '结果未确认', uncertain),
          ),
        );
      }
      expect(sent, [submit, recall, recall, recall, recall]);
    });
    testWidgets('${d.label}撤回冲突重新查询，不能用旧按钮反审或重试', (t) async {
      size(t, 320, 680);
      var posts = 0, reads = 0;
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          if (req.method == 'POST') {
            posts++;
            expect(req.url.path, '/api/$key/$num/audit');
            expect(jsonDecode(utf8.decode(req.bodyBytes)), recall);
            return http.Response.bytes(
              utf8.encode(jsonEncode({'detail': '审批流程已变更'})),
              409,
            );
          }
          if (req.url.path == '/api/mobile/workspace') {
            return http.Response(
              jsonEncode({
                'username': 'admin',
                'rights': {
                  key: {'read': true, 'write': true},
                },
              }),
              200,
            );
          }
          expect(req.url.path, '/api/$key/$num');
          reads++;
          return http.Response.bytes(
            utf8.encode(
              jsonEncode({
                'head': {
                  'num': num,
                  'audit': posts > 0 ? '已审核' : '审批中',
                  'operator': 'maker',
                },
                'review': posts > 0 ? {...recall, 'action': 'reverse'} : recall,
                'steps': [],
                'logs': [],
                'items': [
                  {'num': num, 'qty': 1, 'price': 10},
                ],
              }),
            ),
            200,
          );
        }),
      );
      addTearDown(api.close);
      await t.pumpWidget(MaterialApp(home: Detail(api, d, {'num': num})));
      await t.pumpAndSettle();
      await tap(t, '撤回审批');
      expect(find.textContaining('库存和往来不变'), findsOneWidget);
      await tap(t, '确认');
      expect(find.text('已审核'), findsOneWidget);
      expect(find.text('撤回审批'), findsNothing);
      expect(find.text('反审核'), findsNothing);
      expect(posts, 1);
      expect(reads, 2);
    });
  }
  testWidgets('旧服务端保留审批历史，不按制单人猜测撤回权限，缺明细不开放审批', (t) async {
    size(t, 390, 900);
    const num = 'XS20261229003';
    const step = {
      'id': 23,
      'level': 1,
      'status': '待审批',
      'btype': '销售单',
      'billnum': num,
    };
    Data lines = {};
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        expect(req.method, 'GET');
        final reply = switch (req.url.path) {
          '/api/mobile/workspace' => {
            'username': 'maker',
            'rights': {
              'sale': {'read': true, 'write': true},
            },
            'tasks': [
              {...step, 'num': num, 'key': 'sale'},
            ],
          },
          '/api/sale/$num' => {
            'head': {'num': num, 'audit': '审批中', 'operator': 'maker'},
            ...lines,
          },
          '/api/approvals/$num' => [step],
          '/api/approval/logs/$num' => [],
          _ => throw StateError(req.url.toString()),
        };
        return http.Response.bytes(utf8.encode(jsonEncode(reply)), 200);
      }),
    );
    addTearDown(api.close);
    await t.pumpWidget(
      MaterialApp(home: Detail(api, docs['sale']!, {'num': num})),
    );
    await t.pumpAndSettle();
    expect(find.text('撤回审批'), findsNothing);
    expect(find.textContaining('升级服务器'), findsOneWidget);
    expect(find.text('第 1 级审批通过'), findsNothing);
    expect(find.text('待审批'), findsOneWidget);
    lines = {'items': []};
    await t.tap(find.byTooltip('刷新'));
    await t.pumpAndSettle();
    expect(find.text('待审批'), findsOneWidget);
    expect(find.text('第 1 级审批通过'), findsNothing);
    lines = {
      'items': [
        {'num': 'XS20261229004', 'qty': 1, 'price': 10},
      ],
    };
    await t.tap(find.byTooltip('刷新'));
    await t.pumpAndSettle();
    expect(find.textContaining('不匹配'), findsOneWidget);
    expect(find.text('第 1 级审批通过'), findsNothing);
    lines = {
      'items': [
        {'num': num, 'qty': 1, 'price': 10},
      ],
    };
    await t.tap(find.byTooltip('刷新'));
    await t.pumpAndSettle();
    expect(find.text('第 1 级审批通过'), findsOneWidget);
    expect(find.text('撤回审批'), findsNothing);
  });

  testWidgets('窄屏菜单筛选、分组开关、取消修改和审批保留', (t) async {
    size(t, 320, 640);
    await t.pumpWidget(const JxcApp(font: shots == '' ? null : 'Preview'));
    await t.pumpAndSettle();
    await tap(t, '体验示例');
    await tap(t, '我的');
    await tap(t, '菜单显示');
    await t.enterText(find.byType(TextField), '生产');
    await t.pumpAndSettle();
    await tap(t, '隐藏该组');
    expect(find.text('已显示 29 / 32 项'), findsOneWidget);
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    expect(find.text('全部显示'), findsOneWidget);
    await tap(t, '菜单显示');
    await tap(t, '全部隐藏');
    await tap(t, '保存显示设置');
    expect(find.text('已隐藏 32 项'), findsOneWidget);
    await tap(t, '我的待办');
    expect(find.text('第 1 级审批'), findsOneWidget);
    expect(find.text('开单'), findsNothing);
  });
  testWidgets('初始为空，退出保留输入，清空和登录失败也更新最近输入', (t) async {
    size(t, 320, 640);
    const channel = MethodChannel('jxc/server');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final saved = <String, String>{};
    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'saveInputs') {
        saved.addAll(Map<String, String>.from(call.arguments));
      }
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final targets = <String>[];
    await t.pumpWidget(
      JxcApp(
        connect: (host, expire) {
          targets.add(host);
          return ServerApi(
            host,
            expire,
            client: MockClient((req) async {
              expect(req.url.origin, host);
              if (req.url.path == '/api/login') {
                if (host == 'https://other.example.org') {
                  return http.Response('{"detail":"denied"}', 400);
                }
                return http.Response('{"token":"mw.test"}', 200);
              }
              if (req.url.path == '/api/mobile/queue') {
                return http.Response('[]', 200);
              }
              return http.Response(
                '{"username":"demo","rights":{},"tasks":[]}',
                200,
              );
            }),
          );
        },
      ),
    );
    await t.pumpAndSettle();
    final field = find.byKey(const Key('server'));
    String address() => t.widget<TextField>(field).controller!.text;
    expect(address(), isEmpty);
    await tap(t, '登录');
    expect(find.text('请填写服务器地址'), findsOneWidget);
    expect(targets, isEmpty);
    Future<void> signIn(String host) async {
      await t.enterText(field, host);
      await t.enterText(find.byKey(const Key('username')), 'test');
      await t.enterText(find.byKey(const Key('password')), 'test');
      await tap(t, '登录');
    }

    await signIn('10.1.2.3:8080');
    await tap(t, '我的');
    await t.scrollUntilVisible(
      find.text('退出登录'),
      140,
      scrollable: find
          .descendant(
            of: find.byType(ListView),
            matching: find.byType(Scrollable),
          )
          .first,
    );
    await tap(t, '退出登录');
    expect(address(), '10.1.2.3:8080');
    expect(saved, {'server': '10.1.2.3:8080', 'username': 'test'});
    expect(
      t.widget<TextField>(find.byKey(const Key('username'))).controller!.text,
      'test',
    );
    await t.tap(find.byTooltip('清空地址'));
    await t.pumpAndSettle();
    expect(address(), isEmpty);
    expect(saved['server'], isEmpty);
    await signIn('other.example.org');
    expect(find.text('denied'), findsOneWidget);
    expect(saved, {'server': 'other.example.org', 'username': 'test'});
    await signIn('https://erp.example.org:9443/');
    expect(saved['server'], 'https://erp.example.org:9443/');
    expect(targets, [
      'http://10.1.2.3:8080',
      'https://other.example.org',
      'https://erp.example.org:9443',
    ]);
  });
  test('生产审核与开单独立，单据动作以服务端为准，默认使用授权部门', () async {
    final api = DemoApi();
    for (final key in ['prod_out', 'prod_in']) {
      final d = docs[key]!;
      api.user['rights'][key]['write'] = false;
      api.user['production'] = {
        key: {'scope': 'department', 'audit': true, 'reverse': true},
      };
      expect(api.permissionLabel(d), '查询 · 审核 · 反审核');
      expect(api.canProcess(d), isTrue);
      expect(api.canAct(d, {}, 'audit'), isFalse);
      final head = <String, dynamic>{
        'actions': ['reverse'],
      };
      expect(api.canAct(d, head, 'reverse'), isTrue);
      expect(api.canAct(d, head, 'audit'), isFalse);
      expect(api.canAct(d, head, 'delete'), isFalse);
      head['mobile_posted'] = true;
      expect(api.canAct(d, head, 'reverse'), isFalse);
      api.user['rights'][key]['write'] = true;
      final options = await api.options(d);
      options['departments'] = [
        {'id': 3, 'name': '仓库部'},
      ];
      final draft = Draft(d, options, api.user);
      draft.fields.addAll({'wid': 1, 'receiver': '王师傅'});
      draft.add(api.goods.first);
      expect(draft.build()['dept'], key == 'prod_out' ? '3' : '仓库部');
    }
  });
  for (final conflict in [false, true]) {
    testWidgets(
      conflict ? '生产改单冲突后保留表单并禁止再次保存' : '只有修改和查询权限的账号可修改待审原单，不能新建和审核',
      (t) async {
        size(t, 320, 680);
        final demo = DemoApi();
        final d = docs['prod_out']!;
        final opts = await demo.options(d);
        final head = <String, dynamic>{
          'num': 'SCQ001',
          'mdate': demo.user['today'],
          'wid': 1,
          'dept': '装配车间',
          'receiver': '王师傅',
          'audit': '待审核',
          'revision': 55,
          'expected': 'a' * 64,
          'unposted': true,
          'actions': ['edit'],
          'plan_num': '',
        };
        int writes = 0;
        final client = MockClient((req) async {
          http.Response ok(dynamic data) =>
              http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
          switch (req.url.path) {
            case '/api/mobile/workspace':
              return ok({
                'username': 'editor',
                'today': demo.user['today'],
                'rights': {
                  'prod_out': {'read': true, 'write': false},
                },
                'production': {
                  'prod_out': {'scope': 'all', 'edit': 'scope'},
                },
              });
            case '/api/mobile/options/prod_out':
              return ok(opts);
            case '/api/mobile/document/prod_out/SCQ001':
              if (req.method == 'PUT') {
                writes++;
                expect(req.headers['X-JXC-Expected'], 'a' * 64);
                final body = jsonDecode(utf8.decode(req.bodyBytes));
                expect(body.containsKey('expected'), isFalse);
                expect(body['revision'], 55);
                expect(body['items'][0]['qty'], 1);
                expect(body['dept'], '1');
                if (conflict) return http.Response('{"detail":"stale"}', 409);
                head['revision'] = 56;
                return ok({'ok': 1, 'num': 'SCQ001'});
              }
              return ok({
                'head': head,
                'items': [
                  {'pid': 1, 'pname': '材料', 'qty': 1, 'price': 3},
                ],
              });
            default:
              fail(req.url.path);
          }
        });
        final api = ServerApi('https://erp.example.org', () {}, client: client);
        await t.pumpWidget(MaterialApp(home: Detail(api, d, head)));
        await t.pumpAndSettle();
        expect(find.text('确认审核'), findsNothing);
        expect(find.text('删除单据'), findsNothing);
        await tap(t, '修改');
        expect(find.text('修改生产领料'), findsOneWidget);
        await tap(t, '保存单据');
        await tap(t, '确认保存');
        expect(writes, 1);
        if (conflict) {
          expect(head['revision'], 55);
          expect(find.text('修改生产领料'), findsOneWidget);
          expect(find.text('保存单据'), findsNothing);
          expect(find.text('原单或权限已变化，请返回详情核对。'), findsOneWidget);
        } else {
          expect(head['revision'], 56);
          expect(find.text('修改'), findsOneWidget);
        }
        api.close();
      },
    );
  }
  testWidgets('缺少生产单版本只能查看，不从列表或旧服务发起操作', (t) async {
    final d = docs['prod_in']!;
    final head = <String, dynamic>{
      'num': 'SCR001',
      'audit': '待审核',
      'unposted': true,
      'actions': ['audit', 'delete', 'edit'],
    };
    final api = ServerApi(
      'https://erp.example.org',
      () {},
      client: MockClient((req) async {
        expect(req.method, 'GET');
        final data = req.url.path.endsWith('workspace')
            ? DemoApi().user
            : {
                'head': head,
                'items': [
                  {'pid': 1, 'pname': '材料', 'qty': 2},
                ],
              };
        return http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
      }),
    );
    addTearDown(api.close);
    await t.pumpWidget(MaterialApp(home: Detail(api, d, head)));
    await t.pumpAndSettle();
    expect(find.text('生产单操作需升级服务器后再核对。'), findsOneWidget);
    expect(find.text('确认审核'), findsNothing);
    expect(find.text('删除单据'), findsNothing);
    expect(find.text('修改'), findsNothing);
    for (final value in [null, '123', 'x' * 64]) {
      expect(
        () => api.action(d, {
          'head': {...head, 'expected': value},
        }, 'audit'),
        throwsA(isA<Problem>()),
      );
    }
  });
  for (final key in ['misc_in', 'misc_out']) {
    final d = docs[key]!;
    final head = <String, dynamic>{
      'num': key == 'misc_in' ? 'QTR001' : 'QTC001',
      'btype': d.label,
      'partner': '装配车间',
      'reason': '装配车间',
      'audit': '待审核',
      'stock_applied': 0,
    };
    final user = <String, dynamic>{
      'username': 'reviewer',
      'rights': {
        key: {'read': true, 'write': true},
      },
      'delete_impact': {key: '未执行库存'},
    };
    testWidgets('${d.label}旧服务仅查看，来源和去向不重复', (t) async {
      size(t, 320, 680);
      final api = ServerApi(
        'https://erp.example.org',
        () {},
        client: MockClient((req) async {
          expect(req.method, 'GET');
          final data = req.url.path.endsWith('workspace')
              ? user
              : {
                  'head': head,
                  'items': [
                    {'pid': 1, 'pname': '材料', 'qty': 2, 'price': 1},
                  ],
                };
          return http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
        }),
      );
      addTearDown(api.close);
      await t.pumpWidget(MaterialApp(home: Detail(api, d, head)));
      await t.pumpAndSettle();
      expect(find.text('出入库单操作需升级服务器后再核对。'), findsOneWidget);
      expect(find.text(key == 'misc_in' ? '来源单位' : '发往单位'), findsOneWidget);
      expect(find.text('装配车间'), findsOneWidget);
      expect(find.text('确认审核'), findsNothing);
      expect(find.text('删除单据'), findsNothing);
      expect(t.takeException(), isNull);
    });
    test('${d.label}只提交已打开的审核或删除版本，断线和冲突不重试', () async {
      final current = {
        ...head,
        'actions': ['edit', 'audit', 'delete'],
        'expected': 'a' * 64,
      };
      final path = '/api/mobile/document/$key/${head['num']}';
      int writes = 0;
      final api = ServerApi(
        'https://erp.example.org',
        () {},
        client: MockClient((req) async {
          writes++;
          expect(req.headers['X-JXC-Expected'], 'a' * 64);
          if (writes == 1) {
            expect(req.method, 'POST');
            expect(req.url.path, '$path/audit');
            expect(jsonDecode(utf8.decode(req.bodyBytes)), {'status': '已审核'});
            return http.Response('{"detail":"stale"}', 409);
          }
          expect(req.method, 'DELETE');
          expect(req.url.path, path);
          throw http.ClientException('lost');
        }),
      );
      addTearDown(api.close);
      api.user = user;
      for (final change in <Data>[
        {'expected': null},
        {'expected': 'invalid'},
        {'stock_applied': 1},
        {'period_closed': true},
        {'audit': '已审核'},
        {'btype': '调拨'},
        {'actions': []},
      ]) {
        final altered = {...current, ...change};
        expect(api.canAct(d, altered, 'audit'), isFalse);
        expect(api.deleteImpact(d, altered), isEmpty);
      }
      expect(api.canAct(d, current, 'edit'), isFalse);
      expect(api.canAct(d, current, 'reverse'), isFalse);
      await expectLater(
        api.action(d, {'head': current}, 'audit'),
        throwsA(isA<Problem>().having((e) => e.stale, 'stale', true)),
      );
      await expectLater(
        api.action(d, {'head': current}, 'delete'),
        throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
      );
      expect(writes, 2);
    });
  }
  test('反审仅回传已核对的版本，冲突和断线不重试', () async {
    final d = docs['prod_in']!;
    final head = <String, dynamic>{
      'num': 'SCR001',
      'audit': '已审核',
      'expected': 'b' * 64,
      'actions': ['reverse'],
    };
    int calls = 0;
    final api = ServerApi(
      'https://erp.example.org',
      () {},
      client: MockClient((req) async {
        calls++;
        expect(req.method, 'POST');
        expect(req.url.path, '/api/mobile/document/prod_in/SCR001/audit');
        expect(req.headers['X-JXC-Expected'], 'b' * 64);
        expect(jsonDecode(utf8.decode(req.bodyBytes)), {'status': '待审核'});
        return switch (calls) {
          1 => http.Response('{"detail":"stale"}', 409),
          2 => throw http.ClientException('lost'),
          3 => http.Response('{"ok":1,"unchanged":true}', 200),
          _ => http.Response('{"ok":1}', 200),
        };
      }),
    );
    addTearDown(api.close);
    api.user = DemoApi().user;
    Future<Data> reverse() => api.action(d, {'head': head}, 'reverse');
    await expectLater(
      reverse(),
      throwsA(isA<Problem>().having((e) => e.stale, 'stale', true)),
    );
    await expectLater(
      reverse(),
      throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
    );
    await expectLater(
      reverse(),
      throwsA(
        isA<Problem>().having((e) => e.message, 'message', contains('未重复操作')),
      ),
    );
    expect((await reverse())['ok'], 1);
    expect(calls, 4);
  });
  test('生产领料只允许正数量，盘点允许清零', () async {
    final api = DemoApi();
    final doc = docs['prod_out']!;
    final f = Draft(doc, await api.options(doc), api.user);
    f.fields.addAll({'wid': 1, 'dept': 1, 'receiver': '王师傅'});
    f.add(api.goods.first);
    expect(() => f.add(api.goods.first), throwsA(isA<Problem>()));
    expect(f.build()['dept'], '1');
    f.items.first['qty'] = '0';
    expect(f.build, throwsA(isA<Problem>()));
    final stock = Draft(docs['check']!, f.options, api.user);
    stock.fields['wid'] = 1;
    stock.add((await api.products(docs['check']!, 1, '')).first);
    expect(stock.build, throwsA(isA<Problem>()));
    stock.items.first['qty'] = '0';
    expect(stock.build()['items'][0]['qty'], 0);
    expect(
      groupProductions([
        {'num': 'a', 'qty': 2, 'price': 4},
        {'num': 'a', 'qty': 1, 'price': 5},
      ]).single['total'],
      13,
    );
  });
  test('领料、入库和退料沿用同一计划，阻止旧服务端重复扣料', () async {
    final api = DemoApi();
    for (final key in ['prod_out', 'prod_in', 'scrt']) {
      final doc = docs[key]!;
      final opts = await api.options(doc);
      final draft = Draft(doc, opts, api.user);
      final plan = opts['plans'][0]['num'];
      draft.fields.addAll({
        'wid': 1,
        'dept': 1,
        'receiver': '王师傅',
        'plan_num': plan,
      });
      draft.add(api.goods.first);
      expect(draft.build()['plan_num'], plan);
      if (key == 'prod_in') {
        expect(doc.impact, contains('只增加成品库存'));
        opts.remove('plans');
        expect(draft.build, throwsA(isA<Problem>()));
      }
    }
  });
  test('金额与跨账户转账校验', () async {
    final api = DemoApi();
    final d = docs['zhuanzhang']!;
    final f = Draft(d, await api.options(d), api.user);
    f.fields.addAll({'account': 'A', 'account_to': 'A', 'amount': '12.34'});
    expect(f.build, throwsA(isA<Problem>()));
    f.fields['account_to'] = 'B';
    expect(f.build()['amount'], 12.34);
    f.fields['amount'] = '12.345';
    expect(f.build, throwsA(isA<Problem>()));
    f.fields['amount'] = '12.3400000001';
    expect(f.build, throwsA(isA<Problem>()));
    f.fields['amount'] = '12.3400';
    expect(f.build()['amount'], 12.34);
  });
  testWidgets('示例模式浏览、领料、确认、退出', (t) async {
    size(t, 390, 844);
    await t.pumpWidget(
      const RepaintBoundary(
        key: Key('preview'),
        child: JxcApp(font: shots == '' ? null : 'Preview'),
      ),
    );
    await t.pumpAndSettle();
    await screenshot(t, 'login');
    await tap(t, '体验示例');
    await screenshot(t, 'home');
    await tap(t, '我的');
    await screenshot(t, 'demo-profile');
    await tap(t, '菜单显示');
    await screenshot(t, 'menus');
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    await tap(t, '工作台');
    expect(find.text('生产领料'), findsWidgets);
    await tap(t, '待办');
    await screenshot(t, 'tasks');
    await tap(t, '生产领料');
    expect(find.text('待审核'), findsWidgets);
    await screenshot(t, 'queue');
    await tap(t, '装配车间');
    await screenshot(t, 'detail');
    await tap(t, '确认审核');
    expect(find.textContaining('不会提交'), findsOneWidget);
    await tap(t, '返回');
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    await tap(t, '开单');
    await tap(t, '生产领料');
    for (final title in [
      '仓库',
      '原料仓',
      '领料部门',
      '装配车间',
      '领料人',
      '王师傅',
      '添加商品',
      '铝合金型材',
    ]) {
      await tap(t, title);
    }
    await tap(t, '铝合金型材');
    await screenshot(t, 'issue');
    await tap(t, '预览确认');
    expect(
      find.descendant(
        of: find.byType(AlertDialog),
        matching: find.textContaining('审核时扣减'),
      ),
      findsOneWidget,
    );
    await tap(t, '返回');
    await tap(t, '装配车间');
    await tap(t, '加工车间');
    expect(find.text('王师傅'), findsNothing);
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    await tap(t, '离开');
    await tap(t, '我的');
    await tap(t, '退出示例');
    expect(find.text('登录'), findsOneWidget);
  });
  bool selected(WidgetTester t, Finder child) => t
      .widgetList<Semantics>(
        find.ancestor(of: child, matching: find.byType(Semantics)),
      )
      .any((node) => node.properties.selected == true);

  testWidgets('同一商品分两行：点击、聚焦、删除只影响当前明细', (t) async {
    size(t, 390, 844);
    await t.pumpWidget(
      MaterialApp(
        home: Editor(DemoApi(), docs['sale']!, seed: const {'wid': 1}),
      ),
    );
    await t.pumpAndSettle();
    const product = '铝合金型材';
    for (var i = 0; i < 2; i++) {
      await tap(t, '添加商品');
      await t.tap(
        find.descendant(of: find.byType(Picker), matching: find.text(product)),
      );
      await t.pumpAndSettle();
    }
    final lines = find.text(product);
    expect(lines, findsNWidgets(2));
    await tap(t, product);
    expect(selected(t, lines.first), isTrue);
    expect(selected(t, lines.last), isFalse);
    final qty = find.byWidgetPredicate(
      (w) => w is TextField && w.decoration?.labelText == '数量',
    );
    await t.ensureVisible(qty.last);
    await t.enterText(qty.last, '4');
    await t.pumpAndSettle();
    expect(selected(t, lines.first), isFalse);
    expect(selected(t, lines.last), isTrue);
    await tap(t, product);
    expect(selected(t, lines.first), isTrue);
    expect(t.testTextInput.isVisible, isFalse);
    await t.ensureVisible(qty.last);
    await t.pumpAndSettle();
    await t.tap(qty.last);
    await t.pumpAndSettle();
    expect(selected(t, lines.last), isTrue);
    final remove = find.byTooltip('删除明细');
    await t.ensureVisible(remove.first);
    await t.pumpAndSettle();
    await t.tap(remove.first);
    await t.pumpAndSettle();
    expect(lines, findsOneWidget);
    expect(selected(t, lines), isTrue);
    expect(t.widget<TextField>(qty).controller!.text, '4');
    await t.ensureVisible(remove);
    await t.pumpAndSettle();
    await t.tap(remove);
    await t.pumpAndSettle();
    expect(lines, findsNothing);
  });
  testWidgets('单据详情与审批进度分别高亮，刷新清除，返回原单仍选中', (t) async {
    size(t, 390, 844);
    final api = DemoApi(), doc = docs['sale']!;
    await t.pumpWidget(MaterialApp(home: Records(api, doc)));
    await t.pumpAndSettle();
    await tap(t, '新远制造');
    await tap(t, '装配支架');
    final step = find.text('第 1 级 · 林晓');
    await t.ensureVisible(step);
    await t.pumpAndSettle();
    await t.tap(step);
    await t.pumpAndSettle();
    expect(selected(t, step), isTrue);
    expect(selected(t, find.text('装配支架')), isTrue);
    await t.tap(find.byTooltip('刷新'));
    await t.pumpAndSettle();
    expect(selected(t, step), isFalse);
    expect(selected(t, find.text('装配支架')), isFalse);
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    expect(selected(t, find.text('新远制造')), isTrue);
  });
  testWidgets('窄屏下所有列表、表单和单据详情可渲染', (t) async {
    size(t, 320, 640);
    final api = DemoApi();
    Future<void> page(Widget child) async {
      await t.pumpWidget(
        MaterialApp(
          key: UniqueKey(),
          locale: const Locale('zh', 'CN'),
          supportedLocales: const [Locale('zh', 'CN')],
          localizationsDelegates: GlobalMaterialLocalizations.delegates,
          theme: ThemeData(fontFamily: shots == '' ? null : 'Preview'),
          home: child,
        ),
      );
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
      expect(find.text('重新加载'), findsNothing);
    }

    await page(Home(api, () async {}));
    expect(docs.length, 32);
    for (final d in catalog) {
      await page(Records(api, d));
      final r = (await api.list(d)).first;
      await page(
        d.type == 'summary' ? Statement(api, d, partner(r)) : Detail(api, d, r),
      );
      if (!d.readOnly) await page(Editor(api, d));
    }
  });
  testWidgets('登录、最小权限、会话失效后清空页面', (t) async {
    size(t, 360, 800);
    var expired = false;
    final client = MockClient((req) async {
      expect(req.headers['X-JXC-Client'], 'mobile-web');
      if (req.url.path == '/api/login') {
        return http.Response('{"token":"mw.example"}', 200);
      }
      expect(req.headers['Authorization'], 'Bearer mw.example');
      if (expired) return http.Response('{}', 401);
      if (req.url.path == '/api/mobile/queue') return http.Response('[]', 200);
      return http.Response(
        jsonEncode({
          'username': 'onlyStock',
          'rights': {
            'stock': {'read': true, 'write': false},
          },
          'tasks': [],
        }),
        200,
      );
    });
    await t.pumpWidget(
      JxcApp(
        connect: (host, expire) => ServerApi(host, expire, client: client),
      ),
    );
    await t.pumpAndSettle();
    await t.enterText(find.byKey(const Key('server')), '10.2.1.10:8899');
    await t.enterText(find.byKey(const Key('username')), 'test');
    await t.enterText(find.byKey(const Key('password')), 'test');
    await tap(t, '登录');
    expect(find.text('生产领料'), findsNothing);
    expect(find.text('实时库存'), findsWidgets);
    expired = true;
    await tap(t, '实时库存');
    expect(find.text('登录已过期，请重新登录'), findsOneWidget);
    expect(find.text('实时库存'), findsNothing);
  });
  test('删除入口须有服务端授权且单据待审、无库存记录、无历史关联', () {
    final api = DemoApi();
    final doc = docs['prod_out']!;
    final head = <String, dynamic>{
      'audit': '待审核',
      'unposted': true,
      'expected': 'a' * 64,
    };
    expect(api.deleteImpact(doc, head), isNotEmpty);
    for (final change in [
      {'audit': '已审核'},
      {'audit': '审批中'},
      {'unposted': false},
      {'mobile_posted': true},
      {'expected': ''},
    ]) {
      expect(api.deleteImpact(doc, {...head, ...change}), isEmpty);
    }
    api.user['rights']['prod_out']['write'] = false;
    expect(api.deleteImpact(doc, head), isEmpty);
    api.user['rights']['prod_out']['write'] = true;
    api.user.remove('delete_impact');
    expect(api.deleteImpact(doc, head), isEmpty);
  });

  for (final remove in [false, true]) {
    testWidgets(remove ? '重复领料取消及确认、待审单取消删除再删除' : '直接领料保存后审核，返回列表显示最新状态', (
      t,
    ) async {
      size(t, remove ? 320 : 390, remove ? 680 : 844);
      String audit = '待审核';
      int writes = 0;
      final attempts = <String>[];
      final List<Data> list = [];
      final api = DemoApi();
      final opts = await api.options(docs['prod_out']!);
      final client = MockClient((req) async {
        http.Response ok(dynamic data) =>
            http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
        switch (req.url.path) {
          case '/api/login':
            return ok({'token': 'mw.test'});
          case '/api/mobile/workspace':
            return ok({
              ...api.user,
              'rights': {
                'prod_out': {'read': 1, 'write': 1},
                'stock': {'read': 1, 'write': false},
              },
            });
          case '/api/mobile/queue':
            return ok([]);
          case '/api/productions':
            return ok(list);
          case '/api/mobile/options/prod_out':
            return ok(opts);
          case '/api/mobile/options/prod_out/products':
            return ok(api.goods);
          case '/api/production/out_batch':
            final body = jsonDecode(utf8.decode(req.bodyBytes));
            expect(body['receiver'], '王师傅');
            expect(body['dept'], '1');
            expect(body['items'].single['qty'], 1);
            expect(body['request_id'], isNotEmpty);
            attempts.add(body['request_id']);
            if (remove && body['duplicate_confirmation'] == null) {
              return http.Response.bytes(
                utf8.encode(jsonEncode({'detail': '已存在相同领料单 SCQ000'})),
                409,
                headers: {'X-JXC-Duplicate': 'guard'},
              );
            }
            if (remove) {
              expect(body['duplicate_confirmation'], 'guard');
              expect(attempts[1], attempts[2]);
            }
            writes++;
            list.add({
              'num': 'SCQ001',
              'audit': audit,
              'unposted': true,
              'qty': 1,
              'price': 28.5,
              'dept': '装配车间',
            });
            return ok({'num': 'SCQ001'});
          case '/api/mobile/document/prod_out/SCQ001':
            if (req.method == 'DELETE') {
              expect(req.headers['Authorization'], 'Bearer mw.test');
              expect(req.headers['X-JXC-Expected'], 'd' * 64);
              list.clear();
              writes++;
              return ok({'ok': 1});
            }
            return ok({
              'head': {...list.single, 'expected': 'd' * 64},
              'items': [
                {'pname': '铝合金型材', 'qty': 1, 'price': 28.5},
              ],
            });
          case '/api/mobile/document/prod_out/SCQ001/audit':
            expect(req.headers['X-JXC-Expected'], 'd' * 64);
            audit = jsonDecode(utf8.decode(req.bodyBytes))['status'];
            list.single['audit'] = audit;
            writes++;
            return ok({'ok': 1});
          default:
            fail(req.url.path);
        }
      });
      await t.pumpWidget(
        JxcApp(
          connect: (host, expire) => ServerApi(host, expire, client: client),
        ),
      );
      await t.pumpAndSettle();
      await t.enterText(
        find.byKey(const Key('server')),
        'https://erp.example.org',
      );
      await t.enterText(find.byKey(const Key('username')), 'test');
      await t.enterText(find.byKey(const Key('password')), 'test');
      for (final title in [
        '登录',
        '生产领料',
        '新建',
        '仓库',
        '原料仓',
        '领料部门',
        '装配车间',
        '领料人',
        '王师傅',
        '添加商品',
        '铝合金型材',
        '保存单据',
        '确认保存',
      ]) {
        await tap(t, title);
      }
      if (remove) {
        expect(find.textContaining('SCQ000'), findsOneWidget);
        await tap(t, '取消');
        expect(writes, 0);
        await tap(t, '保存单据');
        await tap(t, '确认保存');
        await tap(t, '仍要新建');
        expect(writes, 1);
        await tap(t, '删除单据');
        expect(find.textContaining('不可恢复'), findsOneWidget);
        await tap(t, '取消');
        expect(writes, 1);
        await tap(t, '删除单据');
        await tap(t, '确认删除');
        expect(writes, 2);
        expect(find.text('新建'), findsOneWidget);
        expect(find.text('暂无符合条件的记录'), findsOneWidget);
        expect(find.text('删除单据'), findsNothing);
        return;
      }
      expect(find.text('待审核'), findsOneWidget);
      expect(find.text('删除单据'), findsOneWidget);
      await tap(t, '确认审核');
      await tap(t, '确认');
      expect(find.text('删除单据'), findsNothing);
      await t.pump(const Duration(seconds: 5));
      await t.pumpAndSettle();
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      expect(find.text('新建'), findsOneWidget);
      expect(find.text('已审核'), findsOneWidget);
      expect(find.text('待审核'), findsNothing);
      expect(writes, 2);
    });
  }
}
