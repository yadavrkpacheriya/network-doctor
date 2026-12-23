// Invisible activity that pops Android's MediaProjection consent dialog ONCE and starts the service.
// Dart calls PhoneData.captureConsent() -> MainActivity launches this. The user sees the system
// 'Start recording or casting with Network Doctor?' dialog; on Start we hand the result to
// ScreenCaptureService which keeps the projection alive. We don't persist the consent token (Android
// doesn't allow that) - every reboot the user grants once, then every captureScreenshot() call reuses
// the live session.
package com.pacheriya.nd_agent

import android.app.Activity
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Bundle

class CaptureRequestActivity : Activity() {
    private val REQ = 7701
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        try { startActivityForResult(mgr.createScreenCaptureIntent(), REQ) } catch (_: Exception) { finish() }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQ && resultCode == RESULT_OK && data != null) {
            val svc = Intent(this, ScreenCaptureService::class.java)
                .putExtra(ScreenCaptureService.EXTRA_CODE, resultCode)
                .putExtra(ScreenCaptureService.EXTRA_DATA, data)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(svc) else startService(svc)
        }
        finish()
    }
}
