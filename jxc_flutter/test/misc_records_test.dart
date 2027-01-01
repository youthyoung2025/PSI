import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';
import 'package:jxc_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

class _Misc {
  _Misc(this.doc);
  final Doc doc;
  String get number =>
      '${switch (doc.key) {
        'transfer' => 'DB',
        'check' => 'PD',
        'misc_in' => 'QTR',
        'scrt' => 'TL',
        'baoyi' => 'BY',
        'baosun' => 'BS',
        _ => 'QTC',
      }}20261215001';
  String get path => '/api/${doc.detailPath}/$number';
  bool read = true, write = true, visible = true, audited = false;
  final logs = <Data>[];
  String username = 'checker', version = 'a' * 64;
  int reads = 0;
  Data? replacement;
  final writes = <http.Request>[];
  Future<http.Response>? delayed, sending;
  late final api = ServerApi(
    'https://example.org',
    () {},
    client: MockClient(handle),
  );
  Data get head => {
    'num': number,
    'btype': doc.label.replaceFirst('库存', ''),
    'wid': 1,
    if (doc.key == 'transfer') ...{
      'wid_from': 1,
      'wid_to': 2,
      'keyman': '二仓小林',
    },
    'partner': '装配车间',
    if (!doc.review) 'reason': '装配车间',
    if (doc.key == 'scrt') 'plan_num': 'JH001',
    'warehouse': '总仓库',
    'mdate': '2026-12-15',
    'total': 25,
    'audit': audited ? '已审核' : '待审核',
    if (logs.isNotEmpty) 'auditor': '库存员',
    'stock_applied': audited || !doc.reviewedMisc ? 1 : 0,
    'actions': !write || !doc.review
        ? []
        : audited
        ? ['reverse']
        : [if (doc.reviewedMisc) 'edit', 'audit', 'delete'],
    if (write && doc.review) 'expected': version,
  };
  Data get detail => {
    'head': head,
    'items': [
      {'num': number, 'pid': 1, 'pname': '型材', 'qty': 1, 'price': 7},
      {'num': number, 'pid': 1, 'pname': '型材', 'qty': 2, 'price': 9},
    ],
    'logs': logs,
    ...?replacement,
  };
  http.Response reply(Object value, [int code = 200]) =>
      http.Response.bytes(utf8.encode(jsonEncode(value)), code);
  Future<http.Response> handle(http.Request req) async {
    if (req.method != 'GET') {
      writes.add(req);
      return sending ?? reply({}, 504);
    }
    final route = req.url.path;
    if (route == '/api/mobile/workspace') {
      return reply({
        'username': username,
        'rights': {
          doc.key: {'read': read, 'write': write},
        },
        'warehouses': {'1': '总仓库', '2': '新调入仓'},
        'delete_impact': {doc.key: doc.reviewedMisc ? '未过账。' : '回冲库存。'},
      });
    }
    reads++;
    if (route == '/api/${doc.query.split('?').first}') {
      return delayed ?? reply([if (visible) head]);
    }
    if (route == path) {
      if (!visible) return reply({'detail': '单据不存在'}, 404);
      return delayed ?? reply(detail);
    }
    throw StateError(route);
  }

  Future<void> open(
    WidgetTester t, {
    bool list = false,
    bool pending = false,
  }) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(320, 740);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    addTearDown(api.close);
    await api.refresh();
    await t.pumpWidget(
      MaterialApp(
        home: list
            ? Records(api, doc, pending: pending)
            : Detail(api, doc, {
                ...head,
                if (doc.key == 'transfer') 'wname_to': '旧调入仓',
              }),
      ),
    );
    await t.pumpAndSettle();
  }
}

Future<void> tap(WidgetTester t, String text) async {
  await t.tap(find.text(text).last);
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
  testWidgets('调拨经手人可搜索，列表与原单不一致时不开放审核和删除', (t) async {
    final a = _Misc(docs['transfer']!);
    await a.open(t, list: true);
    await t.enterText(find.byType(TextField), '小林');
    await t.pumpAndSettle();
    expect(find.textContaining('经手人：二仓小林'), findsOneWidget);
    await tap(t, '装配车间');
    expect(find.text('经手人'), findsOneWidget);
    expect(find.text('二仓小林'), findsOneWidget);
    expect(find.text('确认审核'), findsOneWidget);
    for (final name in ['他人', null]) {
      a.replacement = {
        'head': {...a.head, 'keyman': name},
      };
      await resume(t);
      expect(find.textContaining('经手人不匹配'), findsOneWidget);
      expect(find.text('确认审核'), findsNothing);
      expect(find.text('删除单据'), findsNothing);
    }
    expect(a.writes, isEmpty);
  });

  for (final key in [
    'misc_in',
    'misc_out',
    'transfer',
    'check',
    'scrt',
    'baoyi',
    'baosun',
  ]) {
    final d = docs[key]!, label = d.label;
    testWidgets('$label列表撤权、切换账号和迟到的查询不显示旧单，恢复时保留搜索', (t) async {
      final a = _Misc(d)..audited = !d.review;
      await a.open(t, list: true);
      await t.enterText(find.byType(TextField), a.number.toLowerCase());
      await t.tap(find.byTooltip('筛选'));
      await t.pumpAndSettle();
      a.read = false;
      await resume(t);
      expect(find.text('确定'), findsNothing);
      expect(find.text('装配车间'), findsNothing);
      expect(find.text('新建'), findsNothing);
      expect(find.textContaining('没有查询权限'), findsOneWidget);
      a.read = true;
      a.username = 'other';
      await resume(t);
      expect(find.textContaining('账号已变化'), findsOneWidget);
      expect(a.reads, 1);
      a.username = 'checker';
      await tap(t, '重新加载');
      expect(find.text('装配车间'), findsOneWidget);
      expect(find.text(a.number.toLowerCase()), findsOneWidget);
      final late = Completer<http.Response>();
      a.delayed = late.future;
      await resume(t, settle: false);
      expect(find.text('装配车间'), findsNothing);
      a.delayed = null;
      a.visible = false;
      await resume(t);
      late.complete(a.reply([a.head]));
      await t.pumpAndSettle();
      expect(find.text('共 0 条'), findsOneWidget);
      expect(a.writes, isEmpty);
    });
    if (!d.review) {
      testWidgets('$label详情切回核对账号和权限，过账单不显示重复的往来单位或手机操作', (t) async {
        final a = _Misc(d)..audited = true;
        await a.open(t);
        expect(find.text('装配车间'), findsOneWidget);
        expect(find.text('业务原因'), findsOneWidget);
        expect(find.text('往来单位'), findsNothing);
        expect(find.text('确认审核'), findsNothing);
        expect(find.text('删除单据'), findsNothing);
        if (key == 'scrt') expect(find.text('JH001'), findsOneWidget);
        a.read = false;
        await resume(t);
        expect(find.text('装配车间'), findsNothing);
        expect(find.textContaining('没有查询权限'), findsOneWidget);
        a.read = true;
        a.username = 'another';
        await resume(t);
        expect(find.textContaining('账号已变化'), findsOneWidget);
        expect(a.reads, 1);
        a.username = 'checker';
        await tap(t, '重新加载');
        final delayed = Completer<http.Response>();
        a.delayed = delayed.future;
        await resume(t, settle: false);
        a.delayed = null;
        a.visible = false;
        await resume(t);
        delayed.complete(a.reply(a.detail));
        await t.pumpAndSettle();
        expect(find.text('单据不存在'), findsOneWidget);
        expect(find.text('装配车间'), findsNothing);
        expect(a.writes, isEmpty);
      });
      test('$label核对单号、仓库、计划与过账状态，拒绝错单和不支持的操作', () async {
        final a = _Misc(d)..audited = true;
        addTearDown(a.api.close);
        await a.api.refresh();
        final good = await a.api.detail(d, a.head);
        for (final change in <Data>[
          {'num': 'other'},
          {'btype': '其它入库'},
          {'wid': 2},
          {'wid': null},
          {'stock_applied': 0},
          {'audit': '待审核'},
          {'total': 26},
          if (key == 'scrt') {'plan_num': 'JH002'},
        ]) {
          a.replacement = {
            'head': {...a.head, ...change},
          };
          await expectLater(a.api.detail(d, a.head), throwsA(isA<Problem>()));
        }
        for (final items in [
          null,
          [],
          [{}],
          [
            {'num': 'other'},
          ],
          [
            {'num': a.number, 'pid': 1, 'qty': 1, 'price': 25, 'total': 24},
          ],
        ]) {
          a.replacement = {'items': items};
          await expectLater(a.api.detail(d, a.head), throwsA(isA<Problem>()));
        }
        for (final action in ['audit', 'delete', 'reverse', 'edit']) {
          expect(a.api.canAct(d, a.head, action), isFalse);
          expect(
            () => a.api.action(d, good, action),
            throwsA(
              isA<Problem>().having(
                (e) => e.message,
                'message',
                contains('只可查看'),
              ),
            ),
          );
        }
        expect(a.writes, isEmpty);
      });
      continue;
    }
    testWidgets('$label待办切回时重新读取，已审或已失权的不再保留', (t) async {
      final a = _Misc(d);
      await a.open(t, list: true, pending: true);
      expect(find.text('装配车间'), findsOneWidget);
      a.audited = true;
      await resume(t);
      expect(find.text('装配车间'), findsNothing);
      a.audited = false;
      await resume(t);
      expect(find.text('装配车间'), findsOneWidget);
      a.write = false;
      await resume(t);
      expect(find.text('装配车间'), findsNothing);
      expect(find.text('新建'), findsNothing);
      expect(a.writes, isEmpty);
    });
    testWidgets('$label电脑审核反审后关闭旧删除，更新版本再审核，不开放手机反审', (t) async {
      final a = _Misc(d);
      await a.open(t);
      await tap(t, '删除单据');
      a.audited = true;
      await resume(t);
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('已审核'), findsOneWidget);
      expect(find.text('反审核'), findsNothing);
      expect(find.text('删除单据'), findsNothing);
      a.audited = false;
      a.version = 'b' * 64;
      await resume(t);
      await tap(t, '确认审核');
      a.write = false;
      await resume(t);
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('确认审核'), findsNothing);
      a.write = true;
      a.version = 'c' * 64;
      await resume(t);
      await tap(t, '确认审核');
      a.sending = Future.value(
        a.reply({
          'ok': 1,
          'expected': 'd' * 64,
          'num': a.number,
          'audit': '已审核',
        }),
      );
      a.audited = true;
      await tap(t, '确认');
      expect(a.writes.single.url.path, '${a.path}/audit');
      expect(a.writes.single.headers['X-JXC-Expected'], 'c' * 64);
      expect(find.text('已审核'), findsOneWidget);
    });
    testWidgets('$label反审人和当前审核人不混用，缺少流转记录时不猜测', (t) async {
      final a = _Misc(d)..audited = true;
      a.logs.add({'action': '审核', 'username': 'checker'});
      await a.open(t);
      expect(find.text('审核人'), findsOneWidget);
      expect(find.text('反审人'), findsNothing);
      a.audited = false;
      a.logs.add({'action': '反审核', 'username': 'other'});
      await resume(t);
      expect(find.text('审核人'), findsNothing);
      expect(find.text('反审人'), findsOneWidget);
      expect(find.text('库存员'), findsOneWidget);
      a.replacement = {'logs': []};
      await resume(t);
      expect(find.text('审核人'), findsNothing);
      expect(find.text('反审人'), findsNothing);
    });
    test('$label混入别单的记录或流转记录格式错误时拒绝显示', () async {
      final a = _Misc(d);
      addTearDown(a.api.close);
      await a.api.refresh();
      for (final bad in [
        [
          {'action': '反审核', 'billnum': 'other'},
        ],
        [
          {'btype': '销售单'},
        ],
        [null],
        {},
      ]) {
        a.replacement = {'logs': bad};
        await expectLater(
          a.api.detail(d, a.head),
          throwsA(
            isA<Problem>().having((e) => e.message, 'message', contains('不匹配')),
          ),
        );
      }
      expect(a.writes, isEmpty);
    });
    testWidgets('$label其它单明细、缺明细和迟到的旧详情不放开审核', (t) async {
      final a = _Misc(d);
      await a.open(t);
      final first = rows(a.detail['items']).first;
      for (final bad in [
        [
          first,
          {'num': 'other'},
        ],
        [first, {}],
        [first, null],
        if (key != 'check') [],
        null,
      ]) {
        a.replacement = {'items': bad};
        await t.tap(find.byTooltip('刷新'));
        await t.pumpAndSettle();
        expect(find.textContaining('不匹配'), findsOneWidget);
        expect(find.text('装配车间'), findsNothing);
        expect(find.text('确认审核'), findsNothing);
      }
      a.replacement = null;
      final late = Completer<http.Response>();
      final old = a.reply(a.detail);
      a.delayed = late.future;
      await resume(t, settle: false);
      a.delayed = null;
      a.audited = true;
      await resume(t);
      late.complete(old);
      await t.pumpAndSettle();
      expect(find.text('已审核'), findsOneWidget);
      expect(find.text('确认审核'), findsNothing);
      a.username = 'other';
      final before = a.reads;
      await resume(t);
      expect(find.textContaining('账号已变化'), findsOneWidget);
      expect(a.reads, before);
      expect(a.writes, isEmpty);
    });
    for (final deleting in [false, true]) {
      final action = deleting ? '删除单据' : '确认审核';
      testWidgets('$label$action途中切回不抢读，断线后刷新和恢复权限不解锁', (t) async {
        final a = _Misc(d);
        final sent = Completer<http.Response>();
        a.sending = sent.future;
        await a.open(t);
        await tap(t, action);
        await tap(t, deleting ? '确认删除' : '确认');
        expect(a.writes.single.method, deleting ? 'DELETE' : 'POST');
        expect(a.writes.single.headers['X-JXC-Expected'], a.version);
        await resume(t, settle: false);
        await resume(t, settle: false);
        expect(find.text('装配车间'), findsNothing);
        expect(a.reads, 1);
        a.audited = !deleting;
        a.visible = !deleting;
        sent.complete(a.reply({}, 504));
        await t.pumpAndSettle();
        void locked() {
          expect(find.text('结果未确认，请返回查单，避免重复提交。'), findsOneWidget);
          expect(find.text('确认审核'), findsNothing);
          expect(find.text('删除单据'), findsNothing);
          expect(a.writes, hasLength(1));
        }

        locked();
        expect(a.reads, 2);
        expect(find.text(deleting ? '单据不存在' : '已审核'), findsOneWidget);
        a.read = false;
        await resume(t);
        locked();
        expect(find.textContaining('没有查询权限'), findsOneWidget);
        a.read = a.visible = true;
        a.audited = false;
        await tap(t, '重新加载');
        await t.tap(find.byTooltip('刷新'));
        await t.pumpAndSettle();
        locked();
        expect(find.text('装配车间'), findsOneWidget);
      });
    }
    test('$label删除回执核对单号，仅旧出入库可省略', () async {
      final a = _Misc(d);
      addTearDown(a.api.close);
      await a.api.refresh();
      final detail = await a.api.detail(d, a.head);
      a.sending = Future.value(a.reply({'ok': 1, 'num': 'other'}));
      await expectLater(
        a.api.action(d, detail, 'delete'),
        throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
      );
      if (!d.reviewedMisc) {
        a.sending = Future.value(a.reply({'ok': 1}));
        await expectLater(
          a.api.action(d, detail, 'delete'),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      final valid = {'ok': 1, if (!d.reviewedMisc) 'num': a.number};
      a.sending = Future.value(a.reply(valid));
      expect(await a.api.action(d, detail, 'delete'), valid);
    });
    test('$label审核回包缺少新版本或与原单不符不能报成功', () async {
      final a = _Misc(d);
      addTearDown(a.api.close);
      await a.api.refresh();
      final detail = await a.api.detail(d, a.head);
      for (final invalid in <Data>[
        {},
        {'expected': 'stale'},
        {'expected': a.version},
        {'expected': 'c' * 64, 'num': 'other'},
        {'expected': 'c' * 64, 'audit': '待审核'},
        {'expected': 'c' * 64, 'stock_applied': 0},
      ]) {
        a.sending = Future.value(a.reply({'ok': 1, ...invalid}));
        await expectLater(
          a.api.action(d, detail, 'audit'),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      expect(a.writes, hasLength(6));
    });
    if (!d.reviewedMisc) {
      testWidgets('$label旧服务只读，仓库名以最新资料为准，盘点允许无差异', (t) async {
        final a = _Misc(d);
        final old = a.head
          ..remove('actions')
          ..remove('expected');
        a.replacement = {'head': old, if (key == 'check') 'items': []};
        await a.open(t);
        expect(find.textContaining('升级服务器'), findsOneWidget);
        expect(find.text('确认审核'), findsNothing);
        expect(find.text('删除单据'), findsNothing);
        a.replacement = {if (key == 'check') 'items': []};
        await resume(t);
        expect(find.text('确认审核'), findsOneWidget);
        if (key == 'check') {
          expect(find.text('无差异明细'), findsOneWidget);
        } else {
          expect(find.text('新调入仓'), findsOneWidget);
          expect(find.text('旧调入仓'), findsNothing);
          expect(find.text('仓库'), findsNothing);
        }
        a.replacement = {
          'head': {...a.head, if (key == 'transfer') 'wid_to': 1 else 'wid': 0},
        };
        await resume(t);
        expect(find.textContaining('不匹配'), findsOneWidget);
        expect(find.text('确认审核'), findsNothing);
        for (final problem in [
          {'stock_applied': 0},
          {'audit': '已审核'},
          {'actions': []},
        ]) {
          a.replacement = {
            'head': {...a.head, ...problem},
          };
          await resume(t);
          expect(find.text('确认审核'), findsNothing);
          expect(find.text('删除单据'), findsNothing);
        }
        expect(a.writes, isEmpty);
      });
    }
  }
}
