import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';

void main() {
  for (final (key, prefix) in [
    ('misc_in', 'QTR'),
    ('misc_out', 'QTC'),
    ('scrt', 'TL'),
    ('baoyi', 'BY'),
    ('baosun', 'BS'),
  ]) {
    test('$key 保存断线只查同一笔，核对原单、审核状态和权限', () async {
      final path = 'misc/$key';
      final reviewed = key == 'misc_in' || key == 'misc_out';
      const first = {'pid': 7, 'qty': 0.5, 'price': 10, 'memo': '甲'};
      const second = {'pid': 7, 'qty': 1, 'price': 5, 'memo': '乙'};
      final body = {
        'wid': 1,
        'mdate': '2026-12-31',
        'reason': '核对',
        'keyman': 'A',
        if (key == 'scrt') 'plan_num': 'P1',
        'items': [first, second],
      };
      final direct = {
        'ok': 1,
        'num': '${prefix}20261231001',
        'audit': reviewed ? '待审核' : '已审核',
        'total': 10,
      };
      final requests = <http.Request>[];
      final ids = <String>{};
      final rights = {'read': true, 'write': true};
      Data changes = {};
      var mode = 'lost';
      late String id;
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          requests.add(req);
          if (req.method == 'POST') {
            final data = jsonDecode(utf8.decode(req.bodyBytes));
            id = data['request_id'];
            expect(id, matches(RegExp(r'^[A-Za-z0-9_-]{22}$')));
            expect(ids.add(id), isTrue);
            expect(data, {...body, 'request_id': id});
            if (mode == 'lost') return http.Response('', 502);
            if (mode == 'invalid') return http.Response('{"num":"TL1"}', 200);
            if (mode == 'legacy') {
              return http.Response.bytes(
                utf8.encode(jsonEncode({...direct, ...changes})),
                200,
              );
            }
          } else if (mode == 'missing') {
            return http.Response('{}', 404);
          }
          return http.Response.bytes(
            utf8.encode(
              jsonEncode({
                ...body,
                ...direct,
                'kind': key,
                'request_id': id,
                'partner': '核对',
                'plan_num': body['plan_num'] ?? '',
                if (req.method == 'GET') 'replayed': true,
                ...changes,
              }),
            ),
            200,
          );
        }),
      );
      addTearDown(api.close);
      api.user = {
        'rights': {key: rights},
      };

      Future<void> check({bool success = false, bool lookup = true}) async {
        requests.clear();
        if (success) {
          expect((await api.post(path, body))['num'], direct['num']);
        } else {
          await expectLater(
            api.post(path, body),
            throwsA(
              isA<Problem>().having((e) => e.uncertain, 'uncertain', true),
            ),
          );
        }
        expect(requests.first.url.path, '/api/$path');
        expect(requests.map((r) => r.method), ['POST', if (lookup) 'GET']);
        if (lookup) {
          expect(requests.last.url.path, '/api/$path/receipt');
          expect(requests.last.url.queryParameters, {'request_id': id});
        }
      }

      await check(success: true);
      mode = 'invalid';
      await check(success: true);
      mode = 'lost';
      if (reviewed) {
        changes = {'audit': '已审核', 'expected': 'a' * 64};
        await check(success: true);
      }
      for (final change in <Data>[
        {'kind': key == 'misc_in' ? 'misc_out' : 'misc_in'},
        {'request_id': 'other'},
        {'replayed': false},
        {'num': 'DB20261231001'},
        {'billnum': 'DB20261231001'},
        {'ok': 0},
        {'audit': reviewed ? '未知' : '待审核'},
        {'expected': 'invalid'},
        if (!reviewed) {'stock_applied': 0},
        if (!reviewed) {'status': '待审核'},
        {'total': 11},
        {'wid': 2},
        {'mdate': '2026-12-30'},
        {'plan_num': 'P2'},
        {'reason': '其他'},
        {'keyman': 'B'},
        {'partner': 'B'},
        {
          'items': [second, first],
        },
        {
          'items': [first],
        },
        for (final field in <Data>[
          {'qty': 1},
          {'price': 4},
          {'memo': ''},
          {'pid': 8},
        ])
          {
            'items': [
              {...first, ...field},
              second,
            ],
          },
      ]) {
        changes = change;
        await check();
      }
      changes = {};
      for (final right in rights.keys) {
        rights[right] = false;
        await check(lookup: false);
        rights[right] = true;
      }
      mode = 'missing';
      changes = {'total': 0};
      await check();
      changes = {};
      mode = 'direct';
      await check(success: true, lookup: false);
      if (reviewed) {
        changes = {'audit': '已审核'};
        rights['read'] = false;
        await check(lookup: false);
        changes = {};
        await check(success: true, lookup: false);
        rights['read'] = true;
      }
      mode = 'legacy';
      await check(success: true, lookup: false);
      for (final extra in <Data>[
        {'wid': 2},
        {'billnum': 'other'},
        {
          'items': [second, first],
        },
      ]) {
        changes = extra;
        await check();
      }
    });
  }
}
