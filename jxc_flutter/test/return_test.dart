import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jxc_mobile/api.dart';
import 'package:jxc_mobile/business.dart';

Draft draft(String kind) {
  final form = Draft(
    docs[kind]!,
    {
      'warehouses': [
        {'id': 1, 'name': '仓库'},
      ],
      'partners': [
        {'name': 'A'},
      ],
    },
    {'today': '2026-12-01', 'realname': '经办人'},
  );
  form.fields['partner'] = 'A';
  for (final id in [1, 2]) {
    form.add({'id': id, 'price': '0.005'});
  }
  return form;
}

void main() {
  for (final kind in ['purchase_return', 'sale_return']) {
    test('$kind 逐行截断至十位再合计，不能逐行四舍五入到分', () {
      final form = draft(kind);
      expect(form.value, 0.01);
      expect(money(subtotal(form.items.first)), '¥0.005');
      expect(form.build()['partner'], 'A');
      form.items.first.addAll({'qty': '0.3333333333', 'price': '0.5'});
      form.items.last['price'] = '0';
      expect(form.value, 0.1666666666);
      expect(money(form.value), '¥0.1666666666');
      expect(qty(form.items.first['qty']), '0.3333333333');
      form.items.first['qty'] = '0.0000000001';
      expect(form.value, 0);
      expect(form.build()['items'][0]['qty'], 1e-10);
      for (final invalid in [
        '0.00000000001',
        '1.00000000000000001',
        '9007199254740993',
      ]) {
        form.items.first['qty'] = invalid;
        expect(form.build, throwsA(isA<Problem>()));
      }
    });
    test('$kind 断线只查一次，单号、请求、金额、类型或权限不符时保留未确认状态', () async {
      final ids = <String>[];
      final requests = <http.Request>[];
      final body = draft(kind).build();
      final number = '${kind == 'sale_return' ? 'XT' : 'CT'}20261201001';
      final api = ServerApi(
        'https://example.org',
        () {},
        client: MockClient((req) async {
          requests.add(req);
          if (req.method == 'POST') {
            ids.add(jsonDecode(utf8.decode(req.bodyBytes))['request_id']);
            if (ids.length == 2) return http.Response('{}', 200);
            if (ids.length == 3) return http.Response('{}', 408);
            return http.Response('bad gateway', 502);
          }
          if (ids.length == 7) return http.Response('{}', 404);
          return http.Response(
            jsonEncode({
              'request_id': ids.length == 2 ? 'other' : ids.last,
              'kind': ids.length == 3 ? 'sale' : kind,
              'total': ids.length == 4 ? 0.02 : 0.01,
              'num': ids.length == 5 ? 'XS20261201001' : number,
              'replayed': ids.length != 6,
            }),
            200,
          );
        }),
      );
      addTearDown(api.close);
      final rights = {'read': true, 'write': true};
      api.user = {
        'rights': {kind: rights},
      };
      expect((await api.post(kind, body))['num'], number);
      for (var i = 2; i <= 9; i++) {
        rights['read'] = i != 8;
        rights['write'] = i != 9;
        await expectLater(
          api.post(kind, body),
          throwsA(isA<Problem>().having((e) => e.uncertain, 'uncertain', true)),
        );
      }
      expect(ids.toSet(), hasLength(9));
      expect(requests, hasLength(16));
      for (var i = 0; i < 9; i++) {
        final write = requests[i < 7 ? i * 2 : i + 7];
        expect(write.method, 'POST');
        expect(write.url.path, '/api/$kind');
        expect(ids[i], matches(RegExp(r'^[A-Za-z0-9_-]{22}$')));
        if (i >= 7) continue;
        final read = requests[i * 2 + 1];
        expect(read.method, 'GET');
        expect(read.url.path, '/api/trade-receipt/$kind');
        expect(read.url.queryParameters, {'request_id': ids[i]});
      }
    });
  }

  test('购销金额合计与运杂优惠按十进制计算，输入尾零不影响保存', () {
    final form = draft('sale');
    form.items.first.addAll({
      'qty': '0.30000000000',
      'price': '1.005',
      'discont': '90',
    });
    form.items.last['price'] = '0.1';
    form.fields.addAll({
      'freight': '0.2',
      'misc_fee': '0.1',
      'discount': '0.67135',
    });
    expect(form.value, 0);
    expect(form.build()['items'][0]['qty'], 0.3);
    form.fields['discount'] = '0.6713500001';
    expect(form.build, throwsA(isA<Problem>()));
    expect(total({'total': 0.1, 'freight': 0.2}), 0.3);
    expect(money(1234.5), '¥1,234.50');
  });
  test('金额和数量显示不引入浮点尾数，往来余额先合计再格式化', () {
    expect(qty(123456789.123456), '123456789.123456');
    expect(money(661489.645154403), '¥661,489.645154403');
    expect(money(-1e-10), '¥-0.0000000001');
    expect(moneySum([0.1, 0.2, -0.3]), '¥0.00');
    expect(moneySum([1e15, 0.01, -1e15]), '¥0.01');
    expect(money('0.00000000001'), '请核对数值');
  });
}
