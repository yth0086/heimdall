package com.heimdall.android

import android.app.Notification
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import org.json.JSONObject
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * Native Android NotificationListenerService.
 * Captures QQ notifications silently on-device (zero root, zero hook, zero ban risk)
 * and forwards them to the Heimdall backend for event-centric Qwen synthesis.
 */
class HeimdallNotificationListener : NotificationListenerService() {

    companion object {
        private const val PKG_QQ = "com.tencent.mobileqq"
        private const val PKG_TIM = "com.tencent.tim"
        private const val PKG_WECHAT = "com.tencent.mm"
        private const val DEDUP_WINDOW_MS = 4000L
    }

    private val executor = Executors.newSingleThreadExecutor()
    private val recentHashes = ConcurrentHashMap<String, Long>()

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null) return
        val pkg = sbn.packageName ?: return

        val source = when {
            pkg == PKG_QQ || pkg == PKG_TIM -> "qq"
            pkg == PKG_WECHAT && HeimdallConfig.isWeChatEnabled(this) -> "wechat"
            else -> return
        }

        val extras = sbn.notification?.extras ?: return
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()?.trim().orEmpty()
        val text = (extras.getCharSequence(Notification.EXTRA_BIG_TEXT)
            ?: extras.getCharSequence(Notification.EXTRA_TEXT))?.toString()?.trim().orEmpty()
        val subText = extras.getCharSequence(Notification.EXTRA_SUB_TEXT)?.toString()?.trim().orEmpty()

        if (text.isEmpty() || text == "QQ正在后台运行") return

        val dedupKey = "$source:$title:$text"
        val now = System.currentTimeMillis()
        val prev = recentHashes[dedupKey]
        if (prev != null && (now - prev) < DEDUP_WINDOW_MS) return
        recentHashes[dedupKey] = now
        if (recentHashes.size > 200) {
            recentHashes.entries.removeIf { (now - it.value) > 60_000L }
        }

        val serverUrl = HeimdallConfig.getServerUrl(this)
        if (serverUrl.isEmpty()) return
        val token = HeimdallConfig.getAccessToken(this)

        val payload = JSONObject().apply {
            put("source", source)
            put("sender", title)
            put("group_name", if (subText.isNotEmpty()) subText else title)
            put("text", text)
            put("dedup_key", "android_${sbn.key}_${sbn.postTime}")
        }.toString()

        executor.execute {
            postToHeimdall(serverUrl, token, payload)
        }
    }

    private fun postToHeimdall(serverUrl: String, token: String, jsonBody: String) {
        var conn: HttpURLConnection? = null
        try {
            val url = URL("$serverUrl/api/ingest")
            conn = (url.openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = 6000
                readTimeout = 8000
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
                if (token.isNotEmpty()) {
                    setRequestProperty("Authorization", "Bearer $token")
                }
            }
            OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use { writer ->
                writer.write(jsonBody)
                writer.flush()
            }
            conn.responseCode // trigger request
        } catch (_: Exception) {
            // Silently ignore transient offline drops; next notification retries naturally
        } finally {
            conn?.disconnect()
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        executor.shutdownNow()
    }
}
