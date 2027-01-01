import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:http/http.dart' as http;

import 'business.dart';

String issueRequestId() {
  final random = Random.secure();
  return base64Url.encode(List.generate(16, (_) => random.nextInt(256)));
}

const _orderSources = {
  'porder/purchase': (key: 'purchase_order', prefix: 'CGD'),
  'porder/sale': (key: 'sale_order', prefix: 'XSD'),
  'quote': (key: 'quote', prefix: 'BJ'),
};

bool _matchesTrail(Object? entries, String number, String type) =>
    entries == null ||
    entries is List &&
        entries.every(
          (r) =>
              r is Data &&
              (!r.containsKey('billnum') || r['billnum'] == number) &&
              (!r.containsKey('btype') || r['btype'] == type),
        );

bool _matchesWarehouses(Doc d, Data head, Data row) {
  final transfer = d.key == 'transfer';
  for (final key in [
    'wid',
    if (transfer) ...['wid_from', 'wid_to'],
  ]) {
    final id = head[key];
    if (id is! int || id <= 0 || row[key] != null && row[key] != id) {
      return false;
    }
  }
  return !transfer ||
      (head['wid'] == head['wid_from'] && head['wid'] != head['wid_to']);
}

bool _matchesTrade(Data result, Data body, String id, String kind) {
  final number = result['num'];
  final prefix = kind == 'sale' ? 'XS' : 'CG';
  // The server returns the discounted lines, before freight, fees and discount.
  return number is String &&
      RegExp('^$prefix[0-9]{11,}\$').hasMatch(number) &&
      (!result.containsKey('kind') || result['kind'] == kind) &&
      (!result.containsKey('request_id') || result['request_id'] == id) &&
      (!result.containsKey('billnum') || result['billnum'] == number) &&
      (!result.containsKey('audit') ||
          const {'待审核', '审批中', '已审核'}.contains(result['audit'])) &&
      result['total'] is num &&
      result['total'] == linesTotal(rows(body['items']));
}

bool _matchesOrder(
  Data result,
  Data body,
  String id,
  String key,
  String prefix,
) {
  final number = result['num'];
  final items = rows(body['items']);
  if (number is! String ||
      !RegExp('^$prefix[0-9]{11,}\$').hasMatch(number) ||
      result.containsKey('billnum') ||
      result['total'] != linesTotal(items)) {
    return false;
  }
  if (result.length == 2) return true; // Legacy direct response: num and total.
  final party = key == 'quote' ? 'customer' : 'partner';
  final saved = result['items'];
  if (result['request_id'] != id ||
      result['kind'] != key ||
      result['mdate'] != body['mdate'] ||
      result['wid'] != body['wid'] ||
      result[party] != body[party] ||
      result['memo'] != (body['memo'] ?? '') ||
      result['keyman'] != (body['keyman'] ?? '') ||
      saved is! List ||
      saved.length != items.length) {
    return false;
  }
  for (final (i, input) in items.indexed) {
    final row = saved[i];
    if (row is! Data ||
        row['pid'] != input['pid'] ||
        row['qty'] != input['qty'] ||
        row['price'] != input['price']) {
      return false;
    }
  }
  return true;
}

const _miscPrefixes = {
  'misc/misc_in': 'QTR',
  'misc/misc_out': 'QTC',
  'misc/scrt': 'TL',
  'misc/baoyi': 'BY',
  'misc/baosun': 'BS',
};

bool _matchesMisc(
  Data result,
  Data body,
  String id,
  String key,
  String prefix,
) {
  final number = result['num'];
  final items = rows(body['items']);
  if (number is! String ||
      !RegExp('^$prefix[0-9]{11,}\$').hasMatch(number) ||
      result['ok'] != 1 ||
      result.containsKey('billnum') ||
      result.containsKey('expected') && inventoryVersion(result) == null ||
      result['total'] != linesTotal(items)) {
    return false;
  }
  if (key == 'misc_in' || key == 'misc_out') {
    if (result['audit'] != '待审核' &&
        !(result['replayed'] == true && result['audit'] == '已审核')) {
      return false;
    }
  } else if (result['audit'] != '已审核' ||
      result.containsKey('status') && result['status'] != '已审核' ||
      result.containsKey('stock_applied') && result['stock_applied'] != 1) {
    return false;
  }
  // Only the minimal legacy response can omit the request and its lines.
  if (result.length == 4) return true;
  final saved = result['items'];
  final reason = body['reason'] ?? '';
  if (result['request_id'] != id ||
      result['kind'] != key ||
      result['mdate'] != body['mdate'] ||
      result['wid'] != body['wid'] ||
      result['plan_num'] != (key == 'scrt' ? s(body['plan_num']) : '') ||
      result['reason'] != reason ||
      result['partner'] !=
          (s(body['partner']).isEmpty ? reason : body['partner']) ||
      result['keyman'] != (body['keyman'] ?? '') ||
      saved is! List ||
      saved.length != items.length) {
    return false;
  }
  for (final (i, input) in items.indexed) {
    final row = saved[i];
    if (row is! Data ||
        row['pid'] != input['pid'] ||
        row['qty'] != input['qty'] ||
        row['price'] != (input['price'] ?? 0) ||
        row['memo'] != (input['memo'] ?? '')) {
      return false;
    }
  }
  return true;
}

bool _matchesDirectAmounts(Data head, Rows items) {
  for (final line in items) {
    final pid = line['pid'], qty = line['qty'], price = line['price'];
    if (pid is! int ||
        pid <= 0 ||
        qty is! num ||
        qty <= 0 ||
        price is! num ||
        price < 0 ||
        (line['discont'] ?? 100) != 100 ||
        line.containsKey('total') && line['total'] != subtotal(line)) {
      return false;
    }
  }
  return head['total'] == linesTotal(items);
}

bool _matchesCount(Data result, Data body, String id) {
  final number = result['num'];
  if (number is! String || !RegExp(r'^PD\d{11,}$').hasMatch(number)) {
    return false;
  }
  if (result.length == 1) return true; // Legacy direct response only.
  final saved = result['items'];
  final items = rows(body['items']);
  if (result['request_id'] != id ||
      result['kind'] != 'check' ||
      result['mdate'] != body['mdate'] ||
      result['wid'] != body['wid'] ||
      result['memo'] != (body['memo'] ?? '') ||
      (result['audit'] != '待审核' &&
          !(result['replayed'] == true && result['audit'] == '已审核')) ||
      saved is! List ||
      saved.length != items.length) {
    return false;
  }
  for (final (i, input) in items.indexed) {
    final row = saved[i];
    if (row is! Data ||
        row['pid'] != input['pid'] ||
        row['qty'] != input['qty']) {
      return false;
    }
  }
  return true;
}

bool _matchesTransfer(Data result, Data body, String id) {
  final number = result['num'];
  if (number is! String ||
      !RegExp(r'^DB\d{11,}$').hasMatch(number) ||
      result.containsKey('billnum') ||
      (result['keyman'] ?? '') != (body['keyman'] ?? '')) {
    return false;
  }
  if (result.length == 1) {
    return true; // Older servers only returned the number on creation.
  }
  final saved = result['items'];
  final items = rows(body['items']);
  if (result['request_id'] != id ||
      result['kind'] != 'transfer' ||
      result['mdate'] != body['mdate'] ||
      result['wid_from'] != body['wid_from'] ||
      result['wid_to'] != body['wid_to'] ||
      result['memo'] != (body['memo'] ?? '') ||
      (result['audit'] != '待审核' &&
          !(result['replayed'] == true && result['audit'] == '已审核')) ||
      saved is! List ||
      saved.length != items.length) {
    return false;
  }
  for (final (i, input) in items.indexed) {
    final row = saved[i];
    if (row is! Data ||
        row['pid'] != input['pid'] ||
        row['qty'] != input['qty'] ||
        row['memo'] != (input['memo'] ?? '')) {
      return false;
    }
  }
  return true;
}

bool _matchesProductionIn(Data result, Data body, String id, bool canRead) {
  final number = result['num'];
  if (number is! String || !RegExp(r'^SCR\d{11,}$').hasMatch(number)) {
    return false;
  }
  if (!result.containsKey('request_id') &&
      !result.containsKey('kind') &&
      !result.containsKey('replayed')) {
    return result['audit'] == '待审核'; // Direct response from an older server.
  }
  if (result['request_id'] != id ||
      result['kind'] != 'prod_in' ||
      result['mdate'] != body['mdate'] ||
      result['wid'] != body['wid'] ||
      result['plan_num'] != s(body['plan_num']) ||
      result['dept'] != s(body['dept']) ||
      !const {'待审核', '已审核'}.contains(result['audit'])) {
    return false;
  }
  final saved = result['items'];
  if (!canRead && result['replayed'] != true && saved == null) {
    return result['audit'] == '待审核';
  }
  final items = rows(body['items']);
  if (saved is! List || saved.length != items.length) return false;
  for (final (i, input) in items.indexed) {
    final row = saved[i];
    if (row is! Data ||
        row['pid'] != input['pid'] ||
        row['qty'] != input['qty'] ||
        row['price'] is! num ||
        row['price'] < 0 ||
        (amount(input['price']) > 0 && row['price'] != input['price'])) {
      return false;
    }
  }
  return result['total'] == linesTotal(rows(saved));
}

class DuplicateIssue extends Problem {
  const DuplicateIssue(super.message, this.confirmation);
  final String confirmation;
}

class InvalidSession extends Problem {
  const InvalidSession() : super('登录已过期，请重新登录');
}

// The original server travels inside the encrypted session, separate from
// the editable login fields. Only the server supplies current menu rights.
class SavedSession {
  const SavedSession._(
    this.origin,
    this.username,
    this._token,
    this._admin,
    this._reportsDisabled,
  );
  final String origin, username, _token;
  final bool? _admin;
  final bool _reportsDisabled;

  factory SavedSession.decode(String text) {
    try {
      final data = jsonDecode(text);
      if (data is Data &&
          data['origin'] is String &&
          serverOrigin(data['origin']) == data['origin'] &&
          data['username'] is String &&
          s(data['username']).isNotEmpty &&
          data['token'] is String &&
          RegExp(r'^mw\.[a-zA-Z0-9_-]+$').hasMatch(data['token']) &&
          data['admin'] is bool? &&
          data['reportsDisabled'] is bool) {
        return SavedSession._(
          data['origin'],
          data['username'],
          data['token'],
          data['admin'],
          data['reportsDisabled'],
        );
      }
    } on FormatException {
      throw const InvalidSession();
    } on Problem {
      throw const InvalidSession();
    }
    throw const InvalidSession();
  }
}

bool _privateAddress(String host) {
  final ip = InternetAddress.tryParse(host);
  if (ip == null) return false;
  if (ip.isLoopback) return true;
  final bytes = ip.rawAddress;
  if (ip.type == InternetAddressType.IPv6) return (bytes[0] & 0xfe) == 0xfc;
  return bytes[0] == 10 ||
      (bytes[0] == 172 && bytes[1] >= 16 && bytes[1] <= 31) ||
      (bytes[0] == 192 && bytes[1] == 168);
}

String serverOrigin(String input) {
  final text = input.trim();
  if (text.isEmpty) throw const Problem('请填写服务器地址');
  const invalid = Problem('请填写有效的服务器根地址，不要带网页路径或账号');
  if (RegExp(r'[\s\\@%?#]').hasMatch(text)) throw invalid;
  // Uri normalizes a schemeless :0 to an omitted port.
  if (RegExp(r':0*/?$').hasMatch(text)) {
    throw const Problem('请填写 1 到 65535 之间的端口号');
  }
  final explicit = text.contains('://');
  final uri = Uri.tryParse(explicit ? text : '//$text');
  if (uri == null ||
      !uri.hasAuthority ||
      uri.host.isEmpty ||
      uri.userInfo.isNotEmpty ||
      !{'', '/'}.contains(uri.path) ||
      (explicit && !{'http', 'https'}.contains(uri.scheme))) {
    throw invalid;
  }
  if (uri.hasPort && (uri.port < 1 || uri.port > 65535)) {
    throw const Problem('请填写 1 到 65535 之间的端口号');
  }
  if (RegExp(r'^[\d.]+$').hasMatch(uri.host) &&
      InternetAddress.tryParse(uri.host) == null) {
    throw invalid;
  }
  final local = _privateAddress(uri.host);
  if (uri.scheme == 'http' && !local) {
    throw const Problem('HTTP 仅限内网 IP，其他地址请使用 HTTPS');
  }
  if (!explicit) {
    return uri
        .replace(scheme: local && uri.port != 443 ? 'http' : 'https')
        .origin;
  }
  return uri.origin;
}

abstract class Api {
  Data user = {};
  bool? _loginAdmin;
  bool _reportsDisabled = false;
  int _refreshId = 0;
  String get accountType {
    if (demo) return '示例账号';
    final flag = user['is_admin'] ?? _loginAdmin;
    if (flag == null) return '已登录';
    return flag == 1 || flag == true ? '管理员' : '操作员';
  }

  List<Doc> get available =>
      catalog.where((d) => can(d.key) || can(d.key, 'write')).toList();

  String permissionLabel(Doc d) {
    if (!can(d.key)) return '仅新建';
    final rule = user['production']?[d.key];
    final labels = [
      '查询',
      if (can(d.key, 'write')) '新建',
      if (['scope', 'self'].contains(rule?['edit'])) '修改',
      if (rule?['audit'] == true) '审核',
      if (rule?['reverse'] == true) '反审核',
      if (['scope', 'self'].contains(rule?['delete'])) '删除',
    ];
    return labels.length == 1 ? '仅查询' : labels.join(' · ');
  }

  bool canProcess(Doc d) {
    if (!can(d.key)) return false;
    if (d.type == 'production' && user['production'] is Map) {
      return user['production'][d.key]?['audit'] == true;
    }
    return can(d.key, 'write') &&
        (d.review || (d.type == 'order' && can(d.target, 'write')));
  }

  bool canAct(
    Doc d,
    Data head,
    String action, {
    Object? review,
    Object? changes,
  }) {
    if (d.directMisc ||
        !can(d.key) ||
        (d.review && head['period_closed'] == true)) {
      return false;
    }
    if (d.stockReview) {
      final actions = head['actions'];
      return can(d.key, 'write') &&
          head['btype'] == d.stockType &&
          head['audit'] == '待审核' &&
          d.state(head) == '待审核' &&
          head['stock_applied'] == (d.postedInventory ? 1 : 0) &&
          inventoryVersion(head) != null &&
          const {'audit', 'delete'}.contains(action) &&
          actions is List &&
          actions.contains(action);
    }
    if (d.type == 'bill' && action == 'delete') {
      return can(d.key, 'write') &&
          head['audit'] == '待审核' &&
          d.state(head) == '待审核' &&
          changes is Data &&
          changes['delete'] is String &&
          RegExp(r'^[0-9a-f]{64}$').hasMatch(changes['delete']);
    }
    if (d.type == 'bill' &&
        const {'audit', 'recall', 'reverse'}.contains(action)) {
      final required = switch (d.state(head)) {
        '待审核' => 'audit',
        '审批中' => 'recall',
        _ => null,
      };
      return can(d.key, 'write') &&
          action == required &&
          review is Data &&
          review['action'] == action &&
          review['status'] == (action == 'audit' ? '已审核' : '待审核') &&
          review['expected'] is String &&
          RegExp(r'^[0-9a-f]{64}$').hasMatch(review['expected']);
    }
    if (d.type == 'production') {
      if (head.containsKey('ptype') && head['ptype'] != d.label) return false;
      if (user.containsKey('production') || head.containsKey('actions')) {
        final actions = head['actions'];
        return actions is List &&
            actions.contains(action) &&
            head['mobile_posted'] != true;
      }
    }
    return action != 'reverse' && action != 'edit' && can(d.key, 'write');
  }

  bool get demo => false;
  bool get productionViews => user['production_views'] == true;
  String get origin;
  Future<dynamic> get(String path, [Map<String, String> query = const {}]);
  Future<Data> post(String path, Data body, {String? expected});
  Future<Data> put(String path, Data body, {required String expected}) async =>
      throw const Problem('当前连接不支持修改');
  Future<Data> delete(String path, {String? expected}) async =>
      throw const Problem('当前连接不支持删除');
  String deleteImpact(Doc d, Data head, {Object? changes}) {
    if (!canAct(d, head, 'delete', changes: changes) ||
        head['audit'] != '待审核' ||
        d.state(head) != '待审核' ||
        head['mobile_posted'] == true ||
        (d.type == 'production' &&
            (head['unposted'] != true || inventoryVersion(head) == null))) {
      return '';
    }
    return s(user['delete_impact']?[d.key]);
  }

  void close() {}
  bool can(String key, [String verb = 'read']) {
    // Only legacy workspaces need the reports switch cached at login.
    if (verb == 'read' &&
        _reportsDisabled &&
        user['stock_report_scope_applied'] != true &&
        const {'check', 'transfer', 'baoyi', 'baosun'}.contains(key)) {
      return false;
    }
    final rights = user['rights'];
    final page = rights is Map ? rights[key] : null;
    final value = page is Map ? page[verb] : null;
    // Servers before 2.6.4 used integer 1 for administrator permissions.
    return value == true || (value is int && value == 1);
  }

  Rows get tasks =>
      rows(user['tasks'])
          .where((r) => docs.containsKey(r['key']) && can(r['key']))
          .toList();
  String get name => first([user['realname'], user['username']]);
  Future<void> refresh() async {
    final id = ++_refreshId;
    final Data result = await get('mobile/workspace');
    if (id != _refreshId) return;
    if (result['rights'] is! Map || s(result['username']).isEmpty) {
      throw const Problem('读取账号权限失败，请重新登录');
    }
    user = result;
  }

  Future<Rows> list(
    Doc d, {
    bool pending = false,
    bool mine = false,
    bool awaiting = false,
    String from = '',
    String to = '',
    String keyword = '',
  }) async {
    final production = d.type == 'production';
    final number = production ? productionNumber(keyword) : '';
    final allDates =
        production && (pending || mine || awaiting || number.isNotEmpty);
    if (mine && (!production || !productionViews)) {
      throw const Problem('当前服务端不支持本人待审查询');
    }
    if (pending && d.stockReview && !canProcess(d)) return [];
    final out = rows(
      await get(d.query, {
        if (pending && d.review) 'pending': '1',
        if (mine) 'mine': '1',
        if (awaiting && production) 'awaiting': '1',
        if (number.isNotEmpty) 'num': number,
        if (!allDates &&
            {
              'summary',
              'production',
              'moves',
              'misc',
              'transfer',
              'check',
            }.contains(d.type)) ...{
          'd1': from,
          'd2': to,
        },
        if (d.key == 'moves') 'kw': keyword,
      }),
    );
    if (!production) {
      if (!pending || !d.review) return out;
      return out
          .where((r) => r['period_closed'] != true && r['audit'] == '待审核')
          .toList();
    }
    return groupProductions(
      out
          .where(
            (row) =>
                (number.isEmpty || s(row['num']) == number) &&
                (!mine || row['operator'] == user['username']) &&
                (!(mine || pending || awaiting) || d.state(row) == '待审核') &&
                (!pending ||
                    (row['period_closed'] != true &&
                        (!productionViews || canAct(d, row, 'audit')))),
          )
          .toList(),
    );
  }

  Future<Data> options(Doc d) async =>
      d.type == 'master' ? {} : await get('mobile/options/${d.key}');
  Future<Rows> products(Doc d, dynamic wid, String kw) async => rows(
    await get('mobile/options/${d.key}/products', {
      'wid': s(wid),
      'kw': kw.trim(),
    }),
  );
  Future<Data> detail(Doc d, Data row) async {
    final id = Uri.encodeComponent(s(row['num']));
    if (d.lines) {
      final Data out = await get('${d.detailPath}/$id');
      final legacyBill = d.type == 'bill' && !out.containsKey('review');
      if (d.type == 'order' ||
          d.versionedInventory ||
          d.directMisc ||
          d.type == 'bill') {
        final number = row['num'], head = out['head'];
        // Older servers may supply approval history without any product rows.
        final items = out['items'] ?? (legacyBill ? const [] : null);
        final production = d.type == 'production';
        // Old read-only inventory details may omit the number on each line.
        final legacyMisc =
            d.stockReview &&
            head is Data &&
            head['actions'] == null &&
            head['expected'] == null;
        if (number is! String ||
            number.trim().isEmpty ||
            head is! Data ||
            head['num'] != number ||
            ((d.stockReview || d.directMisc) && head['btype'] != d.stockType) ||
            (production &&
                head.containsKey('ptype') &&
                head['ptype'] != d.label) ||
            items is! List ||
            (items.isEmpty && !legacyBill && d.key != 'check') ||
            items.any(
              (line) =>
                  line is! Data ||
                  ((!(production || legacyMisc) || line.containsKey('num')) &&
                      line['num'] != number),
            )) {
          throw const Problem('原单明细不匹配，请重新查询');
        }
        if ((d.postedInventory || d.directMisc) &&
            !_matchesWarehouses(d, head, row)) {
          throw const Problem('原单仓库不匹配，请重新查询');
        }
        if (d.key == 'transfer' &&
            row.containsKey('keyman') &&
            (row['keyman'] ?? '') != (head['keyman'] ?? '')) {
          throw const Problem('原单经手人不匹配，请重新查询');
        }
        if (d.directMisc &&
            (head['audit'] != '已审核' ||
                d.state(head) != '已审核' ||
                head.containsKey('status') && head['status'] != '已审核' ||
                head['stock_applied'] != 1 ||
                (d.key == 'scrt' &&
                    row.containsKey('plan_num') &&
                    s(row['plan_num']) != s(head['plan_num'])))) {
          throw const Problem('原单计划或过账状态不匹配，请重新查询');
        }
        if (d.directMisc && !_matchesDirectAmounts(head, rows(items))) {
          throw const Problem('原单数量或金额不匹配，请重新查询');
        }
        if ((d.stockReview || d.directMisc) &&
            !_matchesTrail(out['logs'], number, d.stockType)) {
          throw const Problem('原单流转记录不匹配，请重新查询');
        }
      }
      if (d.type == 'bill') {
        if (legacyBill) {
          out['steps'] = await get('approvals/$id');
          out['logs'] = await get('approval/logs/$id');
        }
        out['step'] = _tradeApproval(d, out);
      }
      return out;
    }
    if (d.funds) {
      final head = (await list(d))
          .where((r) => r['num'] == row['num'])
          .firstOrNull;
      if (head == null) throw const Problem('未找到这张单据');
      return {'head': head};
    }
    return {'head': row};
  }

  Future<Data> statement(Doc d, String name, String from, String to) async =>
      await get('finance/statement', {
        'kind': d.party,
        'partner': name,
        'd1': from,
        'd2': to,
      });

  Future<Data> _convert(Doc d, Data head) async {
    if (d.type != 'order' ||
        !can(d.key) ||
        !can(d.key, 'write') ||
        !can(d.target, 'write')) {
      throw const Problem('当前账号没有转单权限');
    }
    final kind = d.key == 'quote' ? 'quote' : d.target;
    final source = head['num'], day = user['today'], expected = head['total'];
    if (expected is! num ||
        !expected.isFinite ||
        s(source).isEmpty ||
        s(day).isEmpty) {
      throw const Problem('来源单据不完整，请刷新后核对');
    }
    final id = issueRequestId().replaceAll('=', '');
    final pattern = d.target == 'sale'
        ? RegExp(r'^XS\d{11,}$')
        : RegExp(r'^CG\d{11,}$');
    bool valid(Data row, {bool lookup = false}) {
      if (row['billnum'] is! String ||
          !pattern.hasMatch(row['billnum']) ||
          row.containsKey('num') ||
          row['total'] != expected) {
        return false;
      }
      if (row.length == 2) return !lookup;
      return row['replayed'] == true &&
          row['request_id'] == id &&
          row['kind'] == kind &&
          row['order_num'] == source &&
          row['mdate'] == day;
    }

    const unknown = Problem('转单结果未确认，请核对来源单及出入库记录。', uncertain: true);
    try {
      final result = await post(
        '${d.path}/${kind == 'quote' ? 'tosale' : 'tobill'}',
        {'num': source, 'mdate': day, 'request_id': id},
      );
      if (valid(result)) return result;
    } on Problem catch (e) {
      if (!e.uncertain) rethrow;
    }
    if (can(d.target) &&
        can(d.target, 'write') &&
        can(d.key) &&
        can(d.key, 'write')) {
      try {
        final row = await get('order-receipt/$kind', {'request_id': id});
        if (row is Data && valid(row, lookup: true)) return row;
      } on InvalidSession {
        rethrow;
      } on Problem {
        throw unknown;
      }
    }
    throw unknown;
  }

  Data? _tradeApproval(Doc d, Data detail) {
    final head = detail['head'], number = head['num'];
    final type = d.key == 'sale' ? '销售单' : '采购单';
    for (final field in ['steps', 'logs']) {
      if (!_matchesTrail(detail[field], number, type)) {
        throw const Problem('原单审批记录不匹配，请重新查询');
      }
    }
    if (!can(d.key) ||
        head['audit'] != '审批中' ||
        head['period_closed'] == true ||
        rows(detail['items']).isEmpty) {
      return null;
    }
    final current = rows(detail['steps'])
        .where((r) => r['status'] != '已审批')
        .firstOrNull;
    if (current == null ||
        current['status'] != '待审批' ||
        current['billnum'] != number ||
        current['btype'] != type ||
        current['id'] is! int ||
        current['id'] < 1 ||
        current['level'] is! int ||
        current['level'] < 1) {
      return null;
    }
    final assigned = tasks.any(
      (t) =>
          t['key'] == d.key &&
          t['num'] == number &&
          t['billnum'] == number &&
          t['btype'] == type &&
          t['status'] == '待审批' &&
          t['id'] == current['id'] &&
          t['level'] == current['level'],
    );
    return assigned ? current : null;
  }

  Future<Data> _approve(String id, Data step, Rows steps) async {
    final remaining = steps.where((s) => s['status'] != '已审批').length - 1;
    final result = await post('approve/$id', {
      for (final k in ['id', 'btype', 'level']) k: step[k],
    });
    if (result['ok'] != 1 ||
        result['remain'] is! int ||
        result['remain'] != remaining ||
        !result.containsKey('audit') ||
        result['audit'] != (remaining == 0 ? '已审核' : null)) {
      throw const Problem('审批结果未确认，请核对原单', uncertain: true);
    }
    return result;
  }

  Future<Data> _reviewBill(Doc d, String id, Data body) async {
    final result = await post('${d.detailPath}/$id/audit', {
      for (final k in ['status', 'action', 'expected']) k: body[k],
    });
    final states = body['action'] == 'audit' ? {'已审核', '审批中'} : {'待审核'};
    if (result['ok'] != 1 || !states.contains(result['status'])) {
      throw const Problem('操作结果未确认，请核对原单', uncertain: true);
    }
    return result;
  }

  Future<Data> _auditMisc(Doc d, String id, String expected) async {
    final result = await post('${d.detailPath}/$id/audit', {
      'status': '已审核',
    }, expected: expected);
    final updated = inventoryVersion(result);
    if (updated == null ||
        updated == expected ||
        ((d.postedInventory || result.containsKey('num')) &&
            result['num'] != Uri.decodeComponent(id)) ||
        (result.containsKey('unchanged') && result['unchanged'] != false) ||
        (result.containsKey('status') && result['status'] != '已审核') ||
        ((d.postedInventory || result.containsKey('audit')) &&
            result['audit'] != '已审核') ||
        (result.containsKey('stock_applied') && result['stock_applied'] != 1)) {
      throw const Problem('审核结果未确认，请返回查单。', uncertain: true);
    }
    return result;
  }

  Future<Data> action(Doc d, Data detail, String action) {
    if (d.directMisc) throw const Problem('该单据在手机上只可查看');
    if (d.review && detail['head']['period_closed'] == true) {
      throw const Problem('已结账，原单只读');
    }
    final num = detail['head']['num'];
    final expected = d.versionedInventory
        ? inventoryVersion(detail['head'])
        : null;
    if (d.versionedInventory && expected == null) {
      throw const Problem('请升级服务器后重新核对原单');
    }
    final id = Uri.encodeComponent(num);
    final Data? step = detail['step'];
    switch (action) {
      case 'delete':
        final changes = detail['changes'];
        if (deleteImpact(d, detail['head'], changes: changes).isEmpty) {
          throw const Problem('当前单据不可删除');
        }
        return delete(
          'mobile/document/${d.key}/$id',
          expected: d.type == 'bill' ? changes['delete'] : expected,
        );
      case 'convert':
        return _convert(d, detail['head']);
      case 'approve':
        if (demo) throw const Problem('示例模式不提交单据');
        if (d.type != 'bill' ||
            step == null ||
            !identical(step, _tradeApproval(d, detail))) {
          throw const Problem('审批步骤已失效，请重新查询');
        }
        return _approve(id, step, rows(detail['steps']));
      case 'audit':
      case 'reverse':
      case 'recall':
        if (d.type == 'bill') {
          if (!canAct(d, detail['head'], action, review: detail['review'])) {
            throw const Problem('购销审核状态已变化，请刷新原单并核对服务端版本');
          }
          return _reviewBill(d, id, detail['review']);
        }
        if (action == 'recall') throw const Problem('此单据不可撤回审批');
        if (d.versionedInventory && !canAct(d, detail['head'], action)) {
          throw const Problem('当前账号没有此单据的操作权限');
        }
        if (d.stockReview) return _auditMisc(d, id, expected!);
        return post('${d.detailPath}/$id/audit', {
          'status': action == 'audit' ? '已审核' : '待审核',
        }, expected: expected);
      default:
        throw const Problem('此操作不可用');
    }
  }
}

class ServerApi extends Api {
  ServerApi(String address, this.expired, {http.Client? client})
    : origin = serverOrigin(address),
      _client = client ?? http.Client();
  @override
  final String origin;
  final void Function() expired;
  final http.Client _client;
  String _token = '';
  bool _closed = false;

  Future<void> login(String username, String password) async {
    final data = await post('login', {
      'username': username.trim(),
      'password': password,
    });
    _token = s(data['token']);
    if (!_token.startsWith('mw.')) throw const Problem('请检查服务器是否支持移动端登录');
    final admin = data['is_admin'];
    _loginAdmin = admin == null ? null : admin == 1 || admin == true;
    final perms = data['perms'];
    _reportsDisabled =
        _loginAdmin != true && perms is Map && perms['reports'] == false;
    await refresh();
  }

  String exportSession() {
    if (_closed || _token.isEmpty || s(user['username']).isEmpty) {
      throw const InvalidSession();
    }
    return jsonEncode({
      'origin': origin,
      'username': user['username'],
      'token': _token,
      'admin': _loginAdmin,
      'reportsDisabled': _reportsDisabled,
    });
  }

  Future<void> resume(SavedSession saved) async {
    if (_closed || origin != saved.origin) throw const InvalidSession();
    _token = saved._token;
    _loginAdmin = saved._admin;
    _reportsDisabled = saved._reportsDisabled;
    await refresh();
    if (user['username'] != saved.username) throw const InvalidSession();
  }

  @override
  void close() {
    _closed = true;
    _token = '';
    _client.close();
  }

  @override
  Future<dynamic> get(String path, [Map<String, String> query = const {}]) =>
      _send('GET', path, query, null);
  @override
  Future<Data> post(String path, Data body, {String? expected}) async {
    if (expected != null) {
      final result = await _send('POST', path, {}, body, expected: expected);
      if (result['ok'] != 1) {
        throw const Problem('审核结果未确认，请返回查单。', uncertain: true);
      }
      if (result['unchanged'] == true) {
        throw const Problem('单据状态已变化，未重复操作');
      }
      return result;
    }
    if (path == 'production/out_batch') {
      final Data result = await _send('POST', path, {}, body);
      final number = result['num'];
      if (number is! String ||
          !RegExp(r'^SCQ\d+$').hasMatch(number) ||
          (result.containsKey('materials') &&
              result['materials'] != body['items'].length) ||
          (result.containsKey('request_id') &&
              result['request_id'] != body['request_id']) ||
          (result.containsKey('audit') &&
              result['audit'] != '待审核' &&
              !(result['replayed'] == true && result['audit'] == '已审核'))) {
        throw const Problem('领料结果未确认，请先核对原单。', uncertain: true);
      }
      return result;
    }
    final funds = const {
      'bank/bill',
      'fundbill',
      'income_expense',
    }.contains(path);
    final invoice = path == 'invoices';
    final returned = path == 'purchase_return' || path == 'sale_return';
    final incoming = path == 'production/in_batch';
    final order = _orderSources[path];
    final miscPrefix = _miscPrefixes[path];
    if (!funds &&
        !invoice &&
        !returned &&
        !incoming &&
        order == null &&
        miscPrefix == null &&
        path != 'check' &&
        path != 'transfer' &&
        path != 'purchase' &&
        path != 'sale') {
      return await _send('POST', path, {}, body);
    }
    final kindField = switch (path) {
      'income_expense' => 'ietype',
      'invoices' => 'itype',
      _ => 'btype',
    };
    final kind = s(body[kindField]);
    final key = funds || invoice
        ? catalog
              .where((d) => d.path == path && d.kind == kind)
              .firstOrNull
              ?.key
        : incoming
        ? 'prod_in'
        : miscPrefix != null
        ? path.split('/').last
        : order?.key ?? path;
    if (key == null) throw const Problem('未知财务单据类型');
    final expectedTotal = returned ? linesTotal(rows(body['items'])) : null;
    final prefix = path == 'sale_return' ? 'XT' : 'CT';
    bool validNumber(dynamic number) =>
        number is String &&
        number.trim().isNotEmpty &&
        (!invoice ||
            (key == 'c_inv' ? RegExp(r'^KP\d{11,}$') : RegExp(r'^GP\d{11,}$'))
                .hasMatch(number));
    final id = body['request_id'] ?? issueRequestId().replaceAll('=', '');
    bool validResult(Data result) => switch (path) {
      'sale' || 'purchase' => _matchesTrade(result, body, id, path),
      'production/in_batch' => _matchesProductionIn(result, body, id, can(key)),
      'transfer' => _matchesTransfer(result, body, id),
      'check' => _matchesCount(result, body, id),
      _ when order != null => _matchesOrder(
        result,
        body,
        id,
        key,
        order.prefix,
      ),
      _ when miscPrefix != null => _matchesMisc(
        result,
        body,
        id,
        key,
        miscPrefix,
      ),
      _ => validNumber(result['num']),
    };
    try {
      final Data result = await _send('POST', path, {}, {
        ...body,
        'request_id': id,
      });
      if (!validResult(result)) {
        throw const Problem('保存结果待核对，请先查询原单。', uncertain: true);
      }
      return result;
    } on Problem catch (e) {
      if (!e.uncertain || !can(key) || !can(key, 'write')) rethrow;
      // 旧服务器可能没有回执接口。只查询，不能自动重发开单请求。
      try {
        final lookup = switch (path) {
          'production/in_batch' => 'production/in-receipt',
          'transfer' || 'check' => '$path/receipt',
          'invoices' => 'invoices/receipt',
          _ when miscPrefix != null || order != null => '$path/receipt',
          _ => funds ? 'bank/receipt' : 'trade-receipt/$path',
        };
        final receipt = await get(lookup, {
          'request_id': id,
          if (funds) 'btype': kind,
          if (invoice) 'itype': kind,
        });
        if (receipt is Data &&
            receipt['request_id'] == id &&
            receipt['replayed'] == true &&
            validResult(receipt) &&
            (!invoice ||
                (receipt['itype'] == kind &&
                    receipt['mdate'] == body['mdate'] &&
                    receipt['partner'] == body['partner'] &&
                    receipt['amount'] is num &&
                    receipt['amount'] == body['amount'] &&
                    receipt['billnum'] == s(body['billnum']) &&
                    receipt['invoicenum'] == s(body['invoicenum']))) &&
            (!funds ||
                (receipt['btype'] == kind &&
                    receipt['amount'] is num &&
                    receipt['amount'] == body['amount'])) &&
            (!returned ||
                (receipt['kind'] == path &&
                    receipt['total'] == expectedTotal &&
                    RegExp('^$prefix[0-9]{11,}\$').hasMatch(receipt['num'])))) {
          return receipt;
        }
      } on InvalidSession {
        rethrow;
      } on Problem {
        throw e;
      }
      rethrow;
    }
  }

  @override
  Future<Data> put(String path, Data body, {required String expected}) async {
    final result = await _send('PUT', path, {}, body, expected: expected);
    if (result['ok'] != 1 ||
        result['num'] != Uri.decodeComponent(path.split('/').last)) {
      throw const Problem('修改结果未确认，请返回查单。', uncertain: true);
    }
    return result;
  }

  @override
  Future<Data> delete(String path, {String? expected}) async {
    final result = await _send('DELETE', path, {}, null, expected: expected);
    final posted =
        path.startsWith('mobile/document/transfer/') ||
        path.startsWith('mobile/document/check/');
    if (result['ok'] != 1 ||
        ((posted || result.containsKey('num')) &&
            result['num'] != Uri.decodeComponent(path.split('/').last))) {
      throw const Problem('删除结果未确认，请返回查单。', uncertain: true);
    }
    return result;
  }

  Future<dynamic> _send(
    String method,
    String path,
    Map<String, String> query,
    Data? body, {
    String? expected,
  }) async {
    if (_closed) throw const Problem('登录已结束');
    final base = Uri.parse('$origin/api/$path');
    final url = query.isEmpty
        ? base
        : base.replace(queryParameters: {...base.queryParameters, ...query});
    final req = http.Request(method, url)..followRedirects = false;
    req.headers['X-JXC-Client'] = 'mobile-web';
    if (expected != null) req.headers['X-JXC-Expected'] = expected;
    if (_token.isNotEmpty) req.headers['Authorization'] = 'Bearer $_token';
    if (body != null) {
      req.headers['Content-Type'] = 'application/json; charset=utf-8';
      req.bodyBytes = utf8.encode(jsonEncode(body));
    }
    final write = method != 'GET' && path != 'login' && path != 'logout';
    const unknown = Problem('未收到明确的提交结果，请先返回查单，避免重复提交。', uncertain: true);
    try {
      final response = await _client
          .send(req)
          .then(http.Response.fromStream)
          .timeout(const Duration(seconds: 30));
      final status = response.statusCode;
      if (status == 401 && _token.isNotEmpty) {
        if (!_closed) expired();
        throw const InvalidSession();
      }
      if (path == 'mobile/workspace' && status >= 500) {
        throw const Problem('服务器暂时不可用，请稍后重试');
      }
      if (write && (status >= 500 || status == 408)) throw unknown;
      final result = jsonDecode(utf8.decode(response.bodyBytes));
      if (status < 200 || status >= 300) {
        final msg = result is Data ? result['detail'] : null;
        final duplicate = response.headers.entries
            .where((e) => e.key.toLowerCase() == 'x-jxc-duplicate')
            .firstOrNull
            ?.value;
        if (path == 'production/out_batch' &&
            status == 409 &&
            duplicate != null &&
            duplicate.isNotEmpty &&
            msg is String) {
          throw DuplicateIssue(msg, duplicate);
        }
        throw Problem(
          msg is String
              ? msg
              : status == 401
              ? '账号或密码不正确'
              : '操作未完成，请检查权限和提交内容（$status）',
          stale: expected != null && {403, 404, 409}.contains(status),
        );
      }
      if (write && result is! Data) throw unknown;
      return result;
    } on Problem {
      rethrow;
    } catch (_) {
      throw write ? unknown : const Problem('连接失败，请检查网络和服务器地址');
    }
  }
}
