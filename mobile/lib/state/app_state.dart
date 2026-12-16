import 'package:flutter/foundation.dart';

import '../models/requisition.dart';
import '../services/api_client.dart';

class AppState extends ChangeNotifier {
  final ApiClient api;
  AppState({ApiClient? client}) : api = client ?? ApiClient();
  int _stockRequest = 0;
  bool demo = false;
  bool busy = false;
  String? error;
  String? username;
  String? realname;
  List<Requisition> requisitions = [];
  List<Product> products = [];
  List<Warehouse> warehouses = [];
  List<Department> departments = [];
  Map<int, double> stockByPid = {};

  static const demoStock = <int, double>{
    18: 94800,
    23: 2040,
    80: 1842,
    123: 31650,
  };

  static const demoProducts = [
    Product(id: 18, code: 'YL009', name: '盐酸', unit: 'KG', spec: '30%'),
    Product(id: 23, code: 'YL014', name: '偶氮', unit: 'KG', spec: '98%'),
    Product(id: 80, code: 'BCP006', name: '右旋反式菊酰氯(BCP)', unit: 'KG', spec: '≥95%'),
    Product(id: 123, code: 'CP014', name: 'FD/四氟对苯二甲醇', unit: 'KG', spec: ''),
  ];

  static const demoWarehouses = [
    Warehouse(id: 4, name: '原料仓'),
    Warehouse(id: 5, name: '危化仓'),
    Warehouse(id: 9, name: '中间体（周转仓）'),
    Warehouse(id: 6, name: '成品仓'),
  ];

  static const demoDepartments = [
    Department(id: 10, name: '二车间'),
    Department(id: 11, name: '三车间'),
    Department(id: 13, name: '一车间东'),
    Department(id: 12, name: '多效车间'),
  ];

  void _clearSession() {
    _stockRequest++;
    demo = false;
    username = null;
    realname = null;
    api.token = null;
    requisitions = [];
    products = [];
    warehouses = [];
    departments = [];
    stockByPid = {};
    error = null;
  }

  void logout() {
    _clearSession();
    notifyListeners();
  }

  Future<bool> login(String baseUrl, String user, String pass) async {
    _clearSession();
    busy = true;
    error = null;
    notifyListeners();
    try {
      api.baseUrl = baseUrl;
      final data = await api.login(user, pass);
      api.token = (data['token'] ?? '').toString();
      if (api.token!.isEmpty) throw ApiException('登录未返回 token');
      await _loadMasterData();
      username = (data['username'] ?? user).toString();
      realname = (data['realname'] ?? data['username'] ?? user).toString();
      return true;
    } catch (e) {
      _clearSession();
      error = e.toString();
      return false;
    } finally {
      busy = false;
      notifyListeners();
    }
  }

  void enterDemo() {
    _clearSession();
    demo = true;
    username = 'demo';
    realname = '车间演示用户';
    products = List<Product>.from(demoProducts);
    warehouses = List<Warehouse>.from(demoWarehouses);
    departments = List<Department>.from(demoDepartments);
    requisitions = demoRequisitions();
    error = null;
    notifyListeners();
  }

  Future<void> loadStock(Warehouse warehouse) async {
    final request = ++_stockRequest;
    stockByPid = {};
    error = null;
    if (demo) {
      stockByPid = Map<int, double>.from(demoStock);
      notifyListeners();
      return;
    }
    notifyListeners();
    try {
      final rows = await api.stock(wid: warehouse.id);
      if (request != _stockRequest) return;
      stockByPid = {
        for (final row in rows)
          if (row['pid'] != null) (row['pid'] as num).toInt(): (row['qty'] as num?)?.toDouble() ?? 0,
      };
      notifyListeners();
    } catch (e) {
      if (request != _stockRequest) return;
      error = e.toString();
      stockByPid = {};
      notifyListeners();
    }
  }

  Future<void> _loadMasterData() async {
    try {
      final results = await Future.wait([
        api.products(),
        api.warehouses(),
        api.departments(),
      ]);
      products = results[0] as List<Product>;
      warehouses = results[1] as List<Warehouse>;
      departments = results[2] as List<Department>;
    } catch (e) {
      throw ApiException('基础资料加载失败，请重新登录重试。$e');
    }
  }

  Future<void> loadRequisitions() async {
    if (demo) {
      notifyListeners();
      return;
    }
    busy = true;
    error = null;
    notifyListeners();
    try {
      requisitions = await api.requisitions();
    } catch (e) {
      error = e.toString();
    } finally {
      busy = false;
      notifyListeners();
    }
  }

  Future<Requisition?> saveRequisition({
    Requisition? original,
    required String workOrder,
    required String dept,
    required String warehouse,
    required List<RequisitionItem> items,
    String memo = '',
  }) async {
    busy = true;
    error = null;
    notifyListeners();
    try {
      if (original != null && !original.effectiveActions.contains('edit')) {
        throw ApiException('当前申请不可修改');
      }
      late final Requisition r;
      if (demo) {
        r = Requisition(
          num: original?.num ?? 'SCQ20261127${(requisitions.length + 1).toString().padLeft(3, '0')}',
          workOrder: workOrder,
          dept: dept,
          applicant: original?.applicant ?? realname ?? '车间演示用户',
          warehouse: warehouse,
          status: original?.status ?? '待车间审批',
          memo: memo,
          createdAt: original?.createdAt ?? '2026-11-27 17:40',
          logs: original?.logs ?? const [],
          items: items,
        );
      } else {
        if (username == null || api.token == null) throw ApiException('请重新登录');
        r = await api.saveRequisition(
          originalNum: original?.num,
          workOrder: workOrder,
          dept: dept,
          warehouse: warehouse,
          items: items,
          memo: memo,
        );
      }
      final index = requisitions.indexWhere((x) => x.num == r.num);
      if (index < 0) {
        requisitions.insert(0, r);
      } else {
        requisitions[index] = r;
      }
      return r;
    } catch (e) {
      error = e.toString();
      return null;
    } finally {
      busy = false;
      notifyListeners();
    }
  }

  Future<bool> performAction(Requisition r, String action) async {
    if (!r.effectiveActions.contains(action) || action == 'edit' || action == 'delete') return false;
    busy = true;
    error = null;
    notifyListeners();
    try {
      if (demo) {
        final idx = requisitions.indexWhere((x) => x.num == r.num);
        if (idx >= 0) {
          final old = requisitions[idx];
          String? next;
          String? prodnum;
          switch (action) {
            case 'workshop-approve': next = '待仓库审核';
            case 'warehouse-review': next = '待拣料';
            case 'pick': next = '待交接';
            case 'handover': next = '待过账';
            case 'return-prev':
              next = {
                '待车间审批': '待领料人',
                '待仓库审核': '待车间审批',
                '待拣料': '待仓库审核',
                '待交接': '待拣料',
                '待过账': '待交接',
              }[old.status] ?? '待领料人';
            case 'return-applicant': next = '待领料人';
            case 'resubmit': next = '待车间审批';
            case 'post':
              next = '已过账';
              prodnum = old.num;
          }
          if (next != null) {
            requisitions[idx] = old.copyWith(status: next, productionNum: prodnum);
          }
        }
        return true;
      }
      await api.requisitionAction(r.num, action);
      final fresh = await api.requisitionDetail(r.num);
      final idx = requisitions.indexWhere((x) => x.num == r.num);
      if (idx >= 0) requisitions[idx] = fresh;
      return true;
    } catch (e) {
      error = e.toString();
      return false;
    } finally {
      busy = false;
      notifyListeners();
    }
  }

  Future<bool> deleteRequisition(Requisition r) async {
    if (!r.effectiveActions.contains('delete')) return false;
    busy = true;
    error = null;
    notifyListeners();
    try {
      if (!demo) await api.deleteRequisition(r.num);
      requisitions.removeWhere((x) => x.num == r.num);
      return true;
    } catch (e) {
      error = e.toString();
      return false;
    } finally {
      busy = false;
      notifyListeners();
    }
  }

  Future<bool> advance(Requisition r) async {
    final next = _nextStatus(r.status);
    if (next == null) return false;
    return performAction(r, _actionForStatus(r.status));
  }

  String? _nextStatus(String status) {
    switch (status) {
      case '待车间审批':
        return '待仓库审核';
      case '待仓库审核':
        return '待拣料';
      case '待拣料':
        return '待交接';
      case '待交接':
        return '待过账';
      case '待过账':
        return '已过账';
      default:
        return null;
    }
  }

  String _actionForStatus(String status) {
    switch (status) {
      case '待车间审批':
        return 'workshop-approve';
      case '待仓库审核':
        return 'warehouse-review';
      case '待拣料':
        return 'pick';
      case '待交接':
        return 'handover';
      case '待过账':
        return 'post';
      default:
        return 'action';
    }
  }

  static List<Requisition> demoRequisitions() => [
        const Requisition(
          num: 'SCQ20261127001',
          workOrder: 'MO20261127001',
          dept: '二车间',
          applicant: '龙世国',
          warehouse: '中间体（周转仓）',
          status: '待车间审批',
          createdAt: '2026-11-27 09:12',
          items: [
            RequisitionItem(pid: 80, pcode: 'BCP006', pname: '右旋反式菊酰氯(BCP)', unit: 'KG', spec: '≥95%', qty: 200, stockQty: 1842),
          ],
        ),
        const Requisition(
          num: 'SCQ20261126008',
          workOrder: 'MO20261126008',
          dept: '一车间东',
          applicant: '詹涛',
          warehouse: '原料仓',
          status: '待仓库审核',
          createdAt: '2026-11-26 15:28',
          items: [
            RequisitionItem(pid: 18, pcode: 'YL009', pname: '盐酸', unit: 'KG', spec: '30%', qty: 500, stockQty: 94800),
          ],
        ),
        const Requisition(
          num: 'SCQ20261126007',
          workOrder: 'MO20261126007',
          dept: '三车间',
          applicant: '沈俊娜',
          warehouse: '危化仓',
          status: '待交接',
          createdAt: '2026-11-26 11:06',
          items: [
            RequisitionItem(pid: 23, pcode: 'YL014', pname: '偶氮', unit: 'KG', spec: '98%', qty: 120, stockQty: 2040),
          ],
        ),
        const Requisition(
          num: 'SCQ20261125002',
          workOrder: 'MO20261125002',
          dept: '二车间',
          applicant: '龙世国',
          warehouse: '中间体（周转仓）',
          status: '已过账',
          productionNum: 'SCQ20261125002',
          createdAt: '2026-11-25 10:20',
          items: [
            RequisitionItem(pid: 80, pcode: 'BCP006', pname: '右旋反式菊酰氯(BCP)', unit: 'KG', spec: '≥95%', qty: 80, stockQty: 1842),
          ],
        ),
      ];
}
