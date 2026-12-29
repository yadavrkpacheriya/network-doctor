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

    /** 1.18.0: lightweight stay-alive ping to admin PC when Flutter is dead - Kotlin-only, no UI. */
    private fun sendKotlinHeartbeat(ctx: android.content.Context) {
        try {
            // Read saved admin URL + device id from the same SharedPreferences Flutter uses. If none
            // are set yet the first run has not happened; nothing to send.
            val prefs = ctx.getSharedPreferences(
                "FlutterSharedPreferences", android.content.Context.MODE_PRIVATE)
            val adminUrl = prefs.getString("flutter.admin_url", null) ?: return
            val devId = prefs.getString("flutter.device_id", null) ?: return
            val name = prefs.getString("flutter.device_name", "") ?: ""
            Thread {
                try {
                    val url = java.net.URL("$adminUrl/api/phone/heartbeat")
                    val body = """{"device_id":"$devId","name":"$name","v":"${BuildConfig.VERSION_NAME}","src":"wake"}"""
                    val c = url.openConnection() as java.net.HttpURLConnection
                    c.requestMethod = "POST"
                    c.connectTimeout = 5000; c.readTimeout = 5000
                    c.doOutput = true
                    c.setRequestProperty("Content-Type", "application/json")
                    c.outputStream.use { it.write(body.toByteArray()) }
                    c.inputStream.use { it.read() }       // discard body, just needs the round-trip
                    c.disconnect()
                } catch (_: Exception) {}
            }.start()
        } catch (_: Exception) {}
    }
}
