import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';

const path = 'production/in_batch';
const number = 'SCR20261231001';
const body = {
  'mdate': '2026-12-31',
  'wid': 1,
  'dept': 'A',
  'plan_num': 'JH1',
  'items': [
    {'pid': 2, 'qty': 2, 'price': 0},
    {'pid': 2, 'qty': 1, 'price': 3},
  ],
};

http.Response reply(Data result) =>
    http.Response.bytes(utf8.encode(jsonEncode(result)), 200);

void main() {
  test('生产入库只回查一次，逐行核对原单和开单时的默认成本', () async {
    final requests = <http.Request>[];
    final ids = <String>[];
    final changes = <Data>[
      {},
      {'audit': '已审核'},
      {'request_id': 'other'},
      {'kind': 'prod_out'},
      {'num': 'SCQ20261231001'},
      {'mdate': '2027-01-01'},
      {'wid': 2},
      {'dept': 'B'},
      {'plan_num': ''},
      {'total': 10},
      {'items': []},
      {
        'items': [null, null],
      },
      {
        'items': [
          {'pid': 2, 'qty': 1, 'price': 10},
          {'pid': 2, 'qty': 1, 'price': 3},
        ],
      },
      {
        'items': [
          {'pid': 2, 'qty': 2, 'price': 4},
          {'pid': 2, 'qty': 1, 'price': 5},
        ],
      },
      {'audit': '未知'},
      {'replayed': false},
    ];
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        requests.add(req);
        if (req.method == 'POST') {
          ids.add(jsonDecode(utf8.decode(req.bodyBytes))['request_id']);
          if (ids.length == 2) return reply({'num': 'SCQ20261231001'});
          if (ids.length == 3) return http.Response('', 408);
          return http.Response('bad gateway', 502);
        }
        if (ids.length > changes.length) return http.Response('{}', 404);
        return reply({
          ...body,
          'request_id': ids.last,
          'kind': 'prod_in',
          'replayed': true,
          'num': number,
          'audit': '待审核',
          'items': [
            {'pid': 2, 'qty': 2, 'price': 5},
            {'pid': 2, 'qty': 1, 'price': 3},
          ],
          'total': 13,
          ...changes[ids.length - 1],
        });
      }),
    );
    addTearDown(api.close);
    final rights = {'read': true, 'write': true};
    api.user = {
      'rights': {'prod_in': rights},
    };
    for (var i = 0; i < changes.length + 3; i++) {
      requests.clear();
      rights['read'] = i != changes.length + 1;
      rights['write'] = i != changes.length + 2;
      if (i < 2) {
        final saved = await api.post(path, body);
        expect(saved['num'], number);
        expect(saved['audit'], i == 0 ? '待审核' : '已审核');
      } else {
        await expectLater(
          api.post(path, body),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      expect(requests.first.url.path, '/api/$path');
      expect(requests.first.method, 'POST');
      expect(ids.last, matches(RegExp(r'^[A-Za-z0-9_-]{22}$')));
      if (i > changes.length) {
        expect(requests, hasLength(1));
      } else {
        expect(requests, hasLength(2));
        expect(requests.last.method, 'GET');
        expect(requests.last.url.path, '/api/production/in-receipt');
        expect(requests.last.url.queryParameters, {'request_id': ids.last});
      }
    }
    expect(ids.toSet(), hasLength(changes.length + 3));
  });

  test('旧版直接成功与明确拒绝均不发回查请求', () async {
    final methods = <String>[];
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        methods.add(req.method);
        if (methods.length == 1) return reply({'num': number, 'audit': '待审核'});
        return http.Response('{"detail":"closed"}', 409);
      }),
    );
    addTearDown(api.close);
    api.user = {
      'rights': {
        'prod_in': {'read': true, 'write': true},
      },
    };
    expect((await api.post(path, body))['num'], number);
    await expectLater(
      api.post(path, body),
      throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', false)),
    );
    expect(methods, ['POST', 'POST']);
  });
}
