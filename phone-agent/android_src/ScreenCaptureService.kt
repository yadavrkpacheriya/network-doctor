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

/**
 * Screen capture with ONE approval (Rakesh, 20 Dec: "kids can't approve again and again"). The parent taps
 * Android's screen-capture consent once; this foreground service then holds the MediaProjection alive and
 * grabs a frame whenever the agent asks, so the child is never prompted again - until a reboot, when Android
 * requires one fresh tap (surfaced as a single notification).
 *
 * Android forces two things that no app can remove, and we do not pretend otherwise: a visible recording
 * indicator while a projection is live, and the per-boot re-approval. Truly indicator-free silent capture is
 * only possible on a Device-Owner-enrolled phone.
 *
 * Frames are written to the app's private cache as one file; the Dart side reads it, uploads it to the office
 * PC, and deletes it. Nothing is kept on the phone.
 */
class ScreenCaptureService : Service() {
    private var projection: MediaProjection? = null
    private var reader: ImageReader? = null
    private var display: VirtualDisplay? = null
    private var w = 0
    private var h = 0
    private var dpi = 0

    companion object {
        const val ACTION_START = "nd_agent.CAP_START"
        const val ACTION_STOP = "nd_agent.CAP_STOP"
        const val EXTRA_CODE = "code"
        const val EXTRA_DATA = "data"
        const val CHANNEL = "nd_capture"
        @Volatile var running = false
        @Volatile var lastShotPath: String? = null
        @Volatile var instance: ScreenCaptureService? = null
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            teardown()
            stopSelf()
            return START_NOT_STICKY
        }
        instance = this
        startForeground(42, buildNotification())
        try {
            val code = intent?.getIntExtra(EXTRA_CODE, 0) ?: 0
            val data = intent?.getParcelableExtra<Intent>(EXTRA_DATA)
            if (code != 0 && data != null) setup(code, data)
        } catch (t: Throwable) {
            teardown()
        }
        return START_STICKY
    }

    private fun setup(code: Int, data: Intent) {
        val metrics = DisplayMetrics()
        (getSystemService(Context.WINDOW_SERVICE) as WindowManager).defaultDisplay.getRealMetrics(metrics)
        // capture at half resolution - plenty to read a screen, a quarter of the bytes
        w = metrics.widthPixels / 2
        h = metrics.heightPixels / 2
        dpi = metrics.densityDpi
        val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        projection = mpm.getMediaProjection(code, data)
        reader = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 2)
        display = projection?.createVirtualDisplay(
            "nd-cap", w, h, dpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader!!.surface, null, null)
        running = true
    }

    /** Grab the most recent frame to a JPEG in the cache, return its path or null. */
    fun grab(): String? {
        val r = reader ?: return null
        return try {
            val image = r.acquireLatestImage() ?: return null
            val plane = image.planes[0]
            val rowStride = plane.rowStride
            val pixelStride = plane.pixelStride
            val rowPadding = rowStride - pixelStride * w
            val bmp = Bitmap.createBitmap(w + rowPadding / pixelStride, h, Bitmap.Config.ARGB_8888)
            bmp.copyPixelsFromBuffer(plane.buffer)
            image.close()
            val cropped = if (rowPadding == 0) bmp else Bitmap.createBitmap(bmp, 0, 0, w, h)
            val f = File(cacheDir, "nd-shot.jpg")
            FileOutputStream(f).use { cropped.compress(Bitmap.CompressFormat.JPEG, 55, it) }
            lastShotPath = f.absolutePath
            f.absolutePath
        } catch (t: Throwable) {
            null
        }
    }

    private fun teardown() {
        running = false
        try { display?.release() } catch (_: Throwable) {}
        try { reader?.close() } catch (_: Throwable) {}
        try { projection?.stop() } catch (_: Throwable) {}
        display = null; reader = null; projection = null
    }

    override fun onDestroy() {
        teardown()
        if (instance === this) instance = null
        super.onDestroy()
    }

    private fun buildNotification(): Notification {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, "Screen check", NotificationManager.IMPORTANCE_LOW))
        }
        val b = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O)
            Notification.Builder(this, CHANNEL) else @Suppress("DEPRECATION") Notification.Builder(this)
        return b.setContentTitle("Network Doctor Agent")
            .setContentText("Screen check is on for this managed phone")
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .build()
    }
}
