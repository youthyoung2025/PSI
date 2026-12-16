import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'state/app_state.dart';

void main() {
  runApp(
    ChangeNotifierProvider(
      create: (_) => AppState(),
      child: const JxcApp(),
    ),
  );
}

class JxcApp extends StatelessWidget {
  const JxcApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'JXC 车间领料',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF1D5A99)),
        scaffoldBackgroundColor: const Color(0xFFF3F6FA),
        inputDecorationTheme: const InputDecorationTheme(
          border: OutlineInputBorder(),
          isDense: true,
        ),
      ),
      home: Consumer<AppState>(
        builder: (context, app, _) {
          if (app.username == null) return const LoginScreen();
          return const HomeScreen();
        },
      ),
    );
  }
}
