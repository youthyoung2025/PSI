package com.jsh.jxc.requisition

import android.content.Context
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val prefs = getSharedPreferences("jxc_login", Context.MODE_PRIVATE)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "jxc_prefs").setMethodCallHandler { call, result ->
            when (call.method) {
                "get" -> result.success(prefs.getString(call.argument<String>("key") ?: "", ""))
                "set" -> {
                    prefs.edit().putString(call.argument<String>("key") ?: "", call.argument<String>("value") ?: "").apply()
                    result.success(true)
                }
                else -> result.notImplemented()
            }
        }
    }
}
