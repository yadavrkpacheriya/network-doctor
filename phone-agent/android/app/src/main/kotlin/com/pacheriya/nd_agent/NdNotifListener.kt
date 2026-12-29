// 1.17.0 (Rakesh, 29 Dec 09:18 "need more improvement specially for... notification history").
// Captures notifications as metadata ONLY - app package + notification title + timestamp.
// Body text is deliberately NOT captured to respect the 21-Dec monitor-only policy ("no WhatsApp/
// Instagram chats, no message text, no call recording").
//
// Requires a one-time user grant in Settings → Notifications → Device & app notifications →
// Special app access → Notification access → Network Doctor. Dart side exposes a "Grant"
// button and verifies the grant before claiming notification history works.
//
// On receipt: appends a line to %filesDir%/notif-history.txt (one JSON line per entry) which the
// agent's periodic report flushes to the admin as part of the conn-*.csv feed.

package com.pacheriya.nd_agent

import android.app.Notification
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import org.json.JSONObject
import java.io.File
import java.io.FileWriter

class NdNotifListener : NotificationListenerService() {
    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null) return
        try {
            // ignore our own notifications (we post a persistent one)
            if (sbn.packageName == packageName) return
            // ignore ongoing/foreground-service notifications (constant noise - WhatsApp call in
            // progress, Spotify playing, Google Maps navigating)
            if ((sbn.notification.flags and Notification.FLAG_ONGOING_EVENT) != 0) return
            val extras = sbn.notification.extras ?: return
            val title = (extras.getCharSequence("android.title") ?: "").toString()
            // DELIBERATELY NOT reading "android.text" / "android.bigText" - that's the message body
            // and Rakesh's 21-Dec policy excludes message content.
            val entry = JSONObject().apply {
                put("ts",  sbn.postTime)
                put("pkg", sbn.packageName)
                put("title", title.take(120))      // cap - some apps put a lot in the title line
            }
            val line = entry.toString() + "\n"
            try {
                val out = File(filesDir, "notif-history.txt")
                // simple size cap to keep the file from growing forever: trim to last 500 KB
                if (out.exists() && out.length() > 512 * 1024) {
                    val keep = out.readText().takeLast(256 * 1024)
                    out.writeText(keep)
                }
                FileWriter(out, true).use { it.write(line) }
            } catch (_: Exception) {}
        } catch (_: Exception) {}
    }
}
