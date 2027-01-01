import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';
import 'package:jxc_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

class _Fixture {
  _Fixture(String key) : doc = docs[key]!;

  final Doc doc;
  final posts = <Data>[];
  final conversions = <Data>[];
  final queries = <Map<String, String>>[];
  final response = Completer<http.Response>();
  int receipts = 0;
  bool write = true;
  bool read = true;
  bool stock = true;
  bool transferKeyman = true;
  String user = 'tester';
  Data? detail;
  Data? tradeReceipt;
  int detailReads = 0;
  int listReads = 0;
  final productionOptions = <String, dynamic>{
    'departments': [
      {'id': 3, 'name': '装配车间'},
    ],
    'staff': [
      {'dept_id': 3, 'name': '领用员'},
    ],
    'plans': [
      {'num': 'JH001', 'wid': 1, 'pid': 8, 'pname': '成品', 'status': '待领料'},
    ],
  };
  Future<http.Response>? options;
  Future<http.Response>? search;
  final partners = ['甲单位', '乙单位'];
  final goods = [
    {'id': 5, 'name': '型材', 'price': 12, 'unit': '件'},
    {'id': 6, 'name': '支架', 'price': 8, 'unit': '件'},
  ];

  Future<http.Response> handle(http.Request req) async {
    http.Response reply(Object data) =>
        http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
    final path = req.url.path;
    if (path == '/api/mobile/workspace') {
      return reply({
        'username': user,
        'today': '2026-12-29',
        'rights': {
          doc.key: {'read': read, 'write': write},
          if (doc.type == 'order') doc.target: {'read': true, 'write': true},
          'stock': {'read': stock},
        },
      });
    }
    if (path == '/api/mobile/options/${doc.key}') {
      if (options != null) return options!;
      return reply({
        if (doc.key == 'transfer' && transferKeyman) 'transfer_keyman': true,
        'warehouses': [
          {'id': 1, 'name': '一号仓'},
          {'id': 2, 'name': '二号仓'},
        ],
        if (doc.party.isNotEmpty)
          'partners': [
            for (final name in partners) {'name': name},
          ],
        if (doc.type == 'production') ...productionOptions,
        if (doc.key == 'scrt') 'plans': productionOptions['plans'],
      });
    }
    if (doc.type == 'production' &&
        path.startsWith('/api/${doc.detailPath}/')) {
      if (req.method == 'PUT') {
        posts.add(jsonDecode(utf8.decode(req.bodyBytes)));
        return response.future;
      }
      detailReads++;
      return reply(detail!);
    }
    if (path == '/api/production/in-receipt') {
      receipts++;
      return http.Response('{}', 404);
    }
    if (path == '/api/trade-receipt/${doc.key}') {
      receipts++;
      expect(req.method, 'GET');
      expect(req.url.queryParameters['request_id'], posts.single['request_id']);
      if (tradeReceipt == null) return http.Response('{}', 404);
      return reply({
        'request_id': posts.single['request_id'],
        'replayed': true,
        ...tradeReceipt!,
      });
    }
    if (req.method == 'GET' &&
        (doc.type == 'bill' ||
            doc.type == 'misc' ||
            doc.key == 'check' ||
            doc.key == 'transfer') &&
        path == '/api/${doc.query.split('?').first}') {
      listReads++;
      return read ? reply([]) : http.Response('{}', 403);
    }
    if (path == '/api/mobile/options/${doc.key}/products') {
      queries.add(req.url.queryParameters);
      if (search != null) return search!;
      return reply(goods);
    }
    if (req.method == 'POST' && path == '/api/${doc.path}') {
      posts.add(jsonDecode(utf8.decode(req.bodyBytes)));
      return response.future;
    }
    if (req.method == 'POST' && path.startsWith('/api/${doc.path}/')) {
      conversions.add(jsonDecode(utf8.decode(req.bodyBytes)));
      return http.Response('{}', 504);
    }
    if (path.startsWith('/api/order-receipt/')) {
      receipts++;
      return http.Response('{}', 404);
    }
    if (path == '/api/${doc.path}/receipt') {
      receipts++;
      return http.Response('{}', 404);
    }
    if (req.method == 'GET' &&
        path.startsWith('/api/${doc.path}/') &&
        detail != null) {
      return reply(detail!);
    }
    throw StateError('Unexpected request ${req.method} $path');
  }

  Future<void> open(
    WidgetTester t, {
    Data seed = const {},
    String? editNum,
  }) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(360, 740);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient(handle),
    );
    addTearDown(api.close);
    await t.pumpWidget(
      MaterialApp(
        home: Editor(api, doc, seed: {'wid': 1, ...seed}, editNum: editNum),
      ),
    );
    await t.pumpAndSettle();
  }
}

Finder field(String label) => find.byWidgetPredicate(
  (w) => w is TextField && w.decoration?.labelText == label,
);

String value(WidgetTester t, String label, {int? line}) {
  final target = field(label);
  return t
      .widget<TextField>(line == null ? target : target.at(line))
      .controller!
      .text;
}

bool selected(WidgetTester t, String product) => t
    .widgetList<Semantics>(
      find.ancestor(of: find.text(product), matching: find.byType(Semantics)),
    )
    .any((node) => node.properties.selected == true);

Future<void> tap(WidgetTester t, String text) async {
  final target = find.text(text).last;
  await t.ensureVisible(target);
  await t.pumpAndSettle();
  await t.tap(target);
  await t.pumpAndSettle();
}

Future<void> pick(WidgetTester t, String label, String name) async {
  await tap(t, label);
  await t.tap(
    find.descendant(of: find.byType(Picker), matching: find.text(name)),
  );
  await t.pumpAndSettle();
}

Future<void> enter(
  WidgetTester t,
  String label,
  String text, {
  int? line,
}) async {
  final target = line == null ? field(label) : field(label).at(line);
  await t.ensureVisible(target);
  await t.enterText(target, text);
  await t.pumpAndSettle();
}

void resume(WidgetTester t) {
  for (final state in [
    AppLifecycleState.inactive,
    AppLifecycleState.hidden,
    AppLifecycleState.paused,
    AppLifecycleState.hidden,
    AppLifecycleState.inactive,
    AppLifecycleState.resumed,
  ]) {
    t.binding.handleAppLifecycleStateChanged(state);
  }
}

void main() {
  Future<void> blocked(WidgetTester t, String reason) async {
    resume(t);
    await t.pumpAndSettle();
    expect(find.byType(Picker), findsNothing);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('型材'), findsNothing);
    expect(find.text('甲单位'), findsNothing);
    expect(find.text('保存单据'), findsNothing);
    expect(find.textContaining(reason), findsOneWidget);
  }

  for (final supported in [true, false]) {
    testWidgets('调拨不填经手人，旧服务不发送隐藏姓名，支持经手人=$supported', (t) async {
      final app = _Fixture('transfer')..transferKeyman = supported;
      await app.open(t, seed: {'wid_to': 2});
      if (supported) {
        expect(value(t, '经手人'), 'tester');
        await enter(t, '经手人', '');
      } else {
        expect(field('经手人'), findsNothing);
      }
      await pick(t, '添加商品', '型材');
      await tap(t, '保存单据');
      expect(find.textContaining('经手人：'), findsNothing);
      await tap(t, '确认保存');
      expect(app.posts.single.containsKey('keyman'), supported);
      expect(app.posts.single['keyman'] ?? '', '');
      app.response.complete(http.Response('{}', 504));
      await t.pumpAndSettle();
      expect(app.posts, hasLength(1));
    });
  }

  for (final key in ['transfer', 'check']) {
    final doc = docs[key]!, count = key == 'check';
    testWidgets('${doc.label}停仓撤权后保留原草稿，盘点保留零和原版本，断线不重复保存', (t) async {
      final app = _Fixture(key);
      app.goods.first.addAll({'available': 30, 'count_version': 'a' * 64});
      await app.open(t, seed: {'memo': '复核库存', if (!count) 'wid_to': 2});
      if (!count) await enter(t, '经手人', '二仓小林');
      await pick(t, '添加商品', '型材');
      final name = count ? '实盘数量' : '数量';
      await enter(t, name, count ? '0' : '2', line: 0);
      await tap(t, '保存单据');
      if (!count) {
        expect(find.textContaining('经手人：二仓小林'), findsOneWidget);
        app.transferKeyman = false;
        await blocked(t, '不支持调拨经手人');
        app.transferKeyman = true;
        await tap(t, '重新加载');
        expect(value(t, '经手人'), '二仓小林');
      }
      app.write = false;
      await blocked(t, '没有新建权限');
      app.write = true;
      app.options = Future.value(
        http.Response.bytes(
          utf8.encode(
            jsonEncode({
              'warehouses': [
                if (!count) {'id': 1, 'name': '一号仓'},
              ],
            }),
          ),
          200,
        ),
      );
      await blocked(t, count ? '原仓库已不可用' : '原调入仓库已不可用');
      app.options = null;
      app.stock = false;
      app.goods.first['count_version'] = 'b' * 64;
      await tap(t, '重新加载');
      expect(value(t, name, line: 0), count ? '0' : '2');
      expect(value(t, '备注'), '复核库存');
      expect(find.textContaining('库存 30'), findsNothing);
      expect(selected(t, '型材'), isTrue);
      if (!count) expect(find.text('二号仓'), findsOneWidget);
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      final body = app.posts.single;
      if (count) {
        expect(body['items'].single['count_version'], 'a' * 64);
        expect(body['items'].single['qty'], 0);
      } else {
        expect(body['wid_from'], 1);
        expect(body['wid_to'], 2);
        expect(body['keyman'], '二仓小林');
      }
      resume(t);
      resume(t);
      await t.pump();
      expect(find.text('型材'), findsNothing);
      app.response.complete(http.Response('{}', 504));
      await t.pumpAndSettle();
      resume(t);
      await t.pumpAndSettle();
      expect(find.textContaining('提交结果未确认'), findsOneWidget);
      expect(find.text('保存单据'), findsNothing);
      expect(app.receipts, 1);
      expect(app.posts, hasLength(1));
    });
  }
  for (final (key, prefix) in [
    ('misc_in', 'QTR'),
    ('misc_out', 'QTC'),
    ('scrt', 'TL'),
    ('baoyi', 'BY'),
    ('baosun', 'BS'),
  ]) {
    final doc = docs[key]!;
    final number = '${prefix}20270101001';
    Future<_Fixture> draft(WidgetTester t) async {
      final app = _Fixture(key);
      app.goods.first['available'] = 30;
      await app.open(
        t,
        seed: {
          'memo': '装配车间',
          'keyman': '经手甲',
          if (key == 'scrt') 'plan_num': 'JH001',
        },
      );
      for (var i = 0; i < 2; i++) {
        await pick(t, '添加商品', i == 0 ? '型材' : '支架');
        await enter(t, '数量', '${i + 1}', line: i);
        await enter(t, '单价', i == 0 ? '7' : '9', line: i);
        await enter(t, '行备注', '记录$i', line: i);
      }
      return app;
    }

    void intact(WidgetTester t) {
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.byType(Picker), findsNothing);
      expect(find.text('一号仓'), findsOneWidget);
      expect(value(t, doc.miscLabel), '装配车间');
      expect(value(t, '经办人'), '经手甲');
      if (key == 'scrt') expect(find.text('JH001'), findsOneWidget);
      for (var i = 0; i < 2; i++) {
        expect(value(t, '数量', line: i), '${i + 1}');
        expect(value(t, '单价', line: i), i == 0 ? '7' : '9');
        expect(value(t, '行备注', line: i), '记录$i');
      }
      expect(selected(t, '支架'), isTrue);
    }

    testWidgets('${doc.label}草稿切回撤权、停仓、换账号后恢复单头与两行明细', (t) async {
      final app = await draft(t);
      intact(t);
      await tap(t, '保存单据');
      app.write = false;
      await blocked(t, '没有新建权限');
      app.write = true;
      app.user = 'other';
      await blocked(t, '账号已变化');
      app.user = 'tester';
      await tap(t, '重新加载');
      intact(t);
      await tap(t, '添加商品');
      app.options = Future.value(
        http.Response.bytes(
          utf8.encode(
            jsonEncode({
              'warehouses': [],
              if (key == 'scrt') 'plans': app.productionOptions['plans'],
            }),
          ),
          200,
        ),
      );
      await blocked(t, '原仓库已不可用');
      app.options = null;
      app.stock = false;
      await tap(t, '重新加载');
      intact(t);
      expect(find.textContaining('库存 30'), findsNothing);
      expect(app.posts, isEmpty);
    });
    if (key == 'scrt') {
      testWidgets('生产退料计划消失、换仓或换成品时不能沿用已有草稿', (t) async {
        final app = await draft(t);
        final plans = app.productionOptions['plans'];
        final plan = rows(plans).single;
        for (final list in [
          null,
          [],
          [
            {...plan, 'wid': 2},
          ],
          [
            {...plan, 'pid': 9},
          ],
        ]) {
          await tap(t, '保存单据');
          app.productionOptions['plans'] = list;
          await blocked(t, list == null ? '开单资料不完整' : '领用计划');
          app.productionOptions['plans'] = plans;
          await tap(t, '重新加载');
          intact(t);
        }
        expect(app.posts, isEmpty);
      });
      testWidgets('生产退料不能向计划之外的仓库提交，允许改回原仓再核对', (t) async {
        final app = _Fixture(key);
        await app.open(t, seed: {'wid': 2, 'plan_num': 'JH001'});
        await pick(t, '添加商品', '型材');
        await tap(t, '保存单据');
        expect(find.byType(AlertDialog), findsNothing);
        expect(find.textContaining('领料仓库'), findsOneWidget);
        await pick(t, '仓库', '一号仓');
        await tap(t, '切换');
        await pick(t, '添加商品', '型材');
        await tap(t, '保存单据');
        expect(find.text('确认保存'), findsOneWidget);
        expect(app.posts, isEmpty);
      });
    }
    testWidgets('${doc.label}草稿保存中切回两次，断线后待核对，恢复授权仍不能重提', (t) async {
      final app = await draft(t);
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      expect(app.posts.single['reason'], '装配车间');
      if (key == 'scrt') expect(app.posts.single['plan_num'], 'JH001');
      expect(app.posts.single['items'].map((r) => r['memo']), ['记录0', '记录1']);
      resume(t);
      resume(t);
      await t.pump();
      expect(find.text('型材'), findsNothing);
      app.response.complete(http.Response('{}', 504));
      await t.pumpAndSettle();
      intact(t);
      expect(find.textContaining('提交结果未确认'), findsOneWidget);
      app.write = false;
      await blocked(t, '提交结果未确认');
      app.write = true;
      await tap(t, '重新加载');
      intact(t);
      expect(find.text('保存单据'), findsNothing);
      expect(app.receipts, 1);
      expect(app.posts, hasLength(1));
    });
    testWidgets('${doc.label}草稿只剩开单权时保存成功跳过无权限列表', (t) async {
      final app = _Fixture(key);
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient(app.handle),
      );
      addTearDown(api.close);
      await api.refresh();
      await t.pumpWidget(const MaterialApp(home: Scaffold(body: Text('工作台'))));
      push(t.element(find.text('工作台')), Records(api, doc));
      await t.pumpAndSettle();
      await tap(t, '新建');
      await pick(t, '仓库', '一号仓');
      await pick(t, '添加商品', '型材');
      app.read = false;
      resume(t);
      await t.pumpAndSettle();
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      app.response.complete(
        http.Response.bytes(
          utf8.encode(
            jsonEncode({
              'ok': 1,
              'num': number,
              'total': 12,
              'audit': doc.reviewedMisc ? '待审核' : '已审核',
            }),
          ),
          200,
        ),
      );
      await t.pumpAndSettle();
      expect(app.posts, hasLength(1));
      expect(app.receipts, 0);
      expect(app.listReads, 1);
      expect(find.text('工作台'), findsOneWidget);
      expect(find.textContaining(number), findsOneWidget);
    });
  }
  for (final key in ['sale', 'purchase']) {
    final doc = docs[key]!, sale = key == 'sale';
    final number = sale ? 'XS20270101001' : 'CG20270101001';
    final wrong = sale ? 'CG20270101001' : 'XS20270101001';
    final gross = sale ? 38.4 : 45.5;

    Future<_Fixture> draft(WidgetTester t) async {
      final app = _Fixture(key);
      app.goods.first['available'] = 33;
      await app.open(t, seed: {'partner': '甲单位', 'memo': '整单备注'});
      for (var i = 0; i < 2; i++) {
        await pick(t, '添加商品', '型材');
        await enter(t, '数量', i == 0 ? '2' : '3', line: i);
        await enter(t, '单价', i == 0 ? '10' : '8.5', line: i);
        if (sale) await enter(t, '折扣 %', i == 0 ? '90' : '80', line: i);
        await enter(t, '批号', 'B$i', line: i);
        await enter(t, '行备注', '批次备注$i', line: i);
      }
      await tap(t, '运费、杂费和优惠');
      await enter(t, '运费', '1.2');
      await enter(t, '杂费', '0.3');
      await enter(t, '优惠', '0.5');
      return app;
    }

    void intact(WidgetTester t, {bool locked = false}) {
      expect(find.byType(Picker), findsNothing);
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('甲单位'), findsOneWidget);
      expect(find.text('一号仓'), findsOneWidget);
      expect(find.text('型材'), findsNWidgets(2));
      for (var i = 0; i < 2; i++) {
        expect(value(t, '数量', line: i), i == 0 ? '2' : '3');
        expect(value(t, '单价', line: i), i == 0 ? '10' : '8.5');
        if (sale) expect(value(t, '折扣 %', line: i), i == 0 ? '90' : '80');
        expect(value(t, '批号', line: i), 'B$i');
        expect(value(t, '行备注', line: i), '批次备注$i');
        final ancestors = find.ancestor(
          of: field('批号').at(i),
          matching: find.byType(Semantics),
        );
        expect(
          t
              .widgetList<Semantics>(ancestors)
              .any((w) => w.properties.selected == true),
          i == 1,
        );
      }
      expect(value(t, '运费'), '1.2');
      expect(value(t, '杂费'), '0.3');
      expect(value(t, '优惠'), '0.5');
      expect(value(t, '备注'), '整单备注');
      expect(find.text('保存单据'), locked ? findsNothing : findsOneWidget);
      if (!locked) expect(find.text(money(gross + 1)), findsOneWidget);
    }

    testWidgets('购销草稿${doc.label}撤销新建、换账号、单位与仓库停用后恢复同品两行', (t) async {
      final app = await draft(t);
      intact(t);
      await tap(t, '保存单据');
      app.write = false;
      await blocked(t, '没有新建权限');
      app.write = true;
      app.user = 'other';
      await blocked(t, '账号已变化');
      app.user = 'tester';
      await tap(t, '重新加载');
      intact(t);
      await tap(t, doc.partyLabel);
      app.partners.remove('甲单位');
      await blocked(t, '原${doc.partyLabel}已不可用');
      app.partners.add('甲单位');
      app.options = Future.value(
        http.Response.bytes(
          utf8.encode(
            jsonEncode({
              'warehouses': [],
              'partners': [
                {'name': '甲单位'},
              ],
            }),
          ),
          200,
        ),
      );
      await blocked(t, '原仓库已不可用');
      app.options = null;
      app.stock = app.read = false;
      await tap(t, '重新加载');
      intact(t);
      expect(find.textContaining('库存 33'), findsNothing);
      expect(app.posts, isEmpty);
    });

    testWidgets('购销草稿${doc.label}切回关闭选品和切仓确认，晚到的名单不替换新草稿', (t) async {
      final app = await draft(t);
      await tap(t, '添加商品');
      final delayed = Completer<http.Response>();
      app.options = delayed.future;
      resume(t);
      await t.pump();
      expect(find.text('甲单位'), findsNothing);
      app.options = null;
      resume(t);
      await t.pumpAndSettle();
      delayed.complete(http.Response('{}', 403));
      await t.pumpAndSettle();
      intact(t);
      await pick(t, '仓库', '二号仓');
      expect(find.text('切换仓库'), findsOneWidget);
      resume(t);
      await t.pumpAndSettle();
      intact(t);
      expect(app.posts, isEmpty);
    });

    testWidgets('购销草稿${doc.label}只许新建时断线不查询不重提，恢复权限仍待核对', (t) async {
      final app = await draft(t);
      app.read = false;
      resume(t);
      await t.pumpAndSettle();
      intact(t);
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      resume(t);
      await t.pump();
      expect(find.text('型材'), findsNothing);
      app.response.complete(http.Response('{}', 504));
      await t.pumpAndSettle();
      intact(t, locked: true);
      app.write = false;
      await blocked(t, '提交结果未确认');
      app.read = app.write = true;
      await tap(t, '重新加载');
      intact(t, locked: true);
      final first = field('批号').first;
      final before = t.getTopLeft(first).dy;
      await t.drag(
        find.byType(SingleChildScrollView).first,
        const Offset(0, -260),
      );
      await t.pumpAndSettle();
      expect(t.getTopLeft(first).dy, lessThan(before));
      await t.ensureVisible(first);
      await t.pumpAndSettle();
      await t.tapAt(t.getCenter(first));
      await t.pumpAndSettle();
      expect(t.testTextInput.isVisible, isFalse);
      expect(Focus.of(t.element(first)).canRequestFocus, isFalse);
      intact(t, locked: true);
      expect(app.receipts, 0);
      expect(app.posts, hasLength(1));
    });

    testWidgets('购销草稿${doc.label}撤销查询后保存成功不返回无权访问的列表', (t) async {
      final app = _Fixture(key);
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient(app.handle),
      );
      addTearDown(api.close);
      await api.refresh();
      await t.pumpWidget(const MaterialApp(home: Scaffold(body: Text('工作台'))));
      push(t.element(find.text('工作台')), Records(api, doc));
      await t.pumpAndSettle();
      await tap(t, '新建');
      await pick(t, doc.partyLabel, '甲单位');
      await pick(t, '仓库', '一号仓');
      await pick(t, '添加商品', '型材');
      app.read = false;
      resume(t);
      await t.pumpAndSettle();
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      app.response.complete(
        http.Response(jsonEncode({'num': number, 'total': 12}), 200),
      );
      await t.pumpAndSettle();
      expect(app.posts, hasLength(1));
      expect(app.receipts, 0);
      expect(app.listReads, 1);
      expect(find.text('工作台'), findsOneWidget);
      expect(find.textContaining(number), findsOneWidget);
    });

    testWidgets('购销草稿${doc.label}切回明确未保存后可继续填写，不能沿用旧确认', (t) async {
      final app = await draft(t);
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      resume(t);
      await t.pump();
      expect(find.text('型材'), findsNothing);
      app.response.complete(http.Response('{"detail":"rejected"}', 422));
      await t.pumpAndSettle();
      intact(t);
      expect(find.text('rejected'), findsOneWidget);
      expect(app.posts, hasLength(1));
      expect(app.receipts, 0);
    });

    for (final mismatch in [true, false]) {
      testWidgets(
        '购销草稿${doc.label}在途切回${mismatch ? '错单号和含运杂费的错误回执保持只读' : '按商品小计核实原单'}',
        (t) async {
          final app = await draft(t);
          await tap(t, '保存单据');
          await tap(t, '确认保存');
          final posted = app.posts.single;
          expect(posted[doc.party], '甲单位');
          expect(posted['items'].map((r) => r['batchno']), ['B0', 'B1']);
          expect(posted['items'].map((r) => r['memo']), ['批次备注0', '批次备注1']);
          expect(posted['freight'], 1.2);
          expect(posted['misc_fee'], 0.3);
          expect(posted['discount'], 0.5);
          app.tradeReceipt = {
            'num': number,
            'total': mismatch ? gross + 1 : gross,
            'audit': '待审核',
          };
          app.detail = {
            'head': {
              'num': number,
              doc.party: '甲单位',
              'audit': '待审核',
              'total': gross,
            },
            'items': [
              for (final item in posted['items'])
                {...item as Data, 'num': number},
            ],
            'review': null,
          };
          resume(t);
          resume(t);
          app.response.complete(
            mismatch
                ? http.Response(jsonEncode({'num': wrong, 'total': gross}), 200)
                : http.Response('{}', 504),
          );
          await t.pumpAndSettle();
          expect(app.receipts, 1);
          expect(app.posts, hasLength(1));
          if (mismatch) {
            intact(t, locked: true);
            expect(find.textContaining('提交结果未确认'), findsOneWidget);
            expect(find.textContaining('已保存'), findsNothing);
          } else {
            expect(find.byType(Detail), findsOneWidget);
            expect(find.textContaining('已核实原单'), findsOneWidget);
          }
        },
      );
    }
  }

  for (final key in ['prod_out', 'prod_in']) {
    final issue = key == 'prod_out', doc = docs[key]!;
    final number = issue ? 'SCQ001' : 'SCR001';
    final seed = {'dept': 3, 'plan_num': 'JH001', if (issue) 'receiver': '领用员'};
    Future<_Fixture> draft(WidgetTester t, {bool edit = false}) async {
      final app = _Fixture(key);
      app.goods.first['available'] = 33;
      if (edit) {
        app.write = false;
        app.detail = {
          'head': {
            'num': number,
            'ptype': doc.label,
            'mdate': '2025-12-16',
            'dept': '装配车间',
            'wid': 1,
            'audit': '待审核',
            'unposted': true,
            'revision': 55,
            'expected': 'a' * 64,
            'actions': ['edit'],
            'plan_num': 'JH001',
            if (issue) 'receiver': '历史领料人',
          },
          'items': [
            {'pid': 5, 'pname': '型材', 'qty': 1, 'price': 12},
          ],
        };
      }
      await app.open(t, seed: seed, editNum: edit ? number : null);
      if (!edit) await pick(t, '添加商品', '型材');
      await enter(t, '数量', '7.25');
      if (!issue) await enter(t, '单价', '8.5');
      await enter(t, '备注', '手机草稿');
      return app;
    }

    void intact(WidgetTester t, {bool edit = false}) {
      expect(find.byType(Picker), findsNothing);
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('装配车间'), findsOneWidget);
      expect(find.text('JH001'), findsOneWidget);
      if (issue) expect(find.text(edit ? '历史领料人' : '领用员'), findsOneWidget);
      expect(value(t, '数量'), '7.25');
      expect(value(t, '单价'), issue ? '12' : '8.5');
      expect(value(t, '备注'), '手机草稿');
      expect(selected(t, '型材'), isTrue);
      expect(find.text('保存单据'), findsOneWidget);
    }

    testWidgets('${doc.label}草稿切回撤销新建、调岗、计划失效和库存撤权', (t) async {
      final app = await draft(t);
      intact(t);
      await tap(t, '保存单据');
      app.write = false;
      await blocked(t, '没有新建权限');
      app.write = true;
      await tap(t, '重新加载');
      intact(t);
      for (final field in ['departments', 'plans', if (issue) 'staff']) {
        await tap(t, field == 'staff' ? '领料人' : '添加商品');
        final old = app.productionOptions[field];
        app.productionOptions[field] = [];
        await blocked(t, '已不可用');
        app.productionOptions[field] = old;
        await tap(t, '重新加载');
        intact(t);
      }
      expect(find.textContaining('库存 33'), findsOneWidget);
      app.stock = false;
      resume(t);
      await t.pumpAndSettle();
      intact(t);
      expect(find.textContaining('库存 33'), findsNothing);
      expect(app.posts, isEmpty);
    });

    testWidgets('${doc.label}改单切回只许修改不许新建，账号变化不查原单，撤权后恢复未改草稿', (t) async {
      final app = await draft(t, edit: true);
      intact(t, edit: true);
      await tap(t, '保存单据');
      app.user = 'other';
      await blocked(t, '账号已变化');
      expect(app.detailReads, 1);
      app.user = 'tester';
      app.read = false;
      await blocked(t, '查询权限');
      expect(app.detailReads, 1);
      app.read = true;
      final head = app.detail!['head'];
      head['actions'] = [];
      await blocked(t, '不可修改');
      head['actions'] = ['edit'];
      await tap(t, '重新加载');
      intact(t, edit: true);
      expect(app.posts, isEmpty);
    });

    testWidgets('${doc.label}改单切回他端改版、审核及反审不得把新版本换进旧稿', (t) async {
      final app = await draft(t, edit: true);
      final head = app.detail!['head'];
      await tap(t, '保存单据');
      head['revision'] = 56;
      await blocked(t, '原单已变更');
      head['revision'] = 55;
      head['audit'] = '已审核';
      await blocked(t, '不可修改');
      head['audit'] = '待审核';
      head['expected'] = 'b' * 64;
      await blocked(t, '原单已变更');
      await tap(t, '重新加载');
      expect(find.text('保存单据'), findsNothing);
      expect(app.posts, isEmpty);
    });

    testWidgets('${doc.label}保存途中切回先隐藏草稿，断线重查不重发不解锁', (t) async {
      final app = await draft(t);
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      resume(t);
      await t.pump();
      expect(find.text('型材'), findsNothing);
      app.response.complete(http.Response('{}', 504));
      await t.pumpAndSettle();
      for (final allowed in [true, false, true]) {
        app.write = allowed;
        resume(t);
        await t.pumpAndSettle();
        expect(find.textContaining('提交结果未确认'), findsOneWidget);
        expect(find.text('型材'), allowed ? findsOneWidget : findsNothing);
        expect(find.text('保存单据'), findsNothing);
      }
      expect(app.posts, hasLength(1));
      expect(app.receipts, issue ? 0 : 1);
    });

    testWidgets('${doc.label}修改回复丢失，重查版本变化不认定是本次保存且不重发', (t) async {
      final app = await draft(t, edit: true);
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      final sent = app.posts.single;
      expect(sent['revision'], 55);
      expect(sent['dept'], issue ? '3' : '装配车间');
      expect(sent['plan_num'], 'JH001');
      expect(sent['items'].single['qty'], 7.25);
      if (issue) expect(sent['receiver'], '历史领料人');
      app.detail!['head']['expected'] = 'b' * 64;
      resume(t);
      await t.pump();
      expect(app.detailReads, 1);
      app.response.complete(http.Response('{}', 504));
      await t.pumpAndSettle();
      for (var i = 0; i < 2; i++) {
        expect(find.textContaining('提交结果未确认'), findsOneWidget);
        expect(find.textContaining('原单已变更'), findsOneWidget);
        expect(find.textContaining('已修改'), findsNothing);
        expect(find.text('保存单据'), findsNothing);
        expect(find.text('型材'), findsNothing);
        await tap(t, '重新加载');
      }
      expect(app.posts, hasLength(1));
    });

    if (issue) {
      testWidgets('生产领料无在职名单的部门切回可继续使用手写姓名', (t) async {
        final app = _Fixture(key);
        app.productionOptions['staff'] = [];
        await app.open(t, seed: {'dept': 3});
        await enter(t, '领料人', '手填领料人');
        resume(t);
        await t.pumpAndSettle();
        expect(value(t, '领料人'), '手填领料人');
        expect(app.posts, isEmpty);
      });

      testWidgets('生产领料收到其他类型的单号不能报成功或再保存', (t) async {
        final app = await draft(t);
        await tap(t, '保存单据');
        await tap(t, '确认保存');
        app.response.complete(http.Response('{"num":"SCR20270101001"}', 200));
        await t.pumpAndSettle();
        expect(find.textContaining('已保存'), findsNothing);
        expect(find.textContaining('提交结果未确认'), findsOneWidget);
        expect(find.text('保存单据'), findsNothing);
        expect(app.posts, hasLength(1));
        expect(app.detailReads, 0);
      });

      testWidgets('生产领料明确拒绝后复查时再切回，以最后一次权限为准', (t) async {
        final app = await draft(t);
        await tap(t, '保存单据');
        await tap(t, '确认保存');
        final delayed = Completer<http.Response>();
        app.options = delayed.future;
        resume(t);
        app.response.complete(http.Response('{"detail":"rejected"}', 422));
        await t.pump();
        await t.pump();
        expect(find.text('型材'), findsNothing);
        app.options = null;
        app.write = false;
        resume(t);
        await t.pump();
        delayed.complete(http.Response('{}', 503));
        await t.pump();
        await t.pump();
        expect(find.text('当前账号没有新建权限'), findsOneWidget);
        app.write = true;
        await tap(t, '重新加载');
        intact(t);
        expect(app.posts, hasLength(1));
      });

      for (final late in [false, true]) {
        testWidgets('生产领料切回不沿用${late ? '迟到的' : '已弹出的'}重复领料确认', (t) async {
          final app = await draft(t);
          await tap(t, '保存单据');
          await tap(t, '确认保存');
          if (late) resume(t);
          app.response.complete(
            http.Response(
              '{"detail":"duplicate"}',
              409,
              headers: {'X-JXC-Duplicate': 'guard'},
            ),
          );
          await t.pumpAndSettle();
          if (!late) {
            expect(find.text('仍要新建'), findsOneWidget);
            resume(t);
            await t.pumpAndSettle();
          }
          intact(t);
          expect(app.posts, hasLength(1));
          expect(
            app.posts.single.containsKey('duplicate_confirmation'),
            isFalse,
          );
        });
      }
    }
  }

  for (final key in ['quote', 'sale_order', 'purchase_order']) {
    final doc = docs[key]!;
    final party = doc.partyLabel;
    testWidgets('${doc.label}首次选择、重选和取消换$party保留手改价，确认后重新开单', (t) async {
      final app = _Fixture(key);
      await app.open(t);
      await enter(t, '经办人', '经办甲');
      await pick(t, '添加商品', '型材');
      await enter(t, '数量', '4');
      await enter(t, '单价', '6.25');
      await enter(t, '备注', '甲单位专用');

      void checkDraft() {
        expect(find.byType(AlertDialog), findsNothing);
        expect(find.text('甲单位'), findsOneWidget);
        expect(value(t, '数量'), '4');
        expect(value(t, '单价'), '6.25');
        expect(value(t, '备注'), '甲单位专用');
        expect(selected(t, '型材'), isTrue);
        expect(find.text(money(25)), findsOneWidget);
      }

      await pick(t, party, '甲单位');
      checkDraft();
      await pick(t, party, '甲单位');
      checkDraft();
      await pick(t, party, '乙单位');
      expect(find.text('更换$party'), findsOneWidget);
      expect(find.textContaining('清空当前明细和备注'), findsOneWidget);
      await tap(t, '取消');
      checkDraft();
      await pick(t, party, '乙单位');
      await tap(t, '确认更换');
      expect(find.text('乙单位'), findsOneWidget);
      expect(find.text('甲单位'), findsNothing);
      expect(find.text('型材'), findsNothing);
      expect(find.text('共 0 项'), findsOneWidget);
      expect(value(t, '备注'), isEmpty);
      expect(value(t, '经办人'), '经办甲');
      expect(find.text('一号仓'), findsOneWidget);
      expect(find.text('2026-12-29'), findsOneWidget);
      await pick(t, '添加商品', '支架');
      expect(selected(t, '支架'), isFalse);
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      final sent = app.posts.single;
      expect(sent, {
        'request_id': isNotEmpty,
        'mdate': '2026-12-29',
        'keyman': '经办甲',
        'wid': 1,
        key == 'quote' ? 'customer' : 'partner': '乙单位',
        'memo': '',
        'items': [
          {
            'pid': 6,
            'qty': 1,
            'price': 8,
            'discont': 100,
            'batchno': '',
            'memo': '',
          },
        ],
      });
      expect(find.text('提交中…'), findsOneWidget);
      expect(find.text('乙单位').hitTestable(), findsNothing);
      resume(t);
      await t.pumpAndSettle();
      expect(find.text('提交中…'), findsOneWidget);
      app.response.complete(http.Response('timeout', 504));
      await t.pumpAndSettle();
      resume(t);
      await t.pumpAndSettle();
      expect(find.text('提交结果未确认，请先返回查单。'), findsOneWidget);
      expect(find.text('乙单位').hitTestable(), findsNothing);
      expect(find.text('保存单据'), findsNothing);
      expect(app.posts, hasLength(1));
      expect(app.receipts, 1);
    });

    testWidgets('${doc.label}仅有备注也须确认更换$party，空草稿直接换', (t) async {
      await _Fixture(key).open(t, seed: {'partner': '甲单位'});
      await pick(t, party, '乙单位');
      expect(find.byType(AlertDialog), findsNothing);
      await enter(t, '备注', '乙单位专用');
      await pick(t, party, '甲单位');
      expect(find.text('更换$party'), findsOneWidget);
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      expect(find.text('乙单位'), findsOneWidget);
      expect(value(t, '备注'), '乙单位专用');
      await pick(t, party, '甲单位');
      await tap(t, '确认更换');
      expect(value(t, '备注'), isEmpty);
      expect(find.text('甲单位'), findsOneWidget);
    });

    testWidgets('${doc.label}切回关闭旧名单，原$party不可用时隐藏草稿，恢复后原值不变', (t) async {
      final app = _Fixture(key);
      app.goods.first['available'] = 33;
      await app.open(t, seed: {'partner': '甲单位', 'memo': '甲单位专用'});
      await pick(t, '添加商品', '型材');
      await enter(t, '单价', '6.25');
      expect(find.textContaining('库存 33'), findsOneWidget);
      await tap(t, party);
      expect(find.byType(Picker), findsOneWidget);
      app.partners.remove('甲单位');
      resume(t);
      await t.pumpAndSettle();
      expect(find.byType(Picker), findsNothing);
      expect(find.textContaining('甲单位'), findsNothing);
      expect(find.text('型材'), findsNothing);
      expect(find.text('保存单据'), findsNothing);
      expect(find.textContaining('原$party已不可用'), findsOneWidget);
      app.partners.add('甲单位');
      app.partners.remove('乙单位');
      app.stock = false;
      await tap(t, '重新加载');
      expect(value(t, '备注'), '甲单位专用');
      expect(value(t, '单价'), '6.25');
      expect(find.textContaining('库存 33'), findsNothing);
      expect(selected(t, '型材'), isTrue);
      await tap(t, party);
      expect(find.text('乙单位'), findsNothing);
      expect(app.posts, isEmpty);
    });

    testWidgets('${doc.label}保存后详情单号或明细不匹配时不可转单，重查不重发', (t) async {
      final app = _Fixture(key);
      final prefix = key == 'quote'
          ? 'BJ'
          : doc.target == 'sale'
          ? 'XSD'
          : 'CGD';
      final number = '${prefix}20261229001', other = '${prefix}20261229002';
      final convert = '转${docs[doc.target]!.label}';
      final head = {
        'num': number,
        'total': 6.25,
        'status': switch (key) {
          'quote' => '待下单',
          'sale_order' => '待出库',
          _ => '待入库',
        },
      };
      final item = {
        'num': number,
        'pid': 5,
        'qty': 1,
        'price': 6.25,
        'pname': '型材',
      };
      await app.open(t, seed: {'partner': '甲单位'});
      await pick(t, '添加商品', '型材');
      expect(value(t, '单价'), '12');
      if (doc.target == 'sale') {
        await enter(t, '单价', '0');
        await tap(t, '保存单据');
        expect(find.text('第 1 行单价须大于零'), findsOneWidget);
        expect(find.byType(AlertDialog), findsNothing);
      }
      await enter(t, '单价', '6.25');
      await tap(t, '保存单据');
      await tap(t, '确认保存');
      expect(app.posts.single['items'].single['price'], 6.25);
      app.detail = {
        'head': {...head, 'num': other},
        'items': [
          {...item, 'num': other},
        ],
      };
      app.response.complete(
        http.Response(jsonEncode({'num': number, 'total': 6.25}), 200),
      );
      await t.pumpAndSettle();
      for (final items in [
        [
          item,
          {...item, 'num': other},
        ],
        [null],
        [],
        [item],
      ]) {
        expect(find.text(convert), findsNothing);
        expect(find.text('原单明细不匹配，请重新查询'), findsOneWidget);
        expect(find.text('型材'), findsNothing);
        app.detail = {'head': head, 'items': items};
        await tap(t, '重新加载');
      }
      expect(find.text(convert), findsOneWidget);
      expect(find.text('型材'), findsOneWidget);
      await tap(t, convert);
      expect(find.byType(AlertDialog), findsOneWidget);
      app.write = false;
      resume(t);
      await t.pumpAndSettle();
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text(convert), findsNothing);
      expect(find.text('型材'), findsOneWidget);
      app.read = false;
      resume(t);
      await t.pumpAndSettle();
      expect(find.text('当前账号没有查询权限'), findsOneWidget);
      expect(find.text('型材'), findsNothing);
      app.read = app.write = true;
      await tap(t, '重新加载');
      expect(find.text(convert), findsOneWidget);
      expect(app.posts, hasLength(1));
      expect(app.receipts, 0);
      expect(app.conversions, isEmpty);
      await tap(t, convert);
      await tap(t, '确认');
      resume(t);
      await t.pumpAndSettle();
      expect(find.text('结果未确认，请返回查单，避免重复提交。'), findsOneWidget);
      expect(find.text(convert), findsNothing);
      expect(app.conversions.single['num'], number);
      expect(app.receipts, 1);
    });
  }

  testWidgets('切回账号、仓库和读取失败时不显示上次草稿，恢复后可继续编辑', (t) async {
    final app = _Fixture('sale_order');
    await app.open(t, seed: {'partner': '甲单位', 'memo': '原备注'});
    await pick(t, '添加商品', '型材');
    await pick(t, '客户', '乙单位');
    app.user = 'other';
    resume(t);
    await t.pumpAndSettle();
    expect(find.text('确认更换'), findsNothing);
    expect(find.text('甲单位'), findsNothing);
    expect(find.text('登录账号已变化，请返回后重新开单'), findsOneWidget);
    app.user = 'tester';
    for (final bad in [
      http.Response('{}', 503),
      http.Response('{}', 200),
      http.Response.bytes(
        utf8.encode(
          jsonEncode({
            'partners': [
              {'name': '甲单位'},
            ],
            'warehouses': [],
          }),
        ),
        200,
      ),
    ]) {
      app.options = Future.value(bad);
      await tap(t, '重新加载');
      expect(find.text('甲单位'), findsNothing);
      expect(find.text('型材'), findsNothing);
      expect(find.text('保存单据'), findsNothing);
    }
    expect(find.textContaining('原仓库已不可用'), findsOneWidget);
    app.options = null;
    await tap(t, '重新加载');
    expect(find.text('甲单位'), findsOneWidget);
    expect(value(t, '备注'), '原备注');
    expect(find.text('型材'), findsOneWidget);
    expect(app.posts, isEmpty);
  });

  testWidgets('切回撤销开单权会关闭保存确认，恢复前不能提交原草稿', (t) async {
    final app = _Fixture('quote');
    await app.open(t, seed: {'partner': '甲单位'});
    await pick(t, '添加商品', '型材');
    await tap(t, '保存单据');
    expect(find.text('确认保存'), findsOneWidget);
    app.write = false;
    resume(t);
    await t.pumpAndSettle();
    expect(find.text('确认保存'), findsNothing);
    expect(find.textContaining('甲单位'), findsNothing);
    expect(find.text('当前账号没有新建权限'), findsOneWidget);
    app.write = true;
    await tap(t, '重新加载');
    expect(find.text('保存单据'), findsOneWidget);
    expect(find.text('型材'), findsOneWidget);
    expect(app.posts, isEmpty);
  });

  testWidgets('先后切回只接受最新名单，旧失败不能覆盖新权限，退出后不再更新', (t) async {
    final app = _Fixture('sale_order');
    await app.open(t, seed: {'partner': '甲单位'});
    final old = Completer<http.Response>();
    app.options = old.future;
    resume(t);
    await t.pump();
    expect(find.text('甲单位'), findsNothing);
    app.options = null;
    resume(t);
    await t.pumpAndSettle();
    old.complete(http.Response('{}', 403));
    await t.pumpAndSettle();
    expect(find.text('甲单位'), findsOneWidget);
    final late = Completer<http.Response>();
    app.options = late.future;
    resume(t);
    await t.pump();
    await t.pumpWidget(const SizedBox());
    late.complete(http.Response('{}', 403));
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    expect(app.posts, isEmpty);
  });

  testWidgets('选品切回后关闭旧结果，迟到商品不可加入，原单价保留', (t) async {
    final app = _Fixture('quote');
    await app.open(t, seed: {'partner': '甲单位'});
    await pick(t, '添加商品', '型材');
    await enter(t, '单价', '6.25');
    final late = Completer<http.Response>();
    app.search = late.future;
    await t.ensureVisible(find.text('添加商品'));
    await t.pumpAndSettle();
    await t.tap(find.text('添加商品'));
    await t.pump();
    await t.pump(const Duration(milliseconds: 400));
    expect(app.queries, hasLength(2));
    resume(t);
    await t.pump(const Duration(milliseconds: 50));
    late.complete(http.Response.bytes(utf8.encode(jsonEncode(app.goods)), 200));
    await t.pumpAndSettle();
    expect(find.byType(Picker), findsNothing);
    expect(find.text('支架'), findsNothing);
    expect(value(t, '单价'), '6.25');
    expect(app.posts, isEmpty);
  });

  testWidgets('换关键字和查询失败后不显示上次的 80 项提示，重试仅查新词', (t) async {
    final app = _Fixture('quote');
    app.goods.addAll(List.generate(78, (i) => {'id': i + 10, 'name': '商品$i'}));
    await app.open(t);
    await tap(t, '添加商品');
    final limit = find.textContaining('仅显示前 80 项');
    expect(limit, findsOneWidget);
    final bad = Completer<http.Response>();
    app.search = bad.future;
    final query = find.descendant(
      of: find.byType(Picker),
      matching: find.byType(TextField),
    );
    await t.enterText(query, '新词');
    await t.pump();
    expect(limit, findsNothing);
    await t.pump(const Duration(milliseconds: 250));
    bad.complete(http.Response('{}', 503));
    await t.pumpAndSettle();
    expect(limit, findsNothing);
    app.search = null;
    app.goods.removeRange(1, app.goods.length);
    await tap(t, '重新加载');
    expect(find.text('型材'), findsOneWidget);
    expect(app.queries.map((q) => q['kw']), ['', '新词', '新词']);
  });

  testWidgets('窄屏带键盘时选品错误可以滚动重试，迟到的旧查询不能覆盖新结果', (t) async {
    final app = _Fixture('purchase_order');
    await app.open(t);
    t.view.physicalSize = const Size(320, 568);
    await t.pumpAndSettle();
    await tap(t, '添加商品');
    final query = find.descendant(
      of: find.byType(Picker),
      matching: find.byType(TextField),
    );
    final old = Completer<http.Response>();
    app.search = old.future;
    await t.enterText(query, '旧');
    await t.pump(const Duration(milliseconds: 250));
    app.search = null;
    await t.enterText(query, '新');
    await t.pump(const Duration(milliseconds: 250));
    await t.pumpAndSettle();
    old.complete(http.Response('{}', 503));
    await t.pumpAndSettle();
    expect(find.text('支架'), findsOneWidget);
    expect(find.text('重新加载'), findsNothing);
    addTearDown(t.view.resetViewInsets);
    t.view.viewInsets = const FakeViewPadding(bottom: 300);
    app.search = Future.value(http.Response('{}', 503));
    await t.enterText(query, '重试');
    await t.pump(const Duration(milliseconds: 250));
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    app.search = null;
    await tap(t, '重新加载');
    expect(app.queries.last['kw'], '重试');
    expect(find.text('支架'), findsOneWidget);
  });

  testWidgets('换仓只清空明细，保留单位与备注，重新选品只按新仓查询', (t) async {
    final app = _Fixture('sale_order');
    await app.open(t, seed: {'partner': '甲单位', 'memo': '保留'});
    await pick(t, '添加商品', '型材');
    await pick(t, '仓库', '二号仓');
    await tap(t, '取消');
    expect(find.text('型材'), findsOneWidget);
    await pick(t, '仓库', '二号仓');
    await tap(t, '切换');
    expect(find.text('型材'), findsNothing);
    expect(find.text('甲单位'), findsOneWidget);
    expect(value(t, '备注'), '保留');
    await pick(t, '添加商品', '支架');
    expect(app.queries.map((q) => q['wid']), ['1', '2']);
  });

  testWidgets('普通销售出库切换客户沿用原规则', (t) async {
    await _Fixture('sale').open(t, seed: {'partner': '甲单位', 'memo': '保留'});
    await pick(t, '添加商品', '型材');
    await pick(t, '客户', '乙单位');
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('乙单位'), findsOneWidget);
    expect(find.text('型材'), findsOneWidget);
    expect(value(t, '备注'), '保留');
  });
}
