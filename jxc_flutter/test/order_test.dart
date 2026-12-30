import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';

void main() {
  for (final key in ['quote', 'sale_order', 'purchase_order']) {
    final d = docs[key]!;
    final kind = key == 'quote' ? 'quote' : d.target;
    final number = '${d.target == 'sale' ? 'XS' : 'CG'}20261229012';
    final source = key == 'quote'
        ? 'BJ20261201001'
        : '${number.substring(0, 2)}D20261201001';
    const day = '2026-12-29';
    final detail = {
      'head': <String, dynamic>{'num': source, 'total': 0.125},
    };
    test('${d.label}只把正确的出入库单作为结果，断线仅查一次', () async {
      final changes = <Data>[
        {},
        {'request_id': 'different'},
        {'order_num': 'other'},
        {'kind': 'other'},
        {'total': 0.126},
        {'mdate': '2026-12-01'},
        {'replayed': false},
        {'billnum': source},
        {'billnum': '', 'num': number},
      ];
      final attempts = <String>[];
      final ids = <String>[];
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          attempts.add(req.method);
          if (req.method == 'POST') {
            expect(
              req.url.path,
              '/api/${d.path}/${kind == 'quote' ? 'tosale' : 'tobill'}',
            );
            final body = jsonDecode(utf8.decode(req.bodyBytes));
            ids.add(body['request_id']);
            expect(body['num'], source);
            expect(body['mdate'], day);
            if (ids.length == 1) {
              return http.Response('{"billnum":"$number","total":0.125}', 200);
            }
            if (ids.length == 2) {
              return http.Response('{"billnum":"$source","total":0.125}', 200);
            }
            if (ids.length == changes.length + 2) {
              return http.Response('{}', 409);
            }
            return http.Response('gateway timeout', 504);
          }
          expect(req.url.path, '/api/order-receipt/$kind');
          expect(req.url.queryParameters, {'request_id': ids.last});
          return http.Response(
            jsonEncode({
              'order_num': source,
              'kind': kind,
              'billnum': number,
              'request_id': ids.last,
              'total': 0.125,
              'replayed': true,
              'mdate': day,
              ...changes[ids.length - 2],
            }),
            200,
          );
        }),
      );
      addTearDown(api.close);
      final target = {'read': true, 'write': true};
      api.user = {
        'today': day,
        'rights': {
          key: {'read': true, 'write': true},
          d.target: target,
        },
      };
      for (var i = 0; i < changes.length + 3; i++) {
        attempts.clear();
        final rejected = i == changes.length + 1;
        target['read'] = i != changes.length + 2;
        final result = api.action(d, detail, 'convert');
        if (i < 2) {
          expect((await result)['billnum'], number);
        } else {
          await expectLater(
            result,
            throwsA(
              isA<Problem>().having((p) => p.uncertain, '结果未确认', !rejected),
            ),
          );
        }
        expect(attempts, ['POST', if (i > 0 && i <= changes.length) 'GET']);
      }
      expect(ids.toSet(), hasLength(ids.length));
      expect(ids, everyElement(matches(RegExp(r'^[A-Za-z0-9_-]{22}$'))));
      attempts.clear();
      target['write'] = false;
      await expectLater(
        api.action(d, detail, 'convert'),
        throwsA(isA<Problem>()),
      );
      expect(attempts, isEmpty);
    });
  }
}
