import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';
import 'package:jxc_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

Draft registration(String key) => Draft(
  docs[key]!,
  {
    'partners': [
      {'name': 'A'},
    ],
  },
  {'today': '2026-12-29'},
  {
    'partner': 'A',
    'amount': '0.1234567891',
    'invoicenum': ' FP-01 ',
    'billnum': key == 'c_inv' ? 'XS20261201001' : 'CG20261201001',
  },
);

void main() {
  testWidgets('只有补票的单位在窄屏显示开票金额，登记列表可以核对两个号码', (tester) async {
    tester.view.physicalSize = const Size(320, 640);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        final summary = req.url.path == '/api/finance/summary2';
        return http.Response(
          jsonEncode([
            if (summary)
              {
                'partner': 'A',
                'payable': 0,
                'paid': 0,
                'owed': 0,
                'invoiced': 12.34,
              }
            else
              {
                'partner': 'A',
                'num': 'KP1',
                'invoicenum': 'FP-01',
                'billnum': 'XS1',
                'amount': 12.34,
              },
          ]),
          200,
        );
      }),
    );
    addTearDown(api.close);
    for (final key in ['c_sum', 'c_inv']) {
      await tester.pumpWidget(
        MaterialApp(key: UniqueKey(), home: Records(api, docs[key]!)),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(
        find.textContaining(key == 'c_sum' ? '已开票 ¥12.34' : 'FP-01 · XS1'),
        findsOneWidget,
      );
    }
  });

  for (final key in ['c_inv', 's_inv']) {
    final kind = docs[key]!.kind;
    test('$kind 不需要银行账户，十位小数和关联单号不丢失', () {
      final draft = registration(key);
      final body = draft.build();
      expect(body['amount'], 0.1234567891);
      expect(body['invoicenum'], 'FP-01');
      expect(body['billnum'], draft.fields['billnum']);
      expect(body['itype'], kind);
      expect(body.containsKey('account'), isFalse);
      for (final invalid in ['0', '-1', '0.00000000001']) {
        draft.fields['amount'] = invalid;
        expect(draft.build, throwsA(isA<Problem>()));
      }
    });

    test('$kind 丢失响应只核对一次，不能误认其他发票或关联单号', () async {
      final body = registration(key).build();
      final number = '${key == 'c_inv' ? 'KP' : 'GP'}20261229001';
      final requests = <http.Request>[];
      final ids = <String>[];
      final changes = <Data>[
        {},
        {'request_id': 'wrong'},
        {'itype': 'other'},
        {'partner': 'B'},
        {'mdate': '2026-12-30'},
        {'amount': 0.1234567892},
        {'invoicenum': 'FP-02'},
        {'billnum': ''},
        {'num': body['billnum']},
        {'replayed': false},
      ];
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          requests.add(req);
          if (req.method == 'POST') {
            ids.add(jsonDecode(utf8.decode(req.bodyBytes))['request_id']);
            if (ids.length == 2) return http.Response('{"num":"XS1"}', 200);
            if (ids.length == 3) return http.Response('{}', 408);
            return http.Response('bad gateway', 502);
          }
          if (ids.length > changes.length) return http.Response('{}', 404);
          return http.Response.bytes(
            utf8.encode(
              jsonEncode({
                ...body,
                'num': number,
                'request_id': ids.last,
                'replayed': true,
                ...changes[ids.length - 1],
              }),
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
      for (var i = 0; i < changes.length + 3; i++) {
        requests.clear();
        rights['read'] = i != changes.length + 1;
        rights['write'] = i != changes.length + 2;
        if (i == 0) {
          expect((await api.post('invoices', body))['num'], number);
        } else {
          await expectLater(
            api.post('invoices', body),
            throwsA(
              isA<Problem>().having((e) => e.uncertain, 'uncertain', true),
            ),
          );
        }
        expect(requests.first.method, 'POST');
        expect(requests.first.url.path, '/api/invoices');
        expect(ids.last, matches(RegExp(r'^[A-Za-z0-9_-]{22}$')));
        if (i > changes.length) {
          expect(requests, hasLength(1));
          continue;
        }
        expect(requests, hasLength(2));
        expect(requests.last.method, 'GET');
        expect(requests.last.url.path, '/api/invoices/receipt');
        expect(requests.last.url.queryParameters, {
          'request_id': ids.last,
          'itype': kind,
        });
      }
      expect(ids.toSet(), hasLength(changes.length + 3));
    });
  }
}
