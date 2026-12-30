import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'business.dart';
import 'demo.dart';

part 'home.dart';
part 'profile.dart';
part 'records.dart';
part 'editor.dart';

const _settings = MethodChannel('jxc/server');
const teal = Color(0xff00796d),
    ink = Color(0xff192f36),
    muted = Color(0xff63777d),
    line = Color(0xffe3eaeb),
    soft = Color(0xfff2f6f6),
    blue = Color(0xff2864c2),
    orange = Color(0xffbc5714),
    plum = Color(0xff7851b2);
const edge = EdgeInsets.symmetric(horizontal: 18);
const bold = TextStyle(fontWeight: FontWeight.w600, color: ink, fontSize: 16);
const small = TextStyle(color: muted, fontSize: 13);
const radius = BorderRadius.all(Radius.circular(8));
const shape = RoundedRectangleBorder(borderRadius: radius);
const gap = SizedBox(height: 12);

void main() => runApp(const JxcApp());

class JxcApp extends StatefulWidget {
  const JxcApp({super.key, this.font, this.connect});
  final String? font;
  final ServerApi Function(String, VoidCallback)? connect;
  @override
  State<JxcApp> createState() => _JxcAppState();
}

enum _Entry { checking, retry, clearFailed, login, home }

class _JxcAppState extends State<JxcApp> {
  String address = '', username = '';
  Api? session;
  _Entry entry = _Entry.checking;
  String notice = '';

  @override
  void initState() {
    super.initState();
    restore();
  }

  @override
  void dispose() {
    session?.close();
    super.dispose();
  }

  void showEntry(_Entry next, [String message = '']) {
    if (!mounted) return;
    setState(() {
      entry = next;
      notice = message;
    });
  }

  ServerApi connect(String host) {
    late final ServerApi api;
    void expire() {
      if (mounted && session == api) unawaited(leave(expired: true));
    }

    api = widget.connect?.call(host, expire) ?? ServerApi(host, expire);
    return api;
  }

  Future<void> restore() async {
    showEntry(_Entry.checking);
    ServerApi? api;
    try {
      final inputs = await _settings.invokeMapMethod<String, String>(
        'loadInputs',
      );
      address = inputs?['server'] ?? '';
      username = inputs?['username'] ?? '';
      final text = await _settings.invokeMethod<String>('loadSession');
      if (!mounted) return;
      if (text == null) {
        showEntry(_Entry.login);
        return;
      }
      final saved = SavedSession.decode(text);
      api = connect(saved.origin);
      await api.resume(saved).timeout(const Duration(seconds: 8));
      if (!mounted) return;
      session = api;
      showEntry(_Entry.home);
    } on InvalidSession {
      if (mounted) await leave(expired: true);
    } on PlatformException catch (e) {
      if (e.code == 'invalid_session' && mounted) {
        await leave(expired: true);
      } else {
        showEntry(_Entry.retry, '暂时无法读取本机登录信息');
      }
    } on MissingPluginException {
      showEntry(_Entry.login);
    } catch (e) {
      showEntry(_Entry.retry, e is Problem ? e.message : '暂时无法连接服务器');
    } finally {
      if (api != session) api?.close();
    }
  }

  Future<void> remember(String host, String name) async {
    address = host.trim();
    // Do not persist credentials, paths or query strings pasted into the URL.
    if (RegExp(r'[@%?#\\]').hasMatch(address) ||
        address
            .replaceFirst(RegExp(r'^https?://', caseSensitive: false), '')
            .contains(RegExp(r'/[^/]'))) {
      address = '';
    }
    username = name.trim();
    try {
      await _settings.invokeMethod<void>('saveInputs', {
        'server': address,
        'username': username,
      });
    } on PlatformException {
      // Input preferences are independent of authentication.
    } on MissingPluginException {
      // Android preferences are optional on other targets.
    }
  }

  Future<void> login(String host, String name, String password) async {
    final api = connect(host);
    try {
      await api.login(name, password);
    } catch (_) {
      api.close();
      rethrow;
    }
    if (!mounted) {
      api.close();
      return;
    }
    var warning = '';
    try {
      await _settings.invokeMethod<void>('saveSession', api.exportSession());
    } catch (_) {
      await clearSession();
      warning = '本机无法保存登录状态，下次启动需重新登录';
    }
    if (!mounted) {
      api.close();
      return;
    }
    session = api;
    showEntry(_Entry.home, warning);
  }

  Future<bool> clearSession() async {
    try {
      await _settings.invokeMethod<void>('clearSession');
      return true;
    } on MissingPluginException {
      return true;
    } on PlatformException {
      return false;
    }
  }

  Future<void> leave({bool expired = false}) async {
    final old = session;
    session = null;
    showEntry(_Entry.checking);
    final cleared = old?.demo == true || await clearSession();
    var message = expired ? const InvalidSession().message : '';
    if (old != null && !old.demo && !expired) {
      try {
        await old.post('logout', {}).timeout(const Duration(seconds: 6));
      } catch (_) {
        message = '服务器未响应，本机已退出';
      }
    }
    old?.close();
    if (cleared) {
      showEntry(_Entry.login, message);
    } else {
      showEntry(_Entry.clearFailed, '未能清除本机登录状态，请重试');
    }
  }

  Widget entryPage() {
    switch (entry) {
      case _Entry.checking:
        return const Scaffold(body: Center(child: CircularProgressIndicator()));
      case _Entry.retry:
      case _Entry.clearFailed:
        final retry = entry == _Entry.retry;
        return Scaffold(
          body: SafeArea(
            child: Center(
              child: SingleChildScrollView(
                padding: const EdgeInsets.all(28),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      retry ? Icons.sync_problem : Icons.lock_outline,
                      color: teal,
                      size: 40,
                    ),
                    gap,
                    Text(notice, textAlign: TextAlign.center, style: bold),
                    const SizedBox(height: 24),
                    FilledButton.icon(
                      icon: const Icon(Icons.refresh),
                      onPressed: retry ? restore : () => leave(),
                      label: const Text('重试'),
                    ),
                    if (retry)
                      TextButton(
                        onPressed: () => leave(),
                        child: const Text('退出本机登录'),
                      ),
                  ],
                ),
              ),
            ),
          ),
        );
      case _Entry.login:
        return Login(address, username, remember, login, () {
          session = DemoApi();
          showEntry(_Entry.home);
        }, notice);
      case _Entry.home:
        return Home(session!, () => leave(), initialNotice: notice);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = ColorScheme.fromSeed(seedColor: teal).copyWith(
      primary: teal,
      surface: Colors.white,
      onSurface: ink,
      onSurfaceVariant: muted,
      outlineVariant: line,
      primaryContainer: const Color(0xffd9f2ec),
    );
    return MaterialApp(
      key: ObjectKey(session),
      debugShowCheckedModeBanner: false,
      title: 'JXC 进销存',
      locale: const Locale('zh', 'CN'),
      supportedLocales: const [Locale('zh', 'CN')],
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      theme: ThemeData(
        colorScheme: scheme,
        fontFamily: widget.font,
        scaffoldBackgroundColor: soft,
        appBarTheme: AppBarThemeData(
          backgroundColor: Colors.white,
          foregroundColor: ink,
          scrolledUnderElevation: 0,
          centerTitle: false,
          titleSpacing: 16,
          titleTextStyle: TextStyle(
            fontFamily: widget.font,
            fontSize: 19,
            fontWeight: FontWeight.w600,
            color: ink,
          ),
        ),
        dividerTheme: const DividerThemeData(space: 1, color: line),
        inputDecorationTheme: const InputDecorationThemeData(
          isDense: true,
          filled: true,
          fillColor: Colors.white,
          contentPadding: EdgeInsets.symmetric(horizontal: 13, vertical: 15),
          border: OutlineInputBorder(borderRadius: radius),
          enabledBorder: OutlineInputBorder(
            borderRadius: radius,
            borderSide: BorderSide(color: Color(0xffcfdbdd)),
          ),
        ),
        filledButtonTheme: FilledButtonThemeData(
          style: FilledButton.styleFrom(
            shape: shape,
            minimumSize: const Size(88, 48),
            textStyle: TextStyle(
              fontFamily: widget.font,
              fontSize: 16,
              fontWeight: FontWeight.w600,
            ),
          ),
        ),
        outlinedButtonTheme: OutlinedButtonThemeData(
          style: OutlinedButton.styleFrom(
            shape: shape,
            minimumSize: const Size(80, 46),
            side: const BorderSide(color: teal),
          ),
        ),
        dialogTheme: const DialogThemeData(
          shape: shape,
          backgroundColor: Colors.white,
        ),
      ),
      home: entryPage(),
    );
  }
}

class Login extends StatefulWidget {
  const Login(
    this.address,
    this.username,
    this.remember,
    this.login,
    this.demo,
    this.notice, {
    super.key,
  });
  final String address, username, notice;
  final Future<void> Function(String, String) remember;
  final Future<void> Function(String, String, String) login;
  final VoidCallback demo;
  @override
  State<Login> createState() => _LoginState();
}

class _LoginState extends State<Login> {
  late final host = TextEditingController(text: widget.address);
  late final name = TextEditingController(text: widget.username);
  final password = TextEditingController();
  late String error = widget.notice;
  bool busy = false, hidden = true;

  void inputChanged(String _) {
    setState(() => error = '');
    unawaited(widget.remember(host.text, name.text));
  }

  bool get usesHttp {
    try {
      return serverOrigin(host.text).startsWith('http://');
    } on Problem {
      return false;
    }
  }

  @override
  void dispose() {
    host.dispose();
    name.dispose();
    password.dispose();
    super.dispose();
  }

  Future<void> submit() async {
    if (busy) return;
    final String origin;
    try {
      origin = serverOrigin(host.text);
    } on Problem catch (e) {
      setState(() => error = e.message);
      return;
    }
    if (name.text.trim().isEmpty || password.text.isEmpty) {
      setState(() => error = '请填写账号和密码');
      return;
    }
    FocusScope.of(context).unfocus();
    setState(() {
      busy = true;
      error = '';
    });
    try {
      await widget.login(origin, name.text, password.text);
    } catch (e) {
      if (mounted) {
        setState(() {
          error = errorText(e);
          busy = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    backgroundColor: Colors.white,
    body: SafeArea(
      child: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 32),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 400),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Align(
                  alignment: Alignment.centerLeft,
                  child: Container(
                    width: 62,
                    height: 62,
                    decoration: const BoxDecoration(
                      color: teal,
                      borderRadius: BorderRadius.all(Radius.circular(14)),
                    ),
                    child: const Icon(
                      Icons.layers_rounded,
                      color: Colors.white,
                      size: 42,
                    ),
                  ),
                ),
                const SizedBox(height: 20),
                const Text(
                  'JXC 进销存',
                  style: TextStyle(
                    color: ink,
                    fontSize: 28,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                const SizedBox(height: 6),
                const Text(
                  '移动工作台',
                  style: TextStyle(color: muted, fontSize: 16),
                ),
                const SizedBox(height: 32),
                TextField(
                  key: const Key('server'),
                  enabled: !busy,
                  controller: host,
                  keyboardType: TextInputType.url,
                  textInputAction: TextInputAction.next,
                  autocorrect: false,
                  enableSuggestions: false,
                  onChanged: inputChanged,
                  decoration: InputDecoration(
                    labelText: '服务器地址',
                    floatingLabelBehavior: FloatingLabelBehavior.always,
                    hintText: '内网 IP:端口 或 HTTPS 地址',
                    hintStyle: small,
                    prefixIcon: const Icon(Icons.dns_outlined),
                    suffixIcon: host.text.isEmpty
                        ? null
                        : IconButton(
                            tooltip: '清空地址',
                            onPressed: busy
                                ? null
                                : () {
                                    host.clear();
                                    inputChanged('');
                                  },
                            icon: const Icon(Icons.clear, size: 20),
                          ),
                  ),
                ),
                if (usesHttp)
                  const Padding(
                    padding: EdgeInsets.only(top: 6),
                    child: Text('HTTP 连接未加密，仅限可信内网', style: small),
                  ),
                const SizedBox(height: 18),
                TextField(
                  key: const Key('username'),
                  enabled: !busy,
                  controller: name,
                  autocorrect: false,
                  enableSuggestions: false,
                  onChanged: inputChanged,
                  decoration: const InputDecoration(
                    labelText: '操作员账号',
                    prefixIcon: Icon(Icons.person_outline),
                  ),
                  textInputAction: TextInputAction.next,
                ),
                const SizedBox(height: 18),
                TextField(
                  key: const Key('password'),
                  enabled: !busy,
                  controller: password,
                  obscureText: hidden,
                  enableSuggestions: false,
                  autocorrect: false,
                  onSubmitted: (_) => submit(),
                  decoration: InputDecoration(
                    labelText: '密码',
                    prefixIcon: const Icon(Icons.lock_outline),
                    suffixIcon: IconButton(
                      tooltip: hidden ? '显示密码' : '隐藏密码',
                      onPressed: () => setState(() => hidden = !hidden),
                      icon: Icon(
                        hidden
                            ? Icons.visibility_outlined
                            : Icons.visibility_off_outlined,
                      ),
                    ),
                  ),
                ),
                if (error.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 14),
                    child: Text(
                      error,
                      textAlign: TextAlign.center,
                      style: const TextStyle(color: Color(0xffb03122)),
                    ),
                  ),
                const SizedBox(height: 22),
                FilledButton(
                  onPressed: busy ? null : submit,
                  child: Text(busy ? '登录中…' : '登录'),
                ),
                gap,
                TextButton.icon(
                  onPressed: busy ? null : widget.demo,
                  icon: const Icon(Icons.play_circle_outline),
                  label: const Text('体验示例'),
                ),
              ],
            ),
          ),
        ),
      ),
    ),
  );
}

String errorText(Object e) => e is Problem ? e.message : '数据读取异常，请刷新后重试';
void flash(BuildContext context, String text) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(text)));
}

Future<bool> confirm(
  BuildContext context,
  String title,
  String text, {
  String action = '确认',
  bool demo = false,
  bool destructive = false,
}) async =>
    await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text(title),
        scrollable: true,
        content: Text(demo ? '$text\n\n当前为示例模式，不会提交或保存。' : text),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(c, false),
            child: Text(demo ? '返回' : '取消'),
          ),
          if (!demo)
            FilledButton(
              style: destructive
                  ? FilledButton.styleFrom(
                      backgroundColor: Theme.of(c).colorScheme.error,
                    )
                  : null,
              onPressed: () => Navigator.pop(c, true),
              child: Text(action),
            ),
        ],
      ),
    ) ??
    false;
Future<T?> push<T>(BuildContext context, Widget next) =>
    Navigator.of(context).push<T>(MaterialPageRoute(builder: (_) => next));
Widget label(String text, [Color color = teal]) => Container(
  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
  decoration: BoxDecoration(
    color: color.withValues(alpha: 0.09),
    borderRadius: BorderRadius.circular(5),
  ),
  child: Text(
    text,
    style: TextStyle(fontSize: 12, color: color, fontWeight: FontWeight.w600),
  ),
);
Widget status(String text) =>
    label(text, text.startsWith('待') || text == '审批中' ? orange : teal);
Widget rowSurface({
  Key? key,
  required bool selected,
  required Widget child,
  VoidCallback? onTap,
}) => Semantics(
  key: key,
  selected: selected,
  child: Material(
    color: selected ? const Color(0xffe6f5ee) : Colors.white,
    child: DecoratedBox(
      position: DecorationPosition.foreground,
      decoration: BoxDecoration(
        border: selected
            ? const Border(left: BorderSide(color: teal, width: 4))
            : null,
      ),
      child: onTap == null ? child : InkWell(onTap: onTap, child: child),
    ),
  ),
);

Widget section(String title, [Widget? trailing]) => Padding(
  padding: const EdgeInsets.fromLTRB(18, 19, 18, 11),
  child: Row(
    children: [
      Expanded(child: Text(title, style: bold)),
      ?trailing,
    ],
  ),
);
Widget info(String title, dynamic value) => s(value).isEmpty
    ? const SizedBox.shrink()
    : Padding(
        padding: const EdgeInsets.symmetric(vertical: 7),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SizedBox(
              width: 88,
              child: Text(title, style: const TextStyle(color: muted)),
            ),
            Expanded(
              child: Text(
                s(value),
                textAlign: TextAlign.right,
                style: const TextStyle(fontWeight: FontWeight.w500),
              ),
            ),
          ],
        ),
      );
Widget empty(String message, {VoidCallback? retry}) => Padding(
  padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 44),
  child: Center(
    child: Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(
          retry == null ? Icons.inbox_outlined : Icons.cloud_off_outlined,
          size: 38,
          color: muted,
        ),
        gap,
        Text(
          message,
          style: const TextStyle(color: muted),
          textAlign: TextAlign.center,
        ),
        if (retry != null)
          TextButton(onPressed: retry, child: const Text('重新加载')),
      ],
    ),
  ),
);
Widget footer(Widget child) => Material(
  color: Colors.white,
  child: SafeArea(
    top: false,
    child: Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      child: child,
    ),
  ),
);
Widget searchBox(
  String hint,
  ValueChanged<String> change, {
  TextEditingController? controller,
  ValueChanged<String>? submit,
}) => TextField(
  controller: controller,
  onChanged: change,
  onSubmitted: submit,
  textInputAction: TextInputAction.search,
  decoration: InputDecoration(
    hintText: hint,
    hintStyle: const TextStyle(color: muted, fontSize: 14),
    prefixIcon: const Icon(Icons.search, size: 21),
    fillColor: soft,
    enabledBorder: const OutlineInputBorder(
      borderRadius: radius,
      borderSide: BorderSide.none,
    ),
    contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
  ),
);
Widget spinner() =>
    const Center(child: CircularProgressIndicator(strokeWidth: 2.5));
Future<String?> chooseDate(BuildContext context, String initial) async {
  final date = await showDatePicker(
    context: context,
    initialDate: DateTime.tryParse(initial) ?? DateTime.now(),
    firstDate: DateTime(1900),
    lastDate: DateTime(2200),
  );
  return date?.toIso8601String().substring(0, 10);
}
