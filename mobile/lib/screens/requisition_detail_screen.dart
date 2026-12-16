import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../models/requisition.dart';
import '../state/app_state.dart';
import 'requisition_list_screen.dart';
import 'requisition_form_screen.dart';

class RequisitionDetailScreen extends StatelessWidget {
  final String num;
  const RequisitionDetailScreen({super.key, required this.num});

  @override
  Widget build(BuildContext context) {
    final app = context.watch<AppState>();
    Requisition? r;
    for (final x in app.requisitions) {
      if (x.num == num) {
        r = x;
        break;
      }
    }
    if (r == null) {
      return Scaffold(appBar: AppBar(title: const Text('领料单详情')), body: const Center(child: Text('单据不存在')));
    }
    final req = r;
    final color = statusColor(req.status);
    return Scaffold(
      appBar: AppBar(title: const Text('领料单详情')),
      body: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          Card(
            elevation: 0,
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(child: Text(req.num, style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold))),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                        decoration: BoxDecoration(color: color.withOpacity(0.12), borderRadius: BorderRadius.circular(20)),
                        child: Text(req.status, style: TextStyle(color: color, fontWeight: FontWeight.w600)),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Text(req.statusHint, style: TextStyle(color: color, fontSize: 13)),
                  const Divider(height: 24),
                  _row('生产工单', req.workOrder),
                  _row('领料部门', req.dept),
                  _row('申请人', req.applicant),
                  _row('领料仓库', req.warehouse),
                  _row('申请时间', req.createdAt),
                  if (req.memo.isNotEmpty) _row('备注', req.memo),
                  if (req.productionNum.isNotEmpty) _row('生产领料单号', req.productionNum, valueColor: const Color(0xFF087F5B)),
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          Card(
            elevation: 0,
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('领料明细', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 6),
                  for (final it in req.items)
                    ListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      leading: const Icon(Icons.inventory_2_outlined, size: 20),
                      title: Text('${it.pcode}  ${it.pname}'),
                      subtitle: Text('${it.spec.isEmpty ? it.unit : '${it.spec} · ${it.unit}'}　库存 ${it.stockQty}'),
                      trailing: Text('${it.qty}', style: const TextStyle(fontWeight: FontWeight.bold)),
                    ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          Card(
            elevation: 0,
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('流程进度', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 10),
                  ...Requisition.statusFlow.map((s) {
                    final passed = _index(s) <= _index(req.status);
                    final current = s == req.status;
                    return Padding(
                      padding: const EdgeInsets.symmetric(vertical: 4),
                      child: Row(
                        children: [
                          Icon(
                            passed ? Icons.check_circle : Icons.radio_button_unchecked,
                            size: 18,
                            color: current ? color : (passed ? const Color(0xFF087F5B) : Colors.black26),
                          ),
                          const SizedBox(width: 8),
                          Text(s, style: TextStyle(fontWeight: current ? FontWeight.bold : FontWeight.normal, color: current ? color : Colors.black87)),
                        ],
                      ),
                    );
                  }),
                ],
              ),
            ),
          ),
          if (req.logs.isNotEmpty) ...[
            const SizedBox(height: 12),
            Card(
              elevation: 0,
              child: Padding(
                padding: const EdgeInsets.all(14),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text('审核 / 交接记录', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                    const SizedBox(height: 8),
                    ...req.logs.map((log) => Padding(
                          padding: const EdgeInsets.symmetric(vertical: 5),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              const Icon(Icons.check_circle_outline, size: 16, color: Color(0xFF087F5B)),
                              const SizedBox(width: 8),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text('${_actionText(log.action)}  ${log.realname.isEmpty ? log.username : log.realname}',
                                        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                                    Text('${log.fromStatus.isEmpty ? '' : '${log.fromStatus} → '}${log.toStatus}  ${log.createdAt}',
                                        style: const TextStyle(fontSize: 11, color: Colors.black45)),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        )),
                  ],
                ),
              ),
            ),
          ],
          const SizedBox(height: 16),
          if (req.effectiveActions.isNotEmpty)
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: req.effectiveActions.map((action) {
                final isDanger = action == 'delete' || action == 'return-applicant' || action == 'return-prev';
                final isMain = action == 'workshop-approve' || action == 'warehouse-review' || action == 'pick' || action == 'handover' || action == 'post';
                return isMain
                    ? FilledButton.icon(
                        onPressed: app.busy ? null : () => _perform(context, app, req, action),
                        icon: Icon(action == 'post' ? Icons.post_add : Icons.arrow_forward),
                        label: Text(_actionText(action)),
                      )
                    : OutlinedButton.icon(
                        onPressed: app.busy ? null : () => _perform(context, app, req, action),
                        icon: Icon(action == 'edit' ? Icons.edit_outlined : isDanger ? Icons.keyboard_return : Icons.refresh),
                        label: Text(_actionText(action)),
                        style: OutlinedButton.styleFrom(foregroundColor: isDanger ? Colors.redAccent : null),
                      );
              }).toList(),
            ),
          if (req.status == '已过账')
            Container(
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(color: const Color(0xFFE8F7EE), borderRadius: BorderRadius.circular(10)),
              child: const Text('已过账：库存已扣减，生产领料单已生成，可在进销存「生产领料查询」查看。', style: TextStyle(color: Color(0xFF087F5B))),
            ),
          const SizedBox(height: 20),
        ],
      ),
    );
  }

  static int _index(String status) => Requisition.statusFlow.indexOf(status);

  static String _actionText(String action) {
    switch (action) {
      case 'workshop-approve': return '车间审批通过';
      case 'warehouse-review': return '仓库审核通过';
      case 'pick': return '确认拣料备料';
      case 'handover': return '交接完成';
      case 'post': return '系统过账';
      case 'return-prev': return '退回上一步';
      case 'return-applicant': return '退回领料人';
      case 'resubmit': return '重新提交';
      case 'edit': return '修改申请';
      case 'delete': return '删除申请';
      default: return action;
    }
  }

  Future<void> _perform(BuildContext context, AppState app, Requisition r, String action) async {
    if (action == 'edit') {
      await Navigator.push(context, MaterialPageRoute(builder: (_) => RequisitionFormScreen(original: r)));
      return;
    }
    bool ok;
    if (action == 'delete') {
      ok = await app.deleteRequisition(r);
    } else {
      ok = await app.performAction(r, action);
    }
    if (!context.mounted) return;
    if (ok && action == 'delete') Navigator.pop(context);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(ok ? '操作成功' : (app.error ?? '操作失败'))),
    );
  }

  Widget _row(String label, String value, {Color? valueColor}) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(width: 86, child: Text(label, style: const TextStyle(color: Colors.black54))),
          Expanded(child: Text(value.isEmpty ? '-' : value, style: TextStyle(color: valueColor ?? Colors.black87))),
        ],
      ),
    );
  }
}
