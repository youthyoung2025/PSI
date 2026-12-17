package com.jsh.jxc_mobile

import android.security.keystore.KeyPermanentlyInvalidatedException
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.StandardMethodCodec
import javax.crypto.AEADBadTagException

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val prefs = getSharedPreferences("connection", MODE_PRIVATE)
        val menus = getSharedPreferences("menu_display", MODE_PRIVATE)
        val sessions = SessionStore(getSharedPreferences("login", MODE_PRIVATE))
        val messenger = flutterEngine.dartExecutor.binaryMessenger
        MethodChannel(messenger, "jxc/server", StandardMethodCodec.INSTANCE, messenger.makeBackgroundTaskQueue())
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "loadInputs" -> result.success(mapOf(
                        "server" to prefs.getString("server", ""),
                        "username" to prefs.getString("username", "")
                    ))
                    "saveInputs" -> {
                        prefs.edit()
                            .putString("server", call.argument<String>("server"))
                            .putString("username", call.argument<String>("username"))
                            .apply()
                        result.success(null)
                    }
                    "loadSession", "saveSession", "clearSession" -> {
                        try {
                            when (call.method) {
                                "loadSession" -> result.success(sessions.read())
                                "saveSession" -> {
                                    sessions.save(call.arguments as String)
                                    result.success(null)
                                }
                                else -> {
                                    sessions.clear()
                                    result.success(null)
                                }
                            }
                        } catch (e: Exception) {
                            val invalid = e is AEADBadTagException ||
                                e is KeyPermanentlyInvalidatedException || e is IllegalArgumentException
                            result.error(if (invalid) "invalid_session" else "storage", null, null)
                        }
                    }
                    "loadHidden" -> result.success(
                        menus.getStringSet(call.arguments as String, emptySet())?.toList()
                    )
                    "saveHidden" -> {
                        val key = call.argument<String>("scope")
                        val hidden = call.argument<List<String>>("hidden")
                        if (key.isNullOrBlank() || hidden == null) {
                            result.error("menu", "Missing account or menu selection", null)
                        } else {
                            menus.edit().putStringSet(key, hidden.toSet()).apply()
                            result.success(null)
                        }
                    }
                    else -> result.notImplemented()
                }
            }
    }
}
