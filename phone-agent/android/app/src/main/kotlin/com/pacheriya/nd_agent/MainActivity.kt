package com.pacheriya.nd_agent

import android.app.AppOpsManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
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
