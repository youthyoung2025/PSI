import 'amounts.dart';

typedef Data = Map<String, dynamic>;
typedef Rows = List<Data>;

Rows rows(dynamic v) => (v as List? ?? const []).cast<Data>();
String s(dynamic v) => v?.toString().trim() ?? '';
String productionNumber(String keyword) {
  final number = keyword.trim().toUpperCase();
  return RegExp(r'^SC[QLR][0-9]{11,}$').hasMatch(number) ? number : '';
}

String? inventoryVersion(Data head, {String field = 'expected'}) {
  final value = head[field];
  return value is String && RegExp(r'^[0-9a-f]{64}$').hasMatch(value)
      ? value
      : null;
}

String first(Iterable<dynamic> values) =>
    values.map(s).where((x) => x.isNotEmpty).firstOrNull ?? '';
String join(Iterable<dynamic> values, [String sep = ' · ']) =>
    values.map(s).where((x) => x.isNotEmpty).join(sep);
num amount(dynamic v) => num.tryParse(s(v)) ?? 0;
String moneySum(Iterable<Object?> values) =>
    decimalText(values, currency: true);
String money(dynamic v) => moneySum([v]);
String qty(dynamic v) => decimalText([v]);
String partner(Data r) => first([r['customer'], r['supplier'], r['partner']]);
String dateOf(Data r) =>
    first([r['mdate'], r['created_at'], r['makedate'], r['updated_at']])
        .split(RegExp('[ T]'))
        .first;
num total(Data r, [num? base]) => sumAmounts([
  base ?? r['total'],
  r['freight'],
  r['misc_fee'],
], subtract: r['discount']);
num subtotal(Data x) => lineAmount(x['qty'], x['price'], x['discont'] ?? 100);
num linesTotal(Rows items) => sumAmounts(items.map(subtotal));

class Problem implements Exception {
  const Problem(this.message, {this.uncertain = false, this.stale = false});
  final String message;
  final bool uncertain;
  final bool stale;
  @override
  String toString() => message;
}

class Doc {
  const Doc(
    this.key,
    this.label,
    this.group,
    this.type,
    this.path, {
    this.party = '',
    String? query,
    this.kind = '',
  }) : query = query ?? path;
  final String key, label, group, type, path, party, query, kind;
  bool get lines => const {
    'order',
    'bill',
    'return',
    'production',
    'transfer',
    'check',
    'misc',
  }.contains(type);
  bool get priced => lines && type != 'transfer' && type != 'check';
  bool get funds =>
      const {'bank', 'prepaid', 'invoice', 'expense'}.contains(type);
  bool get reviewedMisc => key == 'misc_in' || key == 'misc_out';
  bool get directMisc => type == 'misc' && !reviewedMisc;
  bool get postedInventory => key == 'transfer' || key == 'check';
  bool get stockReview => reviewedMisc || postedInventory;
  bool get versionedInventory => type == 'production' || stockReview;
  String get stockType => switch (key) {
    'transfer' => '调拨',
    'check' => '盘点',
    'baoyi' => '报溢',
    'baosun' => '报损',
    _ => label,
  };
  String get miscLabel => switch (key) {
    'misc_in' => '来源单位',
    'misc_out' => '发往单位',
    _ => '业务原因',
  };
  bool get review =>
      const {
        'bill',
        'production',
        'transfer',
        'check',
        'prepaid',
        'expense',
      }.contains(type) ||
      reviewedMisc;
  bool get readOnly => const {'summary', 'stock', 'moves'}.contains(type);
  bool get hasDate => type != 'master' && type != 'stock';
  String get partyLabel => party == 'customer' ? '客户' : '供应商';
  String get target => key == 'purchase_order' ? 'purchase' : 'sale';
  String get summary => party == 'customer' ? 'c_sum' : 's_sum';
  String get invoice => party == 'customer' ? 'c_inv' : 's_inv';
  String get settle => party == 'customer' ? 'shoukuan' : 'fukuan';
  String get detailPath => switch (type) {
    'return' => 'purchase',
    'bill' || 'order' => path,
    _ => 'mobile/document/$key',
  };
  String state(Data r) => switch (type) {
    'return' => '已退货',
    'bank' => '已记账',
    'invoice' => '已登记',
    'moves' => amount(r['direction']) > 0 ? '入库' : '出库',
    'master' => r['stop'] == true || r['stop'] == 1 ? '停用' : '',
    _ => first([r['status'], r['audit'], if (review) '待审核']),
  };
  String get impact => switch (type) {
    'bill' => '按赊账保存，立即更新库存和往来余额。后续审核不会重复记账。',
    'return' => '立即退货并调整库存和往来余额。',
    'order' => '保存后等待转单，暂不变更库存。',
    'production' =>
      key == 'prod_out'
          ? '保存为待审核的生产领料单，审核时扣减领料仓库库存。'
          : '保存后等待审核。审核只增加成品库存，原料由生产领料单扣减。',
    'check' => '立即用实盘数量覆盖所选商品库存。填 0 将清空该商品库存。',
    'transfer' => '立即从调出仓转入调入仓。',
    'misc' => review ? '保存后等待审核，审核时更新库存。' : '立即更新库存。',
    'invoice' => '仅登记发票，不改变资金余额。',
    'master' => '保存到共用的基础资料。',
    'prepaid' => '立即更新账户余额，预收付款单独记录。',
    _ => '立即更新账户余额，收付款按往来单位入账。',
  };
}

const catalog = [
  Doc(
    'prod_out',
    '生产领料',
    '生产',
    'production',
    'production/out_batch',
    query: 'productions?ptype=生产领料',
  ),
  Doc(
    'prod_in',
    '生产入库',
    '生产',
    'production',
    'production/in_batch',
    query: 'productions?ptype=生产入库',
  ),
  Doc('scrt', '生产退料', '生产', 'misc', 'misc/scrt'),
  Doc(
    'purchase_order',
    '采购订单',
    '采购',
    'order',
    'porder/purchase',
    party: 'supplier',
  ),
  Doc('purchase', '采购入库', '采购', 'bill', 'purchase', party: 'supplier'),
  Doc(
    'purchase_return',
    '采购退货',
    '采购',
    'return',
    'purchase_return',
    party: 'supplier',
    query: 'purchase?numfilter=CT',
  ),
  Doc('quote', '销售报价', '销售', 'order', 'quote', party: 'customer'),
  Doc('sale_order', '销售订单', '销售', 'order', 'porder/sale', party: 'customer'),
  Doc('sale', '销售出库', '销售', 'bill', 'sale', party: 'customer'),
  Doc(
    'sale_return',
    '销售退货',
    '销售',
    'return',
    'sale_return',
    party: 'customer',
    query: 'purchase?numfilter=XT',
  ),
  Doc('stock', '实时库存', '库存', 'stock', 'stock'),
  Doc('moves', '出入库明细', '库存', 'moves', 'moves'),
  Doc(
    'transfer',
    '库存调拨',
    '库存',
    'transfer',
    'transfer',
    query: 'miscq?bname=调拨',
  ),
  Doc('check', '库存盘点', '库存', 'check', 'check', query: 'miscq?bname=盘点'),
  Doc('misc_in', '其它入库', '库存', 'misc', 'misc/misc_in'),
  Doc('misc_out', '其它出库', '库存', 'misc', 'misc/misc_out'),
  Doc('baoyi', '库存报溢', '库存', 'misc', 'misc/baoyi'),
  Doc('baosun', '库存报损', '库存', 'misc', 'misc/baosun'),
  Doc(
    'c_sum',
    '应收对账',
    '往来',
    'summary',
    'finance/summary2?kind=customer',
    party: 'customer',
  ),
  Doc(
    's_sum',
    '应付对账',
    '往来',
    'summary',
    'finance/summary2?kind=supplier',
    party: 'supplier',
  ),
  Doc(
    'shoukuan',
    '客户收款',
    '往来',
    'bank',
    'bank/bill',
    party: 'customer',
    query: 'bank/bills?btype=收款单',
    kind: '收款单',
  ),
  Doc(
    'fukuan',
    '供应商付款',
    '往来',
    'bank',
    'bank/bill',
    party: 'supplier',
    query: 'bank/bills?btype=付款单',
    kind: '付款单',
  ),
  Doc(
    'c_inv',
    '客户发票',
    '往来',
    'invoice',
    'invoices',
    party: 'customer',
    query: 'invoices?itype=客户发票',
    kind: '客户发票',
  ),
  Doc(
    's_inv',
    '供应商发票',
    '往来',
    'invoice',
    'invoices',
    party: 'supplier',
    query: 'invoices?itype=供应商发票',
    kind: '供应商发票',
  ),
  Doc(
    'c_prepaid',
    '客户预收',
    '往来',
    'prepaid',
    'fundbill',
    party: 'customer',
    query: 'fundbill?btype=预收款',
    kind: '预收款',
  ),
  Doc(
    's_prepaid',
    '供应商预付',
    '往来',
    'prepaid',
    'fundbill',
    party: 'supplier',
    query: 'fundbill?btype=预付款',
    kind: '预付款',
  ),
  Doc(
    'income',
    '收入单',
    '资金',
    'expense',
    'income_expense',
    query: 'income_expense?ietype=收入',
    kind: '收入',
  ),
  Doc(
    'expense',
    '支出单',
    '资金',
    'expense',
    'income_expense',
    query: 'income_expense?ietype=支出',
    kind: '支出',
  ),
  Doc(
    'zhuanzhang',
    '银行转账',
    '资金',
    'bank',
    'bank/bill',
    query: 'bank/bills?btype=银行转账',
    kind: '银行转账',
  ),
  Doc('products', '产品资料', '资料', 'master', 'products'),
  Doc('customers', '客户资料', '资料', 'master', 'customers'),
  Doc('suppliers', '供应商资料', '资料', 'master', 'suppliers'),
];
final docs = {for (final d in catalog) d.key: d};

Rows groupProductions(Rows list) {
  final heads = <String, Data>{};
  for (final r in list) {
    final head = heads.putIfAbsent(
      r['num'],
      () => {...r, 'total': 0, 'names': <String>[]},
    );
    head['total'] = sumAmounts([head['total'], subtotal(r)]);
    head['names'].add(join([r['pname'], r['pcode']]));
  }
  return heads.values.toList();
}

class Draft {
  Draft(this.doc, this.options, Data user, [Data seed = const {}]) {
    if (doc.type == 'master') {
      fields.addAll({'price_in': '0', 'price_sale': '0'});
    } else {
      final wh = rows(options['warehouses']);
      final departments = rows(options['departments']);
      fields.addAll({
        'mdate': user['today'],
        'memo': '',
        if (doc.key != 'transfer' || options['transfer_keyman'] == true)
          'keyman': first([user['realname'], user['username']]),
        if (wh.length == 1) 'wid': wh.first['id'],
        if (doc.type == 'production' &&
            user['production']?[doc.key]?['scope'] == 'department' &&
            departments.length == 1)
          'dept': departments.single['id'],
        'freight': '0',
        'misc_fee': '0',
        'discount': '0',
        'way': '转账',
        ...seed,
      });
    }
  }
  final Doc doc;
  Data options;
  final Data fields = {};
  final Rows items = [];

  void refreshOptions(Data next, {required bool showStock, Data? original}) {
    final party = fields['partner'], wid = fields['wid'];
    final production = doc.type == 'production', issue = doc.key == 'prod_out';
    final usePlan = production || doc.key == 'scrt';
    if (next['warehouses'] is! List ||
        (doc.party.isNotEmpty && next['partners'] is! List) ||
        (production && next['departments'] is! List) ||
        (usePlan && next['plans'] is! List) ||
        (issue && next['staff'] is! List)) {
      throw const Problem('开单资料不完整，请重新加载');
    }
    if (doc.party.isNotEmpty &&
        s(party).isNotEmpty &&
        !rows(next['partners']).any((p) => p['name'] == party)) {
      throw Problem('原${doc.partyLabel}已不可用，草稿已隐藏。');
    }
    if (wid != null && !rows(next['warehouses']).any((w) => w['id'] == wid)) {
      throw const Problem('原仓库已不可用，草稿已隐藏。');
    }
    if (doc.key == 'transfer' &&
        fields['wid_to'] != null &&
        !rows(next['warehouses']).any((w) => w['id'] == fields['wid_to'])) {
      throw const Problem('原调入仓库已不可用，草稿已隐藏。');
    }
    if (doc.key == 'transfer' &&
        next['transfer_keyman'] != true &&
        s(fields['keyman']).isNotEmpty) {
      throw const Problem('当前服务不支持调拨经手人，草稿已保留。');
    }
    final plan = s(fields['plan_num']);
    if (usePlan && plan.isNotEmpty) {
      Data? findPlan(Data source) =>
          rows(source['plans']).where((p) => p['num'] == plan).firstOrNull;
      final current = findPlan(next), previous = findPlan(options);
      if (current == null ||
          (doc.key == 'scrt' &&
              (previous?['wid'] != current['wid'] ||
                  previous?['pid'] != current['pid']))) {
        throw const Problem('原领用计划已不可用，草稿已隐藏。');
      }
    }
    if (production) {
      final dept = fields['dept'];
      final name = lookup('departments', 'dept');
      if (dept != null &&
          !rows(next['departments'])
              .any((x) => x['id'] == dept && x['name'] == name)) {
        throw const Problem('原部门已不可用，草稿已隐藏。');
      }
      final receiver = s(fields['receiver']);
      final historical =
          original?['receiver'] == receiver && original?['dept'] == name;
      if (issue && receiver.isNotEmpty && !historical) {
        final roster = rows(next['staff']).where((p) => p['dept_id'] == dept);
        if ((roster.isNotEmpty || receivers.isNotEmpty) &&
            !roster.any((p) => p['name'] == receiver)) {
          throw const Problem('原领料人已不可用，草稿已隐藏。');
        }
      }
    }
    options = next;
    if (!showStock) {
      for (final item in items) {
        item.remove('available');
      }
    }
  }

  void loadProduction(Data detail) {
    final Data head = detail['head'];
    final dept = rows(options['departments'])
        .where((x) => x['name'] == head['dept'])
        .firstOrNull;
    if (s(head['dept']).isNotEmpty && dept == null) {
      throw const Problem('原部门已不可用，请返回详情核对');
    }
    fields.addAll({
      for (final k in [
        'mdate',
        'wid',
        'keyman',
        'memo',
        'receiver',
        'plan_num',
        'revision',
        'expected',
      ])
        k: head[k],
      'dept': dept?['id'],
    });
    items.addAll(
      rows(detail['items']).map(
        (x) => <String, dynamic>{
          ...x,
          'name': x['pname'],
          'code': x['pcode'],
          'qty': s(x['qty']),
          'price': s(x['price'] ?? 0),
          'discont': '100',
        },
      ),
    );
  }

  Rows get receivers =>
      rows(options['staff'])
          .where((p) => p['dept_id'] == fields['dept'])
          .toList();
  String lookup(String list, String field) => s(
    rows(options[list])
        .where((r) => r['id'] == fields[field])
        .firstOrNull?['name'],
  );
  num get value => total(fields, linesTotal(items));
  void add(Data p) {
    if (doc.type != 'bill' && items.any((x) => x['pid'] == p['id'])) {
      throw const Problem('该商品已添加，请直接修改数量');
    }
    items.add({
      ...p,
      'pid': p['id'],
      'qty': doc.key == 'check' ? '' : '1',
      'price': s(p['price'] ?? 0),
      'discont': '100',
    });
  }

  Data build() {
    final f = fields, d = doc;
    String required(String key, String title) {
      if (s(f[key]).isEmpty) throw Problem('请填写$title');
      return s(f[key]);
    }

    num valid(dynamic raw, String title, {bool positive = false}) {
      final n = num.tryParse(s(raw));
      if (n == null || !n.isFinite || n < 0 || (positive && n == 0)) {
        throw Problem('$title${positive ? '须大于零' : '须为非负数'}');
      }
      if (!exactInput(raw, n)) {
        throw Problem('$title最多支持 10 位小数，请核对数值精度');
      }
      return n;
    }

    if (d.type == 'master') {
      required('name', '名称');
      if (d.key != 'products') {
        return {...f}
          ..remove('price_in')
          ..remove('price_sale');
      }
      for (final e in {
        'code': '编号',
        'pym': '拼音码',
        'unit': '单位',
        'sort': '类别',
      }.entries) {
        required(e.key, e.value);
      }
      return {
        ...f,
        'price_in': valid(f['price_in'], '进价'),
        'price_sale': valid(f['price_sale'], '售价'),
      };
    }
    final Data body = {
      'mdate': required('mdate', '日期'),
      'memo': s(f['memo']),
      'keyman': s(f['keyman']),
    };
    if (d.party.isNotEmpty) {
      if (!rows(options['partners']).any((x) => x['name'] == f['partner'])) {
        throw Problem('请选择${d.partyLabel}');
      }
      body[d.type == 'bill' || d.key == 'quote' ? d.party : 'partner'] =
          f['partner'];
    }
    if (d.funds) {
      final n = valid(f['amount'], '金额', positive: true);
      if (d.type != 'invoice' && !exactInput(f['amount'], n, decimals: 2)) {
        throw const Problem('金额最多两位小数');
      }
      body['amount'] = n;
      if (d.type == 'invoice') {
        return {
          ...body,
          'itype': d.kind,
          'invoicenum': required('invoicenum', '发票号码'),
          'billnum': s(f['billnum']),
        };
      }
      required('account', '资金账户');
      if (d.key == 'zhuanzhang' &&
          (s(f['account_to']).isEmpty || f['account_to'] == f['account'])) {
        throw const Problem('请选择不同的转入账户');
      }
      if (d.type == 'expense') required('category', '收支类别');
      return {
        ...body,
        (d.type == 'expense' ? 'ietype' : 'btype'): d.kind,
        for (final k in ['account', 'account_to', 'way', 'category'])
          k: s(f[k]),
      };
    }
    if (lookup('warehouses', 'wid').isEmpty) throw const Problem('请选择仓库');
    if (d.key == 'transfer') {
      if (options['transfer_keyman'] != true) {
        if (s(f['keyman']).isNotEmpty) {
          throw const Problem('当前服务不支持调拨经手人');
        }
        body.remove('keyman');
      }
      if (lookup('warehouses', 'wid_to').isEmpty || f['wid_to'] == f['wid']) {
        throw const Problem('请选择不同的调入仓库');
      }
      body.addAll({'wid_from': f['wid'], 'wid_to': f['wid_to']});
    } else {
      body['wid'] = f['wid'];
    }
    if (d.key == 'prod_out') {
      if (lookup('departments', 'dept').isEmpty) throw const Problem('请选择领料部门');
      body.addAll({
        'dept': s(f['dept']),
        'receiver': required('receiver', '领料人'),
      });
    }
    if (d.key == 'prod_in') body['dept'] = lookup('departments', 'dept');
    if (d.type == 'production' || d.key == 'scrt') {
      if (d.key == 'prod_in' && options['plans'] == null) {
        throw const Problem('请先将服务端升级至 2.7.0，避免入库重复扣料');
      }
      final plan = s(f['plan_num']);
      if (d.key == 'scrt' && plan.isNotEmpty) {
        final selected = rows(options['plans'])
            .where((p) => p['num'] == plan)
            .firstOrNull;
        if (selected == null) throw const Problem('原领用计划已不可用，请重新选择');
        if (selected['wid'] != f['wid']) {
          throw const Problem('退料仓库须与计划的领料仓库一致');
        }
      }
      body['plan_num'] = plan;
    }
    if (d.type == 'misc') body['reason'] = s(f['memo']);
    if (items.isEmpty) throw const Problem('请添加商品');
    body['items'] = items.indexed.map((pair) {
      final (i, x) = pair;
      final label = '第 ${i + 1} 行';
      if (d.key == 'check') {
        final version = inventoryVersion(x, field: 'count_version');
        if (version == null) {
          throw Problem('$label缺少盘点确认信息，请重新选品或升级服务');
        }
        return <String, dynamic>{
          'pid': x['pid'],
          'qty': valid(x['qty'], '$label实盘数量'),
          'count_version': version,
        };
      }
      final discount = d.key == 'sale' ? valid(x['discont'], '$label折扣') : 100;
      if (discount > 100) throw Problem('$label折扣不能超过 100%');
      return {
        'pid': x['pid'],
        'qty': valid(x['qty'], '$label数量', positive: true),
        'price': d.priced
            ? valid(
                x['price'],
                '$label单价',
                positive: const {'sale', 'sale_order', 'quote'}.contains(d.key),
              )
            : 0,
        'discont': discount,
        'batchno': s(x['batchno']),
        'memo': s(x['memo']),
      };
    }).toList();
    if (d.priced && !value.isFinite) {
      throw const Problem('明细或合计金额无法精确保存，请核对数量和单价');
    }
    if (d.type == 'production' && f.containsKey('revision')) {
      body['revision'] = f['revision'];
      for (final item in body['items']) {
        if (item['memo'] == items.first['memo'] || s(item['memo']).isEmpty) {
          item['memo'] = s(f['memo']);
        }
      }
    }
    if (d.type == 'bill') {
      for (final k in ['freight', 'misc_fee', 'discount']) {
        body[k] = valid(f[k], '运费、杂费和优惠');
      }
      if (value < 0) throw const Problem('优惠不能超过本单金额');
      body['deal_type'] = '赊账';
    }
    return body;
  }
}
