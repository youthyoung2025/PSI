part of 'main.dart';

bool _recheckRecords(Doc doc) =>
    doc.type == 'order' ||
    doc.versionedInventory ||
    doc.directMisc ||
    doc.type == 'bill';

String _recordAccount(Api api, String previous) {
  final current = s(api.user['username']);
  if (current.isEmpty || (previous.isNotEmpty && previous != current)) {
    throw const Problem('登录账号已变化，请返回后重新查询');
  }
  return current;
}

class Records extends StatefulWidget {
  const Records(
    this.api,
    this.doc, {
    super.key,
    this.state = '',
    this.pending = false,
    this.mine = false,
    this.keyword = '',
    this.warehouse = '',
  });
  final Api api;
  final Doc doc;
  final String state, keyword, warehouse;
  final bool pending, mine;
  @override
  State<Records> createState() => _RecordsState();
}

class _RecordsState extends State<Records> with WidgetsBindingObserver {
  Api get api => widget.api;
  Doc get d => widget.doc;
  late final search = TextEditingController(text: widget.keyword);
  late String state = widget.state,
      warehouse = widget.warehouse,
      keyword = widget.keyword;
  String from = '', to = '', error = '';
  Rows all = [];
  Object? currentRecord;
  bool loading = true;
  bool filtering = false;
  bool searchingNumber = false;
  String recordOwner = '';
  int seq = 0;
  Timer? debounce;
  bool get production => d.type == 'production';
  bool get worklist => production && (widget.mine || widget.pending);
  bool get acrossDates =>
      production &&
      (worklist || state == '待审核' || productionNumber(keyword).isNotEmpty);
  @override
  void initState() {
    super.initState();
    if (_recheckRecords(d)) {
      WidgetsBinding.instance.addObserver(this);
      recordOwner = s(api.user['username']);
    }
    load();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    debounce?.cancel();
    search.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    final route = ModalRoute.of(context);
    if (route == null || !route.isActive) return;
    // Leave an editor or detail screen above this list in charge of its own refresh.
    if (filtering && !route.isCurrent) {
      Navigator.of(context).popUntil((r) => r == route || r is! PopupRoute);
    }
    if (route.isCurrent) {
      FocusScope.of(context).unfocus();
      load();
    }
  }

  Future<void> load({bool numberSearch = false}) async {
    final id = ++seq;
    setState(() {
      loading = true;
      searchingNumber = numberSearch;
      error = '';
      if (_recheckRecords(d)) all = [];
    });
    try {
      if (_recheckRecords(d)) {
        await api.refresh();
        if (!mounted || id != seq) return;
        recordOwner = _recordAccount(api, recordOwner);
        if (!api.can(d.key)) throw const Problem('当前账号没有查询权限');
      }
      final out = await api.list(
        d,
        from: from,
        to: to,
        keyword: keyword,
        pending: widget.pending,
        mine: widget.mine,
        awaiting: production && !worklist && state == '待审核',
      );
      if (mounted && id == seq) all = out;
    } catch (e) {
      if (mounted && id == seq) error = errorText(e);
    } finally {
      if (mounted && id == seq) {
        setState(() => loading = searchingNumber = false);
      }
    }
  }

  Future<void> open(Widget next) async {
    FocusScope.of(context).unfocus();
    await push(context, next);
    if (!mounted) return;
    if (next is Editor &&
        (d.type == 'bill' || d.stockReview || d.directMisc) &&
        !api.can(d.key)) {
      // The editor may still save after list access was revoked.
      final leave =
          ModalRoute.of(context)?.isCurrent == true &&
          Navigator.canPop(context);
      setState(() {
        seq++;
        loading = false;
        all = [];
        error = leave ? '' : '当前账号没有查询权限';
      });
      if (leave) Navigator.pop(context);
      return;
    }
    load();
  }

  Object? recordKey(Data r) => switch (d.type) {
    'stock' => (r['pid'] ?? r['id'] ?? r['code'], r['wid'] ?? r['warehouse']),
    'summary' => r['partner'],
    _ => r['num'] ?? r['id'],
  };

  void show(Data r) {
    setState(() => currentRecord = recordKey(r));
    if (d.type != 'summary') {
      open(Detail(api, d, r));
      return;
    }
    if (!api.can(d.key, 'statement')) {
      flash(context, '当前账号仅可查看汇总');
      return;
    }
    open(Statement(api, d, partner(r), from: from, to: to));
  }

  Future<void> filters() async {
    final opened = seq;
    filtering = true;
    var a = from, b = to, c = state, w = warehouse;
    final states = production
        ? {'待审核', '已审核'}
        : ({state, ...all.map(d.state)}..remove(''));
    final warehouses = {warehouse, ...all.map((r) => s(r['warehouse']))}
      ..remove('');
    final apply = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (context) => StatefulBuilder(
        builder: (context, update) {
          Widget choices(
            String title,
            Set<String> values,
            String chosen,
            ValueChanged<String> change,
          ) => Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              gap,
              Text(title, style: bold),
              Wrap(
                spacing: 8,
                children: [
                  for (final x in ['', ...values])
                    ChoiceChip(
                      label: Text(x.isEmpty ? '全部' : x),
                      selected: chosen == x,
                      onSelected: (_) => update(() => change(x)),
                    ),
                ],
              ),
            ],
          );
          final dates =
              d.hasDate &&
              !(production &&
                  (worklist ||
                      c == '待审核' ||
                      productionNumber(keyword).isNotEmpty));
          final invalid = dates && b.isNotEmpty && a.compareTo(b) > 0;
          return SafeArea(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      const Expanded(child: Text('筛选', style: bold)),
                      TextButton(
                        onPressed: () => update(() {
                          a = b = c = w = '';
                        }),
                        child: const Text('重置'),
                      ),
                    ],
                  ),
                  if (dates)
                    Row(
                      children: [
                        Expanded(
                          child: OutlinedButton(
                            onPressed: () async {
                              final v = await chooseDate(context, a);
                              if (v != null && context.mounted) {
                                update(() => a = v);
                              }
                            },
                            child: Text(first([a, '开始日期'])),
                          ),
                        ),
                        const Text('  至  '),
                        Expanded(
                          child: OutlinedButton(
                            onPressed: () async {
                              final v = await chooseDate(context, b);
                              if (v != null && context.mounted) {
                                update(() => b = v);
                              }
                            },
                            child: Text(first([b, '结束日期'])),
                          ),
                        ),
                      ],
                    ),
                  if (invalid)
                    const Text('开始日期不能晚于结束日期', style: TextStyle(color: orange)),
                  if (states.isNotEmpty && !worklist && !widget.pending)
                    choices('状态', states, c, (v) => c = v),
                  if (warehouses.isNotEmpty)
                    choices('仓库', warehouses, w, (v) => w = v),
                  gap,
                  FilledButton(
                    onPressed: invalid
                        ? null
                        : () => Navigator.pop(context, true),
                    child: const Text('确定'),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
    filtering = false;
    if (apply == true && mounted && (!_recheckRecords(d) || opened == seq)) {
      from = a;
      to = b;
      state = widget.pending ? widget.state : c;
      warehouse = w;
      load();
    }
  }

  bool matches(Data r) {
    if (state.isNotEmpty && d.state(r) != state ||
        warehouse.isNotEmpty && r['warehouse'] != warehouse) {
      return false;
    }
    if (d.hasDate && d.type != 'summary' && !acrossDates) {
      final day = dateOf(r);
      if (day.compareTo(from) < 0 || to.isNotEmpty && day.compareTo(to) > 0) {
        return false;
      }
    }
    return d.key == 'moves' ||
        keyword.isEmpty ||
        r.values.any((v) => s(v).toLowerCase().contains(keyword.toLowerCase()));
  }

  Widget row(Data r) {
    final name = first([
      r['name'],
      partner(r),
      r['dept'],
      r['warehouse'],
      r['category'],
      r['account'],
      r['reason'],
      d.label,
    ]);
    final tag = d.state(r);
    final desc = join([
      first([r['num'], r['billnum'], r['code']]),
      dateOf(r),
    ]);
    final sub = switch (d.type) {
      'summary' =>
        '发生 ${money(r['payable'])} · 已${d.party == 'customer' ? '收' : '付'} ${money(r['paid'])}',
      'invoice' => join([r['invoicenum'], r['billnum'], r['memo']]),
      'transfer' => join([
        join([r['wname_from'], r['wname_to']], ' → '),
        if (s(r['keyman']).isNotEmpty) '经手人：${r['keyman']}',
      ]),
      'stock' || 'moves' => join([r['warehouse'], r['spec'], r['btype']]),
      'master' => join([
        r['spec'],
        r['person'],
        first([r['mobile'], r['phone']]),
      ]),
      _ => join([r['receiver'], r['warehouse'], r['plan_num'], r['memo']]),
    };
    final value = switch (d.type) {
      'stock' || 'moves' => join([qty(r['qty']), r['unit']], ' '),
      'summary' => money(r['owed']),
      _ =>
        d.funds
            ? money(r['amount'])
            : d.priced && r['total'] != null
            ? money(total(r))
            : '',
    };
    return rowSurface(
      selected: currentRecord != null && currentRecord == recordKey(r),
      onTap: () => show(r),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 15),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(child: Text(name, style: bold)),
                if (r['period_closed'] == true)
                  const Padding(
                    padding: EdgeInsets.only(right: 8),
                    child: Text('已结账', style: small),
                  ),
                if (tag.isNotEmpty) status(tag),
              ],
            ),
            const SizedBox(height: 5),
            Row(
              children: [
                Expanded(
                  child: Text(
                    join([
                      desc,
                      sub,
                      if (d.type == 'summary' && amount(r['invoiced']) != 0)
                        '已开票 ${money(r['invoiced'])}',
                    ], '\n'),
                    style: small.copyWith(height: 1.6),
                    maxLines: d.type == 'summary' ? null : 3,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                if (value.isNotEmpty)
                  ConstrainedBox(
                    constraints: BoxConstraints(
                      maxWidth: MediaQuery.sizeOf(context).width * .38,
                    ),
                    child: Text(
                      value,
                      style: bold.copyWith(color: teal),
                      textAlign: TextAlign.right,
                    ),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_recheckRecords(d) &&
        ((loading && !searchingNumber) || error.isNotEmpty)) {
      return Scaffold(
        appBar: AppBar(title: Text(d.label)),
        body: loading ? spinner() : empty(error, retry: load),
      );
    }
    final result = all.where(matches).toList();
    final filter = join([
      if (worklist) widget.mine ? '我制单的待审单据' : '待我审核',
      state,
      warehouse,
      if (acrossDates) '不限日期',
      if (!acrossDates && (from.isNotEmpty || to.isNotEmpty))
        '${first([from, '期初'])} 至 ${first([to, '当前'])}',
    ]);
    return Scaffold(
      appBar: AppBar(
        title: Text(d.label),
        actions: [
          if (!worklist && !searchingNumber && api.can(d.key, 'write'))
            TextButton.icon(
              onPressed: () => open(Editor(api, d)),
              icon: const Icon(Icons.add),
              label: const Text('新建'),
            ),
        ],
      ),
      body: Column(
        children: [
          ColoredBox(
            color: Colors.white,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 5, 6, 12),
              child: Row(
                children: [
                  Expanded(
                    child: searchBox(
                      d.key == 'moves' ? '商品、条码或单号' : '搜索单号、名称或关键词',
                      (v) {
                        final oldNumber = productionNumber(keyword);
                        setState(() => keyword = v.trim());
                        if (production &&
                            oldNumber != productionNumber(keyword)) {
                          load(numberSearch: true);
                        } else if (d.key == 'moves') {
                          debounce?.cancel();
                          debounce = Timer(
                            const Duration(milliseconds: 280),
                            load,
                          );
                        }
                      },
                      controller: search,
                    ),
                  ),
                  IconButton(
                    tooltip: '筛选',
                    onPressed: searchingNumber ? null : filters,
                    icon: Icon(
                      Icons.tune,
                      color: filter.isEmpty ? muted : teal,
                    ),
                  ),
                ],
              ),
            ),
          ),
          if (filter.isNotEmpty)
            Padding(
              padding: edge,
              child: Row(
                children: [
                  Expanded(child: Text(filter, style: small)),
                  if ((!widget.pending && state.isNotEmpty) ||
                      warehouse.isNotEmpty ||
                      (!acrossDates && (from.isNotEmpty || to.isNotEmpty)))
                    TextButton(
                      onPressed: () {
                        from = to = warehouse = '';
                        if (!widget.pending) state = '';
                        load();
                      },
                      child: const Text('清除筛选'),
                    ),
                ],
              ),
            ),
          if (!loading && error.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 10),
              child: Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  join([
                    '共 ${result.length} 条',
                    if (d.type == 'summary')
                      '余额合计 ${moneySum(result.map((r) => r['owed']))}',
                    if (d.key == 'moves' && all.length >= 1000)
                      '仅显示前 1000 条，请缩小范围',
                  ]),
                  style: small,
                ),
              ),
            ),
          Expanded(
            child: loading
                ? spinner()
                : error.isNotEmpty
                ? empty(error, retry: load)
                : RefreshIndicator(
                    onRefresh: load,
                    child: ListView.separated(
                      physics: const AlwaysScrollableScrollPhysics(),
                      keyboardDismissBehavior:
                          ScrollViewKeyboardDismissBehavior.onDrag,
                      itemCount: result.isEmpty ? 1 : result.length,
                      separatorBuilder: (_, _) => const Divider(),
                      itemBuilder: (_, i) =>
                          result.isEmpty ? empty('暂无符合条件的记录') : row(result[i]),
                    ),
                  ),
          ),
        ],
      ),
    );
  }
}

class Detail extends StatefulWidget {
  const Detail(this.api, this.doc, this.row, {super.key});
  final Api api;
  final Doc doc;
  final Data row;
  @override
  State<Detail> createState() => _DetailState();
}

class _DetailState extends State<Detail> with WidgetsBindingObserver {
  Api get api => widget.api;
  Doc get d => widget.doc;
  Data data = {};
  final currentLines = <String, Data>{};
  Data get head => data['head'] ?? <String, dynamic>{};
  Rows get items => rows(data['items']);
  String get state => d.state(head);
  String error = '';
  bool loading = true, busy = false, uncertain = false;
  bool confirming = false;
  String recordOwner = '';
  int loadId = 0;
  @override
  void initState() {
    super.initState();
    if (_recheckRecords(d)) {
      WidgetsBinding.instance.addObserver(this);
      recordOwner = s(api.user['username']);
    }
    load();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    final route = ModalRoute.of(context);
    if (route == null || !route.isActive) return;
    if (busy && !confirming) {
      // Do not issue a read ahead of a submitted review or deletion.
      if ((d.type == 'bill' || d.stockReview) && route.isCurrent) {
        setState(() => loading = true);
      }
      return;
    }
    if (confirming && !route.isCurrent) Navigator.pop(context);
    if (route.isCurrent) load();
  }

  Future<void> load() async {
    final id = ++loadId;
    setState(() {
      loading = true;
      currentLines.clear();
      error = '';
    });
    try {
      await api.refresh();
      if (!mounted || id != loadId) return;
      if (_recheckRecords(d)) {
        recordOwner = _recordAccount(api, recordOwner);
      }
      if (!api.can(d.key)) throw const Problem('当前账号没有查询权限');
      final result = await api.detail(d, widget.row);
      if (mounted && id == loadId) data = result;
    } catch (e) {
      if (mounted && id == loadId) error = errorText(e);
    } finally {
      if (mounted && id == loadId) setState(() => loading = false);
    }
  }

  String get deleteImpact =>
      api.deleteImpact(d, head, changes: data['changes']);

  bool get missingVersion =>
      d.versionedInventory && inventoryVersion(head) == null;
  Map<String, String> get actions => missingVersion || d.directMisc
      ? {}
      : {
          if (d.type == 'production' &&
              state == '待审核' &&
              head['unposted'] == true &&
              api.canAct(d, head, 'edit'))
            'edit': '修改',
          if (data['step'] != null && head['period_closed'] != true)
            'approve': '第 ${data['step']['level']} 级审批通过',
          if (api.can(d.key, 'write')) ...{
            if (d.type == 'order' &&
                {'待下单', '待出库', '待入库'}.contains(state) &&
                api.can(d.target, 'write'))
              'convert': '转${docs[d.target]!.label}',
            if (d.type == 'bill' &&
                api.canAct(d, head, 'recall', review: data['review']))
              'recall': '撤回审批',
          },
          if (d.review &&
              state == '待审核' &&
              head['mobile_posted'] != true &&
              api.canAct(d, head, 'audit', review: data['review']))
            'audit': d.type == 'bill' ? '提交审核' : '确认审核',
          if (deleteImpact.isNotEmpty) 'delete': '删除单据',
          if (d.type == 'production' &&
              state == '已审核' &&
              api.canAct(d, head, 'reverse'))
            'reverse': '反审核',
          if (d.type == 'bill' && state == '已审核' && api.can(d.summary))
            'balance': '查看往来',
        };
  Future<void> openRelated(Widget next) async {
    await push(context, next);
    if (mounted) await load();
  }

  Future<void> act(String key, String title) async {
    if (loading || busy || uncertain || !actions.containsKey(key)) return;
    if (key == 'edit') {
      await push(context, Editor(api, d, editNum: s(head['num'])));
      if (mounted) await load();
      return;
    }
    if (key == 'balance') {
      final sum = docs[d.summary]!;
      await openRelated(
        api.can(d.summary, 'statement') && partner(head).isNotEmpty
            ? Statement(api, sum, partner(head))
            : Records(api, sum, keyword: partner(head)),
      );
      return;
    }
    if (d.key == 'prod_in' && key == 'audit' && !head.containsKey('plan_num')) {
      flash(context, '请先将服务端升级至 2.7.0，避免入库重复扣料');
      return;
    }
    final opened = data;
    final message = switch (key) {
      'delete' => '$deleteImpact删除后不可恢复。',
      'convert' =>
        '按 ${api.user['today']} 整单转换，金额 ${money(head['total'])}，'
            '立即${d.target == 'sale' ? '扣减库存并记应收' : '增加库存并记应付'}。',
      'recall' => '当前审批步骤将失效，单据恢复待审核，库存和往来不变。',
      'reverse' =>
        d.key == 'prod_out'
            ? '反审核将退回本单领用的原料，单据恢复待审核。'
            : '反审核将撤销本单的库存变动，单据恢复待审核。',
      'approve' => '确认已核对单据并同意本级审批。',
      _ => switch (d.key) {
        'prod_in' => '审核只增加成品库存，原料由生产领料单扣减。',
        'prod_out' => '审核后将从领料仓库扣减本单材料。',
        'misc_in' || 'misc_out' => '审核后立即更新库存。',
        'transfer' || 'check' => '保存时已更新库存，审核只变更状态。',
        _ => d.type == 'bill' ? '按现有审批流程处理，不重复记账。' : '请确认已核对单据。',
      },
    };
    final openedId = loadId;
    confirming = true;
    setState(() => busy = true);
    final proceed = await confirm(
      context,
      key == 'delete' ? '删除${d.label}单据？' : title,
      join([
        join([
          head['num'],
          head['plan_num'],
          partner(head),
          head['dept'],
          head['receiver'],
        ]),
        message,
      ], '\n\n'),
      demo: api.demo,
      action: key == 'delete' ? '确认删除' : '确认',
      destructive: key == 'delete',
    );
    confirming = false;
    if (!proceed || !mounted || openedId != loadId) {
      if (mounted) setState(() => busy = false);
      return;
    }
    bool deleted = false;
    try {
      if (!identical(opened, data)) throw const Problem('原单已更新，请重新核对');
      final result = await api.action(d, opened, key);
      if (!mounted) return;
      if (key == 'delete') {
        deleted = true;
        flash(context, '已删除 ${head['num']}');
        Navigator.pop(context);
        return;
      }
      final num = first([result['billnum'], result['num']]);
      if (key == 'convert') {
        flash(
          context,
          join([
            result['replayed'] == true
                ? '已核实原单'
                : '已生成${docs[d.target]!.label}',
            num,
          ]),
        );
        if (api.can(d.target) && num.isNotEmpty) {
          await push(context, Detail(api, docs[d.target]!, {'num': num}));
        }
      } else {
        flash(
          context,
          first([
            result['status'],
            amount(result['remain']) > 0 ? '已通过，等待下一步审批' : '操作成功',
          ]),
        );
      }
    } catch (e) {
      if (mounted) {
        uncertain = e is Problem && e.uncertain;
        flash(context, errorText(e));
      }
    } finally {
      if (mounted && !deleted) {
        setState(() => busy = false);
        // A read after resuming updates the status but cannot confirm our write.
        if (!uncertain ||
            d.versionedInventory ||
            (d.type == 'bill' && loading)) {
          await load();
        }
      }
    }
  }

  Widget summary() {
    final r = head;
    String warehouse(dynamic id) =>
        id == null ? '' : first([api.user['warehouses']?[s(id)], '仓库 $id']);
    String transferWarehouse(String side) {
      final id = r['wid_$side'];
      return first([
        if (id != null) api.user['warehouses']?[s(id)],
        r['wname_$side'],
        if (widget.row['wid_$side'] == id) widget.row['wname_$side'],
        warehouse(id),
      ]);
    }

    final value = d.funds
        ? r['amount']
        : r['total'] != null
        ? total(r)
        : linesTotal(items);
    final title = first([r['num'], r['name'], r['billnum'], d.label]);
    final party = first([partner(r), if (d.reviewedMisc) r['reason']]);
    return ColoredBox(
      color: Colors.white,
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(child: SelectableText(title, style: bold)),
                if (state.isNotEmpty) status(state),
              ],
            ),
            if (r['period_closed'] == true)
              const Text('已结账 · 原单只读', style: small),
            if (d.type == 'production' &&
                missingVersion &&
                r['actions'] is List &&
                r['actions'].isNotEmpty)
              const Text('生产单操作需升级服务器后再核对。', style: small),
            if (d.stockReview &&
                missingVersion &&
                api.can(d.key, 'write') &&
                state == '待审核' &&
                r['period_closed'] != true &&
                r['actions'] is! List)
              Text(
                '${d.postedInventory ? d.label : '出入库单'}操作需升级服务器后再核对。',
                style: small,
              ),
            if (d.priced || d.funds)
              Text(
                money(value),
                style: bold.copyWith(fontSize: 25, color: teal),
              ),
            gap,
            const Divider(),
            const SizedBox(height: 6),
            info('日期', dateOf(r)),
            info('材料领用计划', r['plan_num']),
            if (d.directMisc) info(d.miscLabel, r['reason']),
            if (!d.directMisc || s(r['reason']) != party)
              info(
                d.reviewedMisc
                    ? d.miscLabel
                    : d.party.isEmpty
                    ? '往来单位'
                    : d.partyLabel,
                party,
              ),
            info('产品编号', r['code']),
            info('条码', r['barcode']),
            info('规格', r['spec']),
            info('单位', r['unit']),
            info('联系人', r['person']),
            info('电话', first([r['mobile'], r['phone']])),
            info('地址', r['address']),
            if (d.key == 'transfer') ...[
              info('调出仓库', transferWarehouse('from')),
              info('调入仓库', transferWarehouse('to')),
            ] else
              info(
                '仓库',
                first([r['warehouse'], r['wid_name'], warehouse(r['wid'])]),
              ),
            if (d.type == 'stock' || d.type == 'moves') ...[
              info('数量', join([qty(r['qty']), r['unit']])),
              info('单价', money(r['price'])),
              info('金额', money(r['total'] ?? r['amount'])),
              info('业务', r['btype']),
            ],
            if (d.key == 'products') ...[
              info('进价', money(r['price_in'])),
              info('售价', money(r['price_sale'])),
            ],
            info('部门', r['dept']),
            info('领料人', r['receiver']),
            info('资金账户', r['account']),
            info('转入账户', r['account_to']),
            info('收付方式', r['way']),
            info('发票号码', r['invoicenum']),
            info('关联单号', r['billnum']),
            info('类别', first([r['category'], r['sort']])),
            info(d.key == 'transfer' ? '经手人' : '经办人', r['keyman']),
            info('制单人', r['operator']),
            if (!d.stockReview || r['audit'] == '已审核')
              info('审核人', r['auditor'])
            else if (r['audit'] == '待审核' &&
                rows(data['logs']).lastOrNull?['action'] == '反审核')
              info('反审人', r['auditor']),
            for (final e in {
              'freight': '运费',
              'misc_fee': '杂费',
              'discount': '优惠',
              'paid': '随单收付',
            }.entries)
              if (amount(r[e.key]) != 0) info(e.value, money(r[e.key])),
            info(
              '备注',
              first([
                r['memo'],
                if (!d.directMisc &&
                    (!d.reviewedMisc || s(r['reason']) != party))
                  r['reason'],
                r['memo1'],
              ]),
            ),
            if (d.type == 'bill' && api.can(d.invoice, 'write'))
              TextButton.icon(
                icon: const Icon(Icons.receipt_long_outlined),
                label: const Text('登记发票'),
                onPressed: busy || uncertain
                    ? null
                    : () => openRelated(
                        Editor(
                          api,
                          docs[d.invoice]!,
                          seed: {'partner': partner(r), 'billnum': r['num']},
                        ),
                      ),
              ),
            if (d.type == 'stock' && api.can('moves'))
              TextButton.icon(
                icon: const Icon(Icons.swap_vert),
                label: const Text('查看出入库'),
                onPressed: () => push(
                  context,
                  Records(
                    api,
                    docs['moves']!,
                    keyword: s(r['code']),
                    warehouse: s(r['warehouse']),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget detailLine(String section, Data row, Widget child) => rowSurface(
    selected: currentLines[section] == row,
    onTap: () => setState(() => currentLines[section] = row),
    child: child,
  );

  List<Widget> content() => [
    summary(),
    if (d.type == 'bill' &&
        !api.demo &&
        !data.containsKey('review') &&
        head['period_closed'] != true &&
        api.can(d.key, 'write') &&
        {'待审核', '审批中'}.contains(state))
      const Padding(
        padding: EdgeInsets.all(16),
        child: Text('购销审核和撤回需升级服务器后操作。', style: TextStyle(color: orange)),
      ),
    if (d.lines) ...[
      section(
        d.key == 'check' ? '盘点差异' : '商品明细',
        Text('${items.length} 项', style: small),
      ),
      if (items.isEmpty) empty(d.key == 'check' ? '无差异明细' : '无明细'),
      for (final x in items)
        detailLine(
          'items',
          x,
          Column(
            children: [
              ListTile(
                title: Text(
                  first([x['pname'], x['name'], x['pcode']]),
                  style: bold,
                ),
                subtitle: Text(
                  join([
                    join([x['pcode'], x['spec'], x['batchno']]),
                    if (d.priced)
                      '单价 ${qty(x['price'])}${(x['discont'] ?? 100) != 100 ? ' · 折扣 ${x['discont']}%' : ''}',
                    x['memo'],
                  ], '\n'),
                  style: small,
                ),
                trailing: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Text(join([qty(x['qty']), x['unit']], ' '), style: bold),
                    if (d.priced)
                      Text(money(x['total'] ?? subtotal(x)), style: small),
                  ],
                ),
              ),
              const Divider(),
            ],
          ),
        ),
    ],
    if (rows(data['steps']).isNotEmpty) section('审批进度'),
    for (final x in rows(data['steps']))
      detailLine(
        'steps',
        x,
        ListTile(
          title: Text('第 ${x['level']} 级 · ${first([x['approver'], '管理员'])}'),
          trailing: status(s(x['status'])),
        ),
      ),
    if (rows(data['logs']).isNotEmpty) section('流转记录'),
    for (final x in rows(data['logs']).reversed)
      detailLine(
        'logs',
        x,
        ListTile(
          title: Text(
            join([
              const {
                    'approve': '审批通过',
                    'audit': '确认审核',
                    'recall': '撤回审批',
                    'reverse': '反审核',
                  }[x['action']] ??
                  x['action'],
              x['to_status'],
            ]),
          ),
          subtitle: Text(
            join([
              first([x['realname'], x['username']]),
              first([x['created_at'], x['ts']]),
              x['memo'],
              x['remark'],
            ]),
          ),
        ),
      ),
    const SizedBox(height: 20),
  ];
  @override
  Widget build(BuildContext context) => PopScope(
    canPop: !busy,
    child: Scaffold(
      appBar: AppBar(
        title: Text(d.label),
        actions: [
          if (api.demo) label('示例模式'),
          IconButton(
            tooltip: '刷新',
            onPressed: busy || loading ? null : load,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: loading
          ? spinner()
          : error.isNotEmpty
          ? empty(error, retry: load)
          : RefreshIndicator(
              onRefresh: () async {
                if (!busy) await load();
              },
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                children: content(),
              ),
            ),
      bottomNavigationBar: uncertain
          ? footer(
              const Text(
                '结果未确认，请返回查单，避免重复提交。',
                style: TextStyle(color: orange),
              ),
            )
          : loading || error.isNotEmpty || actions.isEmpty
          ? null
          : footer(
              Row(
                spacing: 10,
                children: [
                  for (final e in actions.entries)
                    Expanded(
                      child: e.key == 'edit'
                          ? OutlinedButton(
                              onPressed: busy
                                  ? null
                                  : () => act(e.key, e.value),
                              child: Text(e.value),
                            )
                          : e.key == 'delete'
                          ? OutlinedButton.icon(
                              style: OutlinedButton.styleFrom(
                                foregroundColor: Theme.of(context)
                                    .colorScheme
                                    .error,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 8,
                                ),
                              ),
                              icon: const Icon(Icons.delete_outline, size: 19),
                              label: Text(actions.length > 2 ? '删除' : e.value),
                              onPressed: busy
                                  ? null
                                  : () => act(e.key, e.value),
                            )
                          : FilledButton(
                              style: FilledButton.styleFrom(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 6,
                                ),
                              ),
                              onPressed: busy
                                  ? null
                                  : () => act(e.key, e.value),
                              child: Text(e.value, textAlign: TextAlign.center),
                            ),
                    ),
                ],
              ),
            ),
    ),
  );
}

class Statement extends StatefulWidget {
  const Statement(
    this.api,
    this.doc,
    this.name, {
    super.key,
    this.from = '',
    this.to = '',
  });
  final Api api;
  final Doc doc;
  final String name, from, to;
  @override
  State<Statement> createState() => _StatementState();
}

class _StatementState extends State<Statement> {
  Data? currentLine;
  Future<Data> load() {
    currentLine = null;
    return widget.api.statement(
      widget.doc,
      widget.name,
      widget.from,
      widget.to,
    );
  }

  late Future<Data> future = load();
  @override
  Widget build(BuildContext context) {
    final settle = docs[widget.doc.settle]!;
    return Scaffold(
      appBar: AppBar(title: Text(widget.doc.label)),
      body: FutureBuilder<Data>(
        future: future,
        builder: (context, snapshot) {
          if (snapshot.hasError) {
            return empty(
              errorText(snapshot.error!),
              retry: () => setState(() => future = load()),
            );
          }
          if (!snapshot.hasData) return spinner();
          final Data data = snapshot.data!, summary = data['summary'];
          final entries = rows(data['rows']);
          return ListView.builder(
            itemCount: entries.length + 1,
            itemBuilder: (_, i) {
              if (i == 0) {
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Material(
                      color: Colors.white,
                      child: Padding(
                        padding: const EdgeInsets.all(18),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(widget.name, style: bold),
                            Text(
                              '${first([data['d1'], '期初'])} 至 ${first([data['d2'], '当前'])}',
                              style: small,
                            ),
                            gap,
                            Text(
                              '${widget.doc.key == 'c_sum' ? '应收' : '应付'} ${money(summary['total_owed'])}',
                              style: bold.copyWith(fontSize: 22, color: teal),
                            ),
                            gap,
                            info('期初余额', money(summary['prev_owed'])),
                            info('本期发生', money(summary['payable'])),
                            info(
                              widget.doc.key == 'c_sum' ? '本期已收' : '本期已付',
                              money(summary['paid']),
                            ),
                          ],
                        ),
                      ),
                    ),
                    section('对账明细', Text('${entries.length} 条', style: small)),
                  ],
                );
              }
              final r = entries[i - 1];
              return rowSurface(
                selected: currentLine == r,
                onTap: () => setState(() => currentLine = r),
                child: ListTile(
                  title: Text(first([r['pname'], r['btype']])),
                  subtitle: Text(join([r['mdate'], r['btype'], r['num']])),
                  trailing: Text(money(r['total']), style: bold),
                ),
              );
            },
          );
        },
      ),
      bottomNavigationBar: !widget.api.can(settle.key, 'write')
          ? null
          : footer(
              FilledButton(
                onPressed: () async {
                  await push(
                    context,
                    Editor(widget.api, settle, seed: {'partner': widget.name}),
                  );
                  if (mounted) setState(() => future = load());
                },
                child: Text(settle.label),
              ),
            ),
    );
  }
}
