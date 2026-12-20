package com.pacheriya.nd_agent

import android.app.AppOpsManager
import android.app.usage.NetworkStats
import android.app.usage.NetworkStatsManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.net.ConnectivityManager
import android.net.VpnService
import android.os.Build
import android.os.Process
import android.provider.CallLog
import android.provider.Telephony
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.util.Calendar

/**
 * Native data for the Network Doctor Agent.
 *
 * Everything here is METADATA only, by deliberate design (Rakesh, 19 Dec):
 *   - app usage  : seconds in the foreground per package (UsageStatsManager) + bytes per package
 *                  (NetworkStatsManager). No idea what was typed or shown.
 *   - call log   : number, type (in/out/missed), date, duration. Never the audio - Android cannot record a
 *                  call from a normal app anyway, and we do not try.
 *   - sms        : address, type (in/out), date. The BODY column is never read.
 *
 * There is no NotificationListener and no AccessibilityService in this app, so WhatsApp/Instagram message
 * contents and their per-contact chats are never touched - only each app's foreground time and data volume.
 */
class MainActivity : FlutterActivity() {
    private val channel = "nd_agent/phone"

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, channel).setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "hasUsageAccess" -> result.success(hasUsageAccess())
                    "appUsage" -> result.success(appUsage((call.argument<Int>("hours") ?: 24)))
                    "callLog" -> result.success(callLog((call.argument<Int>("max") ?: 200)))
                    "smsLog" -> result.success(smsLog((call.argument<Int>("max") ?: 200)))
                    // --- parental controls (decision stays in Dart; native only reports + enforces) ---
                    "foregroundApp" -> result.success(foregroundApp())
                    "blockNow" -> { blockNow(call.argument<String>("reason") ?: ""); result.success(true) }
                    "safeDnsOn" -> result.success(safeDns(true))
                    "safeDnsOff" -> { safeDns(false); result.success(true) }
                    "vpnReady" -> result.success(VpnService.prepare(this) == null)
                    // --- one-approval screen capture ---
                    "captureConsent" -> { askCaptureConsent(); result.success(true) }
                    "captureOn" -> result.success(ScreenCaptureService.running)
                    "inUse" -> result.success(inUse())
                    "captureScreenshot" -> result.success(ScreenCaptureService.instance?.grab())
                    "stopCapture" -> { stopCapture(); result.success(true) }
                    // --- uninstall lock (device admin) ---
                    "adminActive" -> result.success(adminActive())
                    "requestAdmin" -> { requestAdmin(); result.success(true) }
                    // --- remote actions ---
                    "deviceLock" -> result.success(deviceLock())
                    "ring" -> { ring(); result.success(true) }
                    "stopRing" -> { stopRing(); result.success(true) }
                    "showMessage" -> { blockNow("MSG:" + (call.argument<String>("text") ?: "")); result.success(true) }
                    // --- reliability ---
                    "ignoringBattery" -> result.success(ignoringBattery())
                    "requestIgnoreBattery" -> { requestIgnoreBattery(); result.success(true) }
                    else -> result.notImplemented()
                }
            } catch (e: Throwable) {
                // never crash the phone over a read: hand back nothing and let the Dart side carry on
                result.success(null)
            }
        }
    }

    // The package in the foreground right now, from the usage-event stream (needs usage access). "" if unknown.
    private fun foregroundApp(): String {
        if (!hasUsageAccess()) return ""
        return try {
            val usm = getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
            val end = System.currentTimeMillis()
            val events = usm.queryEvents(end - 60_000L, end)
            val e = UsageEvents.Event()
            var last = ""
            while (events.hasNextEvent()) {
                events.getNextEvent(e)
                if (e.eventType == UsageEvents.Event.MOVE_TO_FOREGROUND) last = e.packageName
            }
            last
        } catch (t: Throwable) {
            ""
        }
    }

    // Put the full-screen block page in front and send the user Home. Harmless if called repeatedly.
    private fun blockNow(reason: String) {
        try {
            startActivity(Intent(this, BlockActivity::class.java).apply {
                putExtra("reason", reason)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            })
        } catch (_: Throwable) {}
    }

    // Turn the safe-content DNS filter on/off. Returns false when the VPN still needs the user's one-time
    // consent (the Dart side then shows a short "allow the safe-content filter" prompt and tries again).
    private fun safeDns(on: Boolean): Boolean {
        return try {
            if (!on) {
                startService(Intent(this, SafeDnsVpnService::class.java).apply {
                    action = SafeDnsVpnService.ACTION_STOP
                })
                return true
            }
            val consent = VpnService.prepare(this)
            if (consent != null) {
                startActivityForResult(consent, 7701) // user must confirm the VPN once
                false
            } else {
                startService(Intent(this, SafeDnsVpnService::class.java))
                true
            }
        } catch (t: Throwable) {
            false
        }
    }

    // Ask for screen-capture consent ONCE. After the user taps allow, the foreground service holds the
    // projection so the child is not prompted again (until a reboot).
    private fun askCaptureConsent() {
        try {
            val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            startActivityForResult(mpm.createScreenCaptureIntent(), 7702)
        } catch (_: Throwable) {}
    }

    private fun startCapture(code: Int, data: Intent) {
        val i = Intent(this, ScreenCaptureService::class.java).apply {
            action = ScreenCaptureService.ACTION_START
            putExtra(ScreenCaptureService.EXTRA_CODE, code)
            putExtra(ScreenCaptureService.EXTRA_DATA, data)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(i) else startService(i)
    }

    private fun stopCapture() {
        try {
            startService(Intent(this, ScreenCaptureService::class.java).apply {
                action = ScreenCaptureService.ACTION_STOP
            })
        } catch (_: Throwable) {}
    }

    // Lock the screen now (real lock, needs the <force-lock> device-admin policy we declared). Returns false if
    // device admin is not active, so the admin app can tell the owner to turn on the uninstall lock first.
    private fun deviceLock(): Boolean {
        return try {
            val dpm = getSystemService(Context.DEVICE_POLICY_SERVICE) as android.app.admin.DevicePolicyManager
            if (!dpm.isAdminActive(adminComponent())) return false
            dpm.lockNow()
            true
        } catch (_: Throwable) {
            false
        }
    }

    private var ringer: android.media.MediaPlayer? = null

    // Ring loud so a lost/hidden phone can be found, even on silent (uses the ALARM stream).
    private fun ring() {
        try {
            stopRing()
            val uri = android.media.RingtoneManager.getActualDefaultRingtoneUri(this,
                android.media.RingtoneManager.TYPE_ALARM)
                ?: android.media.RingtoneManager.getActualDefaultRingtoneUri(this,
                    android.media.RingtoneManager.TYPE_RINGTONE) ?: return
            val am = getSystemService(Context.AUDIO_SERVICE) as android.media.AudioManager
            am.setStreamVolume(android.media.AudioManager.STREAM_ALARM,
                am.getStreamMaxVolume(android.media.AudioManager.STREAM_ALARM), 0)
            ringer = android.media.MediaPlayer().apply {
                setDataSource(this@MainActivity, uri)
                setAudioStreamType(android.media.AudioManager.STREAM_ALARM)
                isLooping = true
                prepare()
                start()
            }
        } catch (_: Throwable) {}
    }

    private fun stopRing() {
        try {
            ringer?.stop(); ringer?.release()
        } catch (_: Throwable) {}
        ringer = null
    }

    private fun ignoringBattery(): Boolean {
        return try {
            val pm = getSystemService(Context.POWER_SERVICE) as android.os.PowerManager
            pm.isIgnoringBatteryOptimizations(packageName)
        } catch (_: Throwable) {
            true // if we cannot tell, do not nag
        }
    }

    @android.annotation.SuppressLint("BatteryLife")
    private fun requestIgnoreBattery() {
        try {
            val i = Intent(android.provider.Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
            i.data = android.net.Uri.parse("package:$packageName")
            startActivity(i)
        } catch (_: Throwable) {}
    }

    // "In use" = the screen is on AND unlocked. When the phone is idle (screen off) or sitting on the lock
    // screen, automatic screen checks are skipped - a locked screenshot is useless and just wastes data/battery
    // (Rakesh, 20 Dec). A deliberate remote "Screenshot now" still works regardless.
    private fun inUse(): Boolean {
        return try {
            val pm = getSystemService(Context.POWER_SERVICE) as android.os.PowerManager
            val km = getSystemService(Context.KEYGUARD_SERVICE) as android.app.KeyguardManager
            pm.isInteractive && !km.isKeyguardLocked
        } catch (_: Throwable) {
            false // if we cannot tell, do not capture
        }
    }

    private fun adminComponent() = android.content.ComponentName(this, NdAdminReceiver::class.java)

    private fun adminActive(): Boolean {
        return try {
            val dpm = getSystemService(Context.DEVICE_POLICY_SERVICE) as android.app.admin.DevicePolicyManager
            dpm.isAdminActive(adminComponent())
        } catch (_: Throwable) {
            false
        }
    }

    // Ask to turn on Device Admin ONCE. After that, Android blocks uninstalling the app until admin is turned
    // back off in Settings - the child cannot just tap uninstall.
    private fun requestAdmin() {
        try {
            val i = Intent(android.app.admin.DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
            i.putExtra(android.app.admin.DevicePolicyManager.EXTRA_DEVICE_ADMIN, adminComponent())
            i.putExtra(android.app.admin.DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                "Turn this on so this managed phone's Network Doctor app cannot be uninstalled without approval.")
            startActivity(i)
        } catch (_: Throwable) {}
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 7701 && resultCode == RESULT_OK) {
            try { startService(Intent(this, SafeDnsVpnService::class.java)) } catch (_: Throwable) {}
        }
        if (requestCode == 7702 && resultCode == RESULT_OK && data != null) {
            startCapture(resultCode, data)
        }
    }

    private fun hasUsageAccess(): Boolean {
        return try {
            val ops = getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
            val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q)
                ops.unsafeCheckOpNoThrow("android:get_usage_stats", Process.myUid(), packageName)
            else
                @Suppress("DEPRECATION")
                ops.checkOpNoThrow("android:get_usage_stats", Process.myUid(), packageName)
            mode == AppOpsManager.MODE_ALLOWED
        } catch (e: Throwable) {
            false
        }
    }

    private fun appUsage(hours: Int): List<Map<String, Any>> {
        val out = ArrayList<Map<String, Any>>()
        if (!hasUsageAccess()) return out
        val end = System.currentTimeMillis()
        val start = end - hours.toLong() * 3600_000L
        val usm = getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
        val stats = usm.queryAndAggregateUsageStats(start, end) ?: return out
        val data = perPackageBytes(start, end)
        for ((pkg, u) in stats) {
            val secs = (u.totalTimeInForeground / 1000L)
            val bytes = data[pkg]
            if (secs <= 0 && bytes == null) continue
            val row = HashMap<String, Any>()
            row["package"] = pkg
            row["seconds"] = secs
            row["rx_bytes"] = bytes?.first ?: 0L
            row["tx_bytes"] = bytes?.second ?: 0L
            out.add(row)
        }
        return out
    }

    // bytes per uid -> resolved to package. Best-effort: needs READ_PHONE_STATE on some OEMs; returns what it can.
    private fun perPackageBytes(start: Long, end: Long): Map<String, Pair<Long, Long>> {
        val map = HashMap<String, Pair<Long, Long>>()
        try {
            val nsm = getSystemService(Context.NETWORK_STATS_SERVICE) as NetworkStatsManager
            val pm = packageManager
            for (type in intArrayOf(ConnectivityManager.TYPE_WIFI, ConnectivityManager.TYPE_MOBILE)) {
                val summary = nsm.querySummary(type, null, start, end) ?: continue
                val bucket = NetworkStats.Bucket()
                while (summary.hasNextBucket()) {
                    summary.getNextBucket(bucket)
                    val pkgs = pm.getPackagesForUid(bucket.uid) ?: continue
                    val pkg = pkgs.firstOrNull() ?: continue
                    val prev = map[pkg] ?: Pair(0L, 0L)
                    map[pkg] = Pair(prev.first + bucket.rxBytes, prev.second + bucket.txBytes)
                }
                summary.close()
            }
        } catch (e: Throwable) {
            // no permission / OEM restriction: usage seconds still work, data just comes back 0
        }
        return map
    }

    private fun callLog(max: Int): List<Map<String, Any>> {
        val out = ArrayList<Map<String, Any>>()
        val since = Calendar.getInstance().apply { add(Calendar.DAY_OF_YEAR, -2) }.timeInMillis
        val cols = arrayOf(CallLog.Calls.NUMBER, CallLog.Calls.TYPE, CallLog.Calls.DATE,
                CallLog.Calls.DURATION, CallLog.Calls.CACHED_NAME)
        contentResolver.query(CallLog.Calls.CONTENT_URI, cols,
                "${CallLog.Calls.DATE}>=?", arrayOf(since.toString()),
                "${CallLog.Calls.DATE} DESC").use { c ->
            if (c == null) return out
            var n = 0
            while (c.moveToNext() && n < max) {
                val type = c.getInt(1)
                val dir = when (type) {
                    CallLog.Calls.INCOMING_TYPE -> "in"
                    CallLog.Calls.OUTGOING_TYPE -> "out"
                    CallLog.Calls.MISSED_TYPE -> "missed"
                    CallLog.Calls.REJECTED_TYPE -> "rejected"
                    else -> "other"
                }
                val row = HashMap<String, Any>()
                row["number"] = c.getString(0) ?: ""
                row["direction"] = dir
                row["date"] = c.getLong(2)
                row["seconds"] = c.getLong(3)
                row["contact"] = c.getString(4) ?: ""
                out.add(row)
                n++
            }
        }
        return out
    }

    // SMS METADATA ONLY: address, type, date. The BODY column is deliberately NOT in the projection.
    private fun smsLog(max: Int): List<Map<String, Any>> {
        val out = ArrayList<Map<String, Any>>()
        val since = Calendar.getInstance().apply { add(Calendar.DAY_OF_YEAR, -2) }.timeInMillis
        val cols = arrayOf(Telephony.Sms.ADDRESS, Telephony.Sms.TYPE, Telephony.Sms.DATE)
        contentResolver.query(Telephony.Sms.CONTENT_URI, cols,
                "${Telephony.Sms.DATE}>=?", arrayOf(since.toString()),
                "${Telephony.Sms.DATE} DESC").use { c ->
            if (c == null) return out
            var n = 0
            while (c.moveToNext() && n < max) {
                val type = c.getInt(1)
                val dir = if (type == Telephony.Sms.MESSAGE_TYPE_SENT) "out" else "in"
                val row = HashMap<String, Any>()
                row["number"] = c.getString(0) ?: ""
                row["direction"] = dir
                row["date"] = c.getLong(2)
                out.add(row)
                n++
            }
        }
        return out
    }
}
