import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';
import 'package:jxc_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

class _Orders extends Api {
  _Orders(String key) : doc = docs[key]! {
    user = workspace;
  }

  final Doc doc;
  String username = 'operator';
  bool read = true, write = true, visible = true, converted = false;
  int lists = 0, details = 0, conversions = 0;
  Future<Rows>? delayed;
  Future<Data>? permission;
  String get waiting => switch (doc.key) {
    'quote' => '待下单',
    'sale_order' => '待出库',
    _ => '待入库',
  };
  String get done => waiting.replaceFirst('待', '已');
  String get number => switch (doc.key) {
    'quote' => 'BJ20261229001',
    'sale_order' => 'XSD20261229001',
    _ => 'CGD20261229001',
  };
  Data get workspace => {
    'username': username,
    'today': '2026-12-29',
    'rights': {
      doc.key: {'read': read, 'write': write},
      doc.target: {'read': false, 'write': true},
    },
  };
  Data get head => {
    'num': number,
    doc.party: '试用单位',
    'status': converted ? done : waiting,
    'total': 25,
    'mdate': '2026-12-29',
  };
  @override
  String get origin => 'https://example.org';

  @override
  Future<dynamic> get(
    String path, [
    Map<String, String> query = const {},
  ]) async {
    if (path == 'mobile/workspace') return permission ?? workspace;
    if (path == doc.query) {
      lists++;
      return delayed ?? <Data>[if (visible) head];
    }
    if (path == '${doc.path}/$number') {
      details++;
      return {
        'head': head,
        'items': <Data>[
          {'num': number, 'pname': '型材', 'qty': 4, 'price': 6.25},
        ],
      };
    }
    throw StateError(path);
  }

  @override
  Future<Data> post(String path, Data body, {String? expected}) async {
    expect(path, '${doc.path}/${doc.key == 'quote' ? 'tosale' : 'tobill'}');
    expect(body['num'], number);
    conversions++;
    converted = true;
    return {
      'billnum': doc.target == 'sale' ? 'XS20261229001' : 'CG20261229001',
      'total': 25,
    };
  }

  Future<void> open(WidgetTester t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(320, 640);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    await t.pumpWidget(MaterialApp(home: Records(this, doc)));
    await t.pumpAndSettle();
  }
}

Future<void> tap(WidgetTester t, Finder f) async {
  await t.ensureVisible(f);
  await t.pumpAndSettle();
  await t.tap(f);
  await t.pumpAndSettle();
}

Future<void> resume(WidgetTester t) async {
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
  await t.pump();
}

void main() {
  for (final key in ['quote', 'sale_order', 'purchase_order']) {
    final label = docs[key]!.label;
    testWidgets('$label切回复核查询和新建权限，恢复后保留搜索及已应用状态', (t) async {
      final api = _Orders(key);
      await api.open(t);
      expect(find.text('新建'), findsOneWidget);
      await t.enterText(find.byType(TextField), api.number);
      await tap(t, find.byTooltip('筛选'));
      await tap(t, find.widgetWithText(ChoiceChip, api.waiting));
      await tap(t, find.text('确定'));
      await tap(t, find.byTooltip('筛选'));
      await tap(t, find.widgetWithText(ChoiceChip, '全部'));
      api.write = false;
      await resume(t);
      await t.pumpAndSettle();
      expect(find.text('确定'), findsNothing);
      expect(find.text('新建'), findsNothing);
      expect(find.text('试用单位'), findsOneWidget);
      expect(find.text('清除筛选'), findsOneWidget);
      api.read = false;
      api.write = true;
      final reads = api.lists;
      await resume(t);
      await t.pumpAndSettle();
      expect(find.text('当前账号没有查询权限'), findsOneWidget);
      expect(find.text('新建'), findsNothing);
      expect(find.text('试用单位'), findsNothing);
      expect(find.byTooltip('筛选'), findsNothing);
      expect(api.lists, reads);
      api.read = true;
      api.visible = false;
      await tap(t, find.text('重新加载'));
      expect(find.text('新建'), findsOneWidget);
      expect(find.text('暂无符合条件的记录'), findsOneWidget);
      expect(find.text(api.number), findsOneWidget);
      api.visible = true;
      api.converted = true;
      await resume(t);
      await t.pumpAndSettle();
      expect(find.text('暂无符合条件的记录'), findsOneWidget);
      await tap(t, find.text('清除筛选'));
      expect(find.text(api.done), findsOneWidget);
      expect(find.text(api.number), findsOneWidget);
      expect(api.conversions, 0);
    });

    testWidgets('$label详情切回不刷新下层列表，转单后返回更新状态并保留选中行', (t) async {
      final api = _Orders(key);
      await api.open(t);
      await tap(t, find.text('试用单位'));
      await resume(t);
      await t.pumpAndSettle();
      expect(api.lists, 1);
      expect(api.details, 2);
      await tap(t, find.text('转${docs[api.doc.target]!.label}'));
      await tap(t, find.text('确认'));
      expect(find.text(api.done), findsOneWidget);
      api.write = false;
      await t.pageBack();
      await t.pumpAndSettle();
      expect(api.lists, 2);
      expect(api.conversions, 1);
      expect(find.text('新建'), findsNothing);
      expect(find.text(api.done), findsOneWidget);
      final ancestors = find.ancestor(
        of: find.text('试用单位'),
        matching: find.byType(Semantics),
      );
      expect(
        t
            .widgetList<Semantics>(ancestors)
            .any((s) => s.properties.selected == true),
        isTrue,
      );
    });
  }

  testWidgets('转单确认时账号变化，不用新账号查询原订单，恢复后只读原单', (t) async {
    final api = _Orders('sale_order');
    await api.open(t);
    await tap(t, find.text('试用单位'));
    await tap(t, find.text('转销售出库'));
    expect(api.details, 1);
    api.username = 'other';
    await resume(t);
    await t.pumpAndSettle();
    expect(api.details, 1);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.textContaining('账号已变化'), findsOneWidget);
    expect(find.text('转销售出库'), findsNothing);
    expect(find.text('型材'), findsNothing);
    api.username = 'operator';
    await tap(t, find.text('重新加载'));
    expect(find.text('转销售出库'), findsOneWidget);
    expect(api.details, 2);
    expect(api.conversions, 0);
  });

  testWidgets('旧列表迟到、账号变化或重读失败时均不显示上一份数据', (t) async {
    final api = _Orders('sale_order');
    await api.open(t);
    final previous = Completer<Rows>();
    api.delayed = previous.future;
    await resume(t);
    expect(api.lists, 2);
    expect(find.text('新建'), findsNothing);
    expect(find.text('试用单位'), findsNothing);
    api.delayed = null;
    api.username = 'other';
    await resume(t);
    await t.pumpAndSettle();
    previous.complete([api.head]);
    await t.pumpAndSettle();
    expect(find.textContaining('账号已变化'), findsOneWidget);
    expect(find.text('试用单位'), findsNothing);
    expect(api.lists, 2);
    api.username = 'operator';
    final failure = Completer<Data>();
    api.permission = failure.future;
    await resume(t);
    failure.completeError(const Problem('网络中断'));
    await t.pumpAndSettle();
    expect(find.text('网络中断'), findsOneWidget);
    expect(find.text('新建'), findsNothing);
    api.permission = null;
    await tap(t, find.text('重新加载'));
    expect(find.text('新建'), findsOneWidget);
    expect(find.text('试用单位'), findsOneWidget);
    expect(api.conversions, 0);
  });
}
