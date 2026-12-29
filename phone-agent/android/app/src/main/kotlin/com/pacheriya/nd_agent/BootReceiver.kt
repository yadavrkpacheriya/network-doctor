// 1.16.0 (Rakesh, 29 Dec 09:11 "Agents still need improvement for both mobile and pc" + the phone
// details screenshot showing agent 1.15.0 last seen 17h ago on a Pixel 8a). The phone agent had
// NO BootReceiver at all - just the RECEIVE_BOOT_COMPLETED permission. So when Android killed the
// process (Realme/OPlus do this aggressively) or the phone rebooted, the WakeAlarmReceiver chain
// broke permanently - the agent stayed dead until Rakesh manually opened the app.
//
// This receiver fires on BOOT_COMPLETED + MY_PACKAGE_REPLACED (after our own self-update too) and
// immediately:
//  - re-schedules the 15-min WakeAlarm (restarts the keep-alive chain)
//  - tries to launch MainActivity hidden, so the Flutter engine boots and the first heartbeat
//    runs within a minute of reboot instead of waiting for the user
package com.pacheriya.nd_agent

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent?) {
        val action = intent?.action ?: return
        if (action != Intent.ACTION_BOOT_COMPLETED &&
            action != "android.intent.action.QUICKBOOT_POWERON" &&
            action != Intent.ACTION_MY_PACKAGE_REPLACED &&
            action != Intent.ACTION_LOCKED_BOOT_COMPLETED) {
            return
        }
        try { WakeAlarmReceiver.schedule(ctx) } catch (_: Exception) {}
        // Try to cold-start the Flutter engine so the first heartbeat runs within ~1 min of boot.
        // Android 10+ restricts activity starts from background, but allows them for a short window
        // after BOOT_COMPLETED - this is exactly that window.
        try {
            val launch = ctx.packageManager.getLaunchIntentForPackage(ctx.packageName)
            if (launch != null) {
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION)
                ctx.startActivity(launch)
            }
        } catch (_: Exception) {}
    }
}
