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
    test('${d.label}新建断线仅查一次本人原单，按行核实且不要求转单权限', () async {
      final party = key == 'quote' ? 'customer' : 'partner';
      final items = <Data>[
        {'pid': 1, 'qty': 0.1, 'price': 0.2},
        {'pid': 2, 'qty': 2, 'price': 4},
      ];
      final Data body = {
        'mdate': day,
        'wid': 1,
        'keyman': 'A',
        'memo': 'first',
        party: 'P',
        'items': items,
      };
      final legacy = {'num': source, 'total': 8.02};
      final changes = <Data>[
        {},
        {'request_id': 'different'},
        {'replayed': false},
        {'num': number},
        {'billnum': number},
        {'kind': d.target},
        {'total': 8},
        {'mdate': '2026-12-30'},
        {'wid': 2},
        {party: 'other'},
        {'keyman': 'B'},
        {'memo': ''},
        {'items': items.reversed.toList()},
        {
          'items': [items.first, null],
        },
        {
          'items': [
            items.first,
            {...items.last, 'pid': 3},
          ],
        },
        {
          'items': [
            items.first,
            {...items.last, 'qty': 4, 'price': 2},
          ],
        },
        {
          'items': [
            items.first,
            {...items.last, 'price': 1},
          ],
        },
      ];
      final attempts = <String>[];
      final ids = <String>[];
      final rights = {'read': true, 'write': true};
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          attempts.add(req.method);
          if (req.method == 'POST') {
            expect(req.url.path, '/api/${d.path}');
            final data = jsonDecode(utf8.decode(req.bodyBytes));
            ids.add(data['request_id']);
            expect(data, {...body, 'request_id': ids.last});
            if (ids.length == 1) return http.Response(jsonEncode(legacy), 200);
            if (ids.length == 2) {
              return http.Response(
                jsonEncode({...data, ...legacy, 'kind': key}),
                200,
              );
            }
            if (ids.length == 3) {
              return http.Response('{"num":"$source","total":9}', 200);
            }
            if (ids.length == changes.length + 3) {
              return http.Response('{}', 409);
            }
            return http.Response('gateway timeout', 504);
          }
          expect(req.url.path, '/api/${d.path}/receipt');
          expect(req.url.queryParameters, {'request_id': ids.last});
          return http.Response(
            jsonEncode({
              ...body,
              ...legacy,
              'kind': key,
              'request_id': ids.last,
              'replayed': true,
              ...changes[ids.length - 3],
            }),
            200,
          );
        }),
      );
      addTearDown(api.close);
      api.user = {
        'rights': {key: rights},
      };
      final conflict = changes.length + 3;
      for (var i = 1; i <= conflict + 2; i++) {
        attempts.clear();
        rights['read'] = i != conflict + 1;
        rights['write'] = i != conflict + 2;
        final result = api.post(d.path, body);
        if (i <= 3) {
          final saved = await result;
          expect(saved['num'], source);
          expect(saved['replayed'] == true, i == 3);
        } else {
          await expectLater(
            result,
            throwsA(
              isA<Problem>().having((e) => e.uncertain, '结果未确认', i != conflict),
            ),
          );
        }
        expect(attempts, ['POST', if (i >= 3 && i < conflict) 'GET']);
      }
      expect(ids.toSet(), hasLength(ids.length));
      expect(ids, everyElement(matches(RegExp(r'^[A-Za-z0-9_-]{22}$'))));
    });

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

    test('${d.label}转单直返带回执时核对来源、请求号、类型和日期，错配只回查一次', () async {
      final calls = <String>[];
      final valid = <String, dynamic>{
        'order_num': source,
        'kind': kind,
        'billnum': number,
        'total': 0.125,
        'mdate': day,
        'replayed': true,
      };
      final different = '${number}9';
      Data change = {};
      bool recover = false;
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          calls.add(req.method);
          if (req.method == 'POST') {
            final body = jsonDecode(utf8.decode(req.bodyBytes));
            valid['request_id'] = body['request_id'];
            return http.Response(jsonEncode({...valid, ...change}), 200);
          }
          expect(req.url.path, '/api/order-receipt/$kind');
          expect(req.url.queryParameters, {'request_id': valid['request_id']});
          return http.Response(
            jsonEncode(recover ? valid : {...valid, ...change}),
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
      Future<Data> submit() => api.action(d, detail, 'convert');
      expect(await submit(), valid);
      expect(calls, ['POST']);
      final uncertain = throwsA(
        isA<Problem>().having((p) => p.uncertain, '待核对', true),
      );
      for (final bad in <Data>[
        {'order_num': 'other'},
        {'request_id': 'other'},
        {'kind': 'other'},
        {'mdate': '2026-12-30'},
        {'replayed': false},
        {'num': source},
      ]) {
        calls.clear();
        change = {...bad, 'billnum': different};
        await expectLater(submit(), uncertain);
        expect(calls, ['POST', 'GET']);
      }
      calls.clear();
      recover = true;
      expect((await submit())['billnum'], number);
      expect(calls, ['POST', 'GET']);
      calls.clear();
      target['read'] = false;
      await expectLater(submit(), uncertain);
      expect(calls, ['POST']);
    });
  }
}
