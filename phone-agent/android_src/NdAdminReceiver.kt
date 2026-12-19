package com.pacheriya.nd_agent

import android.app.admin.DeviceAdminReceiver
import android.content.Context
import android.content.Intent

/**
 * Device Admin for the agent (Rakesh, 20 Dec: "child should not be able to uninstall it without my approval").
 * While this admin is ACTIVE, Android blocks a direct uninstall of the app - the phone's user is told to
 * deactivate device admin first. The parent turns it on once (one tap, like the screen-check approval).
 *
 * Honest limit, stated to the user: this stops casual/direct uninstalling. Truly locking the "deactivate device
 * admin" screen itself behind the parent needs Device Owner enrolment (a factory reset), which we are not doing.
 * We deliberately do NOT add an accessibility service that auto-backs-out of that screen - that is the evasion
 * trick real malware uses and would get the app classed as such.
 */
class NdAdminReceiver : DeviceAdminReceiver() {
    override fun onDisableRequested(context: Context, intent: Intent): CharSequence {
        // Shown on the confirm screen when someone tries to turn admin off (so they can uninstall).
        return "This phone is managed by Network Doctor. Turning this off lets the app be removed - ask the " +
            "person who set up this phone before continuing."
    }
}
