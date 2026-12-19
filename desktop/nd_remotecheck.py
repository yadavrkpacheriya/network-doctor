# -*- coding: utf-8 -*-
"""Why the phone cannot reach this PC from outside the office - checked one step at a time, in order.

Rakesh, 19 Dec: "connection with the mobile app outside of office is still not working". Four separate things
must all be true, and when one is missing the phone just says "cannot connect", which looks the same every
time. So the app checks each one itself and says which step fails, instead of leaving it to guesswork:

  1. Pro is on                 - remote access is a Pro feature.
  2. A user exists             - the server REFUSES every connection from outside when nobody is signed up
                                 (nd_share: remote_enabled AND auth.has_users()). An empty user list is the
                                 single most common cause and nothing on the phone can show it.
  3. Remote access is on       - the switch in Setup > Users & sign-in.
  4. A public address is live  - a tunnel is running and the app knows its current address.
  5. It answers from outside   - the only honest test: ask the PUBLIC address for /api/hello. That request
                                 leaves this PC, goes to Cloudflare and comes back in, so if it answers, a phone
                                 on mobile data can reach it too.

Also flags a QUICK tunnel (*.trycloudflare.com), whose address changes every time it restarts - the reason
remote worked once and then stopped.

Pure logic: the caller hands in what it knows and a `fetch(url)` it can test with. Never raises.
"""

QUICK_HOST = "trycloudflare.com"

OK, FAIL, WARN = "ok", "fail", "warn"


def _row(state, what, detail, fix=""):
    return {"state": state, "what": what, "detail": detail, "fix": fix}


def check(pro=False, users=0, remote_on=False, remote_addr="", tunnel_running=False, fetch=None):
    """Returns (rows, verdict). `fetch(url)` should return the body text (or raise) - the app passes a plain
    HTTPS GET. It is only called when there is an address to test."""
    rows = []
    rows.append(_row(OK if pro else FAIL, "Pro is on",
                     "Remote access from outside the office is a Pro feature."
                     if pro else "Pro is off, so the PC will not accept a connection from outside.",
                     "" if pro else "Setup > Pro / Activate > Sign in with Google."))
    rows.append(_row(OK if users else FAIL, "Someone can sign in",
                     ("%d user(s) can sign in." % users) if users else
                     "There is NO user on this PC. Network Doctor refuses EVERY connection from outside while "
                     "the user list is empty - whatever the tunnel is doing. This is the usual reason the phone "
                     "works on office Wi-Fi and not outside.",
                     "" if users else "Setup > Users & sign-in > Add user, then sign in with it on the phone."))
    rows.append(_row(OK if remote_on else FAIL, "Remote access is switched on",
                     "On." if remote_on else "Off - only the office Wi-Fi can reach this PC.",
                     "" if remote_on else "Setup > Users & sign-in > turn on remote access."))
    addr = (remote_addr or "").strip()
    if not addr:
        rows.append(_row(FAIL, "There is a public address",
                         "No public address is known%s." % (" (the tunnel is running but has not published one "
                                                            "yet)" if tunnel_running else " and no tunnel is "
                                                            "running"),
                         "Setup > Users & sign-in > Start tunnel."))
    else:
        quick = QUICK_HOST in addr
        rows.append(_row(WARN if quick else OK, "There is a public address",
                         addr + ("  - this is a QUICK tunnel: its address changes EVERY time the PC or the "
                                 "tunnel restarts, so the phone's saved address goes stale and outside access "
                                 "stops until the phone is opened on office Wi-Fi again." if quick else ""),
                         "Setup > Users & sign-in > make it permanent with your own domain (a fixed address "
                         "that survives restarts)." if quick else ""))
        if not tunnel_running:
            rows.append(_row(FAIL, "The tunnel is running",
                             "An address is saved but no tunnel is running now, so nothing answers on it.",
                             "Setup > Users & sign-in > Start tunnel."))
        else:
            rows.append(_row(OK, "The tunnel is running", "Running."))
    if addr and fetch:
        url = addr if addr.startswith("http") else "https://" + addr
        try:
            body = fetch(url.rstrip("/") + "/api/hello") or ""
            got = ("Network Doctor" in body) or ("\"app\"" in body) or ("remote_on" in body)
            rows.append(_row(OK if got else FAIL, "It answers from the internet",
                             "The public address answered - a phone on mobile data can reach this PC."
                             if got else "Something answered, but not Network Doctor: %s" % body[:120],
                             "" if got else "Another service may be using that address."))
        except Exception as e:  # noqa: BLE001 - the whole point is to report the failure, not raise it
            rows.append(_row(FAIL, "It answers from the internet",
                             "The public address did not answer (%s)." % str(e)[:120],
                             "Restart the tunnel; if it keeps failing, the cloudflared service on this PC is "
                             "not reaching Cloudflare."))
    bad = [r for r in rows if r["state"] == FAIL]
    if bad:
        verdict = "Outside access cannot work yet: " + bad[0]["what"].lower() + " - " + (bad[0]["fix"] or
                                                                                         bad[0]["detail"])
    elif any(r["state"] == WARN for r in rows):
        verdict = ("Outside access works now, but the address is a quick tunnel that changes on every restart. "
                   "Make it permanent, or open the phone on office Wi-Fi after each restart so it picks up the "
                   "new address by itself.")
    else:
        verdict = ("Everything needed for outside access is in place. If the phone still cannot connect, sign "
                   "out and in again on the phone so it takes the current address.")
    return rows, verdict
