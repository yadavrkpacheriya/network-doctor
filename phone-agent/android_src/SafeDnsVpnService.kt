package com.pacheriya.nd_agent

import android.content.Intent
import android.net.VpnService
import android.os.ParcelFileDescriptor

/**
 * Keeps a child safe from adult web pages and forces YouTube/Google SafeSearch, by pointing the whole phone
 * at a family-filtering DNS resolver (CleanBrowsing Family Filter). It is a local VpnService that sets the
 * DNS servers and routes DNS through itself; it does not send any traffic anywhere else and reads nothing -
 * it only changes which resolver answers name lookups, so adult domains do not resolve and search engines
 * return filtered results. No account, no payment, no data leaves the phone.
 *
 * This is the standard no-root way to enforce safe content device-wide; the parent turns it on from the
 * Network Doctor Agent and Android asks the user to confirm the VPN once.
 */
class SafeDnsVpnService : VpnService() {
    private var iface: ParcelFileDescriptor? = null

    companion object {
        // CleanBrowsing Family Filter - blocks adult/obscene sites and forces safe search. Free, no sign-up.
        const val DNS1 = "185.228.168.168"
        const val DNS2 = "185.228.169.168"
        const val ACTION_STOP = "nd_agent.STOP_SAFE_DNS"
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            iface?.close()
            val b = Builder()
                .setSession("Network Doctor Safe Content")
                .addAddress("10.111.222.1", 24)
                .addDnsServer(DNS1)
                .addDnsServer(DNS2)
                // route only DNS (port 53 traffic goes to the resolvers above); everything else is untouched
                .addRoute(DNS1, 32)
                .addRoute(DNS2, 32)
            iface = b.establish()
        } catch (e: Throwable) {
            stopSelf()
        }
        return START_STICKY
    }

    override fun onDestroy() {
        try { iface?.close() } catch (_: Throwable) {}
        iface = null
        super.onDestroy()
    }
}
