import 'api.dart';
import 'business.dart';

// A separate, read-only data source. It never creates a network client.
class DemoApi extends Api {
  DemoApi() {
    user = {
      'username': 'demo',
      'realname': '林晓',
      'today': today,
      'version': '2.9.0',
      'production_views': true,
      'delete_impact': {
        'prod_out': '此单尚未执行库存，删除不会改变库存。',
        'prod_in': '此单尚未执行库存，删除不会改变库存。',
      },
      'rights': {
        for (final d in catalog)
          d.key: {
            'read': true,
            'write': !d.readOnly,
            'statement': d.type == 'summary',
          },
      },
      'warehouses': {'1': '原料仓', '2': '成品仓'},
      'tasks': [
        {
          'id': 1,
          'key': 'sale',
          'num': 'XS$stamp-003',
          'level': 1,
          'btype': '销售单',
        },
      ],
    };
  }
  @override
  bool get demo => true;
  @override
  String get origin => '本机示例';
  final String today = DateTime.now().toIso8601String().substring(0, 10);
  String get stamp => today.replaceAll('-', '');
  final Rows goods = [
    {
      'id': 1,
      'name': '铝合金型材',
      'code': 'YL-0102',
      'spec': '6063-T5',
      'unit': '米',
      'price': 28.50,
      'available': 356,
    },
    {
      'id': 2,
      'name': '不锈钢螺栓',
      'code': 'YL-0116',
      'spec': 'M8 × 30',
      'unit': '个',
      'price': 0.65,
      'available': 2480,
    },
    {
      'id': 3,
      'name': '装配支架',
      'code': 'CP-0028',
      'spec': '标准型',
      'unit': '套',
      'price': 138,
      'available': 68,
    },
  ];
  @override
  Future<Data> post(String path, Data body, {String? expected}) async =>
      throw const Problem('示例模式不提交单据');
  @override
  Future<void> refresh() async {}
  @override
  Future<Data> options(Doc d) async => {
    if (d.key == 'transfer') 'transfer_keyman': true,
    if (d.type == 'production' || d.key == 'scrt')
      'plans': [
        {
          'num': 'JH${stamp}001',
          'wid': 1,
          'pid': goods.last['id'],
          'pname': goods.last['name'],
          'warehouse': '原料仓',
          'status': '待领料',
        },
      ],
    if (d.lines)
      'warehouses': [
        {'id': 1, 'name': '原料仓'},
        {'id': 2, 'name': '成品仓'},
      ],
    if (d.type == 'production')
      'departments': [
        {'id': 1, 'name': '装配车间'},
        {'id': 2, 'name': '加工车间'},
      ],
    'staff': [
      {'dept_id': 1, 'name': '王师傅'},
      {'dept_id': 1, 'name': '陈师傅'},
    ],
    'accounts': [
      {'name': '银行账户'},
      {'name': '现金账户'},
    ],
    'partners': [
      {'name': d.party == 'customer' ? '新远制造' : '恒兴材料'},
    ],
  };
  @override
  Future<Rows> products(Doc d, dynamic wid, String kw) async => goods
      .where((g) => join(g.values).toLowerCase().contains(kw.toLowerCase()))
      .map((g) => d.key == 'check' ? {...g, 'count_version': '0' * 64} : g)
      .toList();
  @override
  Future<dynamic> get(
    String path, [
    Map<String, String> query = const {},
  ]) async {
    if (path == 'mobile/queue') {
      return <Data>[
        {'key': 'prod_out', 'status': '待审核', 'count': 1},
        if (query['include_created'] == '1')
          {'key': 'prod_out', 'status': '待审核', 'count': 1, 'mine': true},
        {'key': 'purchase_order', 'status': '待入库', 'count': 1},
        {'key': 'prod_in', 'status': '待审核', 'count': 1},
      ];
    }
    if (path == 'finance/statement') {
      return {
        'partner': query['partner'],
        'summary': {
          'total_owed': 1200,
          'paid': 1800,
          'payable': 3000,
          'prev_owed': 0,
        },
        'rows': <Data>[
          {'mdate': today, 'pname': '装配支架', 'total': 3000, 'btype': '商品交易'},
        ],
      };
    }
    final d = catalog.firstWhere((x) => x.query == path);
    if (d.key == 'stock' || d.key == 'products' || d.key == 'moves') {
      return <Data>[
        for (final p in goods)
          {
            ...p,
            'warehouse': p['id'] == 3 ? '成品仓' : '原料仓',
            'qty': d.key == 'moves' ? 2 : p['available'],
            if (d.key == 'moves') ...{
              'mdate': today,
              'direction': 1,
              'btype': '入库',
              'billnum': 'RK$stamp-001',
            },
          },
      ];
    }
    if (d.type == 'master') {
      return <Data>[
        {'name': d.key == 'customers' ? '新远制造' : '恒兴材料', 'person': '陈经理'},
      ];
    }
    if (d.type == 'summary') {
      return <Data>[
        {
          'partner': d.party == 'customer' ? '新远制造' : '恒兴材料',
          'owed': 1200,
          'paid': 1800,
          'payable': 3000,
        },
      ];
    }
    if (d.key == 'prod_out') {
      return <Data>[
        for (int i = 0; i < 5; i++)
          {
            'num': 'SCQ${stamp}00${5 - i}',
            'operator': i.isEven ? 'operator' : 'demo',
            'actions': i == 0
                ? ['audit']
                : i == 1
                ? ['delete']
                : [],
            'dept': i.isEven ? '装配车间' : '加工车间',
            'receiver': i.isEven ? '王师傅' : '陈师傅',
            'mdate': today,
            'warehouse': '原料仓',
            'audit': i < 2 ? '待审核' : '已审核',
            'qty': 12 + i,
            'price': 28.5,
            'pname': goods[0]['name'],
            'pcode': goods[0]['code'],
          },
      ];
    }
    return <Data>[
      {
        'num': d.key == 'prod_in'
            ? 'SCR${stamp}001'
            : d.key == 'sale'
            ? 'XS$stamp-003'
            : 'JX$stamp-001',
        if (d.key == 'prod_in') ...{
          'operator': 'operator',
          'actions': ['audit'],
        },
        'mdate': today,
        'qty': 10,
        'price': 138,
        'amount': 1380,
        'total': 1380,
        if (d.party.isNotEmpty)
          'partner': d.party == 'customer' ? '新远制造' : '恒兴材料',
        if (d.lines) 'warehouse': '成品仓',
        if (d.key == 'prod_in') 'plan_num': 'JH${stamp}001',
        if (d.funds) 'account': '银行账户',
        'status': switch (d.key) {
          'quote' => '待下单',
          'purchase_order' => '待入库',
          'sale_order' => '待出库',
          'sale' => '审批中',
          'prod_in' => '待审核',
          _ => '已审核',
        },
      },
    ];
  }

  @override
  Future<Data> detail(Doc d, Data row) async {
    if (!d.lines) return {'head': row};
    final head = (await list(d)).firstWhere((x) => x['num'] == row['num']);
    final p = goods[d.key == 'prod_out' ? 0 : 2];
    return {
      'head': {
        ...head,
        'operator': head['operator'] ?? '林晓',
        if (d.type == 'production') ...{
          'unposted': true,
          'expected': '0' * 64,
          'audit': d.state(head),
        },
      },
      'items': <Data>[
        {...p, 'pname': p['name'], 'pcode': p['code'], 'qty': head['qty']},
      ],
      if (d.key == 'sale') ...{
        'step': tasks.first,
        'steps': <Data>[
          {'level': 1, 'approver': '林晓', 'status': '待审批'},
        ],
      },
    };
  }
}
