package com.heimdall.android

import android.content.Context

object HeimdallConfig {
    private const val PREF_NAME = "heimdall_prefs"
    private const val KEY_SERVER_URL = "server_url"
    private const val KEY_ACCESS_TOKEN = "access_token"
    private const val KEY_ENABLE_WECHAT = "enable_wechat"

    fun getServerUrl(ctx: Context): String {
        return ctx.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)
            .getString(KEY_SERVER_URL, "")
            ?.trim()
            ?.trimEnd('/') ?: ""
    }

    fun getAccessToken(ctx: Context): String {
        return ctx.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)
            .getString(KEY_ACCESS_TOKEN, "")
            ?.trim() ?: ""
    }

    fun isWeChatEnabled(ctx: Context): Boolean {
        return ctx.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)
            .getBoolean(KEY_ENABLE_WECHAT, false)
    }

    fun save(ctx: Context, serverUrl: String, accessToken: String) {
        ctx.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_SERVER_URL, serverUrl.trim().trimEnd('/'))
            .putString(KEY_ACCESS_TOKEN, accessToken.trim())
            .apply()
    }
}
