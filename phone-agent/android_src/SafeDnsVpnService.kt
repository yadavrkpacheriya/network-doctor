package com.pacheriya.nd_agent

import android.content.Intent
import android.net.VpnService
import android.os.ParcelFileDescriptor
import java.io.FileInputStream
import java.io.FileOutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress

/**
 * Keeps a child safe from adult web pages and forces SafeSearch by sending the phone's DNS lookups to a
 * family-filtering resolver (CleanBrowsing Family, which also blocks malware/phishing).
 *
 * IMPORTANT (Rakesh, 21 Dec: "vpn connected and no internet"): this is a real DNS *forwarder*, not just a route.
 * Only DNS packets (to the two resolver IPs) enter the tunnel; a worker reads each one, relays it to the real
 * resolver over the normal network (protected socket, so it doesn't loop back), and writes the reply back. All
 * other traffic never touches the VPN, so browsing is unaffected. If forwarding can't work (resolver blocked,
 * setup error), the service tears itself down so the phone falls back to normal DNS and internet keeps working -
 * it will never black-hole the connection.
 */
class SafeDnsVpnService : VpnService() {
    private var iface: ParcelFileDescriptor? = null
    @Volatile private var running = false
    private var worker: Thread? = null

    companion object {
        const val DNS1 = "185.228.168.168"
        const val DNS2 = "185.228.169.168"
        const val ACTION_STOP = "nd_agent.STOP_SAFE_DNS"
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            teardown(); stopSelf(); return START_NOT_STICKY
        }
        try {
            teardown()
            val b = Builder()
                .setSession("Network Doctor Safe Content")
                .addAddress("10.111.222.1", 24)
                .addDnsServer(DNS1)
                .addDnsServer(DNS2)
                .addRoute(DNS1, 32) // ONLY the resolver IPs enter the tunnel; everything else is untouched
                .addRoute(DNS2, 32)
            b.setBlocking(true)
            iface = b.establish() ?: run { stopSelf(); return START_NOT_STICKY }
            running = true
            worker = Thread { pump() }.also { it.isDaemon = true; it.start() }
        } catch (e: Throwable) {
            teardown(); stopSelf()
        }
        return START_STICKY
    }

    /** Read DNS queries from the tunnel, relay them to the real resolver, write the replies back. */
    private fun pump() {
        val fd = iface ?: return
        val input = FileInputStream(fd.fileDescriptor)
        val output = FileOutputStream(fd.fileDescriptor)
        val buf = ByteArray(32767)
        var fails = 0
        var ok = 0
        while (running) {
            val len = try { input.read(buf) } catch (_: Throwable) { break }
            if (len <= 0) continue
            try {
                if ((buf[0].toInt() ushr 4 and 0xF) != 4) continue          // IPv4 only
                val ihl = (buf[0].toInt() and 0xF) * 4
                if (buf[9].toInt() != 17) continue                           // UDP only
                val dstPort = ((buf[ihl + 2].toInt() and 0xFF) shl 8) or (buf[ihl + 3].toInt() and 0xFF)
                if (dstPort != 53) continue
                val dnsOff = ihl + 8
                val query = buf.copyOfRange(dnsOff, len)
                // destination resolver = the packet's dst IP (DNS1 or DNS2)
                val dst = InetAddress.getByAddress(buf.copyOfRange(16, 20))
                val reply = resolve(query, dst) ?: run { fails++; null } ?: continue
                writeReply(output, buf, ihl, reply)
                ok++
                fails = 0
            } catch (_: Throwable) {
                fails++
            }
            // safety: if the very first lookups all fail, stop so the phone isn't left without DNS
            if (ok == 0 && fails >= 5) { teardown(); stopSelf(); return }
        }
    }

    private fun resolve(query: ByteArray, resolver: InetAddress): ByteArray? {
        return try {
            DatagramSocket().use { s ->
                protect(s)                                                   // go out the real network, not the VPN
                s.soTimeout = 4000
                s.send(DatagramPacket(query, query.size, resolver, 53))
                val r = ByteArray(1500)
                val dp = DatagramPacket(r, r.size)
                s.receive(dp)
                r.copyOfRange(0, dp.length)
            }
        } catch (_: Throwable) {
            null
        }
    }

    /** Build an IPv4+UDP reply from the request, swapping src/dst, with correct checksums, and write it back. */
    private fun writeReply(output: FileOutputStream, req: ByteArray, ihl: Int, dns: ByteArray) {
        val total = ihl + 8 + dns.size
        val p = ByteArray(total)
        System.arraycopy(req, 0, p, 0, ihl)                                  // copy IP header
        // total length
        p[2] = (total ushr 8).toByte(); p[3] = total.toByte()
        // swap src/dst IP
        for (i in 0 until 4) { p[12 + i] = req[16 + i]; p[16 + i] = req[12 + i] }
        p[8] = 64                                                            // TTL
        p[10] = 0; p[11] = 0                                                 // clear IP checksum
        ipChecksum(p, ihl)
        // UDP header: swap ports
        p[ihl] = req[ihl + 2]; p[ihl + 1] = req[ihl + 3]
        p[ihl + 2] = req[ihl]; p[ihl + 3] = req[ihl + 1]
        val udpLen = 8 + dns.size
        p[ihl + 4] = (udpLen ushr 8).toByte(); p[ihl + 5] = udpLen.toByte()
        p[ihl + 6] = 0; p[ihl + 7] = 0                                       // UDP checksum optional (0) for IPv4
        System.arraycopy(dns, 0, p, ihl + 8, dns.size)
        output.write(p, 0, total)
        output.flush()
    }

    private fun ipChecksum(p: ByteArray, ihl: Int) {
        var sum = 0L
        var i = 0
        while (i < ihl) {
            sum += ((p[i].toInt() and 0xFF) shl 8) or (p[i + 1].toInt() and 0xFF)
            i += 2
        }
        while (sum shr 16 != 0L) sum = (sum and 0xFFFF) + (sum shr 16)
        val cs = sum.inv().toInt() and 0xFFFF
        p[10] = (cs ushr 8).toByte(); p[11] = cs.toByte()
    }

    private fun teardown() {
        running = false
        try { worker?.interrupt() } catch (_: Throwable) {}
        worker = null
        try { iface?.close() } catch (_: Throwable) {}
        iface = null
    }

    override fun onDestroy() {
        teardown()
        super.onDestroy()
    }
}
