package com.pacheriya.nd_agent

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Restart the agent after the phone reboots (Rakesh, 20 Dec: "never stops"). Monitoring and controls live in
 * the app's own process, so after a boot we relaunch it. Android 10+ limits starting an activity from the
 * background, so this is best-effort on some OEMs - the reliable belt-and-braces is the battery-optimisation
 * exemption (which keeps the running app alive) plus the uninstall lock. A deliberate force-stop in Settings
 * still halts it until the next boot or open; only full device-owner enrolment removes that gap.
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val a = intent?.action ?: return
        if (a == Intent.ACTION_BOOT_COMPLETED ||
            a == Intent.ACTION_LOCKED_BOOT_COMPLETED ||
            a == "android.intent.action.QUICKBOOT_POWERON") {
            try {
                val launch = context.packageManager.getLaunchIntentForPackage(context.packageName)
                launch?.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                if (launch != null) context.startActivity(launch)
            } catch (_: Throwable) {}
        }
    }
}
