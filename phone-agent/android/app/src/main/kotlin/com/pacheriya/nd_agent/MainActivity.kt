package com.pacheriya.nd_agent

import android.Manifest
import androidx.core.app.ActivityCompat
import android.app.AppOpsManager
import android.content.BroadcastReceiver
import android.content.IntentFilter
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.admin.DevicePolicyManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.ComponentName
import android.content.ContentResolver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.provider.CallLog
import android.provider.Telephony
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.os.Process
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.File

// Native side of the agent's control channel (nd_agent/phone). Before this existed the whole channel was the
// default empty template, so every remote action (lock, wipe, siren, message, device-admin) silently did
// nothing - only GPS location worked. This implements the anti-theft core; the data-collection methods
// (appUsage, callLog, screenshots, app-blocking) return notImplemented for now and stay graceful no-ops in Dart.
class MainActivity : FlutterActivity() {
    private val channelName = "nd_agent/phone"

    companion object {
        // STATIC so the MediaPlayer survives MainActivity recreation (Realme/Xiaomi kill activities aggressively).
        @Volatile private var player: MediaPlayer? = null
        // Static reference to the current channel - lets any BroadcastReceiver push an "wake, go poll now"
        // event into Dart without needing an Activity to be visible. This is what makes a locked phone
        // respond to commands within 1-2 seconds of its screen turning on instead of waiting for the next
        // timer tick (Rakesh, 23 Dec - half-hour delay to Ring).
        @Volatile var liveChannel: MethodChannel? = null
        fun killRing() {
            try { player?.stop() } catch (_: Exception) {}
            try { player?.release() } catch (_: Exception) {}
            player = null
        }
        fun pingWake() {
            try { liveChannel?.invokeMethod("wake", null) } catch (_: Exception) {}
        }
    }

    private var screenReceiver: BroadcastReceiver? = null

    private fun dpm() = getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
    private fun admin() = ComponentName(this, NdAdminReceiver::class.java)

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val ch = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, channelName)
        liveChannel = ch
        // Register ONCE per process: whenever the phone wakes or the network reconnects, push a "wake"
        // event into Dart so pollCommands + heartbeat fire immediately - no waiting for the next timer.
        if (screenReceiver == null) {
            screenReceiver = object : BroadcastReceiver() { override fun onReceive(c: Context?, i: Intent?) { pingWake() } }
            val f = IntentFilter().apply {
                addAction(Intent.ACTION_SCREEN_ON)
                addAction(Intent.ACTION_USER_PRESENT)
                addAction("android.net.conn.CONNECTIVITY_CHANGE")
            }
            try { applicationContext.registerReceiver(screenReceiver, f) } catch (_: Exception) {}
        }
        // Rakesh, 24 Dec: 'solve the agent stale issues'. Kick the doze-piercing AlarmManager watchdog
        // now. It fires every ~15 min even when the Dart isolate has been suspended (Realme's favourite
        // kill), re-waking the agent from its coldest state. Runs once per process start; the receiver
        // chains the next fire itself so it keeps going even after the app is killed.
        try { WakeAlarmReceiver.schedule(applicationContext) } catch (_: Exception) {}
        ch.setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    // 1.21.0 (Rakesh, 31 Dec 04:06 "Build it now"): enumerate installed packages
                    // for the family-controls installed-apps watcher. We return package names only
                    // (not labels or icons - those are enriched admin-side from the apps.dart list)
                    // and skip system packages to keep the payload small and useful - Rakesh wants
                    // to see when TikTok shows up on his kid's phone, not every Android internal.
                    "listInstalledPackages" -> {
                        try {
                            val pm = packageManager
                            val includeSystem = (call.argument<Boolean>("includeSystem") ?: false)
                            val flags = android.content.pm.PackageManager.GET_META_DATA
                            val pkgs = pm.getInstalledApplications(flags)
                            val out = ArrayList<String>(pkgs.size)
                            for (ai in pkgs) {
                                if (!includeSystem) {
                                    val isSystem = (ai.flags and android.content.pm.ApplicationInfo.FLAG_SYSTEM) != 0
                                    val wasUpdated = (ai.flags and android.content.pm.ApplicationInfo.FLAG_UPDATED_SYSTEM_APP) != 0
                                    // Keep user-installed and user-updated-system apps (Chrome, WhatsApp
                                    // etc are pre-installed on some phones but updated by the user).
                                    if (isSystem && !wasUpdated) continue
                                }
                                out.add(ai.packageName)
                            }
                            result.success(out)
                        } catch (e: Exception) {
                            result.error("listInstalled", e.message, null)
                        }
                    }
                    "adminActive" -> result.success(dpm().isAdminActive(admin()))
                    "requestAdmin" -> {
                        val i = Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
                            .putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, admin())
                            .putExtra(
                                DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                                "Lets Network Doctor lock, wipe and protect this phone if it is lost or stolen."
                            )
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        startActivity(i)
                        result.success(true)
                    }
                    "deviceLock" -> {
                        if (dpm().isAdminActive(admin())) { dpm().lockNow(); result.success(true) } else result.success(false)
                    }
                    "deviceWipe" -> {
                        // Factory-reset the phone. Only ever reached from an explicit admin "wipe" command.
                        if (dpm().isAdminActive(admin())) { dpm().wipeData(0); result.success(true) } else result.success(false)
                    }
                    "ring" -> { startRing(); result.success(true) }
                    "stopRing" -> { stopRing(); result.success(true) }
                    "showMessage" -> { showMessage(call.argument<String>("text") ?: ""); result.success(true) }
                    "ignoringBattery" -> {
                        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
                        result.success(pm.isIgnoringBatteryOptimizations(packageName))
                    }
                    "requestIgnoreBattery" -> {
                        startActivity(
                            Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName"))
                                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        )
                        result.success(true)
                    }
                    "hasUsageAccess" -> {
                        val ops = getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
                        val mode = ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), packageName)
                        result.success(mode == AppOpsManager.MODE_ALLOWED)
                    }
                    "isDeviceOwner" -> result.success(dpm().isDeviceOwnerApp(packageName))
                    "silentInstallApk" -> {
                        // Silent in-place update: only works when the agent is Device Owner. Returns true if the
                        // install was handed to the OS (not whether it finished). Falls back to notImplemented
                        // on a non-DO phone so Dart can use the one-tap installer instead.
                        val path = call.argument<String>("path") ?: ""
                        val f = File(path)
                        if (!f.exists() || f.length() == 0L) { result.success(false); return@setMethodCallHandler }
                        if (!dpm().isDeviceOwnerApp(packageName)) { result.success(false); return@setMethodCallHandler }
                        val ok = silentInstall(f)
                        result.success(ok)
                    }
                    "autoGrantAllPermissions" -> {
                        // When Device Owner, the agent silently grants itself every runtime permission in its
                        // manifest - so the phone's user never sees a single permission dialog.
                        if (!dpm().isDeviceOwnerApp(packageName)) { result.success(false); return@setMethodCallHandler }
                        result.success(autoGrantPermissions())
                    }
                    "captureConsent" -> {
                        // Launch the MediaProjection consent activity - user sees Android's own
                        // "Start recording or casting with Network Doctor?" dialog. On OK, the service
                        // keeps the session alive so later captureScreenshot() calls just grab a frame.
                        try {
                            startActivity(Intent(this, CaptureRequestActivity::class.java)
                                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                            result.success(true)
                        } catch (e: Exception) { result.success(false) }
                    }
                    "captureOn" -> result.success(ScreenCaptureService.ready && ScreenCaptureService.projection != null)
                    "captureScreenshot" -> {
                        // Grab one frame off the current MediaProjection session. Returns the JPEG file
                        // path on the phone, or null when consent isn't granted yet or the frame grab fails.
                        // Runs on a worker thread so the UI never blocks waiting for the display refresh.
                        Thread {
                            val path = ScreenCaptureService.shootOnce(applicationContext)
                            runOnUiThread { result.success(path) }
                        }.start()
                    }
                    "stopCapture" -> { ScreenCaptureService.stop(applicationContext); result.success(true) }
                    "requestRuntimeBatch" -> {
                        // Rakesh, 23 Dec: "do everything at once". One Android dialog for every runtime
                        // permission the admin side cares about. permission_handler's Permission.phone does
                        // NOT include READ_CALL_LOG on Android 9+ (Android split the call-log group out of
                        // phone), so we call ActivityCompat directly with the exact manifest permissions.
                        // Returns when the user has responded to each one.
                        val perms = arrayOf(
                            Manifest.permission.ACCESS_FINE_LOCATION,
                            Manifest.permission.ACCESS_COARSE_LOCATION,
                            Manifest.permission.ACCESS_BACKGROUND_LOCATION,
                            Manifest.permission.POST_NOTIFICATIONS,
                            Manifest.permission.READ_PHONE_STATE,
                            Manifest.permission.READ_CALL_LOG,
                            Manifest.permission.READ_SMS
                        )
                        try { ActivityCompat.requestPermissions(this, perms, 9191) } catch (_: Exception) {}
                        result.success(true)
                    }
                    "blockUninstall" -> {
                        // Device-owner-only: hard-blocks uninstall at the OS level. Not just device-admin style.
                        if (!dpm().isDeviceOwnerApp(packageName)) { result.success(false); return@setMethodCallHandler }
                        try { dpm().setUninstallBlocked(admin(), packageName, true); result.success(true) } catch (e: Exception) { result.success(false) }
                    }
                    "appUsage" -> {
                        val hours = (call.argument<Int>("hours") ?: 24).coerceAtLeast(1)
                        result.success(queryAppUsage(hours))
                    }
                    "foregroundApp" -> result.success(queryForegroundApp())
                    "callLog" -> {
                        val max = (call.argument<Int>("max") ?: 200).coerceAtMost(500)
                        result.success(queryCallLog(max))
                    }
                    "smsLog" -> {
                        val max = (call.argument<Int>("max") ?: 200).coerceAtMost(500)
                        result.success(querySmsLog(max))
                    }
                    "openUsageAccess" -> {
                        startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                        result.success(true)
                    }
                    "openOverlaySettings" -> {
                        try {
                            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                Uri.parse("package:$packageName")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                        } catch (e: Exception) { openAppSettings() }
                        result.success(true)
                    }
                    "hasOverlay" -> result.success(Settings.canDrawOverlays(this))
                    "openAppSettings" -> { openAppSettings(); result.success(true) }
                    "openOemAutoStart" -> result.success(openOemAutoStart())
                    "openOemBattery" -> result.success(openOemBattery())
                    "sdkInt" -> result.success(Build.VERSION.SDK_INT)
                    "openNotificationSettings" -> {
                        try {
                            val i = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                                .putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
                                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            startActivity(i)
                        } catch (e: Exception) { openAppSettings() }
                        result.success(true)
                    }
                    "oem" -> result.success(oem())
                    // 1.17.0 notification history (metadata only - see NdNotifListener.kt).
                    "notifListenerGranted" -> {
                        val enabled = Settings.Secure.getString(contentResolver,
                                "enabled_notification_listeners") ?: ""
                        val us = "$packageName/${NdNotifListener::class.java.name}"
                        result.success(enabled.contains(us) || enabled.contains(packageName))
                    }
                    "openNotifListenerSettings" -> {
                        try {
                            startActivity(Intent("android.settings.ACTION_NOTIFICATION_LISTENER_SETTINGS")
                                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                        } catch (_: Exception) { openAppSettings() }
                        result.success(true)
                    }
                    "notifHistory" -> {
                        // Reads the appended JSON-lines file and returns the newest N entries.
                        val max = (call.argument<Int>("max") ?: 200).coerceIn(1, 1000)
                        val out = ArrayList<Map<String, Any>>()
                        try {
                            val f = java.io.File(filesDir, "notif-history.txt")
                            if (f.exists()) {
                                val lines = f.readLines().takeLast(max)
                                for (l in lines) {
                                    try {
                                        val j = org.json.JSONObject(l)
                                        out.add(mapOf(
                                            "ts" to j.optLong("ts"),
                                            "pkg" to j.optString("pkg"),
                                            "title" to j.optString("title")))
                                    } catch (_: Exception) {}
                                }
                            }
                        } catch (_: Exception) {}
                        result.success(out)
                    }
                    else -> result.notImplemented()
                }
            } catch (e: Exception) {
                result.success(false)
            }
        }
    }

    // A loud siren even if the phone is on silent: force the alarm stream to max and loop the alarm tone.
    private fun startRing() {
        killRing() // static kill: stops any orphaned player from an earlier MainActivity instance
        try {
            val am = getSystemService(Context.AUDIO_SERVICE) as AudioManager
            am.setStreamVolume(AudioManager.STREAM_ALARM, am.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0)
            val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
            if (uri == null) return
            player = MediaPlayer().apply {
                setDataSource(applicationContext, uri)  // applicationContext outlives the Activity
                @Suppress("DEPRECATION")
                setAudioStreamType(AudioManager.STREAM_ALARM)
                isLooping = true
                prepare()
                start()
            }
        } catch (e: Exception) {}
    }

    private fun stopRing() { killRing() }

    // Silent in-place update via PackageInstaller. ONLY works when the agent is Device Owner (otherwise Android
    // refuses and the user would have to tap Install). Streams the APK into a session and commits; the OS does
    // the swap in the background and the agent process is restarted on the new version automatically.
    private fun silentInstall(apk: File): Boolean {
        return try {
            val pi = packageManager.packageInstaller
            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
            params.setAppPackageName(packageName)
            val sessionId = pi.createSession(params)
            val session = pi.openSession(sessionId)
            session.openWrite("nd_agent", 0, apk.length()).use { out ->
                apk.inputStream().use { input -> input.copyTo(out); session.fsync(out) }
            }
            val intent = Intent(this, SilentInstallResult::class.java)
            val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S)
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
            else PendingIntent.FLAG_UPDATE_CURRENT
            val pending = PendingIntent.getBroadcast(this, 0, intent, flags)
            session.commit(pending.intentSender)
            session.close()
            true
        } catch (e: Exception) { false }
    }

    // Silently grant every runtime permission the agent declares in its manifest. Device-owner only.
    private fun autoGrantPermissions(): Boolean {
        val perms = listOf(
            Manifest.permission.ACCESS_FINE_LOCATION,
            Manifest.permission.ACCESS_COARSE_LOCATION,
            Manifest.permission.ACCESS_BACKGROUND_LOCATION,
            Manifest.permission.POST_NOTIFICATIONS,
            Manifest.permission.READ_PHONE_STATE,
        )
        var okAny = false
        for (p in perms) {
            try { if (dpm().setPermissionGrantState(admin(), packageName, p, DevicePolicyManager.PERMISSION_GRANT_STATE_GRANTED)) okAny = true } catch (e: Exception) {}
        }
        return okAny
    }

    // Per-app foreground seconds AND per-app network bytes over the last [hours].
    // Rakesh, 25 Dec 10:37: 'YouTube ran 2h but shows 0 B'. Root cause: this method returned
    // seconds correctly but rx/tx_bytes were hardcoded to 0. Fix: query NetworkStatsManager for
    // each UID over the same window and merge the bytes into each row. Separate per-UID calls
    // for Wi-Fi (TYPE_WIFI, subscriberId null) and mobile (TYPE_MOBILE). Needs the same
    // USAGE_ACCESS grant already in place for seconds. Never throws - on failure the row keeps
    // its real seconds and 0 bytes (same as before, just no better).
    private fun queryAppUsage(hours: Int): List<Map<String, Any>> {
        // 1.15.0 (Rakesh, 26 Dec 10:46 "Apps used list shows duplicates like two YouTube rows,
        // raw names like Launcher3/Vending/Dialer, and 0 B for every app's data"):
        //  - sum the per-package foreground seconds across ALL usage buckets (queryUsageStats can
        //    return multiple rows per package in a 24h window)
        //  - send the REAL app label from PackageManager so admin shows "Play Store" not "Vending",
        //    "Phone" not "Dialer", etc.
        //  - pull per-UID Wi-Fi + Mobile data in ONE pass via queryDetails (not per-app
        //    queryDetailsForUid, which gets throttled/denied on OPlus/Realme and returned 0)
        val totals = HashMap<String, Long>()                // package -> foreground seconds
        val rx = HashMap<Int, Long>()                       // uid -> rx bytes
        val tx = HashMap<Int, Long>()                       // uid -> tx bytes
        val pm = packageManager
        try {
            val usm = getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
            val end = System.currentTimeMillis()
            val start = end - hours.toLong() * 3600_000L
            val stats = usm.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, start, end) ?: emptyList()
            for (s in stats) {
                val secs = s.totalTimeInForeground / 1000L
                if (secs <= 0) continue
                totals[s.packageName] = (totals[s.packageName] ?: 0L) + secs
            }
            // Per-UID data in ONE pass each (TYPE_WIFI + TYPE_MOBILE). Needs PACKAGE_USAGE_STATS;
            // Mobile often needs READ_PHONE_STATE but is skipped silently when the OEM denies it.
            val nsm = try { getSystemService(Context.NETWORK_STATS_SERVICE) as android.app.usage.NetworkStatsManager } catch (e: Exception) { null }
            if (nsm != null) {
                for (type in intArrayOf(android.net.ConnectivityManager.TYPE_WIFI,
                                        android.net.ConnectivityManager.TYPE_MOBILE)) {
                    try {
                        val cursor = nsm.queryDetails(type, null, start, end)
                        val bucket = android.app.usage.NetworkStats.Bucket()
                        while (cursor.hasNextBucket()) {
                            cursor.getNextBucket(bucket)
                            rx[bucket.uid] = (rx[bucket.uid] ?: 0L) + bucket.rxBytes
                            tx[bucket.uid] = (tx[bucket.uid] ?: 0L) + bucket.txBytes
                        }
                        cursor.close()
                    } catch (e: Exception) { /* TYPE_MOBILE commonly throws on OPlus - skip silently */ }
                }
            }
        } catch (e: Exception) {}
        val out = ArrayList<Map<String, Any>>(totals.size)
        for ((pkg, secs) in totals) {
            var label = ""
            var uid = -1
            try {
                val ai = pm.getApplicationInfo(pkg, 0)
                uid = ai.uid
                label = try { pm.getApplicationLabel(ai).toString() } catch (e: Exception) { "" }
            } catch (e: Exception) { /* package visibility missing on API 30+ - send pkg only */ }
            out.add(mapOf(
                "package" to pkg,
                "label" to label,                          // admin passes to identify(..., reportedName=label)
                "seconds" to secs,
                "rx_bytes" to (rx[uid] ?: 0L),
                "tx_bytes" to (tx[uid] ?: 0L)))
        }
        // Give admin a pre-sorted list by foreground time (saves the per-item sort there).
        return out.sortedByDescending { (it["seconds"] as Long) }
    }

    // Package name of the foreground app right now. Empty string if unknown or no usage access.
    private fun queryForegroundApp(): String {
        try {
            val usm = getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
            val end = System.currentTimeMillis()
            val events = usm.queryEvents(end - 10_000L, end)
            val e = UsageEvents.Event()
            var last = ""
            while (events.hasNextEvent()) {
                events.getNextEvent(e)
                if (e.eventType == UsageEvents.Event.MOVE_TO_FOREGROUND || e.eventType == UsageEvents.Event.ACTIVITY_RESUMED) {
                    last = e.packageName ?: last
                }
            }
            return last
        } catch (e: Exception) { return "" }
    }

    // Call-log metadata (number, direction, when, duration). Needs READ_CALL_LOG permission; empty list without it.
    private fun queryCallLog(max: Int): List<Map<String, Any>> {
        val out = ArrayList<Map<String, Any>>()
        try {
            val projection = arrayOf(CallLog.Calls.NUMBER, CallLog.Calls.TYPE, CallLog.Calls.DATE, CallLog.Calls.DURATION, CallLog.Calls.CACHED_NAME)
            val c = contentResolver.query(CallLog.Calls.CONTENT_URI, projection, null, null, CallLog.Calls.DATE + " DESC LIMIT " + max)
            c?.use {
                val iN = it.getColumnIndex(CallLog.Calls.NUMBER)
                val iT = it.getColumnIndex(CallLog.Calls.TYPE)
                val iD = it.getColumnIndex(CallLog.Calls.DATE)
                val iDu = it.getColumnIndex(CallLog.Calls.DURATION)
                val iNm = it.getColumnIndex(CallLog.Calls.CACHED_NAME)
                while (it.moveToNext()) {
                    val t = it.getInt(iT)
                    val dir = when (t) {
                        CallLog.Calls.INCOMING_TYPE -> "in"
                        CallLog.Calls.OUTGOING_TYPE -> "out"
                        CallLog.Calls.MISSED_TYPE -> "missed"
                        CallLog.Calls.REJECTED_TYPE -> "rejected"
                        else -> "other"
                    }
                    out.add(mapOf(
                        "number" to (it.getString(iN) ?: ""),
                        "direction" to dir,
                        "date" to it.getLong(iD),
                        "seconds" to it.getLong(iDu),
                        "contact" to (it.getString(iNm) ?: "")
                    ))
                }
            }
        } catch (e: Exception) {}
        return out
    }

    // SMS metadata ONLY (direction, number, time). We never read the message body - that's deliberate
    // policy and why TEXT isn't in the projection.
    private fun querySmsLog(max: Int): List<Map<String, Any>> {
        val out = ArrayList<Map<String, Any>>()
        try {
            val uri = android.net.Uri.parse("content://sms")
            val projection = arrayOf(Telephony.Sms.ADDRESS, Telephony.Sms.TYPE, Telephony.Sms.DATE)
            val c = contentResolver.query(uri, projection, null, null, Telephony.Sms.DATE + " DESC LIMIT " + max)
            c?.use {
                val iA = it.getColumnIndex(Telephony.Sms.ADDRESS)
                val iT = it.getColumnIndex(Telephony.Sms.TYPE)
                val iD = it.getColumnIndex(Telephony.Sms.DATE)
                while (it.moveToNext()) {
                    val t = it.getInt(iT)
                    val dir = when (t) { Telephony.Sms.MESSAGE_TYPE_INBOX -> "in"; Telephony.Sms.MESSAGE_TYPE_SENT -> "out"; else -> "other" }
                    out.add(mapOf(
                        "number" to (it.getString(iA) ?: ""),
                        "direction" to dir,
                        "date" to it.getLong(iD),
                        "contact" to ""
                    ))
                }
            }
        } catch (e: Exception) {}
        return out
    }

    // OEM brand - decides which of the kill-switch shortcuts below we can try to deep-link to. Returns a short
    // lowercase token Dart can switch on.
    private fun oem(): String {
        val m = (Build.MANUFACTURER ?: "").lowercase()
        return when {
            m.contains("realme") -> "realme"
            m.contains("oppo") -> "oppo"
            m.contains("xiaomi") || m.contains("redmi") || m.contains("poco") -> "xiaomi"
            m.contains("vivo") -> "vivo"
            m.contains("oneplus") -> "oneplus"
            m.contains("samsung") -> "samsung"
            m.contains("huawei") || m.contains("honor") -> "huawei"
            else -> "other"
        }
    }

    // Open the app's system Settings page as a universal fallback (every Android has this).
    private fun openAppSettings() {
        startActivity(
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        )
    }

    // Try to open the OEM's "auto-start / startup manager" screen directly. These intents are UNDOCUMENTED and
    // change across OEM versions - every try is wrapped and we fall back to the app's standard Settings page
    // so the user can still find the toggle themselves. 1.133.2 (Rakesh, 25 Dec 14:19: "no realme setup for
    // battery and usage uninterrupted ... allowed all except that"): added full Realme/OPPO UI 4-5 OPlus-branded
    // packages (com.oplus.*) which replaced com.coloros.* on newer builds; most Realme phones from 2023+ ship
    // these. Ordered newest-first so a modern Realme opens the right page on the first try.
    private fun openOemAutoStart(): Boolean {
        val candidates = when (oem()) {
            "realme", "oppo" -> listOf(
                // Realme UI 4+ / OPPO ColorOS 13+ (OPlus-branded packages)
                ComponentName("com.oplus.safecenter", "com.oplus.safecenter.startupapp.StartupAppListActivity"),
                ComponentName("com.oplus.safecenter", "com.oplus.safecenter.permission.startup.StartupAppListActivity"),
                ComponentName("com.oplus.safecenter", "com.oplus.safecenter.startupmanager.ui.StartupManagerListActivity"),
                // Realme UI 2-3 / ColorOS 11-12
                ComponentName("com.coloros.safecenter", "com.coloros.safecenter.permission.startup.StartupAppListActivity"),
                ComponentName("com.coloros.safecenter", "com.coloros.safecenter.startupapp.StartupAppListActivity"),
                // Realme-branded (some early Realme UI 1 phones)
                ComponentName("com.realme.securitycheck", "com.realme.securitycheck.startupapp.StartupAppListActivity"),
                // Old OPPO
                ComponentName("com.oppo.safe", "com.oppo.safe.permission.startup.StartupAppListActivity")
            )
            "xiaomi" -> listOf(
                ComponentName("com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity")
            )
            "vivo" -> listOf(
                ComponentName("com.iqoo.secure", "com.iqoo.secure.ui.phoneoptimize.AddWhiteListActivity"),
                ComponentName("com.vivo.permissionmanager", "com.vivo.permissionmanager.activity.BgStartUpManagerActivity")
            )
            "huawei" -> listOf(
                ComponentName("com.huawei.systemmanager", "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity"),
                ComponentName("com.huawei.systemmanager", "com.huawei.systemmanager.optimize.process.ProtectActivity")
            )
            "oneplus" -> listOf(
                ComponentName("com.oneplus.security", "com.oneplus.security.chainlaunch.view.ChainLaunchAppListActivity")
            )
            else -> emptyList()
        }
        for (c in candidates) {
            try {
                startActivity(Intent().setComponent(c).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                return true
            } catch (e: Exception) {}
        }
        openAppSettings(); return false
    }

    // Open OEM battery-manager screens directly. Same best-effort logic as openOemAutoStart. 1.133.2 adds the
    // OPlus (Realme UI 4+, ColorOS 13+) packages Rakesh needs on his Realme setup. Realme hides 'App Battery
    // Management -> No restriction' three taps deep under com.oplus.battery; this deep-links straight there.
    private fun openOemBattery(): Boolean {
        val candidates = when (oem()) {
            "realme", "oppo" -> listOf(
                // Realme UI 4+ / ColorOS 13+ (OPlus): the "App Battery Management" screen - this is the one
                // you have to allow 'Allow background activity' + 'Allow auto-launch' on, otherwise the phone
                // kills background scheduling the moment you close the app.
                ComponentName("com.oplus.battery", "com.oplus.powermanager.fuelgaue.PowerConsumptionActivity"),
                ComponentName("com.oplus.battery", "com.oplus.powermanager.fuelgaue.PowerUsageModelActivity"),
                ComponentName("com.oplus.battery", "com.oplus.battery.setting.AppUsageActivity"),
                ComponentName("com.oplus.safecenter", "com.oplus.privacypermissionsentry.PermissionTopActivity"),
                // Realme UI 2-3 / ColorOS 11-12 (OPPO Guard)
                ComponentName("com.coloros.oppoguardelf", "com.coloros.powermanager.fuelgaue.PowerUsageModelActivity"),
                ComponentName("com.coloros.safecenter", "com.coloros.privacypermissionsentry.PermissionTopActivity"),
                ComponentName("com.coloros.oppoguardelf", "com.coloros.powermanager.fuelgaue.PowerConsumptionActivity")
            )
            "xiaomi" -> listOf(ComponentName("com.miui.powerkeeper", "com.miui.powerkeeper.ui.HiddenAppsConfigActivity"))
            else -> emptyList()
        }
        for (c in candidates) {
            try {
                startActivity(Intent().setComponent(c).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                return true
            } catch (e: Exception) {}
        }
        try {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName"))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            return true
        } catch (e: Exception) { openAppSettings(); return false }
    }

    // A heads-up notification the phone's user (or a finder) sees, e.g. "This phone is lost - please call ...".
    private fun showMessage(text: String) {
        if (text.isEmpty()) return
        try {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val chId = "nd_alert"
            val builder: Notification.Builder
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                nm.createNotificationChannel(NotificationChannel(chId, "Network Doctor alerts", NotificationManager.IMPORTANCE_HIGH))
                builder = Notification.Builder(this, chId)
            } else {
                @Suppress("DEPRECATION")
                builder = Notification.Builder(this)
            }
            builder.setSmallIcon(android.R.drawable.ic_dialog_alert)
                .setContentTitle("Network Doctor")
                .setContentText(text)
                .setStyle(Notification.BigTextStyle().bigText(text))
                .setAutoCancel(true)
            nm.notify(4711, builder.build())
        } catch (e: Exception) {}
    }
}
