// Android's one reliable way to execute code while the phone is in Doze mode: AlarmManager with
// setExactAndAllowWhileIdle. Rakesh, 24 Dec: 'solve the agent stale issues'. Realme/Oppo/Xiaomi
// aggressively kill background Dart timers once the screen is off for a while, so the agent's
// 20s heartbeat silently stops and the admin app sees 'agent 1.14.25 - 4h ago' with no way to
// force a refresh. AlarmManager wakes us every 15 minutes (Android's doze-whitelist minimum) and
// invokes the already-wired pingWake() path: that calls into Dart's onWake callback which fires
// pollCommands() + heartbeat(). Result: worst-case staleness drops from "hours" to "15 min, hard".
//
// This is NOT a replacement for FCM push (sub-second wake); it is the no-infra fallback that works
// on day 1 for every phone without a Firebase project.
package com.pacheriya.nd_agent

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.PowerManager

class WakeAlarmReceiver : BroadcastReceiver() {

    companion object {
        const val ACTION = "com.pacheriya.nd_agent.WAKE_ALARM"
        private const val REQ = 4201
        // Android's minimum interval for setExactAndAllowWhileIdle on Android 6+. Asking for less
        // is silently rounded up to 15 min anyway, so we match it exactly to avoid false expectations.
        private const val INTERVAL_MS = 15L * 60L * 1000L

        /** Schedule the next wake. Called once on app start AND on every fire (exact-alarm doesn't repeat). */
        fun schedule(ctx: Context) {
            try {
                val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager
                val intent = Intent(ctx, WakeAlarmReceiver::class.java).setAction(ACTION)
                val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M)
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                else PendingIntent.FLAG_UPDATE_CURRENT
                val pi = PendingIntent.getBroadcast(ctx, REQ, intent, flags)
                val whenAt = System.currentTimeMillis() + INTERVAL_MS
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                    // setExactAndAllowWhileIdle is the only API that pierces Doze; without it the agent
                    // silently sleeps forever on a phone with the screen off and no charger.
                    am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, whenAt, pi)
                } else {
                    am.setExact(AlarmManager.RTC_WAKEUP, whenAt, pi)
                }
            } catch (_: Exception) {
                // SecurityException on Android 12+ without SCHEDULE_EXACT_ALARM, or OEM-blocked. Fall
                // back to setAndAllowWhileIdle which is still doze-aware, just time-shifted.
                try {
                    val am = ctx.getSystemService(Context.ALARM_SERVICE) as AlarmManager
                    val intent = Intent(ctx, WakeAlarmReceiver::class.java).setAction(ACTION)
                    val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M)
                        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                    else PendingIntent.FLAG_UPDATE_CURRENT
                    val pi = PendingIntent.getBroadcast(ctx, REQ, intent, flags)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                        am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, System.currentTimeMillis() + INTERVAL_MS, pi)
                    }
                } catch (_: Exception) {}
            }
        }
    }

    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != ACTION) return
        // Short wake-lock so the broadcast has time to ping Dart before the CPU re-sleeps.
        val pm = context.getSystemService(Context.POWER_SERVICE) as PowerManager
        val wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ND:WakeAlarm").apply { setReferenceCounted(false) }
        try {
            wl.acquire(10_000L)  // 10s is plenty for one pollCommands + one heartbeat round-trip
            // 1.18.0 (Rakesh, 29 Dec 11:34 "Mobile agent is opening again and again which is making
            // phone not usable properly"). The 1.16.0 cold-start chain fixed the 17h-stale problem
            // but caused a worse one: on aggressive OEMs the OS kills Flutter so often that this
            // alarm's foreground-launch ran every 15 min, visibly interrupting whatever the user was
            // doing. Removed entirely. Now: if Flutter is alive, pingWake as before; if not, send a
            // lightweight Kotlin-only heartbeat directly to the admin PC so staleness stays bounded
            // without opening the app. Dart catches up when the user next opens it on their own.
            if (MainActivity.liveChannel != null) {
                MainActivity.pingWake()
            } else {
                sendKotlinHeartbeat(context)
            }
        } finally {
            try { if (wl.isHeld) wl.release() } catch (_: Exception) {}
            // Re-schedule the next fire. setExactAndAllowWhileIdle is one-shot by design (the repeating
            // variants don't honor doze), so every fire chains the next one. If the app has been killed
            // this still fires via the manifest-registered receiver, which keeps the whole mechanism
            // alive even when the user force-stops the app's process.
            schedule(context)
        }
    }

    /** 1.19.0 (Rakesh, 29 Dec 11:46 "make the agent more better so its presence will be minimum
     * but functions and data share will be best"). Kotlin-only payload sent when Flutter is dead.
     * Includes: battery/charging state, network type + signal, and any NEW notification-history
     * entries since the last Kotlin push (offset tracked in SharedPreferences). This gives the
     * admin PC fresh device state AND the real event data (notifications) between app opens, so
     * the "silent" agent is now a complete agent - just without a visible Flutter process. */
    private fun sendKotlinHeartbeat(ctx: android.content.Context) {
        try {
            val prefs = ctx.getSharedPreferences(
                "FlutterSharedPreferences", android.content.Context.MODE_PRIVATE)
            val adminUrl = prefs.getString("flutter.admin_url", null) ?: return
            val devId = prefs.getString("flutter.device_id", null) ?: return
            val name = prefs.getString("flutter.device_name", "") ?: ""

            // --- device state -------------------------------------------------------
            val batt = try {
                val bm = ctx.getSystemService(android.content.Context.BATTERY_SERVICE)
                        as android.os.BatteryManager
                bm.getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY)
            } catch (_: Exception) { -1 }
            val charging = try {
                val bm = ctx.getSystemService(android.content.Context.BATTERY_SERVICE)
                        as android.os.BatteryManager
                bm.isCharging
            } catch (_: Exception) { false }
            val netType = try {
                val cm = ctx.getSystemService(android.content.Context.CONNECTIVITY_SERVICE)
                        as android.net.ConnectivityManager
                val nc = cm.getNetworkCapabilities(cm.activeNetwork)
                when {
                    nc == null -> "none"
                    nc.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
                    nc.hasTransport(android.net.NetworkCapabilities.TRANSPORT_CELLULAR) -> "cell"
                    nc.hasTransport(android.net.NetworkCapabilities.TRANSPORT_ETHERNET) -> "eth"
                    else -> "other"
                }
            } catch (_: Exception) { "?" }

            // --- notification-history deltas ---------------------------------------
            // Tail notif-history.txt from the last Kotlin offset forward; cap payload at 32 KB
            // so a long tail does not stall the wake window.
            val notifsJson = StringBuilder("[")
            val sentPref = "kotlin_notif_sent_bytes"
            var newOffset = prefs.getLong(sentPref, 0)
            try {
                val f = java.io.File(ctx.filesDir, "notif-history.txt")
                if (f.exists() && f.length() > newOffset) {
                    f.inputStream().use { fin ->
                        fin.skip(newOffset)
                        val remaining = (f.length() - newOffset).coerceAtMost(32 * 1024)
                        val buf = ByteArray(remaining.toInt())
                        val read = fin.read(buf)
                        if (read > 0) {
                            val text = String(buf, 0, read)
                            var first = true
                            for (line in text.lines()) {
                                val t = line.trim()
                                if (t.isEmpty()) continue
                                if (!first) notifsJson.append(",")
                                notifsJson.append(t)
                                first = false
                            }
                            newOffset += read
                        }
                    }
                }
            } catch (_: Exception) {}
            notifsJson.append("]")

            val appVer = try { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "?" } catch (_: Exception) { "?" }
            Thread {
                try {
                    val url = java.net.URL("$adminUrl/api/phone/heartbeat")
                    val body = """{"device_id":"$devId","name":"$name",""" +
                               """"v":"$appVer","src":"wake",""" +
                               """"battery":$batt,"charging":$charging,"net":"$netType",""" +
                               """"notifs":$notifsJson}"""
                    val c = url.openConnection() as java.net.HttpURLConnection
                    c.requestMethod = "POST"
                    c.connectTimeout = 5000; c.readTimeout = 5000
                    c.doOutput = true
                    c.setRequestProperty("Content-Type", "application/json")
                    c.outputStream.use { it.write(body.toByteArray()) }
                    val code = c.responseCode
                    c.inputStream.use { it.read() }       // drain
                    c.disconnect()
                    // Only advance the notif offset if the admin actually accepted the payload -
                    // otherwise the next wake will retry the same entries (at-least-once delivery).
                    if (code in 200..299) {
                        prefs.edit().putLong(sentPref, newOffset).apply()
                    }
                } catch (_: Exception) {}
            }.start()
        } catch (_: Exception) {}
    }
}
