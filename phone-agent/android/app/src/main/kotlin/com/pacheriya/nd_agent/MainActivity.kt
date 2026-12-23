package com.pacheriya.nd_agent

import android.Manifest
import android.app.AppOpsManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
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
    private var player: MediaPlayer? = null

    private fun dpm() = getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
    private fun admin() = ComponentName(this, NdAdminReceiver::class.java)

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, channelName).setMethodCallHandler { call, result ->
            try {
                when (call.method) {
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
                    "blockUninstall" -> {
                        // Device-owner-only: hard-blocks uninstall at the OS level. Not just device-admin style.
                        if (!dpm().isDeviceOwnerApp(packageName)) { result.success(false); return@setMethodCallHandler }
                        try { dpm().setUninstallBlocked(admin(), packageName, true); result.success(true) } catch (e: Exception) { result.success(false) }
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
        stopRing()
        try {
            val am = getSystemService(Context.AUDIO_SERVICE) as AudioManager
            am.setStreamVolume(AudioManager.STREAM_ALARM, am.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0)
            val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
            if (uri == null) return
            player = MediaPlayer().apply {
                setDataSource(this@MainActivity, uri)
                @Suppress("DEPRECATION")
                setAudioStreamType(AudioManager.STREAM_ALARM)
                isLooping = true
                prepare()
                start()
            }
        } catch (e: Exception) {}
    }

    private fun stopRing() {
        try { player?.stop(); player?.release() } catch (e: Exception) {}
        player = null
    }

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
