import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../models/requisition.dart';
import '../state/app_state.dart';

class RequisitionFormScreen extends StatefulWidget {
  final Requisition? original;
  const RequisitionFormScreen({super.key, this.original});

  @override
  State<RequisitionFormScreen> createState() => _RequisitionFormScreenState();
}

class _RequisitionFormScreenState extends State<RequisitionFormScreen> {
  final _workOrder = TextEditingController();
  final _memo = TextEditingController();
  final _qty = TextEditingController(text: '1');
  Product? _product;
  Department? _dept;
  Warehouse? _warehouse;
  final List<RequisitionItem> _items = [];

  @override
  void initState() {
    super.initState();
    final r = widget.original;
    if (r == null) return;
    final app = context.read<AppState>();
    _workOrder.text = r.workOrder;
    _memo.text = r.memo;
    _dept = app.departments.where((d) => d.name == r.dept).firstOrNull;
    _warehouse = app.warehouses.where((w) => w.name == r.warehouse).firstOrNull;
    _items.addAll(r.items);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _warehouse != null) app.loadStock(_warehouse!);
    });
  }

  @override
  void dispose() {
    _workOrder.dispose();
    _memo.dispose();
    _qty.dispose();
    super.dispose();
  }

  void _addItem() {
    if (_product == null) {
      _toast('请先选择产品');
      return;
    }
    if (_warehouse == null) {
      _toast('请先选择领料仓库');
      return;
    }
    final qty = double.tryParse(_qty.text.trim()) ?? 0;
    if (!qty.isFinite || qty <= 0) {
      _toast('请输入有效数量');
      return;
    }
    final available = context.read<AppState>().stockByPid[_product!.id] ?? 0;
    final existing = _items.indexWhere((x) => x.pid == _product!.id);
    final already = existing >= 0 ? _items[existing].qty : 0;
    if (already + qty > available) {
      _toast('库存不足：${_product!.name} 现有 $available，申请 ${already + qty}');
      return;
    }
    setState(() {
      if (existing >= 0) {
        final old = _items[existing];
        _items[existing] = _withQuantity(old, old.qty + qty, available);
      } else {
        _items.add(RequisitionItem(
          pid: _product!.id,
          pcode: _product!.code,
          pname: _product!.name,
          unit: _product!.unit,
          spec: _product!.spec,
          qty: qty,
          stockQty: available,
        ));
      }
      _qty.text = '1';
    });
  }

  RequisitionItem _withQuantity(RequisitionItem old, double qty, double available) =>
      RequisitionItem(pid: old.pid, pcode: old.pcode, pname: old.pname,
          unit: old.unit, spec: old.spec, qty: qty, stockQty: available,
          price: old.price, memo: old.memo);

  Future<void> _editQuantity(RequisitionItem item) async {
    var value = item.qty.toString();
    final qty = await showDialog<double>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(item.pname),
        content: TextFormField(
          initialValue: value,
          autofocus: true,
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
          decoration: const InputDecoration(labelText: '申请数量'),
          onChanged: (text) => value = text,
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('取消')),
          FilledButton(onPressed: () => Navigator.pop(ctx, double.tryParse(value.trim()) ?? 0.0),
              child: const Text('确定')),
        ],
      ),
    );
    if (!mounted || qty == null) return;
    final available = context.read<AppState>().stockByPid[item.pid] ?? 0;
    if (!qty.isFinite || qty <= 0 || qty > available) {
      _toast('数量必须大于零且不超过库存 $available');
      return;
    }
    setState(() => _items[_items.indexOf(item)] = _withQuantity(item, qty, available));
  }

  Future<void> _submit(AppState app) async {
    if (_dept == null) {
      _toast('请选择领料部门');
      return;
    }
    if (_warehouse == null) {
      _toast('请选择领料仓库');
      return;
    }
    if (_items.isEmpty) {
      _toast('请添加至少一条产品明细');
      return;
    }
    final r = await app.saveRequisition(
      original: widget.original,
      workOrder: _workOrder.text.trim(),
      dept: _dept!.name,
      warehouse: _warehouse!.name,
      items: List<RequisitionItem>.from(_items),
      memo: _memo.text.trim(),
    );
    if (!mounted) return;
    if (r != null) {
      _toast(widget.original == null ? '领料申请已提交：${r.num}' : '修改已保存，待重新提交');
      Navigator.pop(context);
    } else {
      _toast(app.error ?? '提交失败');
    }
  }

  void _toast(String text) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  @override
  Widget build(BuildContext context) {
    final app = context.watch<AppState>();
    return Scaffold(
      appBar: AppBar(title: Text(widget.original == null ? '新建领料申请' : '修改领料申请')),
      body: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          Card(
            elevation: 0,
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('申请信息', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _workOrder,
                    decoration: const InputDecoration(labelText: '生产工单号（可空，自动使用领料单号）', prefixIcon: Icon(Icons.precision_manufacturing_outlined)),
                  ),
                  const SizedBox(height: 10),
                  DropdownButtonFormField<Department>(
                    value: _dept,
                    isExpanded: true,
                    decoration: const InputDecoration(labelText: '领料部门 *', prefixIcon: Icon(Icons.apartment_outlined)),
                    items: app.departments.map((d) => DropdownMenuItem(value: d, child: Text(d.name))).toList(),
                    onChanged: (v) => setState(() => _dept = v),
                  ),
                  const SizedBox(height: 10),
                  DropdownButtonFormField<Warehouse>(
                    value: _warehouse,
                    isExpanded: true,
                    decoration: const InputDecoration(labelText: '领料仓库 *', prefixIcon: Icon(Icons.warehouse_outlined)),
                    items: app.warehouses.map((w) => DropdownMenuItem(value: w, child: Text(w.name))).toList(),
                    onChanged: (v) { setState(() => _warehouse = v); if (v != null) context.read<AppState>().loadStock(v); },
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    controller: _memo,
                    decoration: const InputDecoration(labelText: '备注', prefixIcon: Icon(Icons.notes_outlined)),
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
                  const Text('领料明细', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
                  const SizedBox(height: 10),
                  DropdownButtonFormField<Product>(
                    value: _product,
                    isExpanded: true,
                    itemHeight: 64,
                    decoration: const InputDecoration(labelText: '产品'),
                    items: app.products
                        .map((p) => DropdownMenuItem(
                              value: p,
                              child: Text('${p.code}  ${p.name}  库存 ${app.stockByPid[p.id] ?? 0}', maxLines: 2, softWrap: true, overflow: TextOverflow.visible),
                            ))
                        .toList(),
                    onChanged: (v) => setState(() => _product = v),
                  ),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: _qty,
                          keyboardType: const TextInputType.numberWithOptions(decimal: true),
                          decoration: const InputDecoration(labelText: '申请数量'),
                        ),
                      ),
                      const SizedBox(width: 8),
                      FilledButton.tonalIcon(
                        onPressed: _addItem,
                        icon: const Icon(Icons.add),
                        label: const Text('添加'),
                      ),
                    ],
                  ),
                  const SizedBox(height: 6),
                  if (_items.isEmpty)
                    const Padding(
                      padding: EdgeInsets.symmetric(vertical: 14),
                      child: Center(child: Text('还没有明细', style: TextStyle(color: Colors.black45))),
                    )
                  else
                    ..._items.map((it) => ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          leading: IconButton(
                            icon: const Icon(Icons.edit_outlined, size: 20),
                            tooltip: '修改数量',
                            onPressed: app.busy ? null : () => _editQuantity(it),
                          ),
                          title: Text('${it.pcode}  ${it.pname}'),
                          subtitle: Text('${it.spec.isEmpty ? '' : '${it.spec} · '}${it.unit}  库存 ${app.stockByPid[it.pid] ?? 0}'),
                          trailing: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(it.qty.toStringAsFixed(it.qty % 1 == 0 ? 0 : 2), style: const TextStyle(fontWeight: FontWeight.bold)),
                              IconButton(
                                icon: const Icon(Icons.delete_outline, size: 20, color: Colors.redAccent),
                                onPressed: () => setState(() => _items.remove(it)),
                              ),
                            ],
                          ),
                        )),
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          if (widget.original == null) Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: const Color(0xFFFFF8E6), borderRadius: BorderRadius.circular(10)),
            child: const Text(
              '提交后进入「待车间审批」。申请、审批和交接阶段都不扣库存，只有系统过账时才扣库存并生成生产领料单。',
              style: TextStyle(fontSize: 12, color: Color(0xFF7A5A00), height: 1.5),
            ),
          ),
          const SizedBox(height: 16),
          FilledButton(
            onPressed: app.busy ? null : () => _submit(app),
            style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
            child: app.busy
                ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2))
                : Text(widget.original == null ? '提交领料申请' : '保存修改'),
          ),
          const SizedBox(height: 20),
        ],
      ),
    );
  }
}
