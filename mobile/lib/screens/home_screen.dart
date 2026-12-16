import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../state/app_state.dart';
import 'requisition_form_screen.dart';
import 'requisition_list_screen.dart';

class HomeScreen extends StatelessWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final app = context.watch<AppState>();
    final pending = app.requisitions.where((r) => r.status != '已过账' && r.status != '已归档').length;
    final posted = app.requisitions.where((r) => r.status == '已过账' || r.status == '已归档').length;
    return Scaffold(
      appBar: AppBar(
        title: const Text('车间领料'),
        actions: [
          if (app.demo)
            const Padding(
              padding: EdgeInsets.only(right: 8),
              child: Chip(label: Text('演示模式'), visualDensity: VisualDensity.compact),
            ),
          IconButton(
            onPressed: () => _showAbout(context),
            icon: const Icon(Icons.info_outline),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: app.loadRequisitions,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Container(
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(
                gradient: const LinearGradient(colors: [Color(0xFF1D5A99), Color(0xFF3C83C6)]),
                borderRadius: BorderRadius.circular(16),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('你好，${app.realname ?? ''}', style: const TextStyle(color: Colors.white, fontSize: 22, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 6),
                  const Text('按流程完成领料，系统过账后自动生成生产领料单', style: TextStyle(color: Colors.white70)),
                  const SizedBox(height: 16),
                  Row(
                    children: [
                      _Stat(label: '进行中', value: '$pending'),
                      const SizedBox(width: 26),
                      _Stat(label: '已过账', value: '$posted'),
                    ],
                  ),
                ],
              ),
            ),
            const SizedBox(height: 18),
            const Text('七步流程', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            const _FlowLine(),
            const SizedBox(height: 20),
            _ActionCard(
              icon: Icons.add_box_outlined,
              color: const Color(0xFF1D5A99),
              title: '新建领料申请',
              subtitle: '选择生产工单、产品和数量',
              onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const RequisitionFormScreen())),
            ),
            const SizedBox(height: 10),
            _ActionCard(
              icon: Icons.list_alt,
              color: const Color(0xFF087F5B),
              title: '我的领料单',
              subtitle: '查看全部状态和审批进度',
              onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const RequisitionListScreen(title: '我的领料单'))),
            ),
            const SizedBox(height: 10),
            _ActionCard(
              icon: Icons.fact_check_outlined,
              color: const Color(0xFFB35C00),
              title: '待车间审批',
              subtitle: '班组长/主任审批数量和限额',
              onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const RequisitionListScreen(title: '待车间审批', initialStatus: '待车间审批'))),
            ),
            const SizedBox(height: 10),
            _ActionCard(
              icon: Icons.warehouse_outlined,
              color: const Color(0xFF5F3DC4),
              title: '仓库审核 / 拣料',
              subtitle: '核对库存、批次并准备物料',
              onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const RequisitionListScreen(title: '仓库审核 / 拣料', initialStatus: '待仓库审核'))),
            ),
            const SizedBox(height: 10),
            _ActionCard(
              icon: Icons.handshake_outlined,
              color: const Color(0xFFC2255C),
              title: '交接 / 过账',
              subtitle: '双方签字确认，系统过账生成生产领料单',
              onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const RequisitionListScreen(title: '待交接 / 过账', initialStatus: '待交接'))),
            ),
            const SizedBox(height: 24),
            Center(
              child: TextButton.icon(
                onPressed: () => _logout(context, app),
                icon: const Icon(Icons.logout),
                label: const Text('退出登录'),
              ),
            ),
          ],
        ),
      ),
    );
  }

  void _logout(BuildContext context, AppState app) {
    app.logout();
  }

  void _showAbout(BuildContext context) {
    showDialog(
      context: context,
      builder: (_) => AlertDialog(
        title: const Text('领料流程说明'),
        content: const Text(
          '申请 → 车间审批 → 仓库审核 → 拣料备料 → 领发交接 → 系统过账 → 单据归档\n\n'
          '前面六步都不扣库存，只有“系统过账”才扣库存并生成生产领料单。',
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(context), child: const Text('知道了'))],
      ),
    );
  }
}

class _Stat extends StatelessWidget {
  final String label;
  final String value;
  const _Stat({required this.label, required this.value});
  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(value, style: const TextStyle(color: Colors.white, fontSize: 24, fontWeight: FontWeight.bold)),
        Text(label, style: const TextStyle(color: Colors.white70, fontSize: 12)),
      ],
    );
  }
}

class _FlowLine extends StatelessWidget {
  const _FlowLine();
  @override
  Widget build(BuildContext context) {
    const steps = ['申请', '车间审批', '仓库审核', '拣料', '交接', '过账', '归档'];
    return Wrap(
      spacing: 6,
      runSpacing: 6,
      children: [
        for (var i = 0; i < steps.length; i++)
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
            decoration: BoxDecoration(
              color: i == 5 ? const Color(0xFFFFE8CC) : Colors.white,
              borderRadius: BorderRadius.circular(20),
              border: Border.all(color: i == 5 ? const Color(0xFFE8892D) : const Color(0xFFD8E1EC)),
            ),
            child: Text('${i + 1}. ${steps[i]}', style: const TextStyle(fontSize: 12)),
          ),
      ],
    );
  }
}

class _ActionCard extends StatelessWidget {
  final IconData icon;
  final Color color;
  final String title;
  final String subtitle;
  final VoidCallback onTap;
  const _ActionCard({required this.icon, required this.color, required this.title, required this.subtitle, required this.onTap});
  @override
  Widget build(BuildContext context) {
    return Card(
      elevation: 0,
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Row(
            children: [
              Container(
                width: 44,
                height: 44,
                decoration: BoxDecoration(color: color.withOpacity(0.12), borderRadius: BorderRadius.circular(12)),
                child: Icon(icon, color: color),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(title, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
                    const SizedBox(height: 3),
                    Text(subtitle, style: const TextStyle(fontSize: 12, color: Colors.black54)),
                  ],
                ),
              ),
              const Icon(Icons.chevron_right, color: Colors.black38),
            ],
          ),
        ),
      ),
    );
  }
}
