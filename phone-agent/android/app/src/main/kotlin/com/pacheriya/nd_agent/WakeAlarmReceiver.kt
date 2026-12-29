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
            // 1.16.0 (Rakesh, 29 Dec 09:11 "Agents still need improvement" - phone details showed
            // agent 1.15.0 last seen 17h ago). pingWake only works when the Flutter engine is alive
            // (MainActivity.liveChannel set). On Realme/OPlus the OS routinely kills the whole
            // process, leaving pingWake a silent no-op until the user manually re-opens the app.
            // If the engine is gone, COLD-START MainActivity hidden so Dart boots up and the first
            // heartbeat lands within a minute, not never.
            if (MainActivity.liveChannel != null) {
                MainActivity.pingWake()
            } else {
                try {
                    val launch = context.packageManager.getLaunchIntentForPackage(context.packageName)
                    if (launch != null) {
                        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or
                                         Intent.FLAG_ACTIVITY_NO_USER_ACTION)
                        context.startActivity(launch)
                    }
                } catch (_: Exception) {}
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
}
