part of 'main.dart';

class Editor extends StatefulWidget {
  const Editor(
    this.api,
    this.doc, {
    super.key,
    this.seed = const {},
    this.editNum,
  });
  final String? editNum;
  final Api api;
  final Doc doc;
  final Data seed;
  @override
  State<Editor> createState() => _EditorState();
}

class _EditorState extends State<Editor> with WidgetsBindingObserver {
  Api get api => widget.api;
  Doc get d => widget.doc;
  late Draft form;
  Data? currentLine;
  Data get f => form.fields;
  String error = '';
  String? savedNum;
  String? draftOwner;
  bool get waitForSave =>
      d.versionedInventory || d.directMisc || d.type == 'bill';
  bool sending = false;
  bool feesOpen = false;
  int loadId = 0;
  bool loading = true,
      busy = false,
      dirty = false,
      uncertain = false,
      stale = false;
  bool get locked =>
      loading ||
      error.isNotEmpty ||
      busy ||
      uncertain ||
      stale ||
      savedNum != null;
  final addKey = GlobalKey();
  @override
  void initState() {
    super.initState();
    if (_recheckRecords(d)) WidgetsBinding.instance.addObserver(this);
    load();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed || savedNum != null) return;
    final route = ModalRoute.of(context);
    if (route == null || !route.isActive) return;
    // Only dismiss this editor's pickers and confirmations, never a detail page.
    if (!route.isCurrent) {
      Navigator.of(context).popUntil((r) => r == route || r is! PopupRoute);
      if (!route.isCurrent) return;
    }
    FocusScope.of(context).unfocus();
    // A request already left the device. Wait for its result before reading again.
    if (sending && waitForSave) {
      loadId++;
      setState(() => loading = true);
      return;
    }
    load();
  }

  Future<void> load() async {
    final id = ++loadId;
    bool current() => mounted && id == loadId && savedNum == null;
    setState(() {
      loading = true;
      error = '';
    });
    try {
      await api.refresh();
      if (!current()) return;
      final owner = s(api.user['username']);
      if (draftOwner != null && draftOwner != owner) {
        throw const Problem('登录账号已变化，请返回后重新开单');
      }
      Data? existing;
      if (widget.editNum != null) {
        if (!api.can(d.key)) throw const Problem('当前账号没有查询权限');
        existing = await api.detail(d, {'num': widget.editNum});
        if (!current()) return;
        final head = existing['head'];
        if (d.type != 'production' ||
            inventoryVersion(head) == null ||
            head['revision'] is! int ||
            head['audit'] != '待审核' ||
            head['unposted'] != true ||
            !api.canAct(d, head, 'edit')) {
          throw const Problem('该单据已不可修改，请返回详情核对');
        }
        if (draftOwner != null &&
            (head['expected'] != f['expected'] ||
                head['revision'] != f['revision'])) {
          throw const Problem('原单已变更，请返回详情重新核对');
        }
      } else if (!api.can(d.key, 'write')) {
        throw const Problem('当前账号没有新建权限');
      }
      final opts = await api.options(d);
      if (!current()) return;
      if (draftOwner == null) {
        form = Draft(d, opts, api.user, widget.seed);
        if (existing != null) form.loadProduction(existing);
      }
      if (_recheckRecords(d)) {
        form.refreshOptions(
          opts,
          showStock: api.can('stock'),
          original: existing?['head'],
        );
        draftOwner = owner;
      }
    } catch (e) {
      if (current()) error = errorText(e);
    } finally {
      if (current()) setState(() => loading = false);
    }
  }

  void change(VoidCallback fn) {
    if (locked) return;
    setState(() {
      dirty = true;
      fn();
    });
  }

  void selectLine(Data x) {
    if (!locked && currentLine != x) setState(() => currentLine = x);
  }

  Future<void> save() async {
    if (locked) return;
    FocusScope.of(context).unfocus();
    late final Data body;
    try {
      body = form.build();
    } on Problem catch (e) {
      flash(context, e.message);
      return;
    }
    final summary = join([
      widget.editNum,
      f['name'],
      f['partner'],
      form.lookup('departments', 'dept'),
      f['receiver'],
      f['account'],
      f['account_to'],
      form.lookup('warehouses', 'wid'),
      f['plan_num'],
      if (d.type == 'invoice') ...[f['invoicenum'], f['billnum']],
      if (f['wid_to'] != null) '调入 ${form.lookup('warehouses', 'wid_to')}',
      if (d.key == 'transfer' && s(body['keyman']).isNotEmpty)
        '经手人：${body['keyman']}',
      if (d.lines) '${form.items.length} 项',
      if (d.priced) money(form.value),
      if (d.funds) money(f['amount']),
    ]);
    final opened = loadId;
    setState(() => busy = true);
    if (!await confirm(
          context,
          '保存${d.label}',
          join([summary, d.impact], '\n\n'),
          action: '确认保存',
          demo: api.demo,
        ) ||
        !mounted ||
        opened != loadId) {
      if (mounted) setState(() => busy = false);
      return;
    }
    sending = true;
    try {
      if (widget.editNum != null) {
        await api.put(
          '${d.detailPath}/${Uri.encodeComponent(widget.editNum!)}',
          body,
          expected: inventoryVersion(f)!,
        );
        sending = false;
        if (mounted) {
          flash(context, '已修改 ${widget.editNum}');
          Navigator.pop(context);
        }
        return;
      }
      if (d.key == 'prod_out') body['request_id'] = issueRequestId();
      Data result;
      try {
        result = await api.post(d.path, body);
      } on DuplicateIssue catch (e) {
        if (!mounted) return;
        sending = false;
        if (opened != loadId) {
          throw const Problem('可能重复领料，请重新核对后保存。');
        }
        final proceed = await confirm(
          context,
          '可能重复领料',
          '$summary\n\n${e.message}',
          action: '仍要新建',
        );
        if (!mounted) return;
        if (!proceed || opened != loadId) {
          setState(() => busy = false);
          return;
        }
        sending = true;
        result = await api.post(d.path, {
          ...body,
          'duplicate_confirmation': e.confirmation,
        });
      }
      sending = false;
      if (!mounted) return;
      final num = first([result['num'], result['billnum']]);
      flash(
        context,
        join([
          if (result['replayed'] == true)
            d.key == 'prod_out' ? '沿用已保存的领料单' : '已核实原单'
          else
            '已保存',
          num,
        ]),
      );
      if (api.can(d.key) && num.isNotEmpty) {
        // Keep this route alive until any follow-up audit has finished.
        setState(() => savedNum = num);
      } else {
        Navigator.pop(context);
      }
    } catch (e) {
      sending = false;
      if (mounted) {
        setState(() {
          busy = false;
          uncertain = e is Problem && e.uncertain;
          stale = e is Problem && e.stale;
        });
        if (opened != loadId && waitForSave) {
          final retry = loadId + 1;
          await load();
          if (retry != loadId) return;
        }
        if (mounted && error.isEmpty) flash(context, errorText(e));
      }
    }
  }

  Future<Data?> pick(String title, Rows list, {bool products = false}) async {
    FocusScope.of(context).unfocus();
    final opened = loadId;
    final wid = f['wid'];
    final result = await showModalBottomSheet<Data>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.white,
      builder: (c) => Picker(
        title,
        list,
        products ? (kw) => api.products(d, wid, kw) : null,
      ),
    );
    return opened == loadId && !locked ? result : null;
  }

  Future<void> add() async {
    if (locked) return;
    if (f['wid'] == null) {
      flash(context, '请先选择仓库');
      return;
    }
    final x = await pick('选择商品', [], products: true);
    if (x == null || !mounted || locked) return;
    try {
      form.add(x);
      change(() {});
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final c = addKey.currentContext;
        if (c != null) {
          Scrollable.ensureVisible(
            c,
            alignment: 0.9,
            duration: const Duration(milliseconds: 230),
          );
        }
      });
    } on Problem catch (e) {
      flash(context, e.message);
    }
  }

  Future<void> select(
    String key,
    String title,
    Rows choices, {
    bool id = false,
  }) async {
    if (locked) return;
    final x = await pick('选择$title', choices);
    if (x == null || !mounted || locked) return;
    final value = x[id ? 'id' : 'name'];
    if (f[key] == value) return;
    final opened = loadId;
    final resetOrder =
        key == 'partner' &&
        d.type == 'order' &&
        s(f[key]).isNotEmpty &&
        (form.items.isNotEmpty || s(f['memo']).isNotEmpty);
    if (resetOrder) {
      if (!await confirm(
            context,
            '更换$title',
            '从「${f[key]}」更换为「$value」会清空当前明细和备注。',
            action: '确认更换',
            destructive: true,
          ) ||
          !mounted) {
        return;
      }
    } else if (key == 'wid' && form.items.isNotEmpty) {
      if (!await confirm(
            context,
            '切换仓库',
            '切换后会清空当前明细，请在新仓库重新选择商品。',
            action: '切换',
          ) ||
          !mounted) {
        return;
      }
    }
    if (opened != loadId) return;
    change(() {
      f[key] = value;
      if (key == 'wid' || resetOrder) {
        form.items.clear();
        currentLine = null;
      }
      if (resetOrder) f['memo'] = '';
      if (key == 'wid') f.remove('wid_to');
      if (key == 'dept') f.remove('receiver');
      if (key == 'account') f.remove('account_to');
    });
  }

  Widget field(
    String key,
    String title, {
    bool number = false,
    Data? item,
    bool readOnly = false,
    bool enabled = true,
    String? hint,
    String? suffix,
  }) {
    final source = item ?? f;
    // TextFormField retains its controller when only initialValue changes.
    final scope = switch (key) {
      'receiver' => f['dept'],
      'memo' when d.type == 'order' => f['partner'],
      _ => null,
    };
    return TextFormField(
      key: ValueKey((source, key, scope)),
      initialValue: s(source[key]),
      onTap: item == null ? null : () => selectLine(item),
      enabled: enabled,
      readOnly: readOnly,
      style: TextStyle(color: readOnly ? muted : ink, fontSize: 15),
      keyboardType: number
          ? const TextInputType.numberWithOptions(decimal: true)
          : key == 'mobile'
          ? TextInputType.phone
          : TextInputType.text,
      inputFormatters: number
          ? [
              TextInputFormatter.withFunction(
                (old, next) =>
                    RegExp(r'^\d*\.?\d*$').hasMatch(next.text) ? next : old,
              ),
            ]
          : null,
      onChanged: (v) => change(() => source[key] = v.trim()),
      decoration: InputDecoration(
        labelText: title,
        hintText: hint,
        suffixText: suffix,
        floatingLabelBehavior: FloatingLabelBehavior.always,
        fillColor: readOnly ? soft : Colors.white,
      ),
    );
  }

  Widget choice(
    String title,
    String value,
    VoidCallback tap, {
    IconData icon = Icons.expand_more,
  }) => InkWell(
    onTap: tap,
    borderRadius: radius,
    child: InputDecorator(
      decoration: InputDecoration(
        labelText: title,
        floatingLabelBehavior: FloatingLabelBehavior.always,
        suffixIcon: Icon(icon, size: 20),
      ),
      child: Text(
        value.isEmpty ? '请选择' : value,
        style: TextStyle(fontSize: 15, color: value.isEmpty ? muted : ink),
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
    ),
  );
  Widget option(
    String key,
    String title,
    String source, {
    bool id = false,
    Rows? options,
  }) => choice(
    title,
    id ? form.lookup(source, key) : s(f[key]),
    () => select(key, title, options ?? rows(form.options[source]), id: id),
  );
  Widget pair(Widget a, Widget b) => Row(
    crossAxisAlignment: CrossAxisAlignment.start,
    spacing: 12,
    children: [
      Expanded(child: a),
      Expanded(child: b),
    ],
  );
  Widget group(List<Widget> children) =>
      Material(color: Colors.white, child: fields(children));
  Widget fields(List<Widget> children) => Padding(
    padding: const EdgeInsets.fromLTRB(16, 18, 16, 16),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      spacing: 17,
      children: children,
    ),
  );
  Widget header() => group([
    if (d.type == 'master') ...[
      field('name', '名称'),
      if (d.key == 'products') ...[
        pair(field('code', '产品编号'), field('pym', '拼音码')),
        pair(field('sort', '类别'), field('unit', '单位')),
        field('spec', '规格'),
        field('barcode', '条码'),
        pair(
          field('price_in', '进价', number: true),
          field('price_sale', '售价', number: true),
        ),
      ] else ...[
        field('person', '联系人'),
        field('mobile', '手机'),
        field('address', '地址'),
      ],
    ] else ...[
      choice('业务日期', s(f['mdate']), () async {
        final opened = loadId;
        final day = await chooseDate(context, s(f['mdate']));
        if (day != null && mounted && opened == loadId) {
          change(() => f['mdate'] = day);
        }
      }, icon: Icons.calendar_today_outlined),
      if (d.party.isNotEmpty) option('partner', d.partyLabel, 'partners'),
      if (d.lines) ...[
        option(
          'wid',
          d.key == 'transfer' ? '调出仓库' : '仓库',
          'warehouses',
          id: true,
        ),
        if (d.key == 'transfer')
          option(
            'wid_to',
            '调入仓库',
            'warehouses',
            id: true,
            options: rows(form.options['warehouses'])
                .where((w) => w['id'] != f['wid'])
                .toList(),
          ),
        if (form.options['plans'] != null)
          choice(
            '材料领用计划',
            first([
              f['plan_num'],
              d.key == 'prod_in' ? '有 BOM 的成品必选' : '未关联计划',
            ]),
            () async {
              final plan = await pick('材料领用计划', [
                {'num': '', 'name': '不关联计划'},
                for (final p in rows(form.options['plans']))
                  {
                    'num': p['num'],
                    'name': join([
                      p['num'],
                      p['pname'],
                      p['warehouse'],
                      p['status'],
                    ]),
                  },
              ]);
              if (plan != null && mounted) {
                change(() => f['plan_num'] = plan['num']);
              }
            },
          ),
        if (d.type == 'production')
          option(
            'dept',
            d.key == 'prod_out' ? '领料部门' : '生产部门',
            'departments',
            id: true,
          ),
        if (d.key == 'prod_out')
          form.receivers.isNotEmpty
              ? option('receiver', '领料人', 'staff', options: form.receivers)
              : field(
                  'receiver',
                  '领料人',
                  enabled: f['dept'] != null,
                  hint: f['dept'] == null ? '请先选择部门' : '请输入姓名',
                ),
        if ({'order', 'bill', 'production', 'misc'}.contains(d.type))
          field('keyman', '经办人'),
        if (d.key == 'transfer' && form.options['transfer_keyman'] == true)
          field('keyman', '经手人'),
      ],
      if (d.funds) ...[
        if (d.type == 'invoice') ...[
          field('invoicenum', '发票号码'),
          field(
            'billnum',
            '关联单号',
            hint: d.key == 'c_inv' ? '销售出库单号（选填）' : '采购入库单号（选填）',
          ),
        ] else ...[
          option(
            'account',
            d.key == 'zhuanzhang' ? '转出账户' : '资金账户',
            'accounts',
          ),
          if (d.key == 'zhuanzhang')
            option(
              'account_to',
              '转入账户',
              'accounts',
              options: rows(form.options['accounts'])
                  .where((x) => x['name'] != f['account'])
                  .toList(),
            ),
          if (d.type == 'expense') field('category', '收支类别'),
          option(
            'way',
            '收付方式',
            'way',
            options: [
              for (final v in ['转账', '现金', '微信', '支付宝', '其他']) {'name': v},
            ],
          ),
        ],
        field('amount', '金额（元）', number: true, hint: '0.00'),
      ],
    ],
  ]);
  Widget item(Data x) => rowSurface(
    key: ObjectKey(x),
    selected: currentLine == x,
    child: Focus(
      canRequestFocus: false,
      onFocusChange: (focused) {
        if (focused) selectLine(x);
      },
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () {
          FocusScope.of(context).unfocus();
          selectLine(x);
        },
        child: itemFields(x),
      ),
    ),
  );

  Widget itemFields(Data x) => fields([
    Row(
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(s(x['name']), style: bold),
              Text(
                join([
                  x['code'],
                  x['spec'],
                  if (x['available'] != null)
                    '库存 ${qty(x['available'])}${s(x['unit'])}',
                ]),
                style: small,
              ),
            ],
          ),
        ),
        IconButton(
          tooltip: '删除明细',
          onPressed: () => change(() {
            if (currentLine == x) currentLine = null;
            form.items.remove(x);
          }),
          icon: const Icon(Icons.delete_outline, color: muted),
        ),
      ],
    ),
    if (d.priced)
      pair(
        field('qty', '数量', item: x, number: true, suffix: s(x['unit'])),
        field(
          'price',
          '单价',
          item: x,
          number: true,
          readOnly: d.key == 'prod_out',
        ),
      )
    else
      field(
        'qty',
        d.key == 'check' ? '实盘数量' : '数量',
        number: true,
        item: x,
        suffix: s(x['unit']),
      ),
    if (d.key == 'sale') field('discont', '折扣 %', item: x, number: true),
    if (d.type == 'bill') field('batchno', '批号', item: x, hint: '选填'),
    if (!{'order', 'production', 'check'}.contains(d.type))
      field('memo', '行备注', item: x, hint: '选填'),
    if (d.priced)
      Align(
        alignment: Alignment.centerRight,
        child: Text(
          '小计  ${money(subtotal(x))}',
          style: bold.copyWith(color: teal),
        ),
      ),
  ]);
  Widget content() => SingleChildScrollView(
    keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
    child: AbsorbPointer(
      absorbing: locked,
      child: ExcludeFocus(
        excluding: locked,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            header(),
            if (d.lines) ...[
              section('商品明细', Text('${form.items.length} 项', style: small)),
              for (final x in form.items) ...[item(x), const Divider()],
              Padding(
                padding: edge.copyWith(top: 12),
                child: OutlinedButton.icon(
                  key: addKey,
                  onPressed: add,
                  icon: const Icon(Icons.add),
                  label: const Text('添加商品'),
                ),
              ),
            ],
            gap,
            if (d.type == 'bill')
              Material(
                color: Colors.white,
                child: ExpansionTile(
                  initiallyExpanded: feesOpen,
                  onExpansionChanged: (open) => feesOpen = open,
                  title: const Text('运费、杂费和优惠'),
                  children: [
                    group([
                      pair(
                        field('freight', '运费', number: true),
                        field('misc_fee', '杂费', number: true),
                      ),
                      field('discount', '优惠', number: true),
                    ]),
                  ],
                ),
              ),
            group([
              field('memo', d.type == 'misc' ? d.miscLabel : '备注', hint: '选填'),
            ]),
            Padding(
              padding: const EdgeInsets.all(18),
              child: Text(d.impact, style: small),
            ),
            const SizedBox(height: 16),
          ],
        ),
      ),
    ),
  );
  @override
  Widget build(BuildContext context) => savedNum != null
      ? Detail(api, d, {
          'num': savedNum,
          if (d.key == 'transfer') ...{
            'keyman': s(f['keyman']),
            'wid_from': f['wid'],
            'wid_to': f['wid_to'],
          },
        })
      : PopScope(
          canPop: !busy && (!dirty || uncertain),
          onPopInvokedWithResult: (popped, _) async {
            if (!popped &&
                !busy &&
                await confirm(context, '离开开单页？', '未保存的内容将丢失。', action: '离开') &&
                context.mounted) {
              Navigator.pop(context);
            }
          },
          child: Scaffold(
            appBar: AppBar(
              title: Text('${widget.editNum == null ? "新建" : "修改"}${d.label}'),
              actions: [
                if (api.demo) Padding(padding: edge, child: label('示例模式')),
              ],
            ),
            body: loading
                ? spinner()
                : error.isNotEmpty
                ? empty(
                    uncertain ? '提交结果未确认，请先返回查单。\n$error' : error,
                    retry: load,
                  )
                : content(),
            bottomNavigationBar: loading || error.isNotEmpty
                ? null
                : footer(
                    uncertain || stale
                        ? Text(
                            stale ? '原单或权限已变化，请返回详情核对。' : '提交结果未确认，请先返回查单。',
                            style: const TextStyle(color: orange),
                          )
                        : Row(
                            spacing: 12,
                            children: [
                              if (d.lines || d.funds)
                                Expanded(
                                  child: Column(
                                    mainAxisSize: MainAxisSize.min,
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        d.lines
                                            ? '共 ${form.items.length} 项'
                                            : '金额合计',
                                        style: small,
                                      ),
                                      if (d.priced || d.funds)
                                        Text(
                                          money(
                                            d.funds ? f['amount'] : form.value,
                                          ),
                                          style: bold.copyWith(
                                            color: teal,
                                            fontSize: 20,
                                          ),
                                        ),
                                    ],
                                  ),
                                ),
                              Expanded(
                                child: FilledButton(
                                  onPressed: busy ? null : save,
                                  child: Text(
                                    busy
                                        ? '提交中…'
                                        : api.demo
                                        ? '预览确认'
                                        : '保存单据',
                                  ),
                                ),
                              ),
                            ],
                          ),
                  ),
          ),
        );
}

class Picker extends StatefulWidget {
  const Picker(this.title, this.source, this.search, {super.key});
  final String title;
  final Rows source;
  final Future<Rows> Function(String)? search;
  @override
  State<Picker> createState() => _PickerState();
}

class _PickerState extends State<Picker> {
  Timer? timer;
  String keyword = '', error = '';
  int seq = 0;
  bool loading = true;
  Rows result = [];
  @override
  void initState() {
    super.initState();
    load();
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  Future<void> load() async {
    final id = ++seq;
    setState(() {
      loading = true;
      error = '';
    });
    try {
      final out = widget.search == null
          ? widget.source
                .where(
                  (r) =>
                      s(r['name'])
                          .toLowerCase()
                          .contains(keyword.toLowerCase()),
                )
                .toList()
          : await widget.search!(keyword);
      if (mounted && seq == id) result = out;
    } catch (e) {
      if (mounted && seq == id) error = errorText(e);
    } finally {
      if (mounted && seq == id) setState(() => loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final products = widget.search != null;
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: SafeArea(
        child: SizedBox(
          height: MediaQuery.sizeOf(context).height * 0.72,
          child: Column(
            children: [
              Padding(
                padding: edge,
                child: Row(
                  children: [
                    Expanded(child: Text(widget.title, style: bold)),
                    IconButton(
                      tooltip: '关闭',
                      onPressed: () => Navigator.pop(context),
                      icon: const Icon(Icons.close),
                    ),
                  ],
                ),
              ),
              Padding(
                padding: edge,
                child: searchBox(products ? '名称、编码、拼音码或条码' : '搜索名称', (v) {
                  timer?.cancel();
                  keyword = v.trim();
                  if (!products) {
                    load();
                    return;
                  }
                  setState(() {
                    seq++;
                    loading = true;
                  });
                  timer = Timer(const Duration(milliseconds: 220), load);
                }),
              ),
              gap,
              Expanded(
                child: loading
                    ? spinner()
                    : error.isNotEmpty || result.isEmpty
                    ? Center(
                        child: SingleChildScrollView(
                          child: error.isNotEmpty
                              ? empty(error, retry: load)
                              : empty('没有可选记录'),
                        ),
                      )
                    : ListView.separated(
                        itemCount: result.length,
                        keyboardDismissBehavior:
                            ScrollViewKeyboardDismissBehavior.onDrag,
                        separatorBuilder: (_, _) => const Divider(),
                        itemBuilder: (context, i) {
                          final x = result[i];
                          return ListTile(
                            onTap: () => Navigator.pop(context, x),
                            title: Text(s(x['name'])),
                            subtitle: products
                                ? Text(
                                    join([
                                      x['code'],
                                      x['spec'],
                                      if (x['available'] != null)
                                        '库存 ${qty(x['available'])}${s(x['unit'])}',
                                    ]),
                                  )
                                : null,
                            trailing: const Icon(Icons.chevron_right, size: 20),
                          );
                        },
                      ),
              ),
              if (products && !loading && error.isEmpty && result.length >= 80)
                const Text('仅显示前 80 项，请缩小搜索范围', style: small),
            ],
          ),
        ),
      ),
    );
  }
}
