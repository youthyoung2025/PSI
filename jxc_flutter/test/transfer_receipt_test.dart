import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';

void main() {
  test('调拨有经手人时单号不能代替回执，错名、漏名或多单号不确认，无权查单不回读', () async {
    const body = {
      'wid_from': 1,
      'wid_to': 2,
      'mdate': '2027-01-01',
      'memo': '',
      'keyman': '二仓小林',
      'items': [
        {'pid': 7, 'qty': 1, 'memo': ''},
      ],
    };
    const number = 'DB20270101001';
    final calls = <String>[];
    late Data reply;
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        calls.add(req.method);
        if (req.method == 'POST') {
          final data = jsonDecode(utf8.decode(req.bodyBytes));
          expect(data['keyman'], body['keyman']);
          reply['request_id'] = data['request_id'];
          return http.Response('{"num":"$number"}', 200);
        }
        expect(req.url.queryParameters['request_id'], reply['request_id']);
        return http.Response.bytes(utf8.encode(jsonEncode(reply)), 200);
      }),
    );
    addTearDown(api.close);
    final rights = {'read': true, 'write': true};
    api.user = {
      'rights': {'transfer': rights},
    };
    for (final change in <Data>[
      {},
      {'keyman': null},
      {'keyman': '他人'},
      {'billnum': 'DB20270101002'},
      {'keyman': ''},
    ]) {
      calls.clear();
      reply = {
        ...body,
        'num': number,
        'audit': '待审核',
        'kind': 'transfer',
        'replayed': true,
        ...change,
      };
      if (change.isEmpty) {
        expect((await api.post('transfer', body))['num'], number);
      } else {
        await expectLater(
          api.post('transfer', body),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      expect(calls, ['POST', 'GET']);
    }
    rights['read'] = false;
    calls.clear();
    await expectLater(
      api.post('transfer', body),
      throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
    );
    expect(calls, ['POST']);
  });

  test('调拨丢失响应核实仓库方向、商品、数量和备注，不再发第二次调拨', () async {
    const body = {
      'wid_from': 1,
      'wid_to': 2,
      'mdate': '2026-12-31',
      'memo': '仓库补货',
      'items': [
        {'pid': 7, 'qty': 1.5, 'memo': '一批'},
      ],
    };
    const number = 'DB20261231001';
    final requests = <http.Request>[];
    final ids = <String>[];
    final changes = <Data>[
      {},
      {'audit': '已审核'},
      {'wid_from': 2, 'wid_to': 1},
      {'wid_to': 3},
      {'num': 'SCR20261231001'},
      {'request_id': 'other'},
      {'replayed': false},
      {'kind': 'prod_in'},
      {'mdate': '2026-12-30'},
      {'memo': '另一批'},
      {'items': []},
      {
        'items': [
          {'pid': 7, 'qty': 2, 'memo': '一批'},
        ],
      },
      {
        'items': [
          {'pid': 8, 'qty': 1.5, 'memo': '一批'},
        ],
      },
      {
        'items': [
          {'pid': 7, 'qty': 1.5, 'memo': ''},
        ],
      },
    ];
    final api = ServerApi(
      'https://example.org',
      () {},
      client: MockClient((req) async {
        requests.add(req);
        if (req.method == 'POST') {
          ids.add(jsonDecode(utf8.decode(req.bodyBytes))['request_id']);
          if (ids.length == 2) return http.Response('{"num":"DB1"}', 200);
          if (ids.length == 3) {
            return http.Response('{"num":"$number","wid_to":9}', 200);
          }
          if (ids.length == changes.length + 4) {
            return http.Response('{"num":"$number"}', 200);
          }
          return http.Response('', 502);
        }
        if (ids.length > changes.length) return http.Response('{}', 404);
        return http.Response.bytes(
          utf8.encode(
            jsonEncode({
              ...body,
              'num': number,
              'request_id': ids.last,
              'replayed': true,
              'kind': 'transfer',
              'audit': '待审核',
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
      'rights': {'transfer': rights},
    };
    for (var i = 0; i < changes.length + 4; i++) {
      requests.clear();
      rights['read'] = i != changes.length + 1;
      rights['write'] = i != changes.length + 2;
      if (i < 2 || i == changes.length + 3) {
        expect((await api.post('transfer', body))['num'], number);
      } else {
        await expectLater(
          api.post('transfer', body),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      expect(requests.first.method, 'POST');
      expect(requests.first.url.path, '/api/transfer');
      expect(ids.last, matches(RegExp(r'^[A-Za-z0-9_-]{22}$')));
      if (i > changes.length) {
        expect(requests, hasLength(1));
      } else {
        expect(requests, hasLength(2));
        expect(requests.last.method, 'GET');
        expect(requests.last.url.path, '/api/transfer/receipt');
        expect(requests.last.url.queryParameters, {'request_id': ids.last});
      }
    }
    expect(ids.toSet(), hasLength(changes.length + 4));
  });
}
