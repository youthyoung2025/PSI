class Product {
  final int id;
  final String code;
  final String name;
  final String unit;
  final String spec;
  final String pym;

  const Product({
    required this.id,
    required this.code,
    required this.name,
    this.unit = '',
    this.spec = '',
    this.pym = '',
  });

  factory Product.fromJson(Map<String, dynamic> j) => Product(
        id: (j['id'] as num?)?.toInt() ?? 0,
        code: (j['code'] ?? '').toString(),
        name: (j['name'] ?? '').toString(),
        unit: (j['unit'] ?? '').toString(),
        spec: (j['spec'] ?? '').toString(),
        pym: (j['pym'] ?? '').toString(),
      );
}

class Warehouse {
  final int id;
  final String name;
  const Warehouse({required this.id, required this.name});
  factory Warehouse.fromJson(Map<String, dynamic> j) => Warehouse(
        id: (j['id'] as num?)?.toInt() ?? 0,
        name: (j['name'] ?? '').toString(),
      );
}

class Department {
  final int id;
  final String name;
  const Department({required this.id, required this.name});
  factory Department.fromJson(Map<String, dynamic> j) => Department(
        id: (j['id'] as num?)?.toInt() ?? 0,
        name: (j['name'] ?? '').toString(),
      );
}

class RequisitionItem {
  final int pid;
  final String pcode;
  final String pname;
  final String unit;
  final String spec;
  final double qty;
  final double pickedQty;
  final double stockQty;
  final double price;
  final String memo;

  const RequisitionItem({
    required this.pid,
    required this.pcode,
    required this.pname,
    this.unit = '',
    this.spec = '',
    required this.qty,
    this.pickedQty = 0,
    this.stockQty = 0,
    this.price = 0,
    this.memo = '',
  });

  factory RequisitionItem.fromJson(Map<String, dynamic> j) => RequisitionItem(
        pid: (j['pid'] as num?)?.toInt() ?? 0,
        pcode: (j['pcode'] ?? j['code'] ?? '').toString(),
        pname: (j['pname'] ?? j['name'] ?? '').toString(),
        unit: (j['unit'] ?? '').toString(),
        spec: (j['spec'] ?? '').toString(),
        qty: (j['qty'] as num?)?.toDouble() ?? 0,
        pickedQty: (j['picked_qty'] as num?)?.toDouble() ?? 0,
        stockQty: (j['stock_qty'] as num?)?.toDouble() ?? 0,
        price: (j['price'] as num?)?.toDouble() ?? 0,
        memo: (j['memo'] ?? '').toString(),
      );

  Map<String, dynamic> toJson() => {
        'pid': pid,
        'pcode': pcode,
        'pname': pname,
        'unit': unit,
        'spec': spec,
        'qty': qty,
        'picked_qty': pickedQty,
        'stock_qty': stockQty,
        'price': price,
        'memo': memo,
      };
}

class RequisitionLog {
  final String action;
  final String status;
  final String fromStatus;
  final String toStatus;
  final String username;
  final String realname;
  final String memo;
  final String createdAt;

  const RequisitionLog({
    required this.action,
    required this.status,
    this.fromStatus = '',
    this.toStatus = '',
    this.username = '',
    this.realname = '',
    this.memo = '',
    this.createdAt = '',
  });

  factory RequisitionLog.fromJson(Map<String, dynamic> j) => RequisitionLog(
        action: (j['action'] ?? '').toString(),
        status: (j['status'] ?? '').toString(),
        fromStatus: (j['from_status'] ?? '').toString(),
        toStatus: (j['to_status'] ?? '').toString(),
        username: (j['username'] ?? '').toString(),
        realname: (j['realname'] ?? '').toString(),
        memo: (j['memo'] ?? '').toString(),
        createdAt: (j['created_at'] ?? '').toString(),
      );
}

class Requisition {
  final String num;
  final String workOrder;
  final String dept;
  final String applicant;
  final String warehouse;
  final String status;
  final String memo;
  final String productionNum;
  final String createdAt;
  final List<RequisitionItem> items;
  final List<String>? allowedActions;
  final List<RequisitionLog> logs;

  const Requisition({
    required this.num,
    required this.workOrder,
    required this.dept,
    required this.applicant,
    required this.warehouse,
    required this.status,
    this.memo = '',
    this.productionNum = '',
    this.createdAt = '',
    this.items = const [],
    this.allowedActions,
    this.logs = const [],
  });

  factory Requisition.fromJson(Map<String, dynamic> j) => Requisition(
        num: (j['num'] ?? '').toString(),
        workOrder: (j['work_order'] ?? j['workOrder'] ?? '').toString(),
        dept: (j['dept'] ?? '').toString(),
        applicant: (j['applicant'] ?? '').toString(),
        warehouse: (j['warehouse'] ?? '').toString(),
        status: (j['status'] ?? '待车间审批').toString(),
        memo: (j['memo'] ?? '').toString(),
        productionNum: (j['production_num'] ?? '').toString(),
        createdAt: (j['created_at'] ?? j['mdate'] ?? '').toString(),
        items: ((j['items'] as List?) ?? const [])
            .whereType<Map>()
            .map((e) => RequisitionItem.fromJson(Map<String, dynamic>.from(e)))
            .toList(),
        allowedActions: ((j['allowed_actions'] as List?) ?? const []).map((e) => e.toString()).toList(),
        logs: ((j['logs'] as List?) ?? const [])
            .whereType<Map>()
            .map((e) => RequisitionLog.fromJson(Map<String, dynamic>.from(e)))
            .toList(),
      );

  Requisition copyWith({String? status, String? productionNum}) => Requisition(
        num: num,
        workOrder: workOrder,
        dept: dept,
        applicant: applicant,
        warehouse: warehouse,
        status: status ?? this.status,
        memo: memo,
        productionNum: productionNum ?? this.productionNum,
        createdAt: createdAt,
        items: items,
        allowedActions: allowedActions,
        logs: logs,
      );

  static const statusFlow = [
    '待车间审批',
    '待仓库审核',
    '待拣料',
    '待交接',
    '待过账',
    '已过账',
    '已归档',
  ];

  List<String> get effectiveActions {
    if (allowedActions != null) return allowedActions!;
    switch (status) {
      case '待领料人':
        return ['edit', 'delete', 'resubmit'];
      case '待车间审批':
        return ['workshop-approve', 'return-applicant'];
      case '待仓库审核':
        return ['warehouse-review', 'return-prev', 'return-applicant'];
      case '待拣料':
        return ['pick', 'return-prev', 'return-applicant'];
      case '待交接':
        return ['handover', 'return-prev', 'return-applicant'];
      case '待过账':
        return ['post', 'return-prev', 'return-applicant'];
      default:
        return [];
    }
  }

  String get statusHint {
    switch (status) {
      case '待领料人':
        return '已退回，等待领料人重新提交';
      case '待车间审批':
        return '等待班组长/主任审批';
      case '待仓库审核':
        return '等待仓管核对库存和批次';
      case '待拣料':
        return '等待仓库拣料备料';
      case '待交接':
        return '等待领料员和仓管交接确认';
      case '待过账':
        return '等待系统过账并生成生产领料单';
      case '已过账':
        return '已扣减库存，生产领料单已生成';
      case '已归档':
        return '单据已归档';
      case '已驳回':
        return '单据已驳回';
      default:
        return '';
    }
  }
}
