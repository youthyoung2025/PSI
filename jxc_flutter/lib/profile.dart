part of 'main.dart';

String _menuScope(Api api) => '${api.origin}\n${s(api.user['username'])}';

extension _Profile on _HomeState {
  List<Widget> profile() {
    final allowed = api.available;
    final hiddenCount = allowed.length - visible.length;
    final stamp = lastSync?.toLocal().toIso8601String().substring(11, 16);
    final sync = api.demo
        ? '本机示例'
        : error.isNotEmpty
        ? '同步失败'
        : loading || stamp == null
        ? '同步中'
        : '已同步 $stamp';
    final login = s(api.user['username']);
    final name = api.name;
    Widget count(int n, String title) => Expanded(
      child: Column(
        children: [
          Text(
            '$n',
            style: const TextStyle(
              fontSize: 23,
              fontWeight: FontWeight.bold,
              color: ink,
            ),
          ),
          Text(title, style: small, textAlign: TextAlign.center),
        ],
      ),
    );
    Widget row(
      IconData icon,
      String title,
      String value, {
      Color color = muted,
      VoidCallback? onTap,
    }) {
      final link = onTap != null;
      return InkWell(
        onTap: onTap,
        child: Padding(
          padding: EdgeInsets.symmetric(
            horizontal: 18,
            vertical: link ? 16 : 14,
          ),
          child: Row(
            children: [
              Icon(icon, color: color, size: 21),
              const SizedBox(width: 12),
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 106),
                child: Text(
                  title,
                  style: TextStyle(
                    fontSize: 15,
                    color: ink,
                    fontWeight: link ? FontWeight.w600 : FontWeight.w500,
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  value,
                  textAlign: TextAlign.end,
                  style: TextStyle(color: link ? color : muted, fontSize: 14),
                ),
              ),
              if (link) const Icon(Icons.chevron_right, size: 19, color: muted),
            ],
          ),
        ),
      );
    }

    const inset = Divider(indent: 51);
    const rule = SizedBox(height: 34, child: VerticalDivider(width: 1));
    return [
      Container(
        color: const Color(0xff00695f),
        padding: const EdgeInsets.fromLTRB(20, 10, 20, 24),
        child: Row(
          children: [
            CircleAvatar(
              radius: 30,
              backgroundColor: const Color(0xffd9f2ec),
              foregroundColor: const Color(0xff005a52),
              child: name.isEmpty
                  ? const Icon(Icons.person_outline)
                  : Text(
                      name.characters.first.toUpperCase(),
                      style: const TextStyle(
                        fontSize: 24,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
            ),
            const SizedBox(width: 15),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Wrap(
                    crossAxisAlignment: WrapCrossAlignment.center,
                    spacing: 10,
                    runSpacing: 4,
                    children: [
                      Text(
                        name,
                        style: const TextStyle(
                          color: Colors.white,
                          fontWeight: FontWeight.bold,
                          fontSize: 22,
                        ),
                      ),
                      if (!api.demo) label(api.accountType, Colors.white),
                    ],
                  ),
                  if (login.isNotEmpty && login != name) ...[
                    const SizedBox(height: 4),
                    Text(
                      '账号  $login',
                      style: const TextStyle(
                        color: Color(0xffc1ede4),
                        fontSize: 14,
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
      Material(
        color: Colors.white,
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 16),
          child: Row(
            children: [
              count(allowed.where((d) => api.can(d.key)).length, '可查询'),
              rule,
              count(
                allowed.where((d) => api.can(d.key, 'write')).length,
                '可新建',
              ),
              rule,
              count(visible.length, '已显示'),
            ],
          ),
        ),
      ),
      section('工作台设置'),
      Material(
        color: Colors.white,
        child: Column(
          children: [
            row(
              Icons.tune_rounded,
              '菜单显示',
              allowed.isEmpty
                  ? '暂无授权'
                  : hiddenCount == 0
                  ? '全部显示'
                  : '已隐藏 $hiddenCount 项',
              color: teal,
              onTap: allowed.isEmpty || !menusReady ? null : editMenus,
            ),
            if (hasTasks) ...[
              inset,
              row(
                Icons.task_alt_rounded,
                '我的待办',
                error.isNotEmpty || loading
                    ? sync
                    : join([
                        if (production)
                          '我制单待审 ${countOf(productionQueue(true))} 笔',
                        if (review) '待我审核 ${countOf(productionQueue(false))} 笔',
                        if (personal) '审批 ${api.tasks.length} 笔',
                        if (shared) '共享 $pendingCount 笔',
                      ]),
                color: blue,
                onTap: () => select(1),
              ),
            ],
          ],
        ),
      ),
      section(
        '系统信息',
        Text(sync, style: small.copyWith(color: error.isEmpty ? teal : orange)),
      ),
      Material(
        color: Colors.white,
        child: Column(
          children: [
            row(Icons.dns_outlined, '服务器', api.origin),
            inset,
            row(
              Icons.layers_outlined,
              '服务端版本',
              first([api.user['version'], '未知']),
            ),
            inset,
            row(Icons.phone_android, '客户端版本', '0.3.12'),
          ],
        ),
      ),
      const SizedBox(height: 22),
      Padding(
        padding: edge,
        child: OutlinedButton.icon(
          onPressed: leaving ? null : signOut,
          style: OutlinedButton.styleFrom(
            backgroundColor: Colors.white,
            side: const BorderSide(color: line),
            foregroundColor: const Color(0xffb03122),
          ),
          icon: const Icon(Icons.logout, size: 19),
          label: Text(api.demo ? '退出示例' : '退出登录'),
        ),
      ),
    ];
  }
}

class _MenuDisplay extends StatefulWidget {
  const _MenuDisplay(this.api, this.hidden);
  final Api api;
  final Set<String> hidden;

  @override
  State<_MenuDisplay> createState() => _MenuDisplayState();
}

class _MenuDisplayState extends State<_MenuDisplay> {
  Api get api => widget.api;
  late final hidden = Set<String>.of(widget.hidden);
  bool saving = false;
  String query = '';
  bool shown(Doc d) => !hidden.contains(d.key);

  void showItems(Iterable<Doc> items, bool on) {
    if (saving) return;
    setState(() {
      final keys = items.map((d) => d.key);
      if (on) {
        hidden.removeAll(keys);
      } else {
        hidden.addAll(keys);
      }
    });
  }

  Future<void> save() async {
    if (saving) return;
    setState(() => saving = true);
    try {
      if (!api.demo) {
        await _settings
            .invokeMethod<void>('saveHidden', {
              'scope': _menuScope(api),
              'hidden': hidden.toList()..sort(),
            })
            .timeout(const Duration(seconds: 3));
      }
      if (mounted) Navigator.pop(context, hidden);
    } catch (_) {
      if (mounted) {
        setState(() => saving = false);
        flash(context, '本机菜单设置未保存，请重试');
      }
    }
  }

  Widget group(String title, List<Doc> items) {
    final n = items.where(shown).length;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(18, 4, 8, 0),
          child: Row(
            children: [
              Text(title, style: bold),
              const SizedBox(width: 8),
              Expanded(child: Text('$n / ${items.length}', style: small)),
              TextButton(
                onPressed: () => showItems(items, n != items.length),
                child: Text(n == items.length ? '隐藏该组' : '显示该组'),
              ),
            ],
          ),
        ),
        Material(
          color: Colors.white,
          child: Column(
            children: [
              for (final d in items) ...[
                if (d != items.first) const Divider(indent: 68),
                SwitchListTile(
                  key: ValueKey('show-${d.key}'),
                  contentPadding: const EdgeInsets.symmetric(
                    horizontal: 16,
                    vertical: 2,
                  ),
                  secondary: symbol(d),
                  title: Text(
                    d.label,
                    style: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  subtitle: Text(api.permissionLabel(d), style: small),
                  value: shown(d),
                  onChanged: saving ? null : (on) => showItems([d], on),
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final allowed = api.available;
    final n = allowed.where(shown).length;
    final matches = allowed
        .where((d) => '${d.group}${d.label}'.contains(query))
        .toList();
    return Scaffold(
      appBar: AppBar(
        title: const Text('菜单显示'),
        actions: [
          TextButton(
            onPressed: () => showItems(allowed, n < allowed.length),
            child: Text(n == allowed.length ? '全部隐藏' : '全部显示'),
          ),
        ],
      ),
      body: Column(
        children: [
          Material(
            color: Colors.white,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(18, 4, 18, 14),
              child: Column(
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          '已显示 $n / ${allowed.length} 项',
                          style: bold,
                        ),
                      ),
                      Text(api.demo ? '示例模式' : '仅本机当前账号', style: small),
                    ],
                  ),
                  if (allowed.length > 8) ...[
                    gap,
                    searchBox(
                      '搜索授权菜单',
                      (v) => setState(() => query = v.trim()),
                    ),
                  ],
                ],
              ),
            ),
          ),
          Expanded(
            child: ListView(
              keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
              padding: const EdgeInsets.only(bottom: 16),
              children: [
                if (matches.isEmpty) empty('没有匹配的业务'),
                for (final name in matches.map((d) => d.group).toSet())
                  group(name, matches.where((d) => d.group == name).toList()),
              ],
            ),
          ),
        ],
      ),
      bottomNavigationBar: footer(
        SizedBox(
          width: double.infinity,
          child: FilledButton(
            onPressed: saving ? null : save,
            child: const Text('保存显示设置'),
          ),
        ),
      ),
    );
  }
}
