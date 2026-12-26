// Foreground service that KEEPS the ntfy /json stream connection open 24/7 so alerts arrive on
// the phone at the same moment the PC raises them, instead of up to 30 minutes later via the
// Workmanager poll (Rakesh, 26 Dec 11:39: "mobile notifications are more than 30 minutes late from
// pc alerts which should be sync at same time").
//
// The Dart NotifyService already has an in-app live stream that works while the UI is open; it dies
// the moment the app is backgrounded or the OS freezes it (Realme/OPlus does this aggressively).
// This native service fixes that: it runs as a foreground service (DATA_SYNC type) under an ongoing
// low-importance notification, holds the ntfy HTTP/1.1 chunked connection in a background thread,
// parses each JSON line, and posts the same local notification the Dart path would have. It also
// writes each delivered message into SharedPreferences (push_seen_ids + push_since + nd_notif_history)
// so the Dart code never shows a duplicate when the UI opens.

package io.github.yadavrkpacheriya.network_doctor

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.os.Build
import android.os.IBinder
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.atomic.AtomicBoolean

class NotifyStreamService : Service() {
    companion object {
        private const val ONGOING_CH = "nd_listen"
        private const val ALERT_CH = "nd_alerts"
        private const val ONGOING_ID = 2401
        const val EXTRA_TOPIC = "topic"
        // Must match Dart's _topicKey / _sinceKey / _seenKey / _historyKey in mobile/lib/net/notify.dart.
        private const val PREFS = "FlutterSharedPreferences"
        private const val KEY_TOPIC = "flutter.push_topic"
        private const val KEY_SINCE = "flutter.push_since"
        private const val KEY_SEEN = "flutter.push_seen_ids"
        private const val KEY_HIST = "flutter.nd_notif_history"

        fun start(ctx: Context, topic: String) {
            if (topic.isEmpty()) return
            val i = Intent(ctx, NotifyStreamService::class.java).putExtra(EXTRA_TOPIC, topic)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) ctx.startForegroundService(i) else ctx.startService(i)
        }
        fun stop(ctx: Context) {
            try { ctx.stopService(Intent(ctx, NotifyStreamService::class.java)) } catch (_: Exception) {}
        }
    }

    private val alive = AtomicBoolean(false)
    @Volatile private var conn: HttpURLConnection? = null
    @Volatile private var worker: Thread? = null
    private var topic: String = ""
    private var notifSeq: Int = 0

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(ONGOING_ID, buildOngoingNote())
        val t = intent?.getStringExtra(EXTRA_TOPIC) ?: ""
        if (t.isNotEmpty()) topic = t
        if (topic.isEmpty()) {
            topic = try { getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_TOPIC, "") ?: "" } catch (_: Exception) { "" }
        }
        if (topic.isEmpty()) { stopSelf(); return START_NOT_STICKY }
        if (alive.compareAndSet(false, true)) {
            worker = Thread({ runLoop(topic) }, "nd-notify-stream").also { it.isDaemon = true; it.start() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        alive.set(false)
        try { conn?.disconnect() } catch (_: Exception) {}
        try { worker?.interrupt() } catch (_: Exception) {}
        super.onDestroy()
    }

    // Open a chunked GET to https://ntfy.sh/<topic>/json and read line by line forever.
    // Reconnects with exponential backoff (5s doubling to 5 min) whenever the server closes.
    private fun runLoop(topic: String) {
        var wait = 5L
        while (alive.get()) {
            try {
                val url = URL("https://ntfy.sh/$topic/json")
                val c = (url.openConnection() as HttpURLConnection).apply {
                    connectTimeout = 10_000
                    readTimeout = 0                               // no read timeout - chunked stream
                    requestMethod = "GET"
                    setRequestProperty("User-Agent", "NetworkDoctor-Android/1.136")
                    setRequestProperty("Accept", "application/x-ndjson")
                }
                conn = c
                c.connect()
                if (c.responseCode != 200) throw RuntimeException("ntfy ${c.responseCode}")
                wait = 5L                                         // reset backoff on a good connect
                BufferedReader(InputStreamReader(c.inputStream, Charsets.UTF_8)).use { r ->
                    var line = r.readLine()
                    while (alive.get() && line != null) {
                        handleLine(line)
                        line = r.readLine()
                    }
                }
            } catch (_: Exception) {
                // network flap / phone slept / ntfy restart - back off and reconnect
            } finally {
                try { conn?.disconnect() } catch (_: Exception) {}
                conn = null
            }
            if (!alive.get()) break
            try { Thread.sleep(wait * 1000L) } catch (_: Exception) { break }
            wait = (wait * 2L).coerceAtMost(300L)
        }
    }

    private fun handleLine(line: String) {
        val l = line.trim()
        if (l.isEmpty()) return
        try {
            val m = JSONObject(l)
            if (m.optString("event", "") != "message") return
            val id = m.optString("id", "")
            val ts = m.optLong("time", 0L)
            val title = m.optString("title", "Network Doctor alert")
            val body = m.optString("message", "")
            if (!firstSighting(id)) return
            showNotification(title, body)
            saveHistory(title, body, System.currentTimeMillis())
            bumpSince(ts)
        } catch (_: Exception) {}
    }

    // ---- dedup against the Dart live-stream path: shared ids list in SharedPreferences ----
    private fun firstSighting(msgId: String): Boolean {
        if (msgId.isEmpty()) return true
        val p = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        return try {
            val raw = p.getString(KEY_SEEN, null)
            val arr = if (raw.isNullOrEmpty()) JSONArray() else JSONArray(raw)
            for (i in 0 until arr.length()) if (arr.optString(i) == msgId) return false
            arr.put(msgId)
            while (arr.length() > 300) arr.remove(0)
            p.edit().putString(KEY_SEEN, arr.toString()).apply()
            true
        } catch (_: Exception) { true }
    }

    private fun bumpSince(ts: Long) {
        if (ts <= 0) return
        try {
            val p = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            if (ts > p.getLong(KEY_SINCE, 0L)) p.edit().putLong(KEY_SINCE, ts).apply()
        } catch (_: Exception) {}
    }

    private fun saveHistory(title: String, body: String, nowMs: Long) {
        try {
            val p = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            val raw = p.getString(KEY_HIST, null)
            val arr = if (raw.isNullOrEmpty()) JSONArray() else JSONArray(raw)
            val entry = JSONObject().put("title", title).put("body", body).put("ts", nowMs)
            // newest first (match Dart _saveToHistory)
            val next = JSONArray(); next.put(entry.toString())
            for (i in 0 until arr.length()) {
                if (next.length() >= 1000) break
                next.put(arr.optString(i))
            }
            p.edit().putString(KEY_HIST, next.toString()).apply()
        } catch (_: Exception) {}
    }

    // ---- notifications ----
    private fun showNotification(title: String, body: String) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && nm.getNotificationChannel(ALERT_CH) == null) {
            val ch = NotificationChannel(ALERT_CH, "Network Doctor alerts", NotificationManager.IMPORTANCE_HIGH)
            ch.description = "Serious network alerts (breach, internet/router down)"
            nm.createNotificationChannel(ch)
        }
        val pi = packageManager.getLaunchIntentForPackage(packageName)?.let {
            PendingIntent.getActivity(this, 0, it,
                PendingIntent.FLAG_UPDATE_CURRENT or
                    (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) PendingIntent.FLAG_IMMUTABLE else 0))
        }
        // unique per notification: seconds + rolling 4-bit counter so same-second alerts don't collide
        val id = (((System.currentTimeMillis() / 1000L) * 16L + (notifSeq++ % 16).toLong()) and 0x7fffffffL).toInt()
        val b = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) Notification.Builder(this, ALERT_CH) else @Suppress("DEPRECATION") Notification.Builder(this)
        b.setContentTitle(title).setContentText(body)
            .setSmallIcon(android.R.drawable.ic_dialog_alert)
            .setAutoCancel(true)
            .setStyle(Notification.BigTextStyle().bigText(body))
        if (pi != null) b.setContentIntent(pi)
        nm.notify(id, b.build())
    }

    private fun buildOngoingNote(): Notification {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && nm.getNotificationChannel(ONGOING_CH) == null) {
            val ch = NotificationChannel(ONGOING_CH, "Network Doctor listening", NotificationManager.IMPORTANCE_MIN)
            ch.description = "Shown continuously while Network Doctor is waiting for live alerts."
            ch.setShowBadge(false)
            nm.createNotificationChannel(ch)
        }
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) Notification.Builder(this, ONGOING_CH) else @Suppress("DEPRECATION") Notification.Builder(this)
        return builder
            .setContentTitle("Network Doctor")
            .setContentText("Listening for alerts")
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setOngoing(true)
            .setPriority(Notification.PRIORITY_MIN)
            .build()
    }
}
