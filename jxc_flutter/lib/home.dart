part of 'main.dart';

const _colors = {
  '生产': teal,
  '采购': blue,
  '销售': orange,
  '库存': plum,
  '往来': teal,
  '资金': blue,
  '资料': muted,
};
const _icons = {
  'prod_out': Icons.inventory_2_outlined,
  'prod_in': Icons.precision_manufacturing_outlined,
  'scrt': Icons.assignment_return_outlined,
  'purchase_order': Icons.assignment_outlined,
  'purchase': Icons.move_to_inbox_outlined,
  'purchase_return': Icons.keyboard_return,
  'quote': Icons.request_quote_outlined,
  'sale_order': Icons.shopping_cart_outlined,
  'sale': Icons.outbox_outlined,
  'sale_return': Icons.undo_rounded,
  'stock': Icons.warehouse_outlined,
  'moves': Icons.swap_vert,
  'transfer': Icons.swap_horiz,
  'check': Icons.fact_check_outlined,
  'misc_in': Icons.south_west,
  'misc_out': Icons.north_east,
  'baoyi': Icons.add_circle_outline,
  'baosun': Icons.remove_circle_outline,
  'c_sum': Icons.account_balance_wallet_outlined,
  's_sum': Icons.credit_card,
  'shoukuan': Icons.payments_outlined,
  'fukuan': Icons.price_check,
  'c_inv': Icons.receipt_long_outlined,
  's_inv': Icons.description_outlined,
  'c_prepaid': Icons.savings_outlined,
  's_prepaid': Icons.paid_outlined,
  'income': Icons.trending_up,
  'expense': Icons.trending_down,
  'zhuanzhang': Icons.account_balance_outlined,
  'products': Icons.category_outlined,
  'customers': Icons.people_outline,
  'suppliers': Icons.business,
};
Widget symbol(Doc d, {bool solid = false}) {
  final color = _colors[d.group]!;
  return Container(
    width: solid ? 46 : 38,
    height: solid ? 46 : 38,
    alignment: Alignment.center,
    decoration: BoxDecoration(
      color: solid ? color : color.withValues(alpha: 0.09),
      borderRadius: radius,
    ),
    child: Icon(
      _icons[d.key],
      color: solid ? Colors.white : color,
      size: solid ? 26 : 22,
    ),
  );
}

class Home extends StatefulWidget {
  const Home(this.api, this.logout, {super.key, this.initialNotice = ''});
  final Api api;
  final String initialNotice;
  final Future<void> Function() logout;
  @override
  State<Home> createState() => _HomeState();
}

class _HomeState extends State<Home> with WidgetsBindingObserver {
  Api get api => widget.api;
  int tab = 0, loadId = 0;
  final search = TextEditingController();
  String filter = '', error = '';
  bool loading = false, leaving = false;
  DateTime? lastSync;
  Set<String> hidden = {};
  bool menusReady = false;
  Rows queue = [];
  (String, String)? currentTask;
  List<Doc> get visible =>
      api.available.where((d) => !hidden.contains(d.key)).toList();
  bool get personal =>
      api.can('purchase') || api.can('sale') || api.tasks.isNotEmpty;
  bool get production =>
      api.productionViews &&
      catalog.any((d) => d.type == 'production' && api.can(d.key));
  bool get review =>
      production &&
      catalog.any((d) => d.type == 'production' && api.canProcess(d));
  bool get shared => catalog.any(
    (d) => (!production || d.type != 'production') && api.canProcess(d),
  );
  bool get hasTasks => personal || shared || production;
  Rows get sharedQueue => queue
      .where((r) => !production || docs[r['key']]?.type != 'production')
      .toList();
  Rows productionQueue(bool mine) => queue
      .where(
        (r) =>
            docs[r['key']]?.type == 'production' && (r['mine'] == true) == mine,
      )
      .toList();
  List<int> get tabs => [
    0,
    if (hasTasks) 1,
    if (menusReady && visible.any((d) => api.can(d.key, 'write'))) 2,
    3,
  ];
  int countOf(Rows items) =>
      items.fold<int>(0, (n, r) => n + amount(r['count']).toInt());
  int get pendingCount => countOf(sharedQueue);

  void reconcileTab() {
    if (tabs.contains(tab)) return;
    tab = 0;
    filter = '';
    search.clear();
  }

  Future<void> editMenus() async {
    if (leaving || !menusReady) return;
    FocusManager.instance.primaryFocus?.unfocus();
    final selection = await push<Set<String>>(
      context,
      _MenuDisplay(api, hidden),
    );
    if (!mounted) return;
    if (selection != null) {
      setState(() {
        hidden = selection;
        filter = '';
        search.clear();
        reconcileTab();
      });
    }
    await refresh();
  }

  Future<void> initialize() async {
    if (!api.demo) {
      try {
        final saved = await _settings
            .invokeListMethod<String>('loadHidden', _menuScope(api))
            .timeout(const Duration(seconds: 2), onTimeout: () => null);
        hidden = saved?.toSet() ?? {};
      } on PlatformException {
        if (mounted) flash(context, '读取本机菜单设置失败');
      } on MissingPluginException {
        // Android preferences are optional on other targets.
      }
    }
    if (!mounted) return;
    menusReady = true;
    await refresh(initial: true);
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    if (widget.initialNotice.isNotEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) flash(context, widget.initialNotice);
      });
    }
    initialize();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    search.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed &&
        ModalRoute.of(context)?.isCurrent == true) {
      refresh();
    }
  }

  Future<void> refresh({bool initial = false}) async {
    final seq = ++loadId;
    setState(() {
      loading = true;
      error = '';
    });
    try {
      if (!initial) await api.refresh();
      if (!mounted || seq != loadId) return;
      setState(() {
        queue = [];
        reconcileTab();
      });
      final tasks = shared || production
          ? rows(
              await api.get('mobile/queue', {
                if (production) 'include_created': '1',
              }),
            )
          : <Data>[];
      if (mounted && seq == loadId) {
        queue = tasks.where((r) {
          final d = docs[r['key']];
          if (d == null) return false;
          if (r['mine'] == true) {
            return production && d.type == 'production' && api.can(d.key);
          }
          return api.canProcess(d);
        }).toList();
        lastSync = DateTime.now();
      }
    } catch (e) {
      if (mounted && seq == loadId) {
        queue = [];
        error = errorText(e);
      }
    } finally {
      if (mounted && seq == loadId) {
        setState(() {
          loading = false;
          reconcileTab();
        });
      }
    }
  }

  void select(int i) {
    if (leaving) return;
    FocusManager.instance.primaryFocus?.unfocus();
    setState(() {
      tab = i;
      filter = '';
      search.clear();
    });
    if (!loading) refresh();
  }

  Future<void> open(Widget page) async {
    FocusManager.instance.primaryFocus?.unfocus();
    await push(context, page);
    if (mounted) refresh();
  }

  Widget overview() {
    final date = DateTime.tryParse(s(api.user['today'])) ?? DateTime.now();
    final dateText =
        '${date.month}月${date.day}日  星期${'一二三四五六日'[date.weekday - 1]}';
    Widget metric(String caption, String number) => InkWell(
      onTap: () => select(1),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              caption,
              style: const TextStyle(color: Color(0xffc9e9e5), fontSize: 13),
            ),
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  number,
                  style: const TextStyle(
                    color: Colors.white,
                    fontSize: 27,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                const Icon(
                  Icons.chevron_right,
                  color: Color(0xffb0dcd6),
                  size: 19,
                ),
              ],
            ),
          ],
        ),
      ),
    );
    String totalFor(bool mine) => loading || error.isNotEmpty
        ? '--'
        : '${countOf(productionQueue(mine))}';
    return ColoredBox(
      color: const Color(0xff00695f),
      child: Stack(
        children: [
          const Positioned(
            right: 12,
            bottom: 6,
            child: IgnorePointer(
              child: CustomPaint(size: Size(115, 99), painter: _Boxes()),
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 3, 16, 11),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${api.name}   /   $dateText',
                  style: const TextStyle(color: Colors.white, fontSize: 14),
                ),
                if (hasTasks) const SizedBox(height: 9),
                if (hasTasks)
                  Wrap(
                    spacing: production ? 16 : 38,
                    children: [
                      if (production) metric('我制单待审', totalFor(true)),
                      if (review) metric('待我审核', totalFor(false)),
                      if (personal) metric('我的审批', '${api.tasks.length}'),
                      if (shared)
                        metric(
                          '共享待办',
                          error.isNotEmpty || loading && queue.isEmpty
                              ? '--'
                              : '$pendingCount',
                        ),
                    ],
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget grid(Iterable<Doc> items, {bool quick = false}) => LayoutBuilder(
    builder: (context, box) {
      final scale = MediaQuery.textScalerOf(context).scale(14) / 14;
      final cols = (box.maxWidth / (80 * scale)).floor().clamp(2, 6);
      return Wrap(
        runSpacing: 5,
        children: [
          for (final d in items)
            SizedBox(
              width: box.maxWidth / cols,
              child: InkWell(
                onTap: () => open(
                  tab == 2 || !api.can(d.key)
                      ? Editor(api, d)
                      : Records(api, d),
                ),
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(1, 8, 1, 9),
                  child: Column(
                    children: [
                      symbol(d, solid: quick),
                      const SizedBox(height: 7),
                      Text(
                        d.label,
                        style: TextStyle(
                          fontWeight: quick ? FontWeight.w600 : FontWeight.w500,
                          fontSize: 13,
                        ),
                        textAlign: TextAlign.center,
                      ),
                    ],
                  ),
                ),
              ),
            ),
        ],
      );
    },
  );
  Widget compactEntry(Doc d) {
    final read = api.can(d.key);
    final write = api.can(d.key, 'write');
    final task = queue.where((item) => item['key'] == d.key).firstOrNull;
    final hint = task != null
        ? '${task['count']} 笔${task['mine'] == true ? '我制单待审' : task['status']}'
        : !read
        ? '仅新建'
        : !write
        ? api.permissionLabel(d)
        : api.canProcess(d) && !loading && error.isEmpty
        ? '暂无待办'
        : '查询记录';
    return ListTile(
      contentPadding: const EdgeInsets.symmetric(horizontal: 18, vertical: 6),
      leading: symbol(d, solid: true),
      title: Text(d.label, style: bold),
      subtitle: Text(
        hint,
        style: task == null ? small : small.copyWith(color: orange),
      ),
      onTap: () => open(read ? Records(api, d) : Editor(api, d)),
      trailing: read && write
          ? TextButton.icon(
              onPressed: () => open(Editor(api, d)),
              icon: const Icon(Icons.add, size: 18),
              label: const Text('新建'),
            )
          : const Icon(Icons.chevron_right, color: muted),
    );
  }

  List<Widget> menu() {
    if (!menusReady) return [gap, spinner()];
    final entries = visible
        .where((d) => tab != 2 || api.can(d.key, 'write'))
        .toList();
    final compact = entries.length <= 8;
    final items = entries
        .where((d) => compact || '${d.group}${d.label}'.contains(filter))
        .toList();
    final quick = compact || tab != 0 || filter.isNotEmpty
        ? <Doc>[]
        : [
            'prod_out',
            'stock',
            'purchase',
            'sale',
          ].map((k) => docs[k]!).where(items.contains).toList();
    items.removeWhere(quick.contains);
    return [
      if (tab == 0) overview(),
      if (quick.isNotEmpty)
        Material(
          color: Colors.white,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(6, 12, 6, 10),
            child: grid(quick, quick: true),
          ),
        ),
      const SizedBox(height: 9),
      if (!compact)
        Material(
          color: Colors.white,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 14, 16, 7),
            child: searchBox(
              tab == 0 ? '搜索业务，如领料、盘点、对账' : '搜索可新建的单据或资料',
              (v) => setState(() => filter = v.trim()),
              controller: search,
            ),
          ),
        ),
      if (items.isEmpty && quick.isEmpty)
        if (entries.isEmpty && api.available.isNotEmpty) ...[
          empty('业务菜单已全部隐藏'),
          Center(
            child: OutlinedButton.icon(
              onPressed: editMenus,
              icon: const Icon(Icons.tune),
              label: const Text('菜单显示'),
            ),
          ),
        ] else
          empty(entries.isEmpty ? '当前账号暂无可用业务' : '没有匹配的业务'),
      for (final group in items.map((d) => d.group).toSet())
        Material(
          color: Colors.white,
          child: Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(18, 13, 18, 4),
                child: Row(
                  children: [
                    Text(group, style: bold),
                    const SizedBox(width: 10),
                    const Expanded(child: Divider()),
                  ],
                ),
              ),
              if (tab == 0 && entries.length <= 4)
                for (final d in items.where((d) => d.group == group)) ...[
                  compactEntry(d),
                  const Divider(indent: 80),
                ]
              else
                Padding(
                  padding: const EdgeInsets.fromLTRB(6, 0, 6, 5),
                  child: grid(
                    items.where((d) => d.group == group),
                    quick: compact,
                  ),
                ),
            ],
          ),
        ),
    ];
  }

  List<Widget> productionTasks(bool mine) {
    final items = productionQueue(mine);
    return [
      section(mine ? '我制单的待审单据' : '待我审核', const Text('不限日期', style: small)),
      if (!loading && error.isEmpty)
        for (final d in catalog.where(
          (d) =>
              d.type == 'production' &&
              (mine ? api.can(d.key) : api.canProcess(d)),
        ))
          taskRow(
            {'key': d.key, 'status': '待审核'},
            '${items.where((r) => r['key'] == d.key).firstOrNull?['count'] ?? 0} 笔',
            () => open(Records(api, d, pending: !mine, mine: mine)),
          ),
    ];
  }

  List<Widget> todo() => [
    if (review) ...productionTasks(false),
    if (production) ...productionTasks(true),
    if (personal) section('我的审批', label('${api.tasks.length} 笔')),
    if (personal && api.tasks.isEmpty) empty('暂时没有需要你审批的单据'),
    for (final t in api.tasks)
      if (docs.containsKey(t['key']))
        taskRow(
          t,
          '第 ${t['level']} 级审批',
          () => open(Detail(api, docs[t['key']]!, t)),
        ),
    if (shared) section('共享待办', Text('${sharedQueue.length} 类', style: small)),
    if (shared && sharedQueue.isEmpty && !loading && error.isEmpty)
      empty('暂无待处理单据'),
    for (final r in sharedQueue)
      if (docs.containsKey(r['key']))
        taskRow(
          r,
          '${r['count']} 笔',
          () => open(
            Records(api, docs[r['key']]!, state: s(r['status']), pending: true),
          ),
        ),
  ];
  Widget taskRow(Data r, String tag, VoidCallback go) {
    final d = docs[r['key']]!;
    final key = (d.key, s(r['num']));
    return rowSurface(
      selected: key.$2.isNotEmpty && currentTask == key,
      child: Column(
        children: [
          ListTile(
            onTap: () {
              if (key.$2.isNotEmpty) setState(() => currentTask = key);
              go();
            },
            leading: symbol(d),
            title: Text(d.label, style: bold),
            subtitle: Text(first([r['num'], r['status']]), style: small),
            trailing: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                label(tag, orange),
                const Icon(Icons.chevron_right, size: 20, color: muted),
              ],
            ),
          ),
          const Divider(),
        ],
      ),
    );
  }

  Future<void> signOut() async {
    if (leaving) return;
    setState(() => leaving = true);
    await widget.logout();
  }

  @override
  Widget build(BuildContext context) {
    final home = tab == 0;
    final branded = home || tab == 3;
    final destinations = tabs;
    return PopScope(
      canPop: home,
      onPopInvokedWithResult: (popped, _) {
        if (!popped) select(0);
      },
      child: Scaffold(
        appBar: AppBar(
          backgroundColor: branded ? const Color(0xff00695f) : Colors.white,
          foregroundColor: branded ? Colors.white : ink,
          title: Row(
            children: [
              if (home) ...[
                const Icon(Icons.layers_rounded, color: Colors.white, size: 27),
                const SizedBox(width: 7),
              ],
              Flexible(
                child: Text(
                  ['JXC 进销存', '待办', '新建单据', '我的'][tab],
                  style: TextStyle(
                    color: branded ? Colors.white : ink,
                    fontWeight: FontWeight.bold,
                  ),
                ),
              ),
              if (api.demo) ...[
                const SizedBox(width: 10),
                Text(
                  '示例模式',
                  style: TextStyle(
                    fontSize: 12,
                    color: branded ? const Color(0xffbcebe1) : teal,
                  ),
                ),
              ],
            ],
          ),
          actions: [
            if (home && menusReady && api.available.isNotEmpty)
              IconButton(
                onPressed: editMenus,
                tooltip: '菜单显示',
                icon: const Icon(Icons.tune_rounded),
              ),
            IconButton(
              onPressed: loading ? null : refresh,
              tooltip: '刷新',
              icon: const Icon(Icons.refresh),
            ),
            const SizedBox(width: 4),
          ],
        ),
        body: RefreshIndicator(
          onRefresh: refresh,
          child: ListView(
            key: ValueKey(tab),
            physics: const AlwaysScrollableScrollPhysics(),
            keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
            padding: const EdgeInsets.only(bottom: 20),
            children: [
              if (error.isNotEmpty)
                ListTile(
                  title: Text(error, style: small),
                  trailing: const Icon(Icons.refresh),
                  onTap: refresh,
                ),
              ...switch (tab) {
                1 => todo(),
                3 => profile(),
                _ => menu(),
              },
            ],
          ),
        ),
        bottomNavigationBar: NavigationBar(
          selectedIndex: destinations
              .indexOf(tab)
              .clamp(0, destinations.length - 1),
          onDestinationSelected: (index) => select(destinations[index]),
          backgroundColor: Colors.white,
          elevation: 1,
          height: 69,
          indicatorColor: const Color(0xffd9f2ec),
          destinations: [
            const NavigationDestination(
              icon: Icon(Icons.grid_view_outlined),
              selectedIcon: Icon(Icons.grid_view_rounded, color: teal),
              label: '工作台',
            ),
            if (destinations.contains(1))
              NavigationDestination(
                icon: Badge.count(
                  count: api.tasks.length,
                  isLabelVisible: api.tasks.isNotEmpty,
                  child: const Icon(Icons.task_alt),
                ),
                label: '待办',
              ),
            if (destinations.contains(2))
              const NavigationDestination(
                icon: Icon(Icons.add_box_outlined),
                selectedIcon: Icon(Icons.add_box, color: teal),
                label: '开单',
              ),
            const NavigationDestination(
              icon: Icon(Icons.person_outline),
              selectedIcon: Icon(Icons.person, color: teal),
              label: '我的',
            ),
          ],
        ),
      ),
    );
  }
}

class _Boxes extends CustomPainter {
  const _Boxes();
  @override
  void paint(Canvas canvas, Size size) {
    void box(double x, double y) {
      canvas.save();
      canvas.translate(x, y);
      final p = Paint()
        ..strokeWidth = 1.2
        ..style = PaintingStyle.stroke
        ..color = const Color(0xff83c8b8);
      final outline = Path()
        ..moveTo(0, 0)
        ..lineTo(23, -12)
        ..lineTo(46, 0)
        ..lineTo(46, 26)
        ..lineTo(23, 38)
        ..lineTo(0, 26)
        ..close();
      canvas.drawPath(outline, Paint()..color = const Color(0xff13796c));
      canvas.drawPath(
        Path()
          ..moveTo(0, 0)
          ..lineTo(23, -12)
          ..lineTo(46, 0)
          ..lineTo(23, 12)
          ..close(),
        Paint()..color = const Color(0xff429989),
      );
      canvas.drawPath(outline, p);
      canvas.drawPath(
        Path()
          ..moveTo(0, 0)
          ..lineTo(23, 12)
          ..lineTo(46, 0)
          ..moveTo(23, 12)
          ..lineTo(23, 38)
          ..moveTo(12, -6)
          ..lineTo(35, 6)
          ..lineTo(35, 14),
        p,
      );
      canvas.restore();
    }

    box(6, 50);
    box(60, 50);
    box(33, 20);
  }

  @override
  bool shouldRepaint(_Boxes oldDelegate) => false;
}
