import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jxc_requisition/models/requisition.dart';
import 'package:jxc_requisition/screens/requisition_detail_screen.dart';
import 'package:jxc_requisition/services/api_client.dart';
import 'package:jxc_requisition/state/app_state.dart';
import 'package:provider/provider.dart';

class TestClient extends ApiClient {
  bool fail = true;

  @override
  Future<Map<String, dynamic>> login(String username, String password) async =>
      {'token': 'local-test', 'username': username};
  @override
  Future<List<Department>> departments() async {
    if (fail) throw ApiException('部门加载失败');
    return [const Department(id: 1, name: 'A')];
  }
  @override
  Future<List<Warehouse>> warehouses() async => [const Warehouse(id: 1, name: 'B')];
  @override
  Future<List<Product>> products() async => [const Product(id: 1, code: 'C', name: 'D')];
}

void main() {
  test('server permissions override state and demo defaults', () async {
    final r = Requisition.fromJson({'status': '待过账', 'allowed_actions': []});
    expect(r.effectiveActions, isEmpty);
    expect(await AppState().advance(r), isFalse);
    expect(AppState.demoRequisitions().first.effectiveActions, contains('workshop-approve'));
  });

  test('failed login clears demo data and can retry', () async {
    final api = TestClient();
    final state = AppState(client: api)..enterDemo();
    await state.loadStock(state.warehouses.first);
    expect(await state.login('local', 'user', ''), isFalse);
    expect(state.username, isNull);
    expect(state.api.token, isNull);
    expect(state.demo, isFalse);
    expect(state.error, contains('基础资料加载失败'));
    expect(state.products, isEmpty);
    expect(state.departments, isEmpty);
    expect(state.warehouses, isEmpty);
    expect(state.stockByPid, isEmpty);
    expect(state.requisitions, isEmpty);
    api.fail = false;
    expect(await state.login('local', 'user', ''), isTrue);
    expect(state.products.single.code, 'C');
    expect(state.departments.single.name, 'A');
    expect(state.warehouses.single.name, 'B');
    state.logout();
    expect(state.products, isEmpty);
  });

  testWidgets('returned request can be edited and resubmitted separately', (tester) async {
    final app = AppState()..enterDemo();
    const r = Requisition(num: 'SCQ1', workOrder: 'MO1', dept: '二车间',
        applicant: 'A', warehouse: '原料仓', status: '待领料人', memo: 'old',
        items: [RequisitionItem(pid: 18, pcode: 'A', pname: 'B', qty: 5, memo: 'line', price: 3)]);
    app.requisitions = [r];
    await tester.pumpWidget(ChangeNotifierProvider.value(value: app,
        child: const MaterialApp(home: RequisitionDetailScreen(num: 'SCQ1'))));
    Future<void> press(String label) async {
      final button = find.text(label);
      if (button.evaluate().isEmpty) {
        await tester.scrollUntilVisible(button, 220, scrollable: find.byType(Scrollable).first);
      }
      await tester.ensureVisible(button);
      await tester.pumpAndSettle();
      await tester.tap(button);
      await tester.pumpAndSettle();
    }
    await press('修改申请');
    expect(find.text('MO1'), findsOneWidget);
    await tester.enterText(find.byType(TextField).at(1), 'new');
    final edit = find.byTooltip('修改数量');
    if (edit.evaluate().isEmpty) {
      await tester.scrollUntilVisible(edit, 220, scrollable: find.byType(Scrollable).first);
    }
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    await tester.drag(find.byType(ListView).first, const Offset(0, -280));
    await tester.pumpAndSettle();
    await tester.ensureVisible(edit);
    await tester.pumpAndSettle();
    await tester.tap(edit);
    await tester.pumpAndSettle();
    await tester.enterText(find.descendant(of: find.byType(AlertDialog), matching: find.byType(TextField)), '2');
    await press('确定');
    await press('保存修改');
    final saved = app.requisitions.single;
    expect(saved.status, '待领料人');
    expect(saved.num, 'SCQ1');
    expect(saved.memo, 'new');
    expect(saved.items.single.qty, 2);
    expect(saved.items.single.price, 3);
    expect(saved.items.single.memo, 'line');
    await press('重新提交');
    expect(app.requisitions.single.status, '待车间审批');
  });
}
