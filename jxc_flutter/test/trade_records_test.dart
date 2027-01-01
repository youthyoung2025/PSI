import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';
import 'package:jxc_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

class _Trade {
  _Trade(this.key);
  final String key;
  Doc get doc => docs[key]!;
  String get number => '${key == 'sale' ? 'XS' : 'CG'}20261208001';
  String get type => key == 'sale' ? '销售单' : '采购单';
  bool read = true, write = true, visible = true, assigned = false;
  bool twoLevels = false;
  String username = 'maker', state = '待审核';
  int level = 1, stepId = 21, lists = 0, details = 0;
  Data? replacement;
  Future<http.Response>? delayed, sending;
  final writes = <http.Request>[];
  late final api = ServerApi(
    'https://example.org',
    () {},
    client: MockClient(handle),
  );
  Data get head => {
    'num': number,
    'audit': state,
    doc.party: '原单位',
    'operator': 'maker',
    'mdate': '2026-12-08',
    'total': 24,
  };
  Data get step => {
    'id': stepId,
    'level': level,
    'btype': type,
    'billnum': number,
    'status': '待审批',
  };
  Data get workspace => {
    'username': username,
    'rights': {
      key: {'read': read, 'write': write},
      doc.invoice: {'read': true, 'write': true},
    },
    'tasks': [
      if (assigned && state == '审批中') {...step, 'key': key, 'num': number},
    ],
    'delete_impact': {key: '回冲库存和往来。'},
  };
  Data get detail => {
    'head': head,
    'items': [
      {'num': number, 'pid': 1, 'pname': '型材', 'qty': 2, 'price': 12},
    ],
    'steps': [
      if (state == '审批中') step,
      if (state == '审批中' && twoLevels && level == 1)
        {...step, 'id': stepId + 1, 'level': 2, 'status': '未开始'},
    ],
    'logs': [],
    'review': write
        ? {
            'action': {
              '待审核': 'audit',
              '审批中': 'recall',
              '已审核': 'reverse',
            }[state],
            'status': state == '待审核' ? '已审核' : '待审核',
            'expected': 'a' * 64,
          }
        : null,
    if (write && state == '待审核') 'changes': {'delete': 'd' * 64},
    ...?replacement,
  };

  http.Response reply(dynamic value, [int code = 200]) =>
      http.Response.bytes(utf8.encode(jsonEncode(value)), code);

  Future<http.Response> handle(http.Request req) async {
    final path = req.url.path;
    if (req.method != 'GET') {
      writes.add(req);
      return sending ?? reply({}, 504);
    }
    if (path == '/api/mobile/workspace') return reply(workspace);
    if (path == '/api/$key') {
      lists++;
      return delayed ?? reply([if (visible) head]);
    }
    if (path == '/api/$key/$number') {
      details++;
      if (!visible) return reply({'detail': '单据不存在'}, 404);
      return delayed ?? reply(detail);
    }
    throw StateError(path);
  }

  Future<void> open(WidgetTester t, {bool list = false}) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(320, 740);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    addTearDown(api.close);
    await api.refresh();
    await t.pumpWidget(
      MaterialApp(home: list ? Records(api, doc) : Detail(api, doc, head)),
    );
    await t.pumpAndSettle();
  }
}

Future<void> tap(WidgetTester t, String label) async {
  final target = find.text(label).last;
  await t.ensureVisible(target);
  await t.pumpAndSettle();
  await t.tap(target);
  await t.pumpAndSettle();
}

Future<void> resume(WidgetTester t, {bool settle = true}) async {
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
  if (settle) await t.pumpAndSettle();
}

void main() {
  for (final key in ['sale', 'purchase']) {
    final label = docs[key]!.label;
    testWidgets('$label列表撤权隐藏、保留搜索，关闭旧筛选并忽略迟到的旧名单', (t) async {
      final a = _Trade(key);
      await a.open(t, list: true);
      await t.enterText(find.byType(TextField), a.number.toLowerCase());
      await t.tap(find.byTooltip('筛选'));
      await t.pumpAndSettle();
      expect(find.text('确定'), findsOneWidget);
      a.read = false;
      await resume(t);
      expect(find.text('确定'), findsNothing);
      expect(find.text('原单位'), findsNothing);
      expect(find.text('新建'), findsNothing);
      expect(find.textContaining('没有查询权限'), findsOneWidget);
      expect(a.lists, 1);
      a.read = true;
      a.username = 'other';
      await resume(t);
      expect(find.textContaining('账号已变化'), findsOneWidget);
      a.username = 'maker';
      await tap(t, '重新加载');
      expect(find.text(a.number.toLowerCase()), findsOneWidget);
      expect(find.text('原单位'), findsOneWidget);
      final late = Completer<http.Response>();
      a.delayed = late.future;
      await resume(t, settle: false);
      expect(find.text('原单位'), findsNothing);
      a.delayed = null;
      a.visible = false;
      await resume(t);
      late.complete(a.reply([a.head]));
      await t.pumpAndSettle();
      expect(find.text('原单位'), findsNothing);
      expect(find.text('共 0 条'), findsOneWidget);
      expect(a.writes, isEmpty);
    });
    testWidgets('$label他端审核、反审、改派、撤权关闭旧确认，不误发撤回或删除', (t) async {
      final a = _Trade(key);
      await a.open(t);
      await tap(t, '删除单据');
      a.state = '审批中';
      await resume(t);
      expect(find.byType(AlertDialog), findsNothing);
      await tap(t, '撤回审批');
      a.state = '已审核';
      await resume(t);
      expect(find.text('已审核'), findsOneWidget);
      expect(find.text('撤回审批'), findsNothing);
      expect(find.text('反审核'), findsNothing);
      a.state = '待审核';
      await resume(t);
      await tap(t, '提交审核');
      a.write = false;
      await resume(t);
      expect(find.text('提交审核'), findsNothing);
      expect(find.text('删除单据'), findsNothing);
      expect(find.text('原单位'), findsOneWidget);
      a.visible = false;
      await resume(t);
      expect(find.text('原单位'), findsNothing);
      expect(find.text('单据不存在'), findsOneWidget);
      a.visible = true;
      a.username = 'other';
      final before = a.details;
      await resume(t);
      expect(find.textContaining('账号已变化'), findsOneWidget);
      a.username = 'maker';
      a.read = false;
      await resume(t);
      expect(find.textContaining('没有查询权限'), findsOneWidget);
      expect(a.details, before);
      expect(a.writes, isEmpty);
    });
    testWidgets('$label同一审批级别重开必须重新确认，只许查询的指定审批人仅通过新步骤', (t) async {
      final a = _Trade(key)
        ..state = '审批中'
        ..twoLevels = true
        ..assigned = true
        ..write = false;
      await a.open(t);
      expect(find.text('撤回审批'), findsNothing);
      await tap(t, '第 1 级审批通过');
      a.stepId = 33;
      await resume(t);
      expect(find.byType(AlertDialog), findsNothing);
      expect(a.writes, isEmpty);
      await tap(t, '第 1 级审批通过');
      a.level = 2;
      a.stepId = 34;
      a.assigned = false;
      a.sending = Future.value(a.reply({'ok': 1, 'remain': 1, 'audit': null}));
      await tap(t, '确认');
      expect(a.writes.single.url.path, '/api/approve/${a.number}');
      expect(jsonDecode(utf8.decode(a.writes.single.bodyBytes)), {
        'id': 33,
        'btype': a.type,
        'level': 1,
      });
      expect(find.textContaining('已通过，等待下一步审批'), findsOneWidget);
      expect(find.text('第 2 级审批通过'), findsNothing);
      expect(find.text('第 1 级审批通过'), findsNothing);
    });
    for (final action in ['提交审核', '撤回审批', '删除单据', '第 1 级审批通过']) {
      testWidgets('$label$action在途切回只等一次，断线、刷新、恢复权限后仍只读', (t) async {
        final a = _Trade(key);
        final approve = action.contains('审批通过'), deleted = action == '删除单据';
        if (approve || action == '撤回审批') a.state = '审批中';
        a.assigned = approve;
        final barrier = Completer<http.Response>();
        a.sending = barrier.future;
        await a.open(t);
        await tap(t, action);
        await tap(t, deleted ? '确认删除' : '确认');
        expect(a.writes, hasLength(1));
        await resume(t, settle: false);
        await resume(t, settle: false);
        expect(find.text('原单位'), findsNothing);
        expect(a.details, 1);
        a.state = action == '撤回审批' ? '待审核' : '已审核';
        a.visible = !deleted;
        barrier.complete(a.reply({}, 504));
        await t.pumpAndSettle();
        void locked() {
          expect(find.text('结果未确认，请返回查单，避免重复提交。'), findsOneWidget);
          for (final button in ['提交审核', '删除单据', '撤回审批', '第 1 级审批通过']) {
            expect(find.text(button), findsNothing);
          }
          if (find.text('登记发票').evaluate().isNotEmpty) {
            final invoice = find.ancestor(
              of: find.text('登记发票'),
              matching: find.bySubtype<TextButton>(),
            );
            expect(t.widget<TextButton>(invoice).onPressed, isNull);
          }
          expect(a.writes, hasLength(1));
        }

        locked();
        expect(a.details, 2);
        expect(find.text(deleted ? '单据不存在' : a.state), findsOneWidget);
        a.read = false;
        await resume(t);
        locked();
        expect(find.textContaining('没有查询权限'), findsOneWidget);
        a.read = a.visible = true;
        a.state = '待审核';
        await tap(t, '重新加载');
        locked();
        await t.tap(find.byTooltip('刷新'));
        await t.pumpAndSettle();
        locked();
        expect(find.text('原单位'), findsOneWidget);
      });
    }
    testWidgets('$label同页旧查询迟到、错明细、错步骤和错历史均不显示业务按钮', (t) async {
      final a = _Trade(key);
      await a.open(t);
      final late = Completer<http.Response>();
      a.delayed = late.future;
      final old = a.reply(a.detail);
      await resume(t, settle: false);
      expect(find.text('原单位'), findsNothing);
      a.delayed = null;
      a.state = '已审核';
      await resume(t);
      late.complete(old);
      await t.pumpAndSettle();
      expect(find.text('已审核'), findsOneWidget);
      a.state = '待审核';
      for (final bad in <Data>[
        {'items': []},
        {
          'items': [
            {'num': 'other'},
          ],
        },
        {
          'steps': [
            {...a.step, 'billnum': 'other'},
          ],
        },
        {
          'logs': [
            {'billnum': a.number, 'btype': 'other'},
          ],
        },
      ]) {
        a.replacement = bad;
        await resume(t);
        expect(find.textContaining('不匹配'), findsOneWidget);
        expect(find.text('原单位'), findsNothing);
        expect(find.text('提交审核'), findsNothing);
      }
      expect(a.writes, isEmpty);
    });
    test('$label分级审批拒绝错误步骤和不完整的通过结果', () async {
      final a = _Trade(key)
        ..state = '审批中'
        ..assigned = true
        ..write = false;
      addTearDown(a.api.close);
      await a.api.refresh();
      final detail = await a.api.detail(a.doc, a.head);
      expect(detail['step'], isNotNull);
      for (final bad in <Data>[
        {},
        {'ok': 1},
        {'ok': 0, 'remain': 0, 'audit': '已审核'},
        {'ok': 1, 'remain': 0, 'audit': null},
        {'ok': 1, 'remain': 1, 'audit': '已审核'},
        {'ok': 1, 'remain': -1, 'audit': null},
        {'ok': 1, 'remain': '0', 'audit': '已审核'},
        {'ok': 1, 'remain': 1, 'audit': null},
      ]) {
        a.sending = Future.value(a.reply(bad));
        await expectLater(
          a.api.action(a.doc, detail, 'approve'),
          throwsA(isA<Problem>().having((p) => p.uncertain, 'uncertain', true)),
        );
      }
      a.sending = Future.value(a.reply({'ok': 1, 'remain': 0, 'audit': '已审核'}));
      expect((await a.api.action(a.doc, detail, 'approve'))['audit'], '已审核');
      a.stepId++;
      await a.api.refresh();
      expect(
        () => a.api.action(a.doc, detail, 'approve'),
        throwsA(isA<Problem>()),
      );
      expect(a.writes, hasLength(9));
    });
    test('$label第一级收到终审回包不能误报已审核', () async {
      final a = _Trade(key)
        ..state = '审批中'
        ..assigned = true
        ..twoLevels = true;
      addTearDown(a.api.close);
      await a.api.refresh();
      final detail = await a.api.detail(a.doc, a.head);
      a.sending = Future.value(a.reply({'ok': 1, 'remain': 0, 'audit': '已审核'}));
      await expectLater(
        a.api.action(a.doc, detail, 'approve'),
        throwsA(isA<Problem>().having((p) => p.uncertain, 'uncertain', true)),
      );
      expect(a.writes, hasLength(1));
    });
  }
}
