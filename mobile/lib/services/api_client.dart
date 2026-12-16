import 'dart:convert';

import 'package:http/http.dart' as http;

import '../models/requisition.dart';

class ApiException implements Exception {
  final String message;
  ApiException(this.message);
  @override
  String toString() => message;
}

class ApiClient {
  String baseUrl;
  String? token;

  ApiClient({this.baseUrl = ''});

  Uri _uri(String path) => Uri.parse('${baseUrl.replaceAll(RegExp(r'/+$'), '')}/$path');

  Map<String, String> get _headers => {
        'Content-Type': 'application/json',
        if (token != null && token!.isNotEmpty) 'Authorization': 'Bearer $token',
      };

  dynamic _decode(http.Response r) {
    final body = r.body.isEmpty ? '{}' : r.body;
    dynamic data;
    try {
      data = jsonDecode(body);
    } catch (_) {
      data = body;
    }
    if (r.statusCode < 200 || r.statusCode >= 300) {
      final msg = data is Map ? (data['detail'] ?? data['message'] ?? data) : data;
      throw ApiException('请求失败 ${r.statusCode}: $msg');
    }
    return data;
  }

  Future<Map<String, dynamic>> login(String username, String password) async {
    final r = await http.post(
      _uri('api/login'),
      headers: _headers,
      body: jsonEncode({'username': username, 'password': password}),
    );
    final data = _decode(r);
    if (data is! Map) throw ApiException('登录返回格式错误');
    return Map<String, dynamic>.from(data);
  }

  Future<List<Product>> products() async {
    final r = await http.get(_uri('api/products'), headers: _headers);
    final data = _decode(r);
    if (data is! List) throw ApiException('商品资料格式错误');
    return data.whereType<Map>().map((e) => Product.fromJson(Map<String, dynamic>.from(e))).toList();
  }

  Future<List<Warehouse>> warehouses() async {
    final r = await http.get(_uri('api/warehouses'), headers: _headers);
    final data = _decode(r);
    if (data is! List) throw ApiException('仓库资料格式错误');
    return data.whereType<Map>().map((e) => Warehouse.fromJson(Map<String, dynamic>.from(e))).toList();
  }

  Future<List<Department>> departments() async {
    final r = await http.get(_uri('api/departments'), headers: _headers);
    final data = _decode(r);
    if (data is! List) throw ApiException('部门资料格式错误');
    return data.whereType<Map>().map((e) => Department.fromJson(Map<String, dynamic>.from(e))).toList();
  }

  Future<List<Map<String, dynamic>>> stock({required int wid}) async {
    final r = await http.get(_uri('api/stock?wid=$wid'), headers: _headers);
    final data = _decode(r);
    if (data is! List) return [];
    return data.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList();
  }

  Future<List<Requisition>> requisitions({String? status}) async {
    final q = status == null || status.isEmpty ? '' : '?status=${Uri.encodeQueryComponent(status)}';
    final r = await http.get(_uri('api/mobile/requisitions$q'), headers: _headers);
    final data = _decode(r);
    if (data is! List) return [];
    return data.whereType<Map>().map((e) => Requisition.fromJson(Map<String, dynamic>.from(e))).toList();
  }

  Future<Requisition> saveRequisition({
    String? originalNum,
    required String workOrder,
    required String dept,
    required String warehouse,
    required List<RequisitionItem> items,
    String memo = '',
  }) async {
    final body = jsonEncode({
      'work_order': workOrder,
      'dept': dept,
      'warehouse': warehouse,
      'memo': memo,
      'items': items.map((e) => e.toJson()).toList(),
    });
    const path = 'api/mobile/requisitions';
    final r = originalNum == null
        ? await http.post(_uri(path), headers: _headers, body: body)
        : await http.put(_uri('$path/${Uri.encodeComponent(originalNum)}'), headers: _headers, body: body);
    final data = _decode(r);
    if (data is Map && data['num'] != null && (originalNum == null || data['num'] == originalNum)) {
      return Requisition.fromJson(Map<String, dynamic>.from(data));
    }
    throw ApiException('保存领料申请返回格式错误');
  }

  Future<Requisition> requisitionDetail(String num) async {
    final r = await http.get(_uri('api/mobile/requisitions/${Uri.encodeComponent(num)}'), headers: _headers);
    final data = _decode(r);
    if (data is Map) return Requisition.fromJson(Map<String, dynamic>.from(data));
    throw ApiException('领料单详情格式错误');
  }

  Future<void> requisitionAction(String num, String action, {Map<String, dynamic>? body}) async {
    final r = await http.post(
      _uri('api/mobile/requisitions/${Uri.encodeComponent(num)}/$action'),
      headers: _headers,
      body: jsonEncode(body ?? {}),
    );
    _decode(r);
  }

  Future<void> deleteRequisition(String num) async {
    final r = await http.delete(_uri('api/mobile/requisitions/${Uri.encodeComponent(num)}'), headers: _headers);
    _decode(r);
  }
}
