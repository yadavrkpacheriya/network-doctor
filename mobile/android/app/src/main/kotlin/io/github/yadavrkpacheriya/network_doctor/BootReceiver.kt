// Restarts the ntfy listen service after the phone reboots, so alerts reach Rakesh at the same
// moment the PC raises them - even if he never opens the app after a restart.
package io.github.yadavrkpacheriya.network_doctor

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent?) {
        try {
            val topic = ctx.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
                .getString("flutter.push_topic", "") ?: ""
            if (topic.isNotEmpty()) NotifyStreamService.start(ctx, topic)
        } catch (_: Exception) {}
    }
}
