import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';
import 'package:jxc_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

class _Production extends Api {
  _Production(String key) : doc = docs[key]! {
    user = workspace;
  }

  final Doc doc;
  final queries = <Map<String, String>>[];
  int details = 0, writes = 0, quantity = 1;
  bool read = true, create = true, audit = true, posted = false;
  bool visible = true, own = false;
  String username = 'reviewer';
  Future<Rows>? delayed;
  Data? response;
  Completer<Data>? sending;
  String get number => '${doc.key == 'prod_in' ? 'SCR' : 'SCQ'}20251216001';
  Data get workspace => {
    'username': username,
    'production_views': true,
    'production': {
      doc.key: {'audit': audit},
    },
    'rights': {
      doc.key: {'read': read, 'write': create},
    },
    'delete_impact': {doc.key: '删除未过账单据。'},
  };
  Data get head => {
    'num': number,
    'ptype': doc.label,
    'operator': own ? username : 'maker',
    'dept': '装配车间',
    'mdate': '2025-12-16',
    'plan_num': '',
    'audit': posted ? '已审核' : '待审核',
    'unposted': !posted,
    'actions': [
      if (posted) 'reverse',
      if (!posted && audit && !own) ...['audit', 'delete'],
    ],
    if (posted || (audit && !own))
      'expected':
          (posted
              ? 'c'
              : quantity == 1
              ? 'a'
              : 'b') *
          64,
  };

  @override
  String get origin => 'https://example.org';

  @override
  Future<dynamic> get(
    String path, [
    Map<String, String> query = const {},
  ]) async {
    if (path == 'mobile/workspace') return workspace;
    if (path == doc.query) {
      queries.add(query);
      return delayed ?? <Data>[if (visible) head];
    }
    if (path == '${doc.detailPath}/$number') {
      details++;
      if (!visible) throw const Problem('生产单不存在或无权查看');
      if (response != null) return response;
      return {
        'head': head,
        'items': <Data>[
          {'pname': '型材', 'qty': quantity, 'price': 10, 'unit': '米'},
        ],
      };
    }
    throw StateError(path);
  }

  @override
  Future<Data> post(String path, Data body, {String? expected}) async {
    writes++;
    expect(path, '${doc.detailPath}/$number/audit');
    expect(expected, head['expected']);
    expect(body['status'], '已审核');
    posted = true;
    return sending!.future;
  }

  Future<void> open(
    WidgetTester t, {
    bool mine = false,
    bool pending = false,
  }) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(320, 740);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    await t.pumpWidget(
      MaterialApp(
        home: Records(this, doc, mine: mine, pending: pending),
      ),
    );
    await t.pumpAndSettle();
  }
}

Future<void> _tap(WidgetTester t, String text) async {
  final target = find.text(text);
  await t.ensureVisible(target);
  await t.pumpAndSettle();
  await t.tap(target);
  await t.pumpAndSettle();
}

Future<void> _resume(WidgetTester t) async {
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
  for (final key in ['prod_out', 'prod_in']) {
    final label = docs[key]!.label;
    test('$label生产单类型或行单号错配时拒绝详情，兼容不带行单号的原单', () async {
      final api = _Production(key);
      final original = await api.detail(api.doc, api.head);
      final Data item = original['items'][0];
      final wrong = {...api.head, 'ptype': key == 'prod_in' ? '生产领料' : '生产入库'};
      for (final change in <Data>[
        {'head': wrong},
        {
          'items': [
            item,
            {...item, 'num': '${api.number}0'},
          ],
        },
        {
          'items': [null],
        },
      ]) {
        api.response = {...original, ...change};
        await expectLater(
          api.detail(api.doc, api.head),
          throwsA(
            isA<Problem>().having((e) => e.message, 'message', contains('不匹配')),
          ),
        );
      }
      expect(api.canAct(api.doc, wrong, 'audit'), isFalse);
      expect(api.deleteImpact(api.doc, wrong), isEmpty);
      api.response = {...original, 'head': api.head..remove('ptype')};
      expect((await api.detail(api.doc, api.head))['items'], original['items']);
      expect(api.writes, 0);
    });

    testWidgets('$label切回收起旧审核、删除和反审确认，按最新数量和授权显示', (t) async {
      final api = _Production(key)..create = false;
      api.user = api.workspace;
      await api.open(t);
      expect(find.text('新建'), findsNothing);
      await _tap(t, '装配车间');
      await _tap(t, '确认审核');
      expect(find.byType(AlertDialog), findsOneWidget);
      api.quantity = 3;
      await _resume(t);
      await t.pumpAndSettle();
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('3 米'), findsOneWidget);
      await _tap(t, '删除单据');
      api.posted = true;
      await _resume(t);
      await t.pumpAndSettle();
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('确认审核'), findsNothing);
      await _tap(t, '反审核');
      api.posted = false;
      api.audit = false;
      await _resume(t);
      await t.pumpAndSettle();
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('待审核'), findsOneWidget);
      expect(find.text('确认审核'), findsNothing);
      expect(find.text('删除单据'), findsNothing);
      expect(find.textContaining('升级服务器'), findsNothing);
      api.visible = false;
      await _resume(t);
      await t.pumpAndSettle();
      expect(find.textContaining('无权查看'), findsOneWidget);
      expect(find.text('型材'), findsNothing);
      expect(api.queries.length, 1);
      expect(api.details, 5);
      expect(api.writes, 0);
    });

    testWidgets('$label输入长单号期间旧查询不打断输入也不覆盖新结果', (t) async {
      final api = _Production(key);
      await api.open(t);
      final old = Completer<Rows>();
      api.delayed = old.future;
      final field = find.byType(TextField);
      await t.enterText(field, api.number);
      await t.pump();
      expect(field, findsOneWidget);
      expect(t.testTextInput.isVisible, isTrue);
      expect(find.text('新建'), findsNothing);
      api.delayed = null;
      await t.enterText(field, '${api.number}0');
      await t.pumpAndSettle();
      old.complete([api.head]);
      await t.pumpAndSettle();
      expect(find.text('装配车间'), findsNothing);
      expect(api.queries.last, {'num': '${api.number}0'});
      expect(find.text('暂无符合条件的记录'), findsOneWidget);
    });

    testWidgets('$label完整单号跨月检索不丢失，失权不显示旧记录或新建', (t) async {
      final api = _Production(key);
      await api.open(t);
      await t.enterText(find.byType(TextField), api.number.toLowerCase());
      await t.pumpAndSettle();
      await t.tap(find.byTooltip('筛选'));
      await t.pumpAndSettle();
      api.create = false;
      await _resume(t);
      await t.pumpAndSettle();
      expect(find.text('确定'), findsNothing);
      expect(find.text('新建'), findsNothing);
      expect(find.text('装配车间'), findsOneWidget);
      expect(api.queries.last, {'num': api.number});
      expect(find.text(api.number.toLowerCase()), findsOneWidget);
      final old = Completer<Rows>();
      api.delayed = old.future;
      await _resume(t);
      expect(find.text('装配车间'), findsNothing);
      final n = api.queries.length;
      api.read = false;
      api.create = true;
      await _resume(t);
      old.complete([api.head]);
      await t.pumpAndSettle();
      expect(find.text('当前账号没有查询权限'), findsOneWidget);
      expect(find.text('新建'), findsNothing);
      expect(find.text('装配车间'), findsNothing);
      expect(api.queries.length, n);
      api.delayed = null;
      api.read = true;
      await _tap(t, '重新加载');
      expect(find.text('新建'), findsOneWidget);
      expect(api.queries.last, {'num': api.number});
    });

    for (final mine in [true, false]) {
      testWidgets('$label${mine ? '本人待审' : '待我审核'}切回移除已审单，反审后恢复', (t) async {
        final api = _Production(key)..own = mine;
        await api.open(t, mine: mine, pending: !mine);
        expect(find.text('装配车间'), findsOneWidget);
        api.posted = true;
        await _resume(t);
        await t.pumpAndSettle();
        expect(find.text('暂无符合条件的记录'), findsOneWidget);
        api.posted = false;
        await _resume(t);
        await t.pumpAndSettle();
        expect(find.text('装配车间'), findsOneWidget);
        expect(find.text('新建'), findsNothing);
        expect(api.queries.length, 3);
        for (final q in api.queries) {
          expect(q, {mine ? 'mine' : 'pending': '1'});
        }
        api.audit = false;
        await _resume(t);
        await t.pumpAndSettle();
        expect(find.text('装配车间'), mine ? findsOneWidget : findsNothing);
      });
    }

    testWidgets('$label切回不重发在途审核，结果未知只读核对，账号变化不读原单', (t) async {
      final api = _Production(key)..sending = Completer<Data>();
      await api.open(t);
      await _tap(t, '装配车间');
      await _tap(t, '确认审核');
      await _tap(t, '确认');
      await _resume(t);
      await t.pumpAndSettle();
      expect(api.details, 1);
      expect(api.writes, 1);
      api.sending!.completeError(const Problem('回复丢失', uncertain: true));
      await t.pumpAndSettle();
      expect(find.textContaining('结果未确认'), findsOneWidget);
      expect(find.text('已审核'), findsOneWidget);
      await _resume(t);
      await t.pumpAndSettle();
      expect(find.textContaining('结果未确认'), findsOneWidget);
      expect(find.text('反审核'), findsNothing);
      final reads = api.details;
      api.username = 'other';
      await _resume(t);
      await t.pumpAndSettle();
      expect(api.details, reads);
      expect(find.textContaining('账号已变化'), findsOneWidget);
      expect(find.text('型材'), findsNothing);
      expect(api.writes, 1);
    });
  }
}
