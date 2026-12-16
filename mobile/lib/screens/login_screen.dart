import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:flutter/services.dart';

import '../state/app_state.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  static const _prefs = MethodChannel('jxc_prefs');
  final _url = TextEditingController();
  final _user = TextEditingController();
  final _pass = TextEditingController();
  bool _obscure = true;

  @override
  void initState() {
    super.initState();
    _loadSavedLogin();
  }

  Future<void> _loadSavedLogin() async {
    try {
      final server = await _prefs.invokeMethod<String>('get', {'key': 'login_server'});
      final username = await _prefs.invokeMethod<String>('get', {'key': 'login_username'});
      final password = await _prefs.invokeMethod<String>('get', {'key': 'login_password'});
      if (!mounted) return;
      setState(() {
        _url.text = server ?? '';
        _user.text = username ?? '';
        _pass.text = password ?? '';
      });
    } catch (_) {
      // Android host channel unavailable in non-Android preview.
    }
  }

  Future<void> _saveLogin() async {
    try {
      await _prefs.invokeMethod('set', {'key': 'login_server', 'value': _url.text.trim()});
      await _prefs.invokeMethod('set', {'key': 'login_username', 'value': _user.text.trim()});
      await _prefs.invokeMethod('set', {'key': 'login_password', 'value': _pass.text});
    } catch (_) {}
  }

  @override
  void dispose() {
    _url.dispose();
    _user.dispose();
    _pass.dispose();
    super.dispose();
  }

  Future<void> _login(AppState app) async {
    final ok = await app.login(_url.text.trim(), _user.text.trim(), _pass.text.trim());
    if (!mounted) return;
    if (ok) {
      await _saveLogin();
    } else {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(app.error ?? '登录失败')),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = context.watch<AppState>();
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const SizedBox(height: 24),
                  const Icon(Icons.inventory_2_rounded, size: 72, color: Color(0xFF1D5A99)),
                  const SizedBox(height: 12),
                  const Text(
                    'JXC 车间领料',
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 28, fontWeight: FontWeight.bold),
                  ),
                  const SizedBox(height: 6),
                  const Text(
                    '生产领料申请 · 审批 · 拣料 · 交接 · 过账',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.black54),
                  ),
                  const SizedBox(height: 28),
                  TextField(
                    controller: _url,
                    decoration: const InputDecoration(labelText: '服务器地址', prefixIcon: Icon(Icons.dns_outlined)),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _user,
                    decoration: const InputDecoration(labelText: '账号', prefixIcon: Icon(Icons.person_outline)),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _pass,
                    obscureText: _obscure,
                    decoration: InputDecoration(
                      labelText: '密码',
                      prefixIcon: const Icon(Icons.lock_outline),
                      suffixIcon: IconButton(
                        onPressed: () => setState(() => _obscure = !_obscure),
                        icon: Icon(_obscure ? Icons.visibility_off : Icons.visibility),
                      ),
                    ),
                  ),
                  const SizedBox(height: 18),
                  FilledButton(
                    onPressed: app.busy ? null : () => _login(app),
                    style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
                    child: app.busy
                        ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Text('登录'),
                  ),
                  const SizedBox(height: 10),
                  OutlinedButton.icon(
                    onPressed: app.busy ? null : app.enterDemo,
                    icon: const Icon(Icons.play_circle_outline),
                    label: const Text('先看演示效果'),
                  ),
                  const SizedBox(height: 20),
                  const Text(
                    '演示模式使用本地示例数据，不连接真实库存。',
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 12, color: Colors.black45),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
