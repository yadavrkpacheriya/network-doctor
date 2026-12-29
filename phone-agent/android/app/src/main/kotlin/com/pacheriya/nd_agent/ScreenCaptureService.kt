// Foreground service that owns the MediaProjection session.
//
// 1.15.0 (Rakesh, 26 Dec 10:46: "screen capture asking every time to share full screen or one app.
// Which is not good because I need screen capture automatically not manually click everytime. If he
// will click again and again on that then he will just close the application or choose not to share
// specific app"). The earlier design tore down VirtualDisplay+ImageReader after every shot; on
// Android 14+ + Realme UI, the system then considered the projection session idle and dropped it,
// which forced Android's "Start recording?" dialog on the next shot. The fix is to KEEP the
// VirtualDisplay and ImageReader alive after the one-time consent; shootOnce() just grabs the latest
// mirrored frame from the already-running reader. Battery hit is tiny (auto-mirror only, no encode),
// and the user sees the ongoing notification once - never the Allow dialog again until they stop it.
package com.pacheriya.nd_agent

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.IBinder
import android.util.DisplayMetrics
import android.view.WindowManager
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer

class ScreenCaptureService : Service() {
    companion object {
        const val CHAN = "nd_capture"
        const val EXTRA_CODE = "code"
        const val EXTRA_DATA = "data"
        @Volatile var projection: MediaProjection? = null
        @Volatile var ready: Boolean = false
        // Persistent VirtualDisplay + ImageReader held across shots (1.15.0: no more per-shot re-consent).
        @Volatile private var liveReader: ImageReader? = null
        @Volatile private var liveDisplay: VirtualDisplay? = null
        @Volatile private var liveW: Int = 0
        @Volatile private var liveH: Int = 0
        fun stop(ctx: Context) {
            try { ctx.stopService(Intent(ctx, ScreenCaptureService::class.java)) } catch (_: Exception) {}
            try { liveDisplay?.release() } catch (_: Exception) {}
            try { liveReader?.close() } catch (_: Exception) {}
            try { projection?.stop() } catch (_: Exception) {}
            liveDisplay = null; liveReader = null; liveW = 0; liveH = 0
            projection = null
            ready = false
        }

        /// Create / recreate the persistent mirror when the service first starts or the display size
        /// changes (rotation, fold/unfold). Called under the companion monitor.
        @Synchronized
        private fun ensureMirror(ctx: Context) {
            val proj = projection ?: return
            val wm = ctx.getSystemService(Context.WINDOW_SERVICE) as WindowManager
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION") wm.defaultDisplay.getRealMetrics(dm)
            val w = dm.widthPixels; val h = dm.heightPixels; val dpi = dm.densityDpi
            if (w <= 0 || h <= 0) return
            if (liveReader != null && w == liveW && h == liveH) return   // still good
            try { liveDisplay?.release() } catch (_: Exception) {}
            try { liveReader?.close() } catch (_: Exception) {}
            liveReader = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 2)
            liveDisplay = proj.createVirtualDisplay("nd-mirror", w, h, dpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, liveReader!!.surface, null, null)
            liveW = w; liveH = h
        }

        /// Take ONE jpeg at current screen resolution, write to the agent's files dir, return absolute path.
        /// Returns null if the session isn't ready or the frame grab fails. Safe to call from a background
        /// thread (Dart does that on command).
        fun shootOnce(ctx: Context): String? {
            val proj = projection ?: return null
            // 1.15.0: reuse the running mirror; only (re)create it when first-run or display rotated.
            ensureMirror(ctx)
            val reader = liveReader ?: return null
            val w = liveW; val h = liveH
            try {
                // Wait up to ~1s for a frame (mirror pushes continuously once the screen refreshes;
                // on a static screen we nudge it via acquireLatestImage repeatedly).
                var img = reader.acquireLatestImage()
                var tries = 0
                while (img == null && tries < 12) { Thread.sleep(80); img = reader.acquireLatestImage(); tries++ }
                if (img == null) return null
                val plane = img.planes[0]
                val buf: ByteBuffer = plane.buffer
                val rowStride = plane.rowStride
                val pixelStride = plane.pixelStride
                val rowPadding = rowStride - pixelStride * w
                val bmp = Bitmap.createBitmap(w + rowPadding / pixelStride, h, Bitmap.Config.ARGB_8888)
                bmp.copyPixelsFromBuffer(buf)
                img.close()
                val crop = if (rowPadding == 0) bmp else Bitmap.createBitmap(bmp, 0, 0, w, h)
                val out = File(ctx.filesDir, "shot-${System.currentTimeMillis()}.jpg")
                FileOutputStream(out).use { crop.compress(Bitmap.CompressFormat.JPEG, 70, it) }
                return out.absolutePath
            } catch (e: Exception) {
                // If the mirror went bad (reader closed by OEM, display dropped), drop it so the
                // next shoot re-creates it from the LIVE projection - still no re-consent needed.
                try { liveDisplay?.release() } catch (_: Exception) {}
                try { liveReader?.close() } catch (_: Exception) {}
                liveDisplay = null; liveReader = null; liveW = 0; liveH = 0
                return null
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(2302, buildNote())
        val code = intent?.getIntExtra(EXTRA_CODE, 0) ?: 0
        val data: Intent? = intent?.getParcelableExtra(EXTRA_DATA)
        if (data == null || code == 0) { stopSelf(); return START_NOT_STICKY }
        try {
            val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            projection = mgr.getMediaProjection(code, data)
            // Required on Android 14+; ignored elsewhere. Without this the session dies on first frame on U+.
            try { projection?.registerCallback(object : MediaProjection.Callback() {
                override fun onStop() {
                    ready = false
                    try { liveDisplay?.release() } catch (_: Exception) {}
                    try { liveReader?.close() } catch (_: Exception) {}
                    liveDisplay = null; liveReader = null; liveW = 0; liveH = 0
                    projection = null
                }
            }, null) } catch (_: Exception) {}
            // Build the persistent mirror NOW so the very first shoot has no cold start.
            ensureMirror(applicationContext)
            ready = true
        } catch (e: Exception) { ready = false; stopSelf() }
        // 1.20.0 (Rakesh, 29 Dec 11:50 "screen capture asking permission before every screen
        // capture"): START_REDELIVER_INTENT re-delivers the SAME intent (with the consent data
        // Extras) to onStartCommand after Android kills + relaunches us, so the service comes
        // back WITHOUT re-prompting the user. START_STICKY would restart us with a null intent,
        // which is exactly what was forcing the dialog to reopen. On Android 14+ the re-delivered
        // token can still be invalidated by the OS (one-time use rule) - the dialog then comes
        // back on the next shoot, now gated by the 6-hour cooldown in Dart.
        return START_REDELIVER_INTENT
    }

    /** 1.20.0: when the user swipes the app away from recents, Android normally kills the
     *  service immediately. Don't - the user didn't ask to stop screen check, they just
     *  cleared the task. Restart ourselves via alarm so the projection continues. */
    override fun onTaskRemoved(rootIntent: Intent?) {
        try {
            val restart = Intent(applicationContext, ScreenCaptureService::class.java)
            val pi = android.app.PendingIntent.getForegroundService(
                applicationContext, 7703, restart,
                android.app.PendingIntent.FLAG_UPDATE_CURRENT or android.app.PendingIntent.FLAG_IMMUTABLE)
            val am = applicationContext.getSystemService(Context.ALARM_SERVICE) as android.app.AlarmManager
            am.set(android.app.AlarmManager.RTC, System.currentTimeMillis() + 1000, pi)
        } catch (_: Exception) {}
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        ready = false
        try { liveDisplay?.release() } catch (_: Exception) {}
        try { liveReader?.close() } catch (_: Exception) {}
        liveDisplay = null; liveReader = null; liveW = 0; liveH = 0
        try { projection?.stop() } catch (_: Exception) {}
        projection = null
        super.onDestroy()
    }

    private fun buildNote(): Notification {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        // 1.19.0 (Rakesh, 29 Dec 11:46 "make the agent more better so its presence will be
        // minimum"): IMPORTANCE_MIN keeps the notification silent AND collapses it to a single
        // greyed-out line at the very bottom of the notification shade - the least-visible
        // Android allows for a foreground service. (We can't hide it entirely; MediaProjection
        // requires a visible notification by OS policy.) Clear old LOW channel if present.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val existing = nm.getNotificationChannel(CHAN)
            if (existing != null && existing.importance != NotificationManager.IMPORTANCE_MIN) {
                try { nm.deleteNotificationChannel(CHAN) } catch (_: Exception) {}
            }
            if (nm.getNotificationChannel(CHAN) == null) {
                val ch = NotificationChannel(CHAN, "Background", NotificationManager.IMPORTANCE_MIN)
                ch.description = "Silent background presence while Network Doctor is active."
                ch.setShowBadge(false)
                ch.enableLights(false)
                ch.enableVibration(false)
                ch.setSound(null, null)
                nm.createNotificationChannel(ch)
            }
        }
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) Notification.Builder(this, CHAN) else @Suppress("DEPRECATION") Notification.Builder(this)
        return builder
            .setContentTitle("Network Doctor")
            .setContentText("Monitoring quietly")
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setOngoing(true)
            .apply {
                if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
                    @Suppress("DEPRECATION")
                    setPriority(Notification.PRIORITY_MIN)
                }
            }
            .build()
    }
}
