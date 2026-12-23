// Foreground service that owns the MediaProjection session. Android REQUIRES MediaProjection to run
// from a foreground service with mediaProjection foreground service type, otherwise VirtualDisplay
// creation silently fails or the system kills the session. The service is started by
// CaptureRequestActivity after the user grants consent, holds the projection, and exposes a static
// shootOnce() that takes one JPEG, saves it to the agent's files dir, and returns the path to Dart.
// Design note: we DO NOT keep continuous recording - each Dart captureScreenshot() call creates a
// VirtualDisplay, reads one frame, tears it down. Lowest-possible battery impact and the user sees
// a brief "Network Doctor is capturing the screen" notification only while a shot is being taken.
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
        fun stop(ctx: Context) {
            try { ctx.stopService(Intent(ctx, ScreenCaptureService::class.java)) } catch (_: Exception) {}
            try { projection?.stop() } catch (_: Exception) {}
            projection = null
            ready = false
        }
        /// Take ONE jpeg at current screen resolution, write to the agent's files dir, return absolute path.
        /// Returns null if the session isn't ready or the frame grab fails. Safe to call from a background
        /// thread (Dart does that on command).
        fun shootOnce(ctx: Context): String? {
            val proj = projection ?: return null
            val wm = ctx.getSystemService(Context.WINDOW_SERVICE) as WindowManager
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            wm.defaultDisplay.getRealMetrics(dm)
            val w = dm.widthPixels; val h = dm.heightPixels; val dpi = dm.densityDpi
            val reader = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 2)
            var vd: VirtualDisplay? = null
            try {
                vd = proj.createVirtualDisplay("nd-shot", w, h, dpi,
                    DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, reader.surface, null, null)
                // Give the display a short moment to render a frame (most ROMs push within ~150 ms).
                var img = reader.acquireLatestImage()
                var tries = 0
                while (img == null && tries < 10) { Thread.sleep(80); img = reader.acquireLatestImage(); tries++ }
                if (img == null) return null
                val plane = img.planes[0]
                val buf: ByteBuffer = plane.buffer
                val rowStride = plane.rowStride
                val pixelStride = plane.pixelStride
                val rowPadding = rowStride - pixelStride * w
                val bmp = Bitmap.createBitmap(w + rowPadding / pixelStride, h, Bitmap.Config.ARGB_8888)
                bmp.copyPixelsFromBuffer(buf)
                img.close()
                // Crop any padding introduced by aligned rowStride, then compress to JPEG.
                val crop = if (rowPadding == 0) bmp else Bitmap.createBitmap(bmp, 0, 0, w, h)
                val out = File(ctx.filesDir, "shot-${System.currentTimeMillis()}.jpg")
                FileOutputStream(out).use { crop.compress(Bitmap.CompressFormat.JPEG, 70, it) }
                return out.absolutePath
            } catch (e: Exception) { return null }
            finally {
                try { vd?.release() } catch (_: Exception) {}
                try { reader.close() } catch (_: Exception) {}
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
                override fun onStop() { ready = false; projection = null }
            }, null) } catch (_: Exception) {}
            ready = true
        } catch (e: Exception) { ready = false; stopSelf() }
        return START_STICKY
    }

    override fun onDestroy() {
        ready = false
        try { projection?.stop() } catch (_: Exception) {}
        projection = null
        super.onDestroy()
    }

    private fun buildNote(): Notification {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && nm.getNotificationChannel(CHAN) == null) {
            val ch = NotificationChannel(CHAN, "Screen capture", NotificationManager.IMPORTANCE_LOW)
            ch.description = "Shown while Network Doctor is taking a screenshot for the admin."
            nm.createNotificationChannel(ch)
        }
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) Notification.Builder(this, CHAN) else @Suppress("DEPRECATION") Notification.Builder(this)
        return builder
            .setContentTitle("Network Doctor")
            .setContentText("Screen capture active")
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setOngoing(true)
            .build()
    }
}
