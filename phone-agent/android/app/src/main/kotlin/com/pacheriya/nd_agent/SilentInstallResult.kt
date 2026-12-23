package com.pacheriya.nd_agent

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

// Receives the PackageInstaller's result broadcast after a silent install commit. We don't need to do anything
// with the outcome - if it failed, the next daily check will try again - but the receiver has to exist for the
// PendingIntent to be deliverable, otherwise the commit is refused on some OS versions.
class SilentInstallResult : BroadcastReceiver() {
    override fun onReceive(context: Context?, intent: Intent?) {
        // no-op by design; result is in the EXTRA_STATUS int if ever needed for logging
    }
}
