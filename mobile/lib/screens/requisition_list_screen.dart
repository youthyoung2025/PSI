import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../models/requisition.dart';
import '../state/app_state.dart';
import 'requisition_detail_screen.dart';

class RequisitionListScreen extends StatefulWidget {
  final String title;
  final String? initialStatus;
  const RequisitionListScreen({super.key, required this.title, this.initialStatus});

  @override
  State<RequisitionListScreen> createState() => _RequisitionListScreenState();
}

class _RequisitionListScreenState extends State<RequisitionListScreen> {
  String? _status;

  @override
  void initState() {
    super.initState();
    _status = widget.initialStatus;
    WidgetsBinding.instance.addPostFrameCallback((_) => context.read<AppState>().loadRequisitions());
  }

  @override
  Widget build(BuildContext context) {
    final app = context.watch<AppState>();
    final rows = app.requisitions.where((r) => _status == null || r.status == _status).toList();
    return Scaffold(
      appBar: AppBar(title: Text(widget.title)),
      body: Column(
        children: [
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.fromLTRB(12, 8, 12, 4),
            child: Row(
              children: [
                _chip(null, '全部', app),
                _chip('待领料人', '待领料人', app),
                _chip('待车间审批', '车间审批', app),
                _chip('待仓库审核', '仓库审核', app),
                _chip('待拣料', '拣料', app),
                _chip('待交接', '交接', app),
                _chip('待过账', '过账', app),
                _chip('已过账', '已过账', app),
              ],
            ),
          ),
          if (app.busy) const LinearProgressIndicator(minHeight: 2),
          if (app.error != null)
            Container(
              width: double.infinity,
              color: const Color(0xFFFFF2F0),
              padding: const EdgeInsets.all(10),
              child: Text(app.error!, style: const TextStyle(color: Color(0xFFB42318), fontSize: 12)),
            ),
          Expanded(
            child: RefreshIndicator(
              onRefresh: app.loadRequisitions,
              child: rows.isEmpty
                  ? ListView(children: const [SizedBox(height: 120), Center(child: Text('暂无领料单', style: TextStyle(color: Colors.black45)))])
                  : ListView.separated(
                      padding: const EdgeInsets.all(12),
                      itemCount: rows.length,
                      separatorBuilder: (_, __) => const SizedBox(height: 8),
                      itemBuilder: (context, i) => _card(context, rows[i]),
                    ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _chip(String? value, String label, AppState app) {
    final selected = _status == value;
    return Padding(
      padding: const EdgeInsets.only(right: 6),
      child: ChoiceChip(
        label: Text(label),
        selected: selected,
        onSelected: (_) => setState(() => _status = value),
      ),
    );
  }

  Widget _card(BuildContext context, Requisition r) {
    final color = statusColor(r.status);
    return Card(
      elevation: 0,
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => RequisitionDetailScreen(num: r.num))),
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(child: Text(r.num, style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15))),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
                    decoration: BoxDecoration(color: color.withOpacity(0.12), borderRadius: BorderRadius.circular(20)),
                    child: Text(r.status, style: TextStyle(color: color, fontSize: 12, fontWeight: FontWeight.w600)),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Text('工单：${r.workOrder}　部门：${r.dept}', style: const TextStyle(fontSize: 13, color: Colors.black87)),
              const SizedBox(height: 4),
              Text('仓库：${r.warehouse}　申请人：${r.applicant}', style: const TextStyle(fontSize: 13, color: Colors.black54)),
              const SizedBox(height: 6),
              Text(
                r.items.map((x) => '${x.pcode} ${x.pname} × ${x.qty}').join('、'),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 12, color: Colors.black45),
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Text(r.createdAt, style: const TextStyle(fontSize: 11, color: Colors.black38)),
                  const Spacer(),
                  Text(r.statusHint, style: TextStyle(fontSize: 11, color: color)),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

Color statusColor(String status) {
  switch (status) {
    case '待领料人':
      return const Color(0xFFB42318);
    case '待车间审批':
      return const Color(0xFFB35C00);
    case '待仓库审核':
      return const Color(0xFF6741D9);
    case '待拣料':
      return const Color(0xFF0B7285);
    case '待交接':
      return const Color(0xFFC2255C);
    case '待过账':
      return const Color(0xFFE8892D);
    case '已过账':
    case '已归档':
      return const Color(0xFF087F5B);
    case '已驳回':
      return const Color(0xFFB42318);
    default:
      return const Color(0xFF495057);
  }
}
