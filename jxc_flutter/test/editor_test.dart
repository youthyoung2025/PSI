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
  String user = 'tester';
  Data? detail;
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
        'warehouses': [
          {'id': 1, 'name': '一号仓'},
          {'id': 2, 'name': '二号仓'},
        ],
        'partners': [
          for (final name in partners) {'name': name},
        ],
      });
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

  Future<void> open(WidgetTester t, {Data seed = const {}}) async {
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
      MaterialApp(home: Editor(api, doc, seed: {'wid': 1, ...seed})),
    );
    await t.pumpAndSettle();
  }
}

Finder field(String label) => find.byWidgetPredicate(
  (w) => w is TextField && w.decoration?.labelText == label,
);

String value(WidgetTester t, String label) =>
    t.widget<TextField>(field(label)).controller!.text;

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

Future<void> enter(WidgetTester t, String label, String text) async {
  await t.ensureVisible(field(label));
  await t.enterText(field(label), text);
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
