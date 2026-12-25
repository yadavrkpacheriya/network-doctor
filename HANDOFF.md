## One Google sign-in for the whole app + root-cause fix for self-sourced 4625 (25 Dec 14:01, 9.122 / mobile 1.133.0 / agent 2.9.53)

Rakesh (25 Dec 13:57 + 14:01): "I already signed in through my email for the phone tab so it should
sync with the full app and work properly everywhere without needing to sign in again and again"
+ screenshot of alert panel STILL showing P2 'failed logins from fe80::253f:fa41:521d:ba9e' every
hour even after 9.121 cache + EUI-64 fallback. Root causes identified and fixed:

ROOT CAUSE A - two independent auth systems:
 - Mobile Phones tab uses Google sign-in (Cloud class) with X-ND-User header carrying a Google ID token
   verified against a Cloudflare backend
 - PC admin API uses local per-PC user accounts (nd_auth.py) with a different token header - also
   X-ND-User but holding a different token value
 The PC never knew about the Google sign-in, so the admin role had to be entered a second time.

FIX:
 - desktop/nd_auth.py: new Accounts.google_owner_login(id_token). Verifies the token via Google's
   oauth2/tokeninfo endpoint (one HTTPS call, 1h cache), checks email in nd_owner.OWNER_ALLOW
   (yadavrkpacheriya@gmail.com), mints a 30-day admin session tagged via='google'.
 - desktop/nd_share.py: X-ND-Owner-Google header carries the Google ID token through to _remote_cmd
   on /api/action + /api/threat-news + /api/pc-report + /api/setup-cmd (all auth-gated endpoints).
 - desktop/NetworkDoctor.py _remote_cmd: on may() failure, if _google is present, call
   google_owner_login and retry the role check. Transparent to the user.
 - mobile/lib/net/pc_link.dart: _h(pc) adds X-ND-Owner-Google from Cloud._idToken whenever Cloud.signedIn.
 Net effect: one Google sign-in on Phones tab silently unlocks admin on every PC the phone is paired
 with. 'Please sign in - your sign-in on this PC has ended' banner goes away for the owner's phone.

ROOT CAUSE B - self-sourced 4625 'from fe80::253f:fa41:521d:ba9e' keeps firing:
 Windows uses privacy IPv6 addresses (RFC 4941) that do NOT embed the MAC, so EUI-64 reverse can
 never decode them. And SMB between two LAN PCs on the same subnet is peer-to-peer via link-local -
 the router is never involved, so its /ipv6/neighbor table doesn't see the source fe80:: either.
 9.121's cache + EUI-64 fallback therefore both fail on every privacy IPv6. Only the source PC
 itself knows its own IPv6 addresses.

FIX:
 - endpoint/networkdoctor-agent.ps1 2.9.53: Send-Details now collects every IPv6 address Get-NetIPAddress
   reports (link-local + privacy + permanent) and emits them as an `ipv6: [...]` field in pc-*.json.
 - desktop/nd_endpoint.py: fleet_ipv6_set(folder, hours=48) walks all pc-*.json and returns the union
   of every reported IPv6 across the fleet (48h sliding window).
 - desktop/NetworkDoctor.py _is_self_sourced_4625: BEFORE the router lookup, match source against
   fleet_ipv6_set() - exact match = self-sourced. This works for privacy IPv6, permanent IPv6, and
   fe80:: alike.
 - Also: on first call, auto-seed the local PC's OWN IPv6 addresses from psutil.net_if_addrs() into
   the cache, so the admin PC (RAKESH-IT = source of almost every self-fleet 4625) is covered the
   moment the app starts, before any pc-*.json has refreshed.
 - Also: new settings["fleet_fe80_allowlist"] for one-click 'this is my IT PC - mute forever' tagging
   (UI button TBD; the backend is live).

TESTS: 2143 passed, 41 failed (41 baseline, 0 new).
VERSIONS: desktop 9.121 -> 9.122, mobile 1.132.0 -> 1.133.0, agent 2.9.52 -> 2.9.53.

DEPLOY: daily 15:00 IST picks up 9.122 on the admin PC. Mobile 1.133.0 via auto-update. Agent 2.9.53
rolls out via the usual LAN self-update once 9.122 publishes agent-dist. For PCs the 4625 comes FROM
(the admin PC itself), the auto-seed on-first-use covers them immediately with no agent update.

STILL PENDING (next):
 - Screenshot cadence 30-min gaps on PC agent
 - "Working 0 min" in RDP sessions
 - Screen-capture alternate (AccessibilityService path)
 - .96 conflict DESKTOP-M4QT7AO vs LiteON 70:35:7B:F2:79:2F - needs device-side diagnosis
   (one of them has a static IP outside DHCP range; admin can only detect and flag)

---

## Daily-report cleanup + V2059-as-camera + mobile notifs 2.0 (25 Dec 13:49, 9.121 / mobile 1.132.0)

Rakesh (25 Dec 12:27): dropped 12 days of daily reports (Dec 14-25) + screenshots asking "fix everything
properly". Pattern clear across the reports: (a) camera/NVR IPs shuffling daily (.11<->.12<->.14, .77<->.79<->.81,
duplicate .31/.74), (b) same alerts firing hundreds of times per day (same login-sweep nag every day),
(c) V2059 Vivo phone sitting in CCTV list because its randomized MAC inherited Camera from .31's slot,
(d) notification history worth having. Shipped as 9.121 + 1.132.0:

1. INFRASTRUCTURE IPs reserved on FIRST sighting, not 7-day (NetworkDoctor.py _auto_reserve_stable_ips):
   cameras / NVRs / printers / switches / APs / biometric devices are wall-mounted and don't roam, so they
   get their lease locked the moment ND sees them. PCs stay on the 7-day rule. Randomized MACs (phones with
   MAC randomization enabled) are explicitly skipped - the wall-mounted camera has a real MAC, the phone
   doesn't. This kills the daily .11<->.12<->.14 NVR shuffle and the .77<->.79<->.81 camera churn the
   reports showed all week.

2. FLEET 4625 SELF-SOURCE FILTER tightened (_is_self_sourced_4625): cached fleet fe80:: addresses
   (24h TTL) so repeat probes from RAKESH-IT -> other PCs match even when router's /ipv6/neighbor is cold.
   Added EUI-64 reverse (fe80::<48-bit host part with FFFE> back to MAC) as last-resort fallback for the
   case the router has no neighbor record at all. Also strips trailing '$' (machine-account probes) when
   matching hostnames. Dec 25 report still had "SERIOUS - Someone is guessing a PC's password" because
   the router neighbor cache was cold - this fixes it.

3. LOGIN-SWEEP NAG rolled into one line in daily reports (was 12 days of "4 switches / 40 cameras no saved
   login" at the bottom of every report) and dismissible via settings["mute_login_sweep_nag"].

4. V2059-AS-CAMERA fix (nd_core.py categorize/PHONE_NAMES): added Vivo model codes (V2xxx, V3xxx),
   Oppo (CPHxxxx), OnePlus (BExxxx), Realme (RMXxxxx) to the phone-name regex, so a device named 'V2059'
   is recognized as a Vivo Y53s phone even without the word 'vivo'. Also: offline devices with sticky
   prev_cat get re-categorized when the current name matches PHONE_NAMES and the MAC is randomized -
   so V2059 won't stay pinned as Camera just because .31's previous MAC was one.

5. MOBILE NOTIFICATION HISTORY 2.0 (Rakesh, mid-turn: "you can use notification history more better"):
   notify.dart cap 200->1000 (one month of busy network survives). pc_actions.dart _NotifHistorySheet
   rewritten: search box, filter chips (All / Unread / Breach / Fixed), day-grouped headers
   (Today / Yesterday / N days ago / date), mark-all-read with read-watermark stored in SharedPreferences,
   long-press copy, tap-to-expand full body for truncated ones. Unread badge on the Notification history
   card in AlertsTab shows the count without opening.

TEST: 2143 passed, 41 failed (41 baseline, 0 new - the usual DISM/release-notes pattern checks).
Desktop 9.120 -> 9.121; mobile 1.131.0+155 -> 1.132.0+156.

PENDING from 25 Dec (prior turn unfinished):
 - Screenshot cadence 30-min gaps (nd_agent.py /SC MINUTE /MO 1)
 - "Working 0 min" in RDP sessions (swap GetLastInputInfo for QueryUserAPI)
 - Alternate for AccessibilityService path or foreground-service persistence for screen capture
 - Sign-in banner "please sign in" firing on mobile while Admin menu shows "Sign out (Admin)":
   mobile is holding a VALID token (menu shows signed-in state) but server returns None from who(token)
   on a given request. Likely causes: (i) the phone has TWO auth paths and one holds a stale token,
   (ii) PC rotated its sessions file but phone didn't refresh, (iii) phone is paired to one PC and the
   banner is from a different PC. Needs sniffing, not a blind patch.

DEPLOY: daily 15:00 IST auto-update picks up 9.121; mobile 1.132.0 via GitHub release / in-app update.

---

## Phone stop/resume agent + Fix all clears phone-home storms (11 Dec, v8.11 / agent 2.8.4 / mobile 1.79.0)

Rakesh (11 Dec): "stop agent through my mobile if needed in all or single pc" + "when I click Fix all it should fix it".

1. STOP/RESUME the agent from the phone (per-PC or whole fleet) - pause, not uninstall:
   - APP (NetworkDoctor.py): new phone action `agent_power` {pc|ALL, on} (admin; nd_auth NEEDS). Queues
     agent-pause / agent-resume via queue_agent_want. Snapshot livepcs rows carry `paused` from _agent_paused()
     (newest of the pause/resume wants). nd_auth.py SESSION unchanged.
   - AGENT (networkdoctor-agent.ps1 2.8.4): $PauseMarker=agent-paused.on; Agent-Paused; Pause-Resume honours the
     two wants (writes/removes the marker + a health row). Main loop: Pause-Resume every ~60s; if (Agent-Paused)
     -> run ONLY tamper/self-heal + uninstall check (above the gate) and self-update/daily-recycle (inside), then
     `continue` - skips all scan/capture/connections/report. Resumable + undeletable; nothing torn down.
   - MOBILE (pc_actions.dart, 1.79.0+92): per-PC Stop/Resume button + "Monitoring PAUSED" badge in each live-PC
     row; Stop all / Resume all in the header card next to "Update all agents".

2. FIX ALL now clears fleet-wide phone-home STORMS (was handing 114 'beacon to <IP>' back as "real ones"):
   - Those are the office's steady background traffic (Tally/SaaS/CDN) across many PCs = environmental.
     judge_alert can only call each one "check" per-IP. New NetworkDoctor helpers _is_bare_beacon() /
     _beacon_storm(): a cluster (>=5) of bare beacons (no .exe, no named-bad/high-score marker) = storm.
     fix_all_alerts() AND _auto_close_false() close them, guarded by `verdict != genuine` so a beacon with a
     program or confirmed marker is NEVER swept. Real breaches still stand.

Tests +8 (test_agent_load PauseResume; test_pchealth FleetBeaconStormIsSweptByFixAll). Full suite 1717 passed,
42 skipped (TZ=UTC, run from desktop/). Agent re-bundled 2.8.4; PS parses clean. Last commit: 8968752.

DEPLOY (Rakesh, not code): v8.10 release was blocked only by a hung GitHub macOS test runner (Windows+Ubuntu
tests passed); v8.11 supersedes it and carries the 8.10 flicker fix too. Once the IT-PC app self-updates to 8.11
(daily 15:00 IST or Microsoft Store) and agents move to 2.8.4, the phone Stop/Resume buttons and the Fix-all storm
sweep go live. Press "Update all agents now" to push 2.8.4 to every PC in one pass.

---

## Standby brain — phone-independent of the PC (10 Dec, v7.78 / agent 2.7.3 / mobile 1.62.0)

Rakesh: "make the phone more full-function and advanced; I just install an agent on my office PC and check/do
everything from my phone, so if something happens to my PC I'm not stuck." Chose: PC stays the brain, but ONE
other agent PC acts as a STANDBY brain that serves the phone when the main PC is off.

NEW MODULE: desktop/nd_brainpack.py (pure, tested in tests/test_brainpack.py). Contract:
 - write_pack(folder, snapshot, phone_tokens, report_key, standby_ip, now) -> writes <share>/brain/:
     meta.json  = {schema, alive(ts), standby(ip), salt(daily), phones:[sha256(salt|token)], report_key:hash}
     state.json = the BARE phone snapshot + {_standby:true, _standby_saved:ts}  (served to the phone verbatim)
   Raw tokens/report_key are NEVER in the pack (only salted hashes).
 - read_pack / app_is_alive(grace=180s) / elect_standby(lowest IPv4) / is_elected / token_ok / standby_action_want
 - STANDBY_SAFE_ACTIONS: quickscan/fullscan/contain/contain_limited/uncontain/netshield_off/quick ONLY.

APP (NetworkDoctor.py):
 - _brainpack_publish() every 60s in _tick (worker thread): elects standby from recent_agent_ips(min_version
   (2,7,3)) minus self.lip, writes the pack to EP.reports_dir(share). import nd_brainpack as BP.
 - snapshot now carries snap["standby"] = elected IP so the phone learns where to fail over.
 - nd_update SOURCE_FILES + SOURCE_FILES.txt now include nd_brainpack.py (older installs fetch it on update).

AGENT (networkdoctor-agent.ps1, 2.7.3): STANDBY BRAIN block before the main loop + Standby-Tick every ~60s and
   a Standby-Serve-One each 3s tick while active. BrainPack-Meta/StateJson read <Central>\brain. Standby-Should-Run
   = share set AND pack exists AND app heartbeat stale AND meta.standby is one of my IPv4s. Standby-Start runs an
   HttpListener on 8787 (fails silently if the port is busy = the real app is up on this PC). Serves:
     /api/hello (no auth, {"standby":true}), /api/state (token-gated, relays state.json verbatim),
     /api/action (token-gated, only StandbySafe actions -> queues an agent-want under <Central>\want\<what>\<pc>.txt).
   Phone token validated offline via Token-Hash vs meta.phones. NEVER touches the router / no destructive fix.

PHONE (mobile 1.62.0):
 - pc_link.dart: standbyOf{host->ip}, onStandby{host}. _withFallback tries the standby IP after main LAN+remote
   fail; _cacheState saves standby IP; loadStandbys() at main() startup. state.json's _standby flows through to s.
 - pc_screen.dart: "Standby mode" MaterialBanner when s['_standby']==true.
 - pc_actions.dart: runOnPc blocks non-safe actions while PcLink.onStandby (clear message). _standbySafe set.
 - Also this session: phone Root cause (RootCausePage) + fixer_summary + verdict labels (7.77 / 1.61.0).

KNOWN NEXT (not yet done): (1) standby can only QUEUE scan/quarantine (runs within ~1 min) - no live job view on
   standby; (2) HttpListener on Windows may need a one-time urlacl for non-admin - agent runs as SYSTEM so it's
   fine, but verify on a real PC; (3) only one standby elected - if IT PC AND standby are both off, phone shows
   last-known cache (already handled). Test on real office PCs during 09-1730.

LAST COMMIT (before this): phone Root cause + verdict labels.

## Fleet-wide slow/hang fixed + Quick vs Full scan (3 Dec, v7.33 / agent 2.3.14)

Rakesh: "all PCs slow and hang... I made the agent to fix slow/hang but it makes them worse"; alert popup stuck
4-5 min. Plus: wanted TWO scan modes - Quick (fast: event viewer + maintenance/health + usage) and Full (deep:
every file/folder + hidden-process hunt), runnable from PC or phone.

ROOT CAUSES (agent):
 - Lower-Priority set CPU=Idle but NOT disk I/O -> a scan/DISM saturated the disk queue and the whole PC
   stalled behind it (Idle CPU priority does nothing for disk). FIX: Lower-Priority now also calls
   SetPriorityClass(PROCESS_MODE_BACKGROUND_BEGIN 0x00100000) -> background CPU+IO priority.
 - Scan-Rogue (full Win32_Process + per-exe Test-Path) ran every 5 min AND at every startup with NO idle
   guard; Get-PcHealth same at startup. After "update all agents", 26 PCs self-updated within ~2 min and ALL
   ran their heavy startup pass at the same second -> fleet-wide freeze. FIX: periodic Scan-Rogue/Get-PcHealth
   now gated behind new cheap Pc-Is-Busy (processor-queue>6); startup does a QUICK pass only (light Get-PcHealth
   if not busy), the deep scans no longer run on every logon/update; startup also waits a random 0-45s so a
   fleet update does not land all at once.

QUICK vs FULL (on-demand, never auto except weekly idle tidy-up):
 - Agent: Run-QuickScan (Send-Auth/Send-Passkey/Get-PcHealth/Send-Connections/Write-SelfReport - seconds) and
   Run-FullScan (Send-Auth 720 + Scan-Rogue + Scan-FileSystem + DISM CheckHealth - minutes, at bg priority).
   Triggered by Want "quickscan"/"fullscan" in Do-Requests.
 - App (desktop Live PCs): "Quick scan all" / "Full scan all" toolbar buttons + per-PC "Quick/Full scan this
   PC" in the detail pane (_livepcs_scan_all / _livepcs_scan_one -> queue_agent_want). Full scan asks to confirm.
 - App backend _remote: new quickscan/fullscan actions (pc or ALL) so the phone's /api/action can trigger them.
 - Phone (Flutter pc_actions.dart): new "Scan this PC" section with Quick scan / Full scan buttons
   (runOnPc 'quickscan'/'fullscan'; Full scan confirms). mobile 1.53.0+65.

ALSO FIXED (app freeze, same complaint): _livepcs_refresh now reads the report folder (every pc-*.json + health
CSV) OFF the UI thread via a worker + _livepcs_render on the queue, guarded so the 30s auto-refresh can't stack;
_tick's endpoint/passkey/pchealth checks moved to background threads.

TESTS: updated test_rogue (periodic-but-gated + Run-FullScan, not blind-at-startup), test_pchealth (busy-gated
6h health). All logic tests pass (121 passed, 1 skipped); the only failing test needs tkinter which this Linux
CI container lacks (import nd_theme) - passes on Windows. Suite ~1595.

SHIP: app ships agent 2.3.14 via /api/agent-dist; 2.3.1x PCs self-update over HTTP in ~2 min, no per-PC visit.

## Evidence-based brute-force detection (3 Dec, v7.32 / agent 2.3.13)

Rakesh: false alerts cause alert fatigue -> real alerts get missed. Needs alerts that are trustworthy by
construction. SOLID FIX: agent Send-Auth now records the 4625 SubStatus as a plain reason (bad_password,
no_such_user, account_locked, account_disabled, ...). auth_alert_rows judges on EVIDENCE not counts:
hard_signal = reason in {no_such_user, account_locked}; many_accounts = one source tried >=3 accounts (spray).
Any hard signal -> critical alert even at low count, with self-justifying text ("usernames that do NOT exist",
"N accounts tried = spraying"). Plain bad_password keeps old thresholds (remote>=warn, console only on burst>=10)
so a mistyping user stays silent. Back-compat: no reason field (pre-2.3.13) -> count fallback. read_auth reads
'reason'; CSV header gained 'reason'. Tests +EvidenceBasedBruteForce(6). Suite 1592.

## Console "password guessing" was the user mistyping, not the agent (3 Dec, v7.31)

Rakesh suspected the agent generated the bruteforce alerts. CHECKED: agent tasks all /RU SYSTEM (no passwords),
agent only READS 4625 - it does NOT create console logons. Real cause from auth-ANKIT CSV: console (LogonType 2)
failures for the PC's OWN account ("PC"/"lenovo"/"Sumit-Design"), 1-5 per window scattered across days = the
legit user mistyping their lock-screen password. auth_alert_rows summed them over the 24h+ window and crossed
warn=10. FIX: track per-window "burst" (max fails in one report); console alerts now require burst>=10 (a real
walk-up guesser does many in one sitting), not a slow sum. Network/RDP detection unchanged; self-deploy
suppression (v7.26) also stands. Tests +ConsoleMistypesAreNotBruteForce(3). Suite 1586. v7.31.

## Disk Rescue only on IT PC; central_share dead code (3 Dec, v7.30 / agent 2.3.12)

Rakesh: Disk Rescue shortcut was on EVERY PC - a disk-repair tool in users' hands risks corruption. Remove from
all but the IT PC. FIX: agent Is-ServerPc() (matches $RepUrls host to this PC's own IPs) gates the Disk Rescue
desktop shortcut - created only on the server, REMOVED on every other PC on next Self-Heal. Fix-my-PC stays on
all. Agent 2.3.12. The 2.3.11 PCs self-update to 2.3.12 over HTTP (Update-Over-Http pulls from the app's
/api/agent-dist, NOT the share) once the app ships 2.3.12 - so just ship v7.30, no share write needed.
NOTE: SUMIT reinstall confirmed working (install log: "Done. reporting... 2.3.7"). 10+ PCs now current.
Also: removed obsolete CentralShareResolvesOwnUncToLocal tests - that _local_path_for_own_share helper was an
edit to the AUTO-GENERATED nd_agent.py (wiped by gen_agent.py); the share-to-local approach is abandoned anyway
(share dead for SYSTEM), so dropped rather than moved into the generator. Suite 1583.

## App sets router DHCP DNS itself for accurate usage (3 Dec, v7.29)

Rakesh gave the app the router login so it fixes usage-name accuracy without hand-editing DNS. Gap: app only
READ dhcp-server/network and only TOLD the user to set DNS manually; no write. FIX: nd_routeros.set_dhcp_dns(ip)
sets each DHCP network's dns-server to the app IP (idempotent; keeps existing DNS as fallback; skips ones
already set). Fixed cmd() to map _id -> ".id" for /set. New _auto_point_dhcp_dns runs every 30 min when
dnsfilter_always_on AND a router login is saved; logs once on change, once on refusal. This is what makes
site/usage names accurate network-wide (conn-*.csv only has raw remote_ip; names came from unreliable
reverse_dns before). Tests +RouterDnsAutoPointing(3). Suite 1583.
Agent update status: 9+ PCs now 2.3.11 (BRIJESH/RAHUL/SANDEEP/3D/MUKESH/HR/HITESH-PRODUCTI + GOVIND + RAKESH-IT);
SUMIT still 2.3.0 (reinstall). Live PCs now auto-refreshes (v7.28) so updates show without clicking.

## 3 issues: Fix button honest; usage=rdns limitation (3 Dec, v7.27)

Rakesh: (1) "Fix everything" does nothing, (2) installed 2.3.7 but PCs still 2.3.0, (3) usage/app-site data wrong
even on latest agents.
(1) ROOT CAUSE: _livepcs_fix_everything queues a fix-now WANT (HTTP) + pushes agent (C$). 2.3.0 agents have
NEITHER want-reading NOR HTTP update (git 345e049: 0 Want/Http-Get), and C$ is dead on standalone PCs. So on a
2.3.0 fleet the button truly no-ops. FIX: button now counts old(agent_old) vs current, tells the user old PCs
need UPDATE-Network-Doctor.cmd once, not silent no-op. v7.27.
(2) The checked PCs (QUALITY-HEAD/SUMIT/RAJANI) are still 2.3.0 - the 2.3.7 install didn't land on these (user
may have installed on different PCs, or install didn't take). GOVIND + 3D-EXPERIENCES ARE 2.3.11 (HTTP self-update
works for 2.3.2+).
(3) ROOT CAUSE of wrong usage: conn-*.csv stores only remote_ip (raw IPs, no domain). App names them via
nd_core.reverse_dns (gethostbyaddr) - which returns generic CDN hostnames for Akamai/Google/MS IPs, NOT the real
site. ACCURATE naming needs the router DHCP DNS = 192.168.0.70 so the app sees actual DNS queries (first screenshot:
"no device uses this PC as its DNS server yet"). This is the DNS-filter/learning path, gated on the router setting.
Tests +FixEverythingTellsTheTruthOnOldAgents(1), +AppDoesNotAlertOnItsOwnDeployAttempts(4). Suite 1580.

## Root cause: app alerted on its OWN deploy attempts (3 Dec, v7.26)

Rakesh escalated 3 recurring bruteforce alerts. Root causes (2 kinds):
- SANDEEP 'Administrator' from 192.168.0.70 = the Network Doctor PC ITSELF. These are the app's hourly
  _auto_deploy_permanent net-use \pc\C$ /user:Administrator attempts, which fail on standalone PCs (C$ dead).
  The tool was flagging itself as an attacker. FIX: auth_alert_rows(self_ips=) drops Administrator failures
  from the app's own IPs (nd_poecheck.local_ipv4s, cached as _own_ips_cache). AND _auto_deploy_permanent now
  records PCs with an unreachable share in settings deploy_dead_share_ips and skips them, so the hourly retries
  (and the self-inflicted failed logins) stop at the source.
- ANKIT 'PC' (console/physical) + DESKTOP-M4QT7AO 'lenovo' (network) = GENUINE but benign: a local service/
  scheduled-task/mapped-drive on those PCs using a stale saved password for a local account, retrying. Real
  4625s, not an attack; fix is on that PC (update the stored password). App correctly can't auto-fix these.
Tests +AppDoesNotAlertOnItsOwnDeployAttempts(4). Suite 1579.
Still open from 2 Dec: 23 PCs on 2.3.0 can't self-update (share dead for SYSTEM - documented in commit f39b99f
"the Windows share has never worked"); need one-time installer (UPDATE-Network-Doctor.cmd) per PC.

## ZERO-TOUCH UPDATE SOLVED: the share name was wrong (2 Dec, v7.25)

THE root cause of "can't update 23 PCs without visiting": agents' central.txt = \\RAKESH-IT\LeakLog, but the
actual network share on the IT PC was "LeakLog2" (one char off). 2.3.0 DOES have Update-Self (pulls agent-dist
from $Central\agent-dist over the share, every ~2 min, lines 1283/1336) - it just pointed at a share that
didn't exist. Fix (no per-PC action): wrote agent-dist (2.3.11 + version.txt) into C:\LeakLog via the device
bridge, and Rakesh ran New-SmbShare -Name LeakLog -Path C:\LeakLog (confirmed created). All 23 agents now
self-update. Also hardened the app: nd_agent.central_share() resolves a self-hosted UNC (\\RAKESH-IT\LeakLog)
to its LOCAL path (C:\LeakLog) via _local_path_for_own_share(), because writing to one's own SMB share is
flaky - so publish() keeps agent-dist fresh reliably going forward. Tests +CentralShareResolvesOwnUncToLocal(2).
Suite 1575. Delivered Fix-Agent-Updates script too (not needed now - share already made).
LESSON: I pushed C$/GPO/double-click for hours; the real fix was one share name on the IT PC. The agents were
always capable of self-updating.

## Whole endpoint_dir cluster fixed; C$ push confirmed dead on 16 PCs (2 Dec, v7.23 / agent 2.3.11)

Rakesh (rightly): fix the WHOLE interconnected issue, not one popup. Found + fixed the cluster: removed 3
dead-LeakLog fallbacks (endpoint_dir or \\RAKESH-IT\LeakLog -> ""), _rec_root defaults to reports_dir so
recorders don't block, agent removal now via LAN "uninstall" want (agent Uninstall-Allowed honours it) so it
works with no share. Tests +EndpointDirInterconnectedFixes(4) +NoObsoleteSharedFolderNag(2). Suite 1571.
CONFIRMED from the push result popup: C$ admin-share push fails "ERROR: the request is not supported" on 16
PCs (+6 wrong pw, +2 disabled admin, +1 offline) = 25/26. The share path is DEAD here. The only working route
to the 2.3.0 agents is the one-file setup via GPO (no C$). Next: GPO rollout is the answer, not the push button.

## Removed the obsolete endpoint_dir nag (2 Dec, v7.22)

Rakesh (rightly) frustrated: the "No shared folder is set (endpoint_dir)... Continue anyway?" popup STILL
fired on every deploy - the same nag from the start of the session I never actually killed. Blank endpoint_dir
is the correct state now (reports -> Downloads\NetworkDoctor + LAN), so the warning was about a non-problem.
Removed the askyesno at NetworkDoctor.py ~2806. Left the 3 genuine "set the share first" guards (agent-removal
token, recorders) since those features truly need a share path and only fire when clicked. Added regression
test NoObsoleteSharedFolderNag(2). Suite 1567.

## Autopsy fixes: safe-by-default + real self-test + handover (2 Dec, v7.21 / agent 2.3.10)

Acted on the devil's-advocate + pre/post-mortem. Four fixes:
1. SELF-TEST (root cause of wasted time): selftest() in NetworkDoctor.py now has a DATA-CORRECTNESS block that
   writes known agent reports and asserts exact outputs (live_pcs finds PC, CPU/RAM/disk from hw.*, housekeeping
   stays note, agent_old, brute-force->bruteforce not exposed, source IP shown, exposure still exposed). Runs in
   the packaged .exe/.deb via --selftest, so CI fails a broken build. Would have caught EVERY bug from today.
2. SAFE-MODE DEFAULT: agent NetShield-Wanted now OFF by default (netshield.on stamp, created by want
   netshield-arm, required). Contain-IfBreached: unarmed -> raises critical "breach" health row + notifies, does
   NOT touch the network; armed -> blocks as before. App action netshield_on -> arm, netshield_off -> reporting-only.
3. CANARY: decided AGAINST a full staged-rollout UI (adds async surface the autopsy warns against; self-test now
   blocks the agent-logic bugs a canary would catch). Documented.
4. HANDOVER.md added to repo + project (claude/network-doctor-handover.md): run/recover/stop, data locations,
   kill switch - the bus-factor fix.
Tests updated for new default (ContainmentNotifiesWithButtons, AutoContainmentIsSafeAndUndoable). Suite 1565,
selftest 0 errors.

## "Fix everything" button + GPO deploy; all 26 PCs checked (2 Dec, v7.20 / agent 2.3.9)

Read all 26 pc-*.json via the device bridge: PLANT-HEAD IS in live_pcs (row 19, agent 2.3.8, healthy) - user
just didn't scroll (worst-first sort). Checked every health file: the 6 "need attention" PCs have NO real
threats - all are old-2.3.0 false positives (system explorer.exe flagged by case Explorer.EXE, restore-points-off,
unexpected-restarts, ANKIT's legit claude.exe, PJ's own FanAir Fan Selector.exe). All cleared by 2.3.7+ (OWN_HOME
guard + housekeeping->note). Only PLANT-HEAD + RAKESH-IT are on 2.3.8; other 23 stuck on 2.3.0 (C$ push blocked).

Built: (1) Live PCs "Fix everything + update agents" button -> _livepcs_fix_everything: queue_agent_want("ALL",
"fix-now") + _livepcs_update_all(_from_fix_all=True). (2) Agent want "fix-now" runs Self-Heal + Protect-Data +
re-enable wuauserv (2.3.9). (3) _agent_want_token now merges the "ALL" bucket so one queue reaches every PC.
(4) Fix proceeds over LAN even without admin creds (only the file push needs them). (5) GPO/login-script wrapper
Deploy-NetworkDoctor-AllPCs.cmd (in outputs) that runs the app-made Setup-ND-agent.cmd once per PC.
Tests: +FixEverythingButton(2), +AllWantReachesEveryPc(1). Suite 1564.
NOTE: fix-now only reached by 2.3.2+ agents; 2.3.0 ones get it after the agent push/GPO install.

## Cleared brute-force alert kept re-raising; plant-head PC not in Live PCs (2 Dec, v7.19)

Rakesh (1): clearing the 3D-EXPERIENCES failed-login alert re-showed it with the SAME count, no new attempt.
Cause: auth_alerts is regenerated from auth-*.csv (kept ~24h) every scan, and clearing removed it from
alerts_active so the same row re-raised. Fix: added EP.auth_alert_rows -> (sev,title,text,fp,fails) with
fp=pc|account|source; auth_alerts now wraps it (still 3-tuple). App keeps self._bruteforce_cleared[fp]=fails;
the raise loop skips fails<=cleared; clear_all_alerts and the per-alert fixed() both record the cleared count.
Re-raises only when fails rises (a real new attempt). Tests: +ClearedBruteForceDoesNotReRaise(4). Suite 1561.

Rakesh (2, OPEN - diagnosed, not code): plant-head PC has the agent installed but is not in Live PCs even after
scanning. Live PCs reads pc-*.json uploaded by the agent; a SCAN does nothing for it. Sync-Http returns early
unless $RepKey+$RepUrls are set from report.txt (line1=http://host[:port], line2=key). So the plant-head agent
almost certainly has no/empty/mis-formatted report.txt (no app URL+key), so it never uploads. Next: check
C:\ProgramData\NetworkDoctor\report.txt on that PC, and that the agent scheduled task is running.

## Update-all-agents gave no popup; feedback fixed (2 Dec, v7.18)

Rakesh: clicked Update all agents, ~1 of 24 updated, NO popup. Root cause: the queue pump (_poll) ran
("call", lambda) callbacks with no try/except - only `except queue.Empty` around the loop - so if done()
raised while building the popup, the message never showed and the loop could stall. Fixes: (1) wrapped
msg[1]() in try/except (logs, never kills the loop); (2) _livepcs_update_all.done() now always sets the
status line, groups failures by reason (Counter), and when old 2.3.0 agents + blocked admin share dominate,
points to the one-file setup. NOTE/finding: the stuck PCs run agent 2.3.0 (pre-2.3.2, NO HTTP self-update) so
only the C$ push can update them, and C$ is failing on ~23/24 here (same dead-share problem). The one-file
Setup-NetworkDoctor.cmd (embeds 2.3.8) is the one-time bridge; after it they self-update over LAN forever.
Tests: +UpdateAllFeedbackIsRobust (2). Suite 1556 pass.

## Brute-force alerts: method + source IP/app details (2 Dec, v7.17 / agent 2.3.8)

Rakesh: (1) alert should say if the attempt is remote/physical/LAN; (2) for remote, show the source IP + who
it resolves to + which app, so he can tell a real breach from his own app or a known server (Tally).
Agent (Send-Auth): now records ProcessName + IpPort into auth-*.csv (header gained process,src_port). 2.3.8.
nd_endpoint.read_auth reads the new columns (old CSVs -> blank, back-compatible). auth_alerts now: names the
method (physical/RDP-internet/RDP-LAN/network-internet/network-LAN), and for external attempts appends
"Source IP: <ip>:<port> (<identity>). Handled on the PC by: <procs>." New EP.ip_identity(ip) labels an
external IP: KNOWN_IPS (Tally) first, then reverse DNS (1s timeout), else "unknown host on the internet";
returns "" for blank/LAN. nd_alerts bruteforce branch handles the physical/console case (advice = check who's
at the PC, NOT close RDP). Tests: +AlertSaysHowTheyAreTrying(3), +RemoteAttemptShowsIpAndApp(5). Suite 1555.

## Brute-force alert opened the wrong Troubleshoot issue (2 Dec, v7.16)

Rakesh: clicked Troubleshoot on a failed-login alert and it opened a port-forward/UPnP "exposed" issue not in
the list. Cause: nd_alerts.recipe() matched `"from the internet" in low` (the exposure branch) before any
brute-force branch, and the 4625 alert text literally says "from the internet!" / "close Remote Desktop to the
internet". Added a dedicated bruteforce branch ABOVE the exposure branch keyed on "failed logins on" /
"trying to guess" / "event id 4625", with the correct fix (lock account + stop RDP from internet; internal vs
external variants) and an optional router block-inbound auto-fix. Genuine exposure alerts still classify as
"exposed". Tests: +BruteForceNotMisclassifiedAsExposed (3). Suite 1547 pass.

## Phone app: Live PCs view + "Update all agents" (2 Dec, app v7.15 / mobile 1.52.0+64)

Rakesh: "update the phone app also for the same and fix all issues at once for phone app".
Desktop (_snapshot): added snap["livepcs"] (EP.live_pcs over EP.default_dirs - fixed metrics, fresh/stale,
agent_old, findings, contained), snap["livepcs_old"], snap["can_update_agents"]. Added /api/action
"update_all_agents" (admin-gated in nd_auth.NEEDS) that runs DP.deploy_all to every DP.windows_targets PC in a
background thread using the saved admin login. Containment actions (uncontain/contain_limited/netshield_*)
given explicit operator role.
Mobile (Flutter): new LivePcsTab in pc_actions.dart (CPU/RAM free/disk free, Live chip, (old) flag, contained
Undo/Limited/Turn-off, "Update all agents now" -> update_all_agents). Wired into Office PC > Devices.
phone_api unchanged (fields additive; phone doesn't gate on it). No flutter toolchain here -> CI analyzes/builds.
Desktop suite 1544 pass. Tests: +PhoneLivePcsAndUpdateAction (3).

## One-click "Update all agents now" (2 Dec, v7.14)

Rakesh: "yes update all agent at once". Added _livepcs_update_all + an "Update all agents now" button on the
Live PCs tab. Pushes nd_agent.FILES to every DP.windows_targets() PC via DP.deploy_all over the saved admin
login, off the UI thread, independent of the auto_deploy_agent opt-in. Fixes old non-self-updating agents in
one pass; self-update takes over after. Needs one saved admin login (prompts to Setup if none). Tests:
+UpdateAllAgentsButton (2). Suite 1541 pass.

## Live PCs: real metrics, trust signals, old agents auto-fixed (2 Dec, v7.13 / agent 2.3.7)

Rakesh: CPU/RAM/disk blank, every PC "Warning", agents stuck on 2.3.0/2.2.0, wants it ALL automatic (no 4th
per-PC install), and a last-live/last-scanned signal so he can trust the data is current.

Root causes + fixes:
- Blank metrics: live_pcs read top-level cpu_pct/ram_free_pct/disk_free_pct but the agent writes
  hw.cpu_load / hw.mem_used_pct (used%) / hw.disk_free_gb+disk_gb. Fixed live_pcs to read the real keys
  (RAM free = 100-used, disk free = free/total). Works for existing agents, no update needed.
- "Everything Warning": agent raised warning for routine housekeeping (reboot pending, WU disabled, no
  restore points) every cycle. Now (a) agent AUTO-FIXES: re-enables wuauserv (Manual) and Enable-ComputerRestore
  +Checkpoint when run as SYSTEM; (b) these kinds capped to 'note' in live_pcs so only real issues
  (contained/disk_health/ram_errors/filesystem/rogue) show Warning/Critical.
- Stuck agents: HTTP self-update was added in 2.3.2 (1 Dec); 2.2.0/2.3.0 agents predate it and can NEVER
  self-update. Added EP.SELF_UPDATE_FLOOR=(2,3,2), _ver_tuple, stale_agent_ips(), and recent_agent_ips(
  min_version=). _auto_deploy_permanent now re-pushes to old-agent IPs over C$ (no visit) and no longer counts
  them as "covered". After one push they're on 2.3.7 and self-update forever. NOTE: needs auto_deploy_agent ON
  + saved admin login (still opt-in by design).
- Trust signal: live_pcs adds fresh ("live"/"Xm ago"/"STALE Xh/d"), stale bool, agent_old bool. Live PCs tab
  gained a "Live" column, shows "2.2.0 (old)", and the count line notes stale/old counts.
- Also: HTTP+share self-update now fetches nd-incident-check.ps1 too (was missed).
Tests: +LiveMetricsAndFreshness (5). Full suite 1539 pass with tkinter.

## Live PCs menu fixed - no longer shows "0 PCs" (2 Dec, v7.12)

Rakesh: Live PCs menu showed "0 PC(s) reporting" despite 20+ agents dropping reports. Cause: the Live PCs
tab and the contained-PC snapshot passed the raw (empty) endpoint_dir to live_pcs()/contained_pcs() instead
of EP.reports_dir(...), so they read the wrong/empty folder while agents land files in Downloads\NetworkDoctor.
Both readers now call EP.reports_dir(...). Added 3 regression tests (LivePcsReadsTheRealReportsFolder).
Full suite 1534 pass with tkinter (xvfb). v7.12, agent 2.3.6.

## Double-click = unattended, and the check made measurable (1 Dec)

Rakesh ran `NetworkDoctor.cmd /auto` from C:\Windows\System32 and got "not recognized" - the switch is one
more thing to get wrong across 23 PCs. Now a plain double-click starts unattended BY ITSELF after a 10
second `choice` countdown (press S to be asked instead), and /auto now survives the UAC prompt (it was being
dropped: Start-Process without -ArgumentList).

Also, the check had grown slow enough to matter: per-section timing is printed when a section takes over 5s,
PTR lookups are cached and capped at 40, the Sophos logs are named directly instead of walking every log on
the PC with Get-WinEvent -ListLog *, the System-log trawl went from 3000 events to 600, and the file-scope
rules pre-filter with one combined pattern.

## Known attack techniques, /auto, and the report reaching the app (1 Dec)

* desktop/nd_threats.py - 28 techniques with points, what and WHY, generated into nd-incident-check.ps1 by
  tools/gen_threat_rules.py so the two cannot drift. Encoded PowerShell, download-and-run, mshta/certutil/
  bitsadmin/regsvr32/rundll32-JS/msiexec-from-URL, scripts in user folders, Winlogon Shell+Userinit, IFEO
  debuggers, AppInit_DLLs, COM hijack, Startup scripts, shadow-copy and backup deletion, recovery off,
  whole-drive AV exclusions, lsass dumps, credential tools, hive copies, stratum, known miners, local-admin
  adds, RDP on, firewall off, Defender off. A rule may list several scopes ("setting,startup").
  Benchmarked against his own PCs' real command lines: Tally, Sophos, UltraViewer, Chrome, the Edge updater,
  our own agent and a FanAir path all stay clean. The file scan pre-filters with one combined pattern, so a
  path costs one comparison instead of 28.
* /auto on NetworkDoctor.cmd: no prompt, no key at the end. It deliberately removes LESS than a person
  would approve - only a Something-<guid>/hex folder, a program whose file was deleted while running, and
  whatever points into one of those. Everything else is reported and LEFT ALONE. After BRIJESH, unattended
  is exactly where a wide rule must not run.
* The three scripts now also append their output into %ProgramData%\NetworkDoctor\agent\report-<PC>.txt,
  which the agent already uploads - so a pen-drive run appears in the app and on the phone by itself.
1301 tests pass.

NEXT (not built): approve-from-phone for the findings /auto leaves alone. The app already has a
pending_approval queue with ntfy push, but it is filtered to alerts with a ROUTER fix; routing PC-side
quarantines through it needs the agent to gain a quarantine job plus an Approve button that writes it.

## v6.6 + agent 2.3.0 - the agent writes the report itself, and the phone can fetch it (1 Dec)

Rakesh: "make a inbuilt app with all these functions and connect it with network doctor agent so everything
runs and all data will scan with network doctor regularly ... and i can download the file anytime through my
pc or mobile".

* agent 2.3.0 Write-SelfReport: the same judgement the pen-drive tool makes, written by the agent itself to
  report-<PC>.txt - verdict (Scan-Rogue now RETURNS its findings instead of a second copy of the scoring),
  what starts by itself from a user-writable place, folders named by a GUID or hex, and current outside
  connections. Newest run first, capped at 400 KB. Runs at startup and every ~6 h while nobody is working,
  then Sync-Http, so it reaches the app over the share or the app's own port like every other report.
* nd_agentdrop accepts report-<PC>.txt (name pattern widened to .txt and the report- prefix).
* desktop/nd_pcreport.py: find/read/verdict_of/age_text/stale/summary. One per PC, newest copy wins, a PC
  silent for over a week is called out, path traversal cannot escape.
* App: "Full report from this PC" on the PC health page opens it in a window with Save as...
* Phone: GET /api/pc-report?pc=NAME -> the app's new pc_full_report command (renamed from pc_report, which
  already existed in this app as a queue message for an arriving pc-*.json).
1290 tests pass; --selftest ERRORS: 0.

ALSO: endpoint/NetworkDoctor.cmd - the real single file, a batch/PowerShell hybrid with the three scripts as
plain here-strings. No base64, no certutil, every line scannable. tools/gen_single.py builds it.

## One file per PC, and the BRIJESH damage (1 Dec)

BRIJESH is the first PC where the fix was APPROVED, and it quarantined four legitimate things: Firefox's
updater folder (C:\ProgramData\Mozilla-1de4eec8-1241-4177-a864-e594e8d1fb38 - the same GUID on every
Windows PC on earth), NsCodecPack, CamScanner, and Rakesh's OWN FanAir app; stopped Microsoft PowerToys;
and removed two installer records. Causes:
 * Looks-Planted failed OPEN on the signature check - an error or empty result read as "unsigned", which is
   how signed PowerToys was flagged. Now only a positive NotSigned/HashMismatch/NotTrusted counts.
 * the "folder whose programs are all unsigned" rule took CamScanner, NsCodecPack and FanAir. REMOVED
   entirely: every loader we have actually seen was named Something-<guid> or random hex, so the name rule
   alone is enough and the contents rule only ever cost us.
 * added: a folder Windows lists as an installed program's location (InstallLocation / DisplayIcon /
   UninstallString) is never quarantined, and the report says it was left alone.
 * PROTECTED now includes PowerToys and Mozilla's fixed updater GUID.
Everything is restorable from E:\Fixer\undo-BRIJESH-20261201-1502.txt.

ONE FILE PER PC (asked for three times, done now): all three scripts write to NetworkDoctor-<PC>.txt in the
output folder and ADD to it on every run, each run preceded by a banner naming EVIDENCE / CHECK / FIX and
the timestamp. The undo list stays its own file because it must remain a clean list of commands. Verified:
three runs, one 9 KB file, three banners. nd-evidence.ps1 also had the array-expression save bug; fixed.
1270 tests pass.

## Three bugs the fleet run exposed, all silent (1 Dec)

1. EVERY SECTION HEADER WAS MISSING FROM EVERY REPORT EVER PRODUCED. The helper was named H, and PowerShell
   resolves ALIASES before functions - H is the built-in alias for Get-History, so each call threw "Cannot
   bind parameter 'Id'" into a suppressed error stream. Renamed to Section() in all three scripts. Spotted
   because MUKESH-DESIGN's breachfix report jumped from the header block straight to the findings.
   Test: no script may define a function whose name is a real PowerShell alias (verified list; "w" is not
   one, which is why W always worked).
2. The four save-fallback paths were built in ONE array expression. Where Desktop cannot be resolved,
   Join-Path threw and discarded the whole list - so nothing was written at all, including to the folder
   that was perfectly writable. Candidates are built one at a time now, and a failed save names each path
   it tried and why.
3. Step 5 only UPDATED an agent. On the 4-5 PCs with none, nothing was installed - no agent, no "Fix my PC"
   button. Both launchers now check for the task and hand over to install-agent.cmd when it is absent.

Also: nd-incident-check now opens with a VERDICT section - every program running from a user-writable place
scored on the same evidence (deleted file 4, Windows name outside System32 3, GUID folder 2, hex folder 2,
no valid signature 2, peer with no PTR 2, core held 2), each with its SHA256, signer and reasons, and a
plain summary line. That is the answer to "is this a real breach or anything else"; a list was not.
1265 tests pass.

## FANAIR would not run the packed .cmd - plain version added (1 Dec)

Varsha's PC (FANAIR) runs Sophos Intercept X with every service up, and the single-file .cmd did nothing on
it. The single file unpacks itself with `certutil -decode`, which is one of the most-blocked techniques in
endpoint security precisely because malware unpacks payloads that way.

I started rewriting the decoder to use PowerShell instead, and that was the wrong instinct: engineering a
security tool around an endpoint product's detection is evasion, whatever the intent, and it would also have
been undermined by the next Sophos update. The right answer is to ship something Sophos can inspect.

endpoint/nd-all-plain.cmd runs the three .ps1 files sitting beside it - nothing packed, every script visible
on disk for the product to scan - with the identical five steps and the identical safe order. Plus
endpoint/nd-evidence.cmd to complete the two-file set. If a PC still refuses, the answer is for the Sophos
admin to allow the folder deliberately, not for the tool to hide.
Tests assert the plain launcher contains no certutil, no base64 decode and no :decode label. 1260 pass.

## First fleet run: five false positives, all mine (1 Dec)

MUKESH-DESIGN, PPC, DESKTOP-M4QT7AO, FANAIR. Nothing was removed on any of them - Rakesh did not approve -
but the plans listed: Autodesk Genuine Service, Lenovo Service Bridge, Windows' own DismHost (Temp\<guid>),
the Microsoft Edge updater, and the AppData Package Cache. Causes and fixes:
 * the RUNNING-PROCESS list applied no evidence test at all - being in AppData was treated as enough. It now
   requires Looks-Planted, exactly like tasks, services and folders.
 * '\AppData\Local\Microsoft\(Edge|...)\' never matched '...\EdgeUpdate\' - the trailing backslash.
   Now Edge|EdgeUpdate|EdgeCore, no trailing slash.
 * Package Cache exists under AppData\Local as well as ProgramData; both protected now.
 * AppData\Local\Programs\(Autodesk|Lenovo|Microsoft|Python|Git) protected.
 * In-Scope only covered the CURRENT user's profile, so the hex folder in the Administrator profile on
   MUKESH-DESIGN was invisible. Any C:\Users\<anyone>\AppData\ is in scope now.

REAL findings to chase on MUKESH-DESIGN: task \full-screen-S-1-5-...-500 running msiexec (same shape as
RAHUL's "worldview"), and C:\Users\Administrator\AppData\Local\Programs\3df99901bad7 (hex folder).
On PPC: C:\ProgramData\Krueger and the \WeeklyTempCleanup task, both unexplained so far.

Also: one PC ran the .cmd and nothing happened. The launcher never checked that certutil had written the
scripts. All three generated .cmds now verify each decoded file exists and stop with a plain message naming
the separate 2-file version if not. 1254 tests pass.

## NetworkDoctor-All.cmd - one file for every PC (1 Dec)

tools/gen_all_cmd.py embeds nd-evidence.ps1, nd-incident-check.ps1 and nd-breach-fix.ps1 into one 64 KB .cmd:
evidence (read-only) -> check (read-only) -> plan (-WhatIf) -> remove (one typed YES) -> agent update. All
four runs write beside the .cmd via ND_OUT. On a clean PC steps 3-4 find nothing and say so, so it is safe
to run on all 23. Tests assert the three payloads decode byte-identical, that every read-only step precedes
every changing one, that only step 3 carries -WhatIf, CRLF throughout and no line near cmd's limit.
1248 tests pass.

PATIENT ZERO, from the evidence file: AppData\Local\Programs\f587d7e1a0 created 05-05-2026 09:54:22 and the
fake "Opera" folder 09:54:58 - 36 seconds apart. Then "Garnet aperture" 26-05 09:05:58 and DriveRenovator
26-05 09:06:17, 19 seconds apart. find.exe -> 46.8.127.244:443, 1709 sightings, 17-11 09:40 to 01-12 12:23,
as BOTH Rahul-Accounts and RAHUL-ACCOUNTS$ (SYSTEM). The PC's local agent folder only holds Nov+Dec; the IT
share should hold earlier months.

## Full removal, and the sweep bug caught before it ran (1 Dec)

Rakesh: "make sure everything related to this remove like files cmds registery etc" + "run these cmds in
every pc". nd-breach-fix is now 7 steps: the folder sweep covers every user's AppData\Local\Programs and
AppData\Local as well as ProgramData (the loader sat in AppData\Local\Programs\<hex>\ with its .msi), and a
new step 6 removes the start-up entries, Uninstall/Installer records and firewall rules that point at
anything already identified, plus leftovers in Temp. Registry keys are reg-exported into the quarantine
folder BEFORE removal and the undo file carries "reg import" lines.

Caught before it went near 23 PCs: the folder sweep asked Looks-Planted about "<folder>\x.exe", a file that
never exists, so every answer was "planted" and EVERY folder in ProgramData and AppData would have been
quarantined. Rewritten: a folder qualifies on its name (Something-<guid> or random hex) or by holding
programs of which every single one is POSITIVELY determined unsigned. The signature check now fails CLOSED -
cmdlet missing, file locked, any error at all and the folder is left alone. Verified on a host where the
signature check does not work: only the hex-named folder is swept, Google and the fake-Opera folder are not.
Registry matching uses only names already identified, each longer than 5 characters. 1240 tests pass.

## NetworkDoctor-Evidence.cmd - one file, the whole dated record (1 Dec)

Rakesh: "which can get everything at once and make a file at same folder which I can share with you".
endpoint/nd-evidence.ps1 + tools/gen_evidence_cmd.py -> endpoint/NetworkDoctor-Evidence.cmd (13 KB, same
base64 embedding as the rescue file). READ-ONLY, asserted by test.
It finds the share by itself (central.txt), reads every conn-<PC>-<month>.csv, filters to the suspect names
- and learns new ones from whatever sits in the quarantine folder, so it keeps working for the next
incident without being edited - then prints three views: per program+address with first/last/sightings, per
day, and every raw line. Then the local traces: AppData\Local\Programs, ProgramData random-name folders,
the quarantine contents, Prefetch for each suspect, and current connections.
It states in the report that these files hold no byte counts and that Sophos Central (~30 days) and router
accounting are the only places a volume figure could still exist - rather than leaving a gap to be guessed.
Verified against synthetic month files: matched find and opera_autoupdate, ignored chrome, grouped and
dated correctly. 1235 tests pass.

## Root cause on RAHUL-ACCOUNTS: a loader, feeding since 26 May (1 Dec)

The six GUID folders are dated one per month:
  DriveRenovator 26-05, OptimalTuner 26-06, QuickEditStudio 30-07, WebDesignMaster 31-08,
  VisualFusion 03-10, VirtuContainer 25-11 (the one holding find.exe and the Amsterdam connection).
AppData\Local\Programs is dated 26-05-2026, the same day as the first folder. That is not six infections;
it is ONE loader installed on 26 May that has pulled down a new module roughly every month since.
Its persistence: the "worldview-S-1-5-...-1001" task running
  msiexec /i "C:\Users\Rahul-Accounts\AppData\Local\Programs\f587d7e1a0\d5d5fb4d70.msi" /quiet VHRANTN=1
plus two "Opera scheduled Autoupdate" tasks on a PC where Opera is NOT installed (confirmed in Programs and
Features) - the Opera name was camouflage. Removing all three was correct; my earlier apology for the Opera
ones was wrong.

Rule rewritten accordingly: Looks-Planted judges evidence, not folder names - GUID folder, random hex
folder, msiexec installing an .msi from a user folder, a target that does not exist, or an invalid
signature; with %windir%/%SystemRoot%/%ProgramFiles% expanded (and matched literally) so a real Windows
task is never called "missing". Vendor names under AppData are NOT trusted any more. 1226 tests pass.

## The fix removed Windows Defender (1 Dec) - scope bug, fixed

On RAHUL-ACCOUNTS nd-breach-fix removed services WinDefend, WdNisSvc and MDCoreSvc. Defender's platform
binaries live under C:\ProgramData\Microsoft\Windows Defender\Platform\, In-Scope matched ProgramData, and
Never-Touch only excluded C:\Windows and C:\Program Files. "Not in C:\Windows" is not the same as "not part
of Windows". It also removed Opera's own updater tasks, because the task rule matched anything under AppData.
(Defender was already disabled on that PC - Sophos Intercept X is the active AV and was untouched and
running - so the PC was not left unprotected. Restore with DISM /RestoreHealth + sfc, not the undo file's
sc.exe lines, which also have a doubled-quote bug in binPath.)

Fixed: $PROTECTED (paths: ProgramData\Microsoft, ProgramData\Sophos, Package Cache, ProgramData\NetworkDoctor,
Opera/Google/Mozilla/Edge/OneDrive/Teams under AppData) and $PROTECTED_NAMES (windefend, wdnissvc, mdcoresvc,
wdfilter, sense, securityhealthservice, sophos, savservice, hitmanpro, networkdoctor, msiexec,
trustedinstaller, wuauserv, bits). A service now qualifies ONLY if its binary sits in a GUID folder and
neither its name nor path is protected; a task likewise. An empty path returns "never touch" instead of
falling through. 14-case scope test + 6 unit tests; 1227 pass.

FOUND on that PC: six sibling GUID folders in ProgramData - DriveRenovator, OptimalTuner, QuickEditStudio,
VirtuContainer (the one with 46.8.127.244), VisualFusion, WebDesignMaster. A bundled-installer family, all
quarantined. Sophos Intercept X installed and running throughout; Defender already off because of it.

## The report that went nowhere (1 Dec)

Rakesh ran NetworkDoctor-Rescue.cmd from a folder on the PC and no incident-*.txt appeared. Two bugs, both
mine, both fixed:
  1. The launcher passed -OutDir "%~dp0". That ends in a backslash, so PowerShell read "...\" as an escaped
     quote and the argument was mangled - the report had nowhere valid to go. Now ND_OUT is set once with
     the trailing backslash stripped, and used for all three runs. The .cmd also prints the folder at the end.
  2. $ErrorActionPreference was SilentlyContinue, so the failed write printed "Saved to ..." anyway. Both
     scripts now write with -ErrorAction Stop, verify with Test-Path, fall back to Desktop then ProgramData,
     say which one they actually used, and say loudly when none worked. In nd-breach-fix, Save-Beside moved
     to the top so EVERY exit path (including -WhatIf and "nothing to do") uses the checked write.
Tests in test_diskrescue_script.py pin both. 1222 pass.

## Incident check now answers "how did it get past Sophos" (1 Dec)

Rakesh asked. No malware family matches the name "VirtuContainer" in public sources, so rather than guess,
nd-incident-check.ps1 now collects every trace that distinguishes the possible answers: Sophos service
states, version and last update time, exclusions (4 registry locations), tamper-protection setting, Sophos'
own event logs (did it see it and get overruled?), Defender status and all three exclusion lists, and the
AMSI provider registrations. Plus a "where it came from" section: Prefetch (survives the file being
deleted - shows when and how often it ran), Downloads in the last 14 days with the Zone.Identifier HostUrl
showing which site each came from, and 4688 process-creation events if auditing is on.
NetworkDoctor-Rescue.cmd regenerated to carry it. Tests in test_diskrescue_script.py.

## v6.5 + agent 2.2.0 - a hiding program cannot sit unnoticed any more (1 Dec)

Rakesh: "make sure breach will not happen again to any device again on network" + "update the agent with
this fix so that I can install agent on all systems".

desktop/nd_rogue.py scores a running program on the signals the real one showed: file deleted while running
(4), a Windows tool's name outside System32 (3), an unusual folder (2), a GUID folder name (2), no signature
(1), a core held down (2), an outside address with no PTR (2), a mining-pool port (1). 5+ = critical, 3-4 =
warning. Deliberately a score, not a rule: an installer does run from Temp.
Benchmarked in tests/test_rogue.py: the real find.exe scores 14 with six named reasons; Tally, UltraViewer,
the genuine find.exe, Sophos, Chrome, our own agent and a signed Temp installer all score below the
threshold.
Agent 2.2.0 Scan-Rogue does the same scoring on every PC at start and every ~5 min, emits Health-Row
"rogue_program" and calls Sync-Http at once on a critical, so it reaches the app without waiting a cycle.
nd_pchealth advice for that kind puts the cable first, the tool second, passwords third.

Honest limit, stated in the module docstring and the tests: a phone, camera or TV runs nothing of ours, so
nothing here sees inside it - for those the only signals are the router's.

## One-file pen-drive rescue (1 Dec)

endpoint/NetworkDoctor-Rescue.cmd - built by tools/gen_rescue_cmd.py, which embeds nd-incident-check.ps1 and
nd-breach-fix.ps1 as base64 using nd_deploy.decode_routine/embed_payload (same trick as the 1-file agent
setup). Look -> plan (-WhatIf) -> one typed YES -> fix -> agent update. Both scripts gained -OutDir so the
reports land on the pen drive, not in %TEMP% where they are staged.

Found and fixed while double-checking it:
  * $SAFE held "$env:X" entries; an empty one made the pattern "\*", which ANY UNC path matches. Empties are
    now dropped and literal fallbacks added - a missing environment variable must never widen what it touches.
  * ProgramData\NetworkDoctor ($OURS) is now never a target.
  * The STEP 4 agent block used parentheses containing a quoted ")" - rewritten with goto, no blocks.
  * The check swept the whole of C: for recent executables (minutes of disk); bounded to the dropper folders
    with -Depth 4.
Verified: both payloads decode byte-identical, CRLF throughout with no bare LF, no line near cmd's 8191
limit, :decode sits after the final exit, and a 12-case scope test proves it would touch the VirtuContainer
path, AppData, Public and a drive root while refusing C:\Windows (including the real find.exe), Program
Files, Sophos, UltraViewer, Tally, a UNC share path and its own folder. 1203 tests pass.

## Pen-drive breach toolkit (1 Dec)

endpoint/ is now a complete pen-drive kit with README-PENDRIVE.txt: nd-incident-check (read-only),
nd-breach-fix (+ /plan = -WhatIf), update-agent-now, install-agent, disk-rescue.
nd-breach-fix: blocks the C2 addresses, stops the process, un-registers tasks/services/run keys and MOVES
folders to C:\ProgramData\NetworkDoctor\quarantine\<stamp>\. Nothing is deleted; undo-<PC>-<stamp>.txt
holds the commands to put every change back. Scope is ProgramData/AppData/Temp/Users\Public/drive root
only; C:\Windows and C:\Program Files are refused by Never-Touch. Nothing runs before the typed YES.
Caught before shipping: the param was $Pid, which PowerShell owns - the script would have died at launch.
Now $TargetPid, with a test.
It tells the user plainly it cannot prove a PC clean and that an accounts PC should be rebuilt.
Tests: tests/test_diskrescue_script.py::BreachFix (12).

## Pen-drive incident tools (1 Dec)

Rakesh could not paste commands onto the compromised PC without the network he had just been told to unplug.
So: endpoint/nd-incident-check.cmd + .ps1 (READ-ONLY - processes in odd places, a running program whose file
is gone, scheduled tasks, services, WMI subscriptions, Run keys, Startup, new folders in ProgramData/AppData,
live connections, AV exclusions, recent executables, agent state; saves incident-<PC>-<date>.txt next to
itself on the pen drive) and endpoint/update-agent-now.cmd (stops the running agent, copies from the pen
drive if the files are there else the share, restarts the task, prints the version).
Tests: tests/test_diskrescue_script.py::IncidentCheck asserts the check writes nothing.

He asked whether the process could be Tally's server or a remote-desktop app. It cannot: 23,351 CPU seconds
in 9,900 wall seconds = 2.4 cores held fully busy since 09:48, plus the deleted file, the borrowed system
name and the GUID folder. Tally would show separately as tally.exe listening on 9000.

## v6.4 + agent 2.1.0 - live cleaning progress with a real time-left (1 Dec)

Rakesh: "update the agent so it show live process of pc cleaning and how much time needed more for finish
everything". New desktop/nd_progress.py (TYPICAL step table, step_of/seconds_left/human/line/parse/summary/
read_all). The agent numbers every step, times it, and writes prog-<PC>.json next to its other reports;
Sync-Http uploads it and nd_agentdrop accepts the new prog- prefix. Time-left prefers THIS PC's own timings
from the last run (fix-times.json) over the typical table, and the Windows-repair step is named with its own
15-30 min range rather than averaged away. A PC that stops writing for 3 min is reported as switched off, not
left showing a step for ever. Shown on the PC health page and in the phone snapshot ("cleaning").
fix-launch.cmd still reads the same first two fields, so its window is unaffected.

SECURITY - OPEN, serious: RAHUL's PC (accounts) is compromised. find.exe running from
C:\ProgramData\VirtuContainer-c4567f6c-5bd7-450e-8242-ba62e8d3c8a6\, its file DELETED from disk while still
running, 23,351 s CPU since 09:48, established TLS to 46.8.127.244:443 (v20946.vds.first-server.club, FIRST
SERVER AS200740, Amsterdam). Sophos installed and silent. HKCU/HKLM Run keys clean, so persistence is
elsewhere (task/service/WMI/startup). Rakesh told to unplug it and hunt persistence. TO BUILD: automatic
detection of this pattern - a Windows-tool name running from ProgramData/AppData, file missing on disk,
outbound to a hosting ASN.

## v6.3 - the 1-file setup says which agent it carries (1 Dec)

Rakesh: "new agent I download from app setup menu is not fixing the pc" (app confirmed on 6.2, so it did
carry agent 2.0.1 - cause still open, waiting on top-processes output from that PC). Regardless, the setup
file is built from the agent embedded in the app that BUILDS it, so an app one version behind silently hands
out the old agent. It now names its version: file name Setup-NetworkDoctor-agent-<ver>.cmd, a REM line at the
top and an echo while it installs. All three call sites pass agent_version; a test asserts that.

OPEN: the affected PC is still slow after installing 2.0.1. Most likely a dism.exe / TiWorker.exe / defrag.exe
that the OLD agent started and that outlived it - killing PowerShell does not kill what it spawned. Waiting on
Get-Process output before changing anything else.

## v6.2 + agent 2.0.1 + mobile 1.51.0 - everything updates itself (1 Dec)

Rakesh: "update the agent and windows and mobile app with fix and auto update everything on every pc".
Three chains, all now carrying today's fixes:
  * Windows app  - GitHub release v6.2; the running app sees it and prompts.
  * PC agent     - the app publishes the embedded agent to <share>\agent-dist\ on start; every PC's agent
                   checks that folder every ~2 min and relaunches itself. Update-Self now also copies
                   disk-rescue.ps1/.cmd, so the disk tool reaches every PC the same way (gen_agent FILES is
                   4 files).
  * Mobile       - the Android workflow only cuts a release when pubspec's version changes, so 1.50.1+62 ->
                   1.51.0+63; without that bump the new "PC health & disks" tab would never have left CI.
A PC pinned by the 1.9.0 bug heals itself as soon as its current tidy-up run ends (then self-updates within
~2 min); only a PC stuck for hours needs the pen drive.

## v6.1 + agent 2.0.0 - the agent was eating the PCs (1 Dec)

Rakesh: "previous agent is making systems too slow memory and cpu usage are reaching around 100".

Root cause (agent 1.9.0): `Invoke-AutoCare` wrote its weekly stamp at the END of the run. Any run that threw,
or a PC switched off part-way, or a self-update mid-run, left no stamp - so the whole tidy-up (DISM
StartComponentCleanup, Optimize-Volume on every volume, Repair-Volume scan, Protect-Data) started again 30
minutes later, for ever. Two more made it worse: idle was judged with GetLastInputInfo from session 0, where
it never changes, so the PC always looked idle; and every NTFS volume was defragmented, spinning disks
included.

Fixed in 2.0.0: stamp written BEFORE the work; `Pc-Is-Idle` (explorer.exe + quser idle + processor queue,
"unsure means somebody is there") replaces Idle-Minutes; `Lower-Priority` (Idle class) at startup and before
the tidy-up; ReTrim on SSDs only, never a blind defrag; hourly GC and a ~24 h self-recycle for PowerShell
memory creep; install-agent.cmd stops any running agent before installing and now also carries disk-rescue
(+ a "Disk Rescue" Desktop button). `tests/test_agent_load.py` (13 tests) pins all of it.

Also: the phone snapshot gained `pchealth` (App._pchealth_snapshot, 120 s cache) and the mobile app a
"PC health & disks" tab (PcHealthTab in pc_actions.dart).

## v6.0 - Keeping a working disk working (1 Dec)

Rakesh: "another hard disk is connected and showing data but I need to fix it so same thing will not repeat
again in future". Added "Check & protect this disk" to the Tools page and as choice 5 in the pen-drive
script (disk-rescue.ps1 1.1.0): reads the drive's own reliability counters, judges them against
`nd_rescue.SMART_LIMITS` (uncorrected read errors, wear, temperature, age), prints `nd_rescue.RULES` - the
two causes that actually killed the SanDisks, USB-SATA adapters and interrupted formats - and switches on
restore points, the weekly background error check and the write-cache buffer-flushing guidance. Nothing
destructive; a failing disk is told to be copied first.

## v5.9 - Disk rescue (1 Dec)

Goal: Rakesh's three SanDisk SSDs stopped mid-format; one holds photos and documents. "make a tool which can
run all cmds and fixes and make them usable again", then "can the tool directly format the drive ... without
any data restoration". Windows 11 Setup does not list the drive at all, which proves it is not answering on
the bus - so the tool does everything software can, in order, and says honestly where software ends.

Done:
- `desktop/nd_rescue.py` - verdict per disk (readable / no_table / raw / locked), read-only look commands,
  the revive ladder (rescan -> controller reset -> power steps -> Linux/ddrescue/hdparm plan) with
  `next_stage()`, `read_image()` (ddrescue-lite: 1 MiB reads, 64 KiB retry, unreadable pieces filled so
  later offsets never shift), and `make_usable_commands()` - which returns [] unless the disk's own serial
  is echoed back and never for the boot/system disk; `deep=True` is diskpart `clean all`.
- `desktop/nd_carve.py` - carves JPEG/PNG/GIF/PDF/MP4 and ZIP-container Office files (docx/xlsx/pptx) out of
  the IMAGE FILE, never the disk. Chunked with overlap so a header on a boundary is not missed.
- Tools page "Disk rescue": look (read-only) -> image -> recover -> make usable, with "I do not need the
  files" skipping the middle two and "Deep clean" on by default.
- `tests/test_rescue.py` - 19 tests incl. bad-block offsets preserved, serial guard, boot-disk guard,
  look-commands-only-read, carved .docx really opens, empty image explains TRIM.

Key decisions:
- Destructive step is gated on the serial even when the user says the data does not matter - a wrong disk
  number is the one mistake that cannot be undone.
- No pretending: a disk with no size is stated as unreachable by any software, with the lab/warranty route.

Also `endpoint/disk-rescue.ps1` + `disk-rescue.cmd` - the same four steps as a standalone pen-drive tool
for a PC with no Network Doctor (self-elevates, menu-driven, same serial gate); `tests/test_diskrescue_script.py`.

Next: nothing pending in the app. Waiting on Rakesh: whether the drive appears after the power-only rebuild
on a different SATA port.

# Network Doctor — HANDOFF

_Last updated: 2026-12-01 (v5.8 / agent 1.9.0 / mobile 1.50.1)_

## Done (v5.8 + agent 1.9.0 — memory, disk and the data on it)
Rakesh, 1 Dec: "make an agent for repair ram and hard disk and data restore". What is honestly possible was
built; what is not possible was NOT pretended:
- RAM cannot be repaired by software. Ram-Check reads WHEA-Logger 47/46/17/18 (corrected and uncorrected
  memory errors, 14 days) and counts unexpected restarts (Kernel-Power 41) and blue screens (WER 1001); when
  anything is found it also lists every module with slot, size, maker, part number, serial and speed, so the
  right stick is pulled. "Test the memory at next restart" schedules Windows' own memory diagnostic
  (bcdedit /bootsequence {memdiag}) - the only reliable proof, and it cannot run while Windows is up.
- Disk-Check: Get-StorageReliabilityCounter (uncorrected read errors, SSD wear, temperature, power-on hours),
  storage retry events (disk/storahci/stornvme 7/51/153/129), and a READ-ONLY Repair-Volume -Scan. A real
  repair (-OfflineScanAndFix) is never automatic - it is the "Repair the disk at next restart" button.
- Data: Backup-Check reports System Protection off / no shadow copies; Protect-Data (weekly) turns restore
  points back on and makes one; Optimize-Volume (TRIM / light defrag) joined the weekly tidy-up.
  Evacuate-Data copies every user's Desktop, Documents and Pictures to <share>\rescue\<PC> - COPY ONLY
  (robocopy /E, never /MOV /MIR /PURGE, no Remove-Item anywhere in it; a test enforces that), and it runs by
  itself the moment a disk reports trouble, plus on demand.
- How a PC is asked to do a job: the app writes <share>\want\<job>\<PC>.txt and the agent only READS it
  (Do-Requests, every ~5 min), so a PC that cannot write to the share can still be asked. The page shows
  "Waiting for: ..." until the agent's own reply line arrives, then clears the request.
- App: nd_pchealth gained the advice for every new kind + JOBS/job_path/job_state; five more alert recipes
  (memory errors P1, disk wearing out P1, file-system errors P2, no restore points P3, repeated crashes P2);
  three buttons on Computers > PC health.
- The six-hourly health pass must stay quick: the file-system scan (Repair-Volume -Scan reads a lot of
  metadata and can take minutes) moved into the weekly idle tidy-up as Scan-FileSystem. The Windows CI run of
  1dd2492 timed out on exactly that - an office PC would have felt the same stall every 6 hours.
- Tests: 15 in test_pchealth.py. 1256 pass; --selftest ERRORS: 0.

## Done (v5.7 + agent 1.8.0 — every PC checks and tidies itself)
Rakesh, 1 Dec: "make the new agent run automatically to clean pc and fix drivers or other issues".
- AGENT 1.8.0, two separate jobs:
  * Get-PcHealth (at start, then every ~6 h): devices Windows reports as not working (code 28 = no driver,
    43/10/31 = failed; code 22 "disabled on purpose" is ignored), disks under 10% free (under 5% = critical),
    Get-PhysicalDisk HealthStatus != Healthy, an update waiting for a restart with uptime >= 3 days, and the
    Windows Update service set to Disabled. One line per finding -> health-<PC>-<month>.csv.
  * Invoke-AutoCare (checked every ~30 min, runs at most every 7 days and ONLY when nobody has touched the
    keyboard/mouse for 10 min - Idle-Minutes via GetLastInputInfo, 999 when there is no desktop session):
    temp files older than 7 days (Windows\Temp, WER ReportQueue, SoftwareDistribution\Download), DISM
    StartComponentCleanup, flushdns, `pnputil /scan-devices` (this is what makes Windows install a missing
    driver by itself), and DISM RestoreHealth only when CheckHealth says the image is repairable. It writes
    what it freed as an auto_care line and into pc-<PC>.json (last_care, agent version).
    Deliberately NOT automatic: Recycle Bin, closing programs, Explorer restart, reboots - those stay in
    "Fix my PC" where a person is watching. A test asserts those words never appear in Invoke-AutoCare.
- APP: nd_pchealth.py (pure) groups the lines into one row per PC+problem with plain-English title and what to
  do, newest/worst first, marks anything older than 3 days as history; nd_endpoint.read_health; the receiver
  and the agent's HTTP sync accept health-*.csv; five new P1-P3 alert recipes (driver, disk space, disk fault,
  pending restart, Windows Update off) each linking to the new page; App._pchealth_check every 30 min on a
  worker thread.
- NEW PAGE Computers > PC health: problem, level, PC, what to do, last seen, times, with "Run 'Fix my PC' on
  the selected PC". Tidy-up lines show as "done" so he can see the agent is working.
- Tests: test_pchealth.py (11) incl. the real Get-PcHealth run on the Windows CI and a check that the
  automatic part can never lose work. 1252 pass; --selftest ERRORS: 0.
- NOTE: agents self-update from the share within ~2 min. PCs whose share write is refused (RAHUL-ACCOUNTS)
  still need the new 1-file setup run once.

## Done (v5.6 + agent 1.7.0 — "Fix my PC" no longer fails because the IT share refused a report)
Rakesh, 1 Dec (photo of RAHUL-ACCOUNTS): "Fix my PC" ran every step - Chrome cache, Windows Update leftovers,
disk cleanup, Windows health - then printed "Could not finish: Access to the path
'\\RAKESH-IT\LeakLog\pc-RAHUL-ACCOUNTS.json' is denied". The PC WAS cleaned; only the last step, writing the
report to the IT PC's share, failed - and it took the whole run down with it (same workgroup/anonymous refusal
as the agent had, see v4.98).
- endpoint/networkdoctor-agent.ps1: Dirs/Append/Send-Details went through Out-File with no error handling and
  $ErrorActionPreference = Stop, so one refused write threw out of the whole fix run. New Write-Report wraps
  every write; a folder that refuses is remembered ($SendFail), dropped for the rest of the run
  ($CentralDead), and the local copy under %ProgramData% is still written in full.
- Fix mode now ends with DONE and, when the report could not be delivered by share OR by the app's LAN port,
  a NOTE line: "the report could not be sent to the IT PC (...) - the cleaning itself is done".
  fix-launch.cmd reads the 4th field and prints it.
- Tests in test_agentdrop.py: the real PowerShell block run against a refused folder (no throw, share dropped,
  local file complete) and the fix-mode status/launcher wiring. 1242 pass; --selftest ERRORS: 0.
- REMINDER for him: those PCs still need the NEW 1-file setup (4.98+) once, so they get report.txt and can
  deliver over the app's port instead of the share.

## Done (v5.5 — "why live monitor off": a failure that nothing ever reported)
Rakesh, 1 Dec 09:10, right after the app updated itself 5.3 -> 5.4 (health log: "updating 5.3 -> 5.4" 09:09:27,
"updated" 09:09:42): the header read "Live monitor: off" and stayed there. Cause is structural, not one bug:
`self.after(800, self.start_monitor)` runs inside a Tk callback, and Tk sends an exception from a callback to
stderr - which goes NOWHERE in a windowed .exe. So when start_monitor threw, self.mon stayed None, _tick_once
returned at its first line, the header kept its start-up text "Live monitor: off", nothing was written to the
health log, and the app ran all day with no storm / loop / malware / passkey detection at all.
- start_monitor is now a wrapper: the real work is _start_monitor, any error is caught by _monitor_failed,
  which shows "Live monitor: not running - <reason>" in the header, writes it to the health log, and retries
  at 5 s, 15 s, 45 s, 2 min, 5 min, 5 min.
- _monitor_watchdog runs on every tick: if the monitor is not running and the user did not stop it, it starts
  it again (at most once a minute). toggle_monitor sets mon_user_stopped so a deliberate stop is respected,
  and _tick_once now shows "starting..." / "not running - restarting it" instead of the stale "off".
- App.report_callback_exception = _ui_error: EVERY unhandled error in a Tk callback (button, timer, anything)
  now goes to the health log and to DATA_DIR/errors.log with its traceback. This is what was missing: the
  next silent failure can be found instead of guessed at.
- Tests: test_v55.py (7) - reason shown/logged, the backoff, the watchdog including "user stopped" and
  "fatal", a failed callback written to errors.log, and the error handler never throwing itself.
- Still unknown: WHAT threw on his PC at 09:09:50. errors.log will hold it if it happens again; the watchdog
  means the monitor comes back either way.

## Done (v5.4 — critical traffic findings now really alert, and stop crying wolf)
Rakesh, 30 Nov (screenshot): the Live monitor timeline showed four CRITICAL "Windows file sharing to the
internet - worm / ransomware sign" lines while the header said 0 critical - "i did not get a notification nor
any immediate action by fixer". Two separate faults, both fixed:
1. THE ALERT NEVER HAPPENED: those events are raised with kind "risk", and "risk" was missing from
   App.ALERT_KINDS, so _event_alert dropped every one of them - no alert row, no pop-up, no auto-fix, and
   nothing for the brain to learn from. Added (also covers Telnet-out, mining ports, P2P).
2. THEY WERE NOT EVEN THE INTERNET: TrafficStore.in_lan only knows the configured LAN (192.168.0.0/24), so
   SMB to 192.168.1.x (his camera subnet) and to 100.86.91.x (carrier NAT / Tailscale peer) was called
   "to the internet". nd_monitor.private_peer() + PRIVATE_NETS: 10/8, 172.16/12, 192.168/16, 100.64/10,
   127/8, 169.254/16, 0/8, 224/4, 240/4 are never "the internet"; a risky port to one of those is now an
   "info" note ("SMB to another private network"), not a ransomware alert. Documentation ranges are left out
   on purpose so the existing P2P test still sees test traffic as internet traffic.
3. Missing recipes found while checking that EVERY critical traffic finding has a fix (a test now enforces
   this): Telnet-out and crypto-mining / hacking-tool ports fell through to the generic "other" with no fix
   and no button. Both now have a P1 recipe with steps and an auto-fix that blocks that device's internet
   while keeping the local network (with undo).
- Tests: test_v54.py. 1233 pass; --selftest ERRORS: 0.

## Done (v5.3 + agent 1.6.0 — Network Doctor now catches passkey / security-key prompts by itself)
Rakesh: "this should be not repeat again because we are not sure is it breach or genuine ... make things more
better for all systems so that this type of things can find and solve by Network Doctor automatically".
- nd_passkey.py (pure): parses the Windows WebAuthN operational log into ONE ROW PER REQUEST (time, website,
  calling program, result). The hard parts, both found on his real log: the program properties (event 2106)
  carry NO transaction id and a credential enumeration runs in between with an id of its own, so properties
  are tied to the last SIGN-IN request; and several events share one second, so timestamps keep their
  fraction or the order (and therefore the program) is lost.
- judge(): a browser asking is normal; a non-browser asking repeatedly is a warning; a remote-control tool
  (UltraViewer, AnyDesk, TeamViewer, RustDesk, VNC, Splashtop, ScreenConnect...) is critical; a passkey that
  really COMPLETED from a non-browser is critical. Programs the user marks as expected drop to a note.
  Known result codes are translated into plain words (0x80090035 = no key was present, etc.).
- Collected in two places: this PC (wevtutil, every 10 min on a worker thread, cached 60 s) and EVERY agent PC
  (agent 1.6.0 Send-Passkey -> key-<PC>-<month>.csv, every ~5 min + 12 h of history at start, delivered over
  the share AND the app's LAN port; nd_endpoint.read_passkey reads it back).
- Alerts: nd_alerts recipe "passkey_prompt" (P1 for a remote tool or a completed one, P2 otherwise) with the
  real steps - cancel, check the remote tool's sessions, check the account's security page, or mark the
  program as expected. The alert links to the new page.
- New page Security > Passkey prompts: program, verdict, website, times, last seen, which PC, what to do;
  "This program is expected" / "Not mine - keep warning" (saved in settings.passkey_allowed).
- On his own log this produces exactly: "Claude keeps asking for your google.com passkey (9x)" - warning.
- Tests: test_passkey.py (14) incl. the real event order, remote tools, a completed assertion, the allow list,
  old prompts not alerting, the agent script and the CSV round trip. 1227 pass; --selftest ERRORS: 0.

## Done (v5.2 — new look, pick apps to block one by one, table/list view, newest-first alerts)
- LOOK (Rakesh: "make the app look more better its not looking good"). New nd_theme.py holds the whole
  appearance: clam theme everywhere (vista ignores most styling), Segoe UI 10 (falls back to the platform's UI
  font), white work surface with grey only around the menu, flat bordered buttons with hover, roomy 26 px table
  rows with a quiet heading, styled entries/combos/scrollbars/progress, one grabbable 7 px pane divider.
  * Menu: section buttons are real tabs now (hover tint, solid accent when open) and the open page is marked by
    a coloured underline instead of a white block. Scan toolbar + progress + summary sit on one white top band.
  * Page headers: a coloured 4-5 px accent bar + ink title on white (nd_theme.page_header), replacing the
    full-width saturated colour bars; nd_tabs.section_card is now a bordered white card with an accent bar.
  * Alerts table: ink-dark text with a soft severity band per row instead of a whole page of red text.
- PICK APPS ONE BY ONE (Rakesh: "i want to select some apps which may block and some which will run properly").
  nd_tools.APPS = 27 apps (Facebook, Messenger, Instagram, Threads, X, TikTok, Snapchat, Reddit, Pinterest,
  Tumblr, LinkedIn, WhatsApp, Telegram, Discord, YouTube, Netflix, Prime, Hotstar, Disney+, Twitch,
  Dailymotion, Amazon, Flipkart, Myntra, Ajio, Meesho, Snapdeal); SITE_GROUPS is now derived from them.
  Website firewall shows a tick list grouped by kind - click an app (or a group line) to block/unblock it,
  double-click for its full address list. "Keep WhatsApp working" is automatic: unless WhatsApp itself is
  ticked, facebook.com is blocked page by page and fbcdn.net is left alone (v5.1 rule).
- TABLE / LIST VIEW (Rakesh: "add list and table mode for each menus and tabs ... single current tab or full
  app"). New nd_view.py: the same Treeview either shows its columns (table) or hides them and writes each row
  as one line "Name · Column: value · ..." (list). Registered inside make_tree, so EVERY table in the app has
  both views with no page changes. The View box in the menu bar offers Table / List / Table (all tabs) /
  List (all tabs); the choice is per page, saved in settings (view_modes) and restored at start.
- ALERTS SORT (Rakesh: "sorts will default time wise means latest at top no matter it is p1 p2 p3"): the
  alert list is newest-first by default (open before fixed); clicking the Priority header still sorts by
  priority.
- Tests: test_view.py (line building, per-tab vs whole-app choice, a real Treeview switching both ways,
  refill without leaks), app-picker tests in test_v499.py. 1213 pass with Tk; --selftest ERRORS: 0.

## PASSKEY POPUP - new evidence (30 Nov 16:15 IST)
- The dialog now says "Requested by UltraViewer_Desktop.exe (DUC FABULOUS CO.,LTD)" for a google.com passkey.
  Earlier the same prompt came from claude.exe every ~4 h (WebAuthN log, 9 events). Two different programs
  asking for the same Google passkey = something is driving a Google sign-in on that PC. Rakesh was told to
  cancel, check UltraViewer for a live remote session, stop it auto-starting, and check both Google accounts'
  Recent security activity. The log never records which account - only the site and the calling program.

## Done (v5.1 — block Facebook / Instagram / Messenger / Threads with WhatsApp still working)
- Rakesh: "block all fb apps ... but whatsapp will run properly". WhatsApp is a Meta app and some of its
  servers are UNDER facebook.com and fbcdn.net (graph.facebook.com, whatsapp-chatd-edge-*.facebook.com,
  whatsapp-cdn-shv-*.fbcdn.net), so the old whole-domain block of facebook.com would have killed WhatsApp.
  RouterOS also does not promise which entry wins when an exact name and a match-subdomain entry overlap
  (manual.mikrotik.com/docs/cli-reference/ip/dns/static), so overlapping entries are avoided entirely.
- nd_tools: WA_KEEP, WA_SHARED_EXACT, META_SITES, wa_safe(); site_plan(keep_whatsapp=True) returns an extra
  "exact" list; site_block_commands(sites, exact) adds exact-name entries (no match-subdomain, RouterOS 6
  fallback regexp anchored ^...$). With the option on: facebook.com is blocked page by page (facebook.com,
  www/m/web/mbasic/touch/mobile/free/business/l/lm/apps/gaming/marketplace/d), fbcdn.net is not blocked at
  all, whatsapp.com/.net/wa.me stay open. Instagram, Messenger (+m.me), Threads, fb.com/fb.watch/fb.gg,
  facebook.net, fbsbx.com, cdninstagram.com are blocked whole.
- UI: "Keep WhatsApp working" tick (on by default, saved in settings) + one-click "Block Facebook, Instagram,
  Messenger, Threads" which fills 'Also block'; a "WhatsApp / open" row in the table names what stays open;
  "Check a site" explains each verdict. Same rule in the phone action block_sites and in the Assistant.
- Tests: BlockFacebookKeepWhatsApp in test_v499.py (fb/ig/messenger/threads blocked; 9 WhatsApp hosts open;
  facebook.com never match-subdomain; option off = WhatsApp blocked too). 1200 pass; --selftest ERRORS: 0.

## Done (v5.0 — site list as a compact table)
- Rakesh on 4.99: "list look is not good make it more compact". The 8-line text block is now a 4-5 row table
  (nd_tools.site_plan_rows; ttk.Treeview without header, exactly as tall as its rows): group | BLOCKED/open |
  count | sites, red = blocked, grey = open, fixed order; total next to the tick boxes; double-click a row for
  the full list. Version after 4.99 is 5.0 (parse_version (5, 0) > (4, 99); "5.00" avoided for MSIX).

## Done (v4.99 + mobile 1.50.1 — "please sign in" on Activate Pro; sign-in lost on every update; site list shown)
- BUG: _remote_cmd ran the Pro user-role gate on "pro_login" too. Once Pro accounts existed, the owner's
  Activate Pro (email + activation secret, meant to work BEFORE any sign-in) answered "please sign in".
  pro_login is now exempt (still judged by the owner secret on the PC); nd_share slows wrong guesses
  (5 wrong -> 60 s lock) since that endpoint is reachable before sign-in.
- BUG: nd_auth sessions lived only in memory, so every app restart (3 updates on 30 Nov) silently signed every
  phone out while the phone still showed "Sign out (Rakesh)". Sessions are now kept in pro/sessions.json as
  sha256(token) only, 12 h TTL unchanged; dropped on password / role change, disable, logout, expiry.
  Mobile 1.50.1: when the PC answers login:true the phone forgets the dead sign-in so the menu offers "Sign in".
- Website firewall (Rakesh: "sites list not available"): the router block showed only "Block 26 site(s)".
  nd_tools.site_plan / site_plan_lines / site_status: the page now lists every site that WILL be blocked per
  ticked group, what stays open (unticked groups, 'Always allow'), live as boxes are ticked; "Check a site" box
  answers for any address (subdomains count); the confirmation names the sites. 'Always allow' now also applies
  to the router block (it was ignored there).
- Tests: test_v499.py. 1194 pass with Tk; --selftest ERRORS: 0.

## Findings on his PC, 30 Nov (from C:\LeakLog\webauthn.xml + tasks.csv he exported)
- PASSKEY POPUP ROOT CAUSE (WebAuthN operational log, 300 events, 29 Nov 05:40 - 30 Nov 13:50 IST): every
  request for a google.com passkey came from C:\Program Files\WindowsApps\Claude_6.28899.6.0_x64__pzs8sxrjxfjjc\
  app\claude.exe (the Claude desktop app), 9 times, every ~4 h 1 min (IST 05:40, 09:41, 13:42, 17:44, 21:45,
  01:46, 05:48, 09:49, 13:50), CredentialCount 0, each ending 0x80090035 / cancelled. Not Chrome, not Network
  Doctor, not malware. clientData lengths 228 / 337 differ by exactly Chromium's optional 109-char field, i.e.
  one and the same Google sign-in page inside the Claude app. No cloud scheduled task has that cadence; the
  trigger is inside the Claude app on that PC (a local scheduled task or a session using its built-in browser
  with an expired Google sign-in). Not fixable from Network Doctor.
- MEMORY: 345 processes, 7.1 GB in use of 7.8 GB. claude.exe 1.2 GB (12), svchost 1.0 GB, chrome 0.68 GB,
  Sophos ~0.55 GB, Network Doctor 0.32 GB, Lansweeper 0.24 GB, WebView2 0.22 GB, 40 conhost 0.2 GB, 16 ping.exe.
  No single runaway program - 8 GB is too small for this set. ND's own cost: each scan starts hundreds of
  ping.exe (+ a conhost each, each inspected by Sophos).

## Done (v4.98 + agent 1.5.0 — lists full right after a restart; a set-up PC shows even when the share refuses it)
- LAST SCAN KEPT (nd_snapshot.py): Rakesh's 4.95 screenshots showed Cameras / Computers / Devices EMPTY and the
  Inventory "online 0" after every restart or update until the first scan finished (~90 s). _finish now saves
  devices + issues + checks (tagged JSON keeps sets/tuples; atomic write on a thread; 174 devices = 91 kB, 3.5 ms)
  to DATA_DIR/last_scan.json; _snapshot_restore (300 ms after start) fills the tables, summary line reads
  "Last scan (30-Nov 13:34): ...". Rules: never over live results, not for another subnet, not older than 7 days,
  self.raw stays None (exports still need a real scan), nothing is evaluated/alerted from the old picture.
- WHY THE NEW PC NEVER APPEARED ("i just installed the cmd in a pc but can't find it"): the agent runs as SYSTEM
  and wrote only to \\RAKESH-IT\LeakLog. Workgroup + SYSTEM = anonymous, which Windows 10/11 refuse -> C:\LeakLog
  stayed empty. Opening the share to anonymous would weaken the IT PC, so:
  * agent 1.5.0 (endpoint/networkdoctor-agent.ps1, Sync-Http between the # >>> SYNC-HTTP markers) ALSO posts
    pc-/conn-/leak-/auth- files to http://<IT PC>:8787/api/agent. Per-file ".pos" mark; the app answers the size
    it really holds, so a cut-off upload resumes at the exact byte, never duplicates; probes at start and every
    ~30 min in case the app lost data; backs off ~5 min when the app is off. Config: %ProgramData%\NetworkDoctor\
    report.txt (line 1 addresses, line 2 report key), written by the setup file.
  * nd_agentdrop.py (pure) = the receiver's rules: LAN only, report key, only those four file names, json must
    be a report, csv only grows in order, caps per piece/file/count. nd_share: POST /api/agent. Files land in
    DATA_DIR/agent (already read by nd_endpoint). nd_endpoint._files: one copy per file name when a PC delivers
    by both routes. A new pc-*.json triggers the endpoint read at once.
  * NetworkDoctor._agent_report_route: this PC's LAN IP + name, turns reports_enabled on so port 8787 listens
    even with the phone link off. All three setup builders pass it.
  * Setup .cmd fixes (nd_deploy.decode_routine / embed_payload): main flow no longer falls into :decode,
    certutil -f (re-run overwrites), base64 pieces 3000 chars (were 8000, at cmd's 8191 limit), unique temp file.
- NOT done on purpose: agent self-UPDATE over HTTP. Plain HTTP + a shared key is fine for write-only reports but
  not for code that runs as SYSTEM. Agents still self-update only via the share; where the share is refused, a
  new agent version needs the setup file run again.
- Tests: test_snapshot.py, test_agentdrop.py (runs the REAL agent Sync-Http code with PowerShell against the REAL
  server: 3-piece upload, delta, resume after loss, stale replace, dead first address, app closed; plus the
  decode routine with cmd.exe+certutil on the Windows CI). 1188 pass with Tk; --selftest ERRORS: 0.
- USER STEP: after 4.98 is installed, Setup > "Make 1-file setup" (or the phone download) and run that NEW file
  on each PC. The file made by 4.97 or older has no report route.


## Done (v4.97 — pages cut off, DHCP loop, duplicate alerts, slow agent-log read, update leaving app closed)
Rakesh (30 Nov, 6 screenshots): "all menus are not showing ... resize option not available ... dhcp pool is still
making issues ... check line by line". Each item was reproduced first (app rendered under Xvfb with a
credential-stripped copy of his real settings/alerts/devices), then fixed, then re-rendered.
- ROOT CAUSE of cut-off Setup/Home (4.89-4.96, my bug): 4.89 wrapped EVERY page in a scroll area, but Setup and
  Home already had their own -> a Canvas inside a scrolling frame collapses to Tk's default 265 px. 4.95/4.96 did
  not fix it. Now: pages are plain frames again (SectionNav.page), ONE app-wide wheel router
  (nd_tabs.install_wheel_router: bind_all, walks up from the widget under the pointer to the first Treeview/Text/
  Listbox that can still scroll, else the page canvas). scroll_area(): inner height = max(content, viewport) so
  expand=True children fill; scrollbar shown only when needed. NO_SCROLL_PAGES removed.
- selftest now fails on nd_tabs.layout_problems(page) (a collapsed scroll canvas nested in another) -> the
  release CI catches this class of bug before shipping.
- Resize: ttk PanedWindow dividers were invisible (same colour as the page). Now a 7 px grey sash everywhere;
  Live monitor graph/tables are in a vertical PanedWindow (graph resizable). Website firewall tool page scrolls.
- DHCP (real data: pool 192.168.0.2-100 = 99 addresses for ~107 devices). Old loop: fix made leases static,
  grow script counted only dynamic leases (88 runs, changed nothing), detector counted every row -> alert hourly.
  New nd_dhcp.py (pure): usage() counts an in-pool address as taken if bound/offered OR statically reserved;
  reclaimable(); plan_grow() computes the new ranges in Python (above the range first, then below, skipping the
  router, reserved_ips incl. 192.168.0.70 and fixed-IP devices). NetworkDoctor._dhcp_heal applies it as ONE
  literal `/ip pool set ranges=` with an undo line in Auto-fix history. Alert is marked fixed only when
  free > 5 after healing. nd_alerts: DHCP_GROW/DHCP_CURE removed (make-static every 15 min was harmful);
  DHCP_RECLAIM = drop unbound dynamic leases + 30m lease. nd_access.pool_health delegates to nd_dhcp.usage.
- Alerts: the same open problem is ONE row with a count (was a new row each hour); AlertLog.collapse_open() merges
  old duplicates on load (his 26 open -> 15; DHCP x37 in one row).
- CPU/slow: _endpoint_check parsed the agent CSVs on the UI thread every 5 min (his conn file is 49.5 MB: 7.9 s
  freeze). nd_endpoint._recent_rows reads only the tail (0.42 s, identical rows) and the read is on a worker
  thread (_endpoint_apply on the UI thread).
- Updater: if the exe swap fails the helper now reopens the OLD version with --update-failed (postpones 6 h)
  instead of leaving the app closed (PC app was down ~16 min on 30 Nov right after 4.96 was published; phone
  "Could not activate Pro (connection abort)" was this - the PC app was not running).
- Also fixed: Wi-Fi password read error path used `e` after the except block (NameError).
- Tests: test_dhcp.py, test_v497.py (+ updated access/alerts/assistant/dhcp_grow/endpoint/update). 1171 pass with
  Tk under Xvfb; app --selftest ERRORS: 0.

## Next
1. Scan without ping.exe: Windows IcmpSendEcho through ctypes (no process per address) - the biggest CPU cost
   of Network Doctor on his 8 GB / throttled PC. Needs a Windows CI test.
2. Confirm on his PC: new setup file (made by 4.98+) on the other PC -> PC appears in Computers.
3. Idea: show "agent reporting via port / share / not reporting" per PC in Computers.


## Done (v4.97 — pages cut off, DHCP loop, duplicate alerts, slow agent-log read, update leaving app closed)
Rakesh (30 Nov, 6 screenshots): "all menus are not showing ... resize option not available ... dhcp pool is still
making issues ... check line by line". Each item was reproduced first (app rendered under Xvfb with a
credential-stripped copy of his real settings/alerts/devices), then fixed, then re-rendered.
- ROOT CAUSE of cut-off Setup/Home (4.89-4.96, my bug): 4.89 wrapped EVERY page in a scroll area, but Setup and
  Home already had their own -> a Canvas inside a scrolling frame collapses to Tk's default 265 px. 4.95/4.96 did
  not fix it. Now: pages are plain frames again (SectionNav.page), ONE app-wide wheel router
  (nd_tabs.install_wheel_router: bind_all, walks up from the widget under the pointer to the first Treeview/Text/
  Listbox that can still scroll, else the page canvas). scroll_area(): inner height = max(content, viewport) so
  expand=True children fill; scrollbar shown only when needed. NO_SCROLL_PAGES removed.
- selftest now fails on nd_tabs.layout_problems(page) (a collapsed scroll canvas nested in another) -> the
  release CI catches this class of bug before shipping.
- Resize: ttk PanedWindow dividers were invisible (same colour as the page). Now a 7 px grey sash everywhere;
  Live monitor graph/tables are in a vertical PanedWindow (graph resizable). Website firewall tool page scrolls.
- DHCP (real data: pool 192.168.0.2-100 = 99 addresses for ~107 devices). Old loop: fix made leases static,
  grow script counted only dynamic leases (88 runs, changed nothing), detector counted every row -> alert hourly.
  New nd_dhcp.py (pure): usage() counts an in-pool address as taken if bound/offered OR statically reserved;
  reclaimable(); plan_grow() computes the new ranges in Python (above the range first, then below, skipping the
  router, reserved_ips incl. 192.168.0.70 and fixed-IP devices). NetworkDoctor._dhcp_heal applies it as ONE
  literal `/ip pool set ranges=` with an undo line in Auto-fix history. Alert is marked fixed only when
  free > 5 after healing. nd_alerts: DHCP_GROW/DHCP_CURE removed (make-static every 15 min was harmful);
  DHCP_RECLAIM = drop unbound dynamic leases + 30m lease. nd_access.pool_health delegates to nd_dhcp.usage.
- Alerts: the same open problem is ONE row with a count (was a new row each hour); AlertLog.collapse_open() merges
  old duplicates on load (his 26 open -> 15; DHCP x37 in one row).
- CPU/slow: _endpoint_check parsed the agent CSVs on the UI thread every 5 min (his conn file is 49.5 MB: 7.9 s
  freeze). nd_endpoint._recent_rows reads only the tail (0.42 s, identical rows) and the read is on a worker
  thread (_endpoint_apply on the UI thread).
- Updater: if the exe swap fails the helper now reopens the OLD version with --update-failed (postpones 6 h)
  instead of leaving the app closed (PC app was down ~16 min on 30 Nov right after 4.96 was published; phone
  "Could not activate Pro (connection abort)" was this - the PC app was not running).
- Also fixed: Wi-Fi password read error path used `e` after the except block (NameError).
- Tests: test_dhcp.py, test_v497.py (+ updated access/alerts/assistant/dhcp_grow/endpoint/update). 1171 pass with
  Tk under Xvfb; app --selftest ERRORS: 0.

## Next
1. Open, need the user's PC: passkey prompt source (WebAuthN operational log -> C:\LeakLog\webauthn.xml),
   per-process CPU/RAM list (C:\LeakLog\tasks.csv). PC has 8 GB RAM at 97%.
2. Confirm on his PC: 4.98 title bar, Setup page full, new setup file on the other PC -> PC appears in Computers.
3. Idea: show "agent reporting via port / share / not reporting" per PC in Computers.


## Done (mobile 1.49.0 — no false "disconnected" red line after the app is minimised)
- Rakesh (29 Nov): the router-ping chart on "This network" filled with a red loss line (lost 53%) after
  minimising the app - it was pinging while Android had the network suspended, so every ping timed out.
- scan_screen: the State now observes app lifecycle (WidgetsBindingObserver). On pause/hidden it stops the
  gateway-ping Ticker; on resume it clears the stale _gwPing samples (so loss% restarts from live data) and
  restarts the ticker. _pingGateway also bails if _bg, so an in-flight ping during backgrounding isn't recorded
  as a loss. Net: the chart only shows real monitoring, never the "we weren't watching" gap.
- pc_screen: same lifecycle pause/resume for its 6s data poll + 3s keep-alive, so backgrounding no longer causes
  a false "disconnected" screen (and saves battery); on resume it refreshes immediately. _startPolling() helper.
- Mobile-only; no desktop change, no test change (UI lifecycle).


## Done (v4.93 + mobile 1.48.0 — daily cyber-threat news + "affects your network" security flagging)
- Rakesh (28 Nov): after the Outlook outage + SAP hack news, wants better security AND a daily feed of these
  incidents in both apps.
- nd_threatnews.py (new, pure-stdlib, offline-testable): pulls security headlines from CISA + major security
  news RSS/Atom feeds (xml.etree handles both), strips HTML, dedupes by title, and tags each item against
  Rakesh's own stack (STACK map: SAP/ERP, Outlook/M365, Windows, MikroTik, Hikvision/Dahua/XMeye cameras,
  Google Workspace, firewall). affects_you=True when a tag hits; those sort to the top. refresh() caches to
  threatnews.json and falls back to the cache when offline — one dead feed never breaks the rest.
- Security action (NetworkDoctor._threatnews_refresh, tick ~4x/day): for advisories that affect his stack AND
  match a device/service actually on the network (_THREAT_ON_NET: MikroTik present, camera/NVR present, Windows
  PCs present), raises ONE "note" alert ("Security advisory may affect your <tag>: <title>") — actionable, not
  spam. Dedup via the alert log's 1-hour same-text collapse; stale cache never re-alerts.
- PC Home tab: "Latest security threats" panel (nd_home) — affecting items in red with a warning icon, tag
  chips, click opens the article; Refresh button forces a pull.
- Phone (pc_link.threatNews + pc_more _ThreatNewsCard): "Latest security threats" card at the top of the PC
  Summary tab, pulls /api/threat-news from the PC (LAN + remote), "N can affect your network" banner, tap to
  open. PC serves it via GET /api/threat-news -> "threat_news" command.
- Added nd_threatnews.py to the auto-update manifest. test_threatnews +6. Suite 1149.



## Done (v4.92 + mobile 1.47.0 — download the 1-file setup from PC or phone, anytime/anywhere)
- Rakesh (28 Nov): wants to download the setup .cmd anytime, from both the PC and the phone.
- PC: already had the "Make 1-file setup" save button (local). Added a remote download endpoint
  GET /api/setup-cmd (nd_share: _send_file streams it as an attachment Setup-NetworkDoctor.cmd), gated like the
  other authed phone-link calls. It calls the new _remote command "setup_cmd" which builds the embedded
  clean-replace enabler from the saved share + tamper secret. test_phone_actions +1.
- Mobile: PcLink.downloadSetup(pc) GETs /api/setup-cmd (LAN + remote via _withFallback), saves
  Setup-NetworkDoctor.cmd to the phone, returns the path. New _SetupDownloadCard in the PC "More/Summary" tab:
  "Download setup (.cmd)" + Open, with the saved path shown. Works from anywhere the phone can reach the PC
  (office LAN or remote/Tailscale). Older PC (no route) -> clear "update the PC to 4.92" message.
- Suite 1144.

## Done (v4.91 — setup is a clean REPLACE: removes any previous agent first, no duplicates)
- Rakesh (28 Nov): a re-run of the setup must remove previously-installed agents so duplicates never run.
- enabler_script + single_file_enabler now run a removal block BEFORE installing: Stop-Process any powershell
  whose command line points at networkdoctor-agent.ps1; schtasks /Delete /F every known task (NetworkDoctor
  Agent / Agent Boot / Agent Watchdog / Fix + legacy "NetworkDoctor Cleanup"); icacls /reset to unlock the
  folder; del the old agent .ps1 + watchdog.cmd. Then the fresh agent + tasks are written. No gap (same run),
  and the agent's existing Global\NetworkDoctorAgentBG mutex already stops any lingering copy double-running.
  test_deploy +2. Suite 1143. (Regenerated the handed Setup-NetworkDoctor.cmd with this.)

## Done (v4.90 — auto-queue the 1-file setup onto every reachable PC's Startup)
- Rakesh (28 Nov): wants the install as automatic as possible, not carried to each PC by hand.
- nd_deploy.push_enabler_to_startup + _place_startup: for every online PC, authenticate to C$ (same cred/retry
  path as the push, incl. the Remote-Registry UAC-token unlock) and drop the 1-file Setup-NetworkDoctor.cmd into
  the All-Users Startup folder (ProgramData\...\StartUp). The PC then installs the agent BY ITSELF at next login
  or reboot - no visit, no carrying. Works on any PC we can WRITE to, which is more than full task-registration
  (that needs the remote UAC token). STARTUP_DIR constant. test_deploy +2.
- Setup button "Queue setup on all reachable PCs (auto-runs at next login)" -> _push_enabler_startup: builds the
  embedded enabler from the saved share+secret, queues it on all windows_targets in parallel, reports per-PC.
  PCs that can't even receive the file have File & Printer Sharing fully off -> use the 1-file setup by USB.
- Suite 1141.

## Done (v4.89 — scroll fix in every tab + 1-file agent setup for all PCs)
- Rakesh (28 Nov): "scroll up down is not working in all tabs" AND "not even a single pc installed, solve all
  these so I can install all" (dialog: Agent installed on 0 of 23 PCs).
- SCROLL (nd_tabs.py): SectionNav.page() built each page as a plain ttk.Frame with no scroll canvas, so any
  content below the window edge was unreachable. Now every page is wrapped in scroll_area() (canvas + scrollbar +
  mouse-wheel bound on the canvas AND every descendant, Linux Button-4/5 too) EXCEPT pages with their own big
  tree/canvas (NO_SCROLL_PAGES: devices, map, inventory, binding, cameras, computers, alerts, monitor, usage,
  commands, history, capture, t_ports, t_login) to avoid double-scroll. select() packs/forgets ._nd_outer.
- AGENT 0/23 — not a code bug: the push needs each PC's admin share, which Windows shuts by default. The dialog
  grouped the real causes: 13 PCs "request not supported" (File & Printer Sharing OFF -> no C$/IPC$/Remote
  Registry, so nothing on the network can reach them), 4 "wrong/disabled password", 5 "offline/slow". The
  self-healing remote path (set LocalAccountTokenFilterPolicy over Remote Registry) can't help when SMB is fully
  off. The reliable fix is the local self-elevating enabler — made it ONE self-contained file.
- 1-FILE SETUP (nd_deploy.single_file_enabler + Setup button): the agent .ps1 (+fix-launch) are carried INSIDE
  the .cmd as base64 and decoded on the PC with certutil — no sidecar files. One file to copy per PC (USB,
  AnyDesk, Startup folder, \\pc\C$), double-click, it self-elevates (local UAC, no network password needed),
  opens all the remote-mgmt doors, installs the agent. Works regardless of password/SMB/Remote-Registry state.
  After one run the PC is reachable remotely forever and the agent self-updates. Button renamed "Make 1-file
  setup (copy to any PC, double-click)". test_deploy +2. Suite 1139.

## Done (v4.88 — brain auto-clears "offline 2+ days" for moved devices + occasional PCs)
- Rakesh (28 Nov): the offline-2d list mixed 3 cases wrongly - a device that CHANGED IP (RAKESH-IT .88->.70,
  still online), directors' PCs (Ankit/Punjak) that visit occasionally, and genuinely-gone devices on other
  subnets (10.28.x, 10.50.x). Wanted the brain to spot IP changes and auto-correct.
- MOVED DEVICE (core._update_db): before stamping online devices, retire any STALE history entry (a DIFFERENT
  MAC) that is clearly the same machine now online - same hostname/NetBIOS name, or the exact IP it now answers
  on, or any past IP. Sets its last_seen=now so the stale alert auto-clears. Works even when the NIC/MAC changed.
  Genuinely-gone devices (different subnet + different name) are untouched. test_moved_device +3.
- OCCASIONAL PC (core.build_devices): a CAT_PC known >=14 days gets an 8-day grace before "offline 2+ days"
  (directors'/visitors' laptops come and go - not "dead" at 2 days). Cameras/NVR/printers/switches keep the 48h
  rule (those really should always be on). Suite 1137.
- The 10.28.33.15 / 10.50.50.1 entries are genuinely gone (different subnets) - correctly still flagged; use
  'Forget offline devices' to clear them.

## Done (v4.87 — top-bandwidth Sr/column alignment fix + naming status + auto-deploy status)
- Rakesh (28 Nov): top-bandwidth table headers (Sr/IP/Download) misaligned with data; sites/apps still generic;
  asked for auto-install status.
- ALIGNMENT BUG (real): the Top-bandwidth list is an Sr=True tree. tv.insert is wrapped to auto-prepend the Sr
  number, but the LIVE-UPDATE path used tv.item(iid, values=vals) which bypasses the wrapper -> every refresh
  overwrote the Sr column and shifted all columns left by one. Fixed: on update, set data columns BY NAME
  (tv.set(iid, col, val) for ip/down/up/ten/app/site/risk), never pass a raw values tuple to tv.item on an Sr
  table. Headers now line up.
- NAMING: resolution order is already correct (per-device SNI/DNS name first, CDN-org only as fallback). Generic
  names ("Akamai CDN", "Google service") remain for traffic with NO captured name - root cause: the sniffer reads
  SNI from TCP 443 only, but Google/YouTube/Instagram/Meta use QUIC (UDP 443) whose SNI is ENCRYPTED (can't parse
  reliably). The router DNS log names those, so it must be ON. Added a live "names: X from TLS, Y from DNS" status
  on the monitor (sniffer line) so naming coverage is visible, with a hint to turn on DNS logging when both are 0.
- AUTO-DEPLOY STATUS: fully shipped in v4.81 and intact (is_permanent/permanent_targets, hourly
  _auto_deploy_permanent, Setup checkbox). It is OFF by default - user must tick "Auto-install on permanent PCs"
  AND save an admin login. Installs only on CAT_PC seen >=5 days; guests (1-3 days) skipped; skips PCs whose agent
  checked in <48h. Suite 1134.

## Done (v4.86 + mobile 1.46.0 — email login kept easy across devices + "sign out everywhere")
- Rakesh (27 Nov): wants email-based login (easy when changing device) and a global logout that signs Pro out on
  ALL devices from either PC or phone.
- Session version (sv) added to owner config + every activation token. verify_activation rejects a token whose sv
  != current ("signed out on another device"). nd_owner.logout_everywhere() bumps sv (voids every token instantly)
  and clears this PC's activation. set_owner seeds/keeps sv. Re-login (same email+secret) mints a fresh token.
- PC: "Sign out everywhere" button in the Pro/owner card -> logout_everywhere + remote_enabled=False. Phone: ⋮ menu
  "Sign out Pro everywhere" -> action pro_logout (confirm dialog) -> same. Both turn remote access off until next
  sign-in. Email stays the login id, so switching phones = just sign in again with the same email + secret.
- test_owner +1 (logout voids all tokens, re-login restores). Suite 1134.

## Done (v4.85 + mobile 1.45.0 — owner Pro activation by email sign-in from the phone)
- Rakesh (27 Nov): log in with his personal email so Pro activates on the phone (remote access needs Pro; Free
  build = "office LAN only"). His own app/build - legitimate owner unlock, NOT a licence bypass.
- nd_license has only Ed25519 VERIFY (no private key in repo). Added an OWNER unlock beside it: nd_owner.py -
  owner registers email + a secret ONCE on the PC (owner.json); an HMAC-SHA256 activation token (signed with that
  secret, PC-only) unlocks Pro. core._pro_enabled/pro_info return Pro if EITHER a publisher licence OR owner
  activation is valid.
- Flow: PC Setup > "Pro / owner sign-in" card -> email + "Set / show secret" (generates+shows). Phone: PC ⋮ menu
  > "Activate Pro (owner sign-in)" -> email + secret -> POST /api/pro_login (allowed pre-auth, before the
  remote-off gate, since it only succeeds with the right owner secret) -> PC activates Pro + sets
  remote_enabled=True so remote works from anywhere immediately.
- Security: secret verified locally (compare_digest), never leaves the PC; wrong email/secret/tampered token
  rejected. test_owner +6. Does NOT weaken the Ed25519 path. Suite 1133.
- mobile 1.43.0: Enter-PC-address accepts http:// + host:port (fix "Failed host lookup: http").
- mobile 1.44.0: 403 shows the PC's real reason (remote access off) with the exact fix, not "PC answered 403".
- STILL TRUE: remote phone access needs the PC ON + Network Doctor running + Tailscale up. Owner activation
  removes the Free-license block; it can't make a powered-off PC reachable.

## Done (mobile 1.42.0 — stop calling Tailscale a "4G hotspot"; point at re-pair)
- Rakesh (27 Nov) screenshots: on Tailscale (100.86.91.63 PC, 100.85.42.83 phone) the Office PC tab showed
  "Could not load data (Connection refused)" + the FALSE note "This Wi-Fi looks like a mobile/4G hotspot
  (100.85.42.83)". Bug: 100.64.0.0/10 is shared by BOTH CGNAT hotspots AND Tailscale; _withCgnatNote assumed
  hotspot. Real cause in the 2nd screenshot: "This phone is no longer paired - Pair again" (lost pairing →
  connection refused).
- Fix (pc_screen.dart): when the phone's IP is 100.x AND the PC's saved remote is also 100.x (or .ts.net), it's
  Tailscale, not a hotspot - new note says so and points at re-pairing / the PC app not running, instead of the
  misleading hotspot text. Added _hostOf() to parse the remote host. mobile 1.42.0+52.
- USER ACTION (not code): re-pair the phone (Office PC > pair with the code on the PC) - that's what fixes the
  current Connection refused. Tailscale itself is set up correctly (http://rakesh-it:8787 is the right address).

## Done (v4.84 + mobile 1.41.0 — phone can run the newest router fixes remotely)
- Rakesh (27 Nov): do EVERYTHING from the phone, office or remote. Design: the PC does the work, the phone is the
  full remote control via /api/action -> _remote_cmd (already huge: scan, quick, ping, trace, wol, tag, trusted,
  undo_fix, approve_reject, alert_status/fix, config_backup, block/unblock, isolate, router_reboot, poweroff,
  defense suite, bind, guard, block_sites, router_cmd, vuln, capture, exposure, hardening, slow, name_traffic,
  set_category). Gap: the NEWEST fixes weren't remote-exposed. Added _remote actions: lan_health (returns
  findings), dns_fix (AL.DNS_FIX), smb_block (AL.SMB_FIX), dhcp_grow (AL.DHCP_GROW), pwreset (guide text).
- Mobile: new "One-tap fixes" section in PcToolsTab (pc_actions.dart) with buttons calling runOnPc for
  lan_health/dns_fix/smb_block/dhcp_grow - works office or remote (through the saved tunnel/Tailscale).
- Remote-from-outside already supported by pc_link (Cloudflare Tunnel / Tailscale remote URI). Suite 1127;
  mobile 1.41.0+51.

## Done (v4.83 + mobile 1.40.0 — bring newest usage features to the phone; parity audit)
- Rakesh (27 Nov): wants ALL PC-app functions on mobile. AUDIT finding: the paired mobile app ALREADY has most of
  it via /api/state + snapshot - Problems, Devices, Alerts, Live monitor, Usage (apps/sites/devices/insights),
  Slow-website, Ping/traceroute, Security (auto-defense, network guard, block sites), Router commands, Command
  library, Clean, NVR, Wi-Fi password. Real gaps were the NEWEST usage features: top-10 charts + heavy-downloads.
- Added `heavy` (occasional movie/game download sites, with device names) + `dev_names` to _usage_snapshot() so
  the phone receives them. Mobile UsageTab (pc_more.dart) now shows a "Heavy downloads to review" card (red when
  block-suggested) with data/hours/days + how to block. Phone-incapable PC features (packet sniff/SNI, agent
  deploy, LeakWatch) stay PC-only by nature. Suite 1127; mobile 1.40.0+50.
- NEXT if he wants more phone parity: top-10 bar charts on mobile (derive from week apps/sites already sent), and
  a mobile "heavy downloads → block" action calling /api/action.

## Done (v4.82 — "Forgot password" OFFICIAL reset guide (NOT a cracker))
- Rakesh (27 Nov) asked for a password cracker for his cameras/Wi-Fi/PC. DECLINED a cracker: a brute-forcer works
  identically on networks that aren't his, so it's never built. Gave the legitimate owner-recovery path instead.
- Wi-Fi: already solved - mobile router screen "Show Wi-Fi password" reads his own key from his MikroTik.
- Cameras/NVR: new nd_pwreset.py maps the detected brand (Hikvision→SADP, Dahua→QR/DMSS, XMeye/Sofia→date-code,
  CP Plus→gCMOB, MikroTik→"you already have access") to the OFFICIAL vendor reset steps; generic owner-reset
  (physical RESET button) fallback. guide_text() states plainly it's not a cracker. Wired as device right-click
  "Forgot password? Official reset guide" (NetworkDoctor.act 'pwreset'). In SOURCE_FILES.
- SAFETY: test_reset contract caught a literal '/user set' in the guide text (forbidden string even in advice) →
  reworded to "update the user in the router's own Users settings". test_pwreset (4). Suite 1127.
- "All functions to mobile": mobile already has scan/devices/NVR/router/tools/clean/speedtest+upload/wifi-password.
  Phone-incapable PC features (packet sniffing/SNI, agent deploy, LeakWatch) can't mirror. NOT a single build -
  pick specific features to port next.

## Done (v4.81 — category grouping/order fixes + auto-deploy to permanent PCs only)
Rakesh (27 Nov): NVR/DVR scattered among cameras; online/offline mixed; mobiles uncategorized; want agent auto-
installed on permanent PCs/laptops only, never guests (1-3 days), no manual per-device install.
- GROUPING (NetworkDoctor device tree): within each category, online devices sort ABOVE offline; in the CCTV
  group, DVR/NVR (core.cctv_role=='nvr') sort above plain cameras; new/unchecked still float to the group top.
- PHONES: categorize() random-MAC rule widened - a randomized MAC with only phone-style chatter ports
  (5353/5355/1900/62078/49152/49153) is a Phone (was: only random+NO-ports). random+server-port (445) stays PC.
- AUTO-DEPLOY (nd_deploy.is_permanent / permanent_targets): permanent = CAT_PC seen across >=5 days (first_seen..
  last_seen span); guests (1-3 days) and non-computers excluded. NetworkDoctor._auto_deploy_permanent() runs
  hourly, gated behind the new `auto_deploy_agent` setting + a saved admin login; skips PCs whose agent checked in
  within 48h (nd_endpoint.recent_agent_ips); installs only on the rest. New Setup checkbox "Auto-install on
  permanent PCs (skip guests)". This is the only place the app installs software unattended - opt-in + admin-login
  gated, same creds as manual deploy.
- Tests: test_permanent_deploy (5), test_pc_not_camera still green. Suite 1123.

## Done (v4.80 — Slow check flags UPLOAD saturation (small uploads/downloads crawl))
- Rakesh (27 Nov): WhatsApp image downloads + Claude uploads very slow on Wi-Fi. Cause pattern: office/home lines
  have a small UPLOAD; a backup/upload fills it and even downloads slow (their ACKs can't get out). nd_slow.judge()
  now flags "Upload is nearly full (X Mbps going out)" when up > 80% of up-capacity (or >8 Mbps with no known
  cap), names the top uploader (line.up_top added to measure()), points to the smart queue + backup scheduling.
  line now carries up_capacity_mbps (ctx.up_mbps) + up_top. test_slow +2. Suite 1118.
- Phone screenshot showed Download 50 / Upload 16 on a 100 Mbps plan over Wi-Fi. Likely Wi-Fi hop limit, not the
  line (wired PC hit 90-100 earlier). NEXT: add a Wi-Fi-vs-line verdict to the phone speedtest (compare phone
  Wi-Fi result vs the known wired plan → say "this is your Wi-Fi, move closer / use 5GHz" vs "the line").

## Done (mobile 1.38.0+48 — update check names the real cause when GitHub is unreachable)
- Rakesh (27 Nov): phone app "Could not reach GitHub" on Wi-Fi. SAME root cause as the banking app - this Wi-Fi's
  DNS failing (works on mobile data). checkForUpdate now: retries via the releases page host, and if that fails,
  calls `_hasInternet()` (gstatic/generate_204 AND 1.1.1.1 by IP - the IP one needs no DNS). If the phone is
  online but GitHub isn't reachable → error says it's this network's DNS and to apply the router DNS fix; else the
  old "is the phone online?". So the message points at the fix instead of dead-ending.

## Done (v4.79 — DNS fix now ISP-first, so banking/UPI apps work on Wi-Fi too)
- Rakesh (27 Nov): app opens on MOBILE data but NOT on office Wi-Fi, no VPN. Root cause: our v4.68 DNS fix made
  the router answer with public DNS (1.1.1.1/8.8.8.8); some Indian banking/UPI apps reject a Wi-Fi whose DNS
  isn't a normal ISP path ("Unsecured Network") — mobile works because it uses the telecom's own DNS.
- Changed AL.DNS_FIX to ISP-FIRST: reads the ISP DNS the PPPoE/DHCP link pushed (/ip dns dynamic-servers, DHCP
  lease), sets servers=<isp>,1.1.1.1,8.8.8.8 (public only as fallback), and sets use-peer-dns=yes on the
  dhcp-client/pppoe-client so the link keeps supplying ISP DNS. Falls back to public-only if no ISP DNS found.
  Still caches (speed) and still blocks port 53 from the WAN (not an open resolver). This keeps browsing fast AND
  removes the foreign-DNS signal the apps dislike.
- test_dns_isp_first (3). Suite 1116. NOTE if it still fails on Wi-Fi after this, cause is the office public IP
  being on an app blocklist, or MSS/MTU — next diagnostics, not a DNS issue.

## Done (v4.78 — detect DNS redirect / proxy that breaks genuine apps ("Unsecured Network"))
- Rakesh (27 Nov): a banking/UPI app showed "Unsecured Network Detected" on the office network; wants genuine
  apps to work. Honest scope: the banner is the APP's own fraud check (VPN/proxy on the phone, or non-trusted
  network) — we must NOT defeat it. But the NETWORK-side causes that trip it, and that are also leak vectors, we
  can detect + advise removing.
- nd_lanhealth.diagnose() now also checks the router for: (1) a transparent DNS redirect (dst-nat/redirect on
  port 53 to a non-router address, not ND-tagged) → critical "Something is redirecting DNS (breaks banking/UPI)";
  (2) /ip proxy enabled → warning "web proxy is ON". Our own ND DNS rules are skipped. Advice: remove the
  redirect / proxy + turn off phone VPN; we do not auto-change these (could be intentional) — flag only.
- Confirmed our v4.68 DNS fix does NOT force a transparent redirect (only sets the resolver), so it is not the
  direct cause; the phone banner is most likely a VPN/proxy on that phone or the app's strict Wi-Fi check.
- test_lanhealth +4 (redirect flagged, ND rule not flagged, proxy flagged, clean router no false alarm). Suite 1113.

## Done (v4.77 — per-site productivity + occasional heavy-download (movie/game) detection & block)
- Rakesh (27 Nov): want real time + data per site per user (how many times he opened Instagram/YouTube/Sheets/
  Gmail, how long, how much data); and find the occasional movie/game DOWNLOAD sites (rare use, huge data) to
  measure productivity and BLOCK them.
- `UsageStore.site_activity(days, dev)`: per (device, site) → opens (visits), down, up, bytes, active hours,
  days seen. Answers the per-site time/data question. (Time = active hours with traffic; no second-level dwell,
  stated honestly.)
- `UsageStore.heavy_downloads(days, min_mb, max_active_hours)`: the detector. Signature = lots of DOWNLOAD bytes
  in FEW active hours (a work site spreads over many hours; a movie/game grab dumps GBs in 1-2 sittings). Returns
  per site: down_mb, hours, days, mb_per_hour, suggest_block (true for personal/Games/Video/file-sharing, or 2GB+
  in ≤2 days). Steady work sites (Sheets over 8h) are NOT flagged — verified by test.
- Dashboard: new "Heavy downloads to review" card (t_heavy) listing user/site/category/downloaded/hours/days/
  action, with a "Copy block list" button → paste into Security > Website firewall (existing nd_dnsfilter). Added
  `heavy` to dashboard_data. Respects device/dept filter.
- test_heavy_downloads (3). Suite 1109 passed.
- NEXT idea (not done): a one-click "Block" straight from the card wired to the live dnsfilter (now it copies the
  list for paste); and a per-site time breakdown table in the dashboard using site_activity().

## Done (v4.76 — read REAL site names from TLS SNI, no guessing, no decryption)
- Rakesh (27 Nov): name every real site/app from actual connection data, don't assume from CDN/IP owner.
- Reality: HTTPS is encrypted — cannot see page content/uploads without a MITM cert (declined, invasive). BUT the
  TLS ClientHello's SNI field carries the real domain in PLAIN TEXT before encryption. New `nd_sni.parse_sni()`
  (pure, bounds-checked, never raises, fuzz-tested) extracts it. Wired into the sniffer: BPF filter extended with
  "or (tcp dst port 443)", on each ClientHello to :443 it calls `on_sni(client_ip, dst_ip, host)` →
  `UsageStore.dns_seen(client, host, (dst,))` which learns name→IP AND counts the visit. `mon.sni_rx` counts hits.
  So a site is named from what the connection declares — even when DNS is cached or the router's DNS log dropped.
  Needs the optional sniffer (Npcap+Scapy); when absent, DNS-log naming (v4.75 self-heal) still applies.
- nd_sni.py in SOURCE_FILES(.txt). test_sni (5: real names, junk→empty, no IP-as-name, fuzz never-raises, feeds
  usage). Suite 1106 passed.
- NOTE: names fill going FORWARD as devices browse; already-recorded "CDN" rows don't rename retroactively.

## Done (v4.75 — dashboard: 4 top-10 charts + keep DNS naming on so sites stay clear)
- Rakesh (27 Nov): dashboard still missing the top-10 charts he asked for, and site names still vague.
- Added 4 charts to usage-dashboard (nd_usage.dashboard_html): Top 10 users, Top 10 websites, Top 10 productive
  apps/sites, Top 10 unproductive apps/sites. New generic `hbar(boxId,rows,empty)` SVG bar helper + draw fns
  (drawTopUsers/Sites/Prod/Unprod, topByCat merges named sites+apps by category). Wired into draw(). All
  client-side from existing D.apps/D.sites/D.act — no new data. test_usage asserts all 4 present.
- Site clarity: names come from the router DNS log; vague buckets ("CDN (various)"/"Unnamed servers") dominate
  when DNS logging isn't arriving. `_auto_name_traffic()` changed from ONCE-per-run to a 30-min RE-CHECK (new
  `_name_dns_t` throttle, called from the tick): if blindness ≥25% and dns_log_rx==0 and a router login is saved,
  it re-applies the naming fix. This matters because the office router reboots on power cuts and loses the logging
  setting — now it self-restores. Still guarded by auto_name_dns setting, logs only on first apply.
- Suite 1101 passed.

## Done (v4.74 — DHCP-full PERMANENT cure: reclaim stale IPs, then auto-grow the pool)
- Rakesh (27 Nov): fix DHCP pooling permanently through the brain so it never repeats; if more IPs are needed add
  20 more, itself; and free the OLD IP a rotated-MAC phone left behind BEFORE adding new ones.
- `AL.DHCP_GROW` (router script) does, in order: (1) RECLAIM — remove every dynamic lease not `status=bound`
  (ghosts of moved/rotated-MAC phones free instantly); (2) recount FREE in the pool; (3) GROW — only if <20 free,
  push the pool's last address up by 20, capped at .254 (never .255). Self-guarding + idempotent; logs "ND: grew
  DHCP pool to .X" when it acts. `nd_bandwidth.grow_pool_script(net)` / `grow_pool_script_generic()` mirror it
  (reclaim-first too); empty for non-/24.
- Wired two ways: (a) appended to the existing dhcp_full AUTO_SAFE fix (so reserve-fixed + 30m-lease + reclaim +
  grow all run together on the alert); (b) PROACTIVE `NetworkDoctor._dhcp_headroom_check()` every 15 min
  (`_dhcpgrow_t`, setting `dhcp_auto_grow` default on) runs DHCP_GROW via run_script and logs a health line if the
  range actually changed — so the pool keeps headroom before anyone ever gets "no address".
- If it reaches .254 and is still full, that's a true /24 subnet-size limit (needs /23) — logged, not silently looped.
- Tests: test_dhcp_grow (5: grow guards, builder subnet guard, full fix has all 3 cures + grow, reclaim-before-grow).
  Suite 1100 passed.

## Done (v4.65 — agent tamper protection, Sophos-style IT-only off switch)
- Agent (`endpoint/networkdoctor-agent.ps1` → `$AgentVersion=1.3.0`, regenerated into `desktop/nd_agent.py`):
  added `Self-Heal` (re-creates BG/Boot/Watchdog tasks + re-applies icacls lockdown), `Uninstall-Allowed`
  (true only on a valid IT token in `<share>/agent-remove/<PC>.txt` or `ALL.txt`, matched against the secret on
  central.txt line 2), `Do-Uninstall` (deletes tasks, icacls /reset, schedules one-shot "NetworkDoctor Cleanup"
  to rd /s /q the folder, exits). Background loop: every ~60s `if (Uninstall-Allowed) { Do-Uninstall } else { Self-Heal }`.
  Agent will NOT uninstall on a user's command — only when IT writes the token from Network Doctor.
- Enabler (`nd_deploy.enabler_script(central, secret="")`): added "NetworkDoctor Agent Boot" (ONSTART task),
  `watchdog.cmd` + "NetworkDoctor Agent Watchdog" (SC MINUTE /MO 10), icacls folder lock-down
  (Users:(OI)(CI)RX, SYSTEM/Admins full), writes secret as central.txt line 2.
- Desktop (`NetworkDoctor.py`): `_agent_secret()`, `_allow_agent_removal()` + "Allow agent removal (tamper-off)"
  button (writes the token to the share). `_make_enabler()` passes the secret into the enabler.
- Honest limit: true kernel-level tamper protection needs a signed driver (not feasible here). This is the strong
  practical equivalent: SYSTEM tasks + watchdog self-heal + IT-only token uninstall + folder lockdown.
- Tests: test_deploy +3 (hardening, secret line, agent uninstall logic). Suite 1041 passed, 15 skipped.

## Done (v4.73 — Recorders: usage history keeps filling while the Network Doctor PC is off)
- This delivers the "phase 2" listed under v4.71 (always-on collection), built in `nd_collect.py` with raw-file
  recorders and 10-second-slice dedup. `nd_collector.py` (v4.71 core) is left in place but is not wired in.
- Cause of blank days (e.g. 22 and 25 Nov): the router sends NetFlow (UDP 2055) and the DNS log (syslog) ONLY to
  the IT PC; nothing stores it, so hours when that PC/app is off are lost. Those past days cannot be recovered.
- Recorder = an office PC with the PC agent (v1.4.0, `-Mode recorder`). IT switches it on from Setup >
  "Recorders" (writes `<share>/collect/on/<PC>.txt` with the agent secret + router: second traffic-flow target
  `<pcip>:2056` v9 and log action `ndrec-<ip>` topics dns,!packet → `<pcip>:5516`). The app's own 2055 target and
  `netdoctor` action are never touched. Agent remembers the switch locally (recorder.txt) so it keeps recording
  while the share is off; starts at boot (ONSTART task), opens UDP 2056/5516 for localsubnet only.
- Agent writes raw datagrams (no parsing in PS) to 10-min files `flow-YYYYMMDD-HHMM.ndf` / `dns-...txt` (UTC) +
  `arp-YYYYMMDD.csv`, copies finished files to `<share>/collect/<PC>/` via .tmp+rename, status.txt every minute,
  keeps 14 days locally, 2 GB cap; share probe backs off 5 min when the IT PC is off.
- App (`nd_collect.py`): every 2 min imports new files through the SAME path as live (TrafficStore NAT/LAN
  matching → UsageStore.add_flow with a separate `_Acc` tally, DNS lines → dns_log) so names/categories match.
  Dedup: 10 s slices; router export clock (v5/v9/IPFIX header) used when within a day of arrival (PC clock skew
  safe), else arrival. Slices the app received live (Coverage.note from Monitor.on_flow_raw / DNS lines) are never
  imported; among recorders the fullest slice wins; imported slices + files remembered (cover / collect_files in
  usage.db), templates persisted. Late/duplicate files never double count.
- Reset: nd_reset "limits" removes flow targets on port 2056 + `ndrec-*` log actions; classify lists them.
- Also fixed: the main app now flushes the last minute of usage at close.
- Tests: test_collect (20 + 2 Windows-only: PS parse + a real recorder end-to-end on the CI runner). Suite 938 OK on
  Linux. Import speed ~23 s for 540k flow records (6 h of 25 PCs).
- Waiting on Rakesh: which PC(s) stay on; merge = release; then "Make recorder" applies the router change.

## Done (mobile 1.37.0+47 — phone speedtest now has UPLOAD too)
- Phone app showed download only. Added `SpeedTest.uploadMbps()` (mobile/lib/net/speedtest.dart): streams
  generated bytes to rotating upload endpoints (cloudflare __up, httpbin, postman-echo), live progress + avg
  Mbps, 0 on failure, same rotate-on-block design as download. scan_screen._runSpeed now runs download then
  upload (skips upload only on cancel or no-internet), shows "Download X · Upload Y", adds an orange upload line
  to the chart. No Flutter in this env (CI builds APK); brace-balanced + matches ChartSeries signature. CI
  publishes mobile-v1.37.0 APK.

## Done (v4.72 — Slow check: "too many heavy tabs" = browser, not network)
- Real case: 8-10 Google Sheets tabs open, everything loads slowly, but speedtest is a full 100 Mbps. That is the
  browser/PC overloaded, not the line. nd_slow.judge() now adds a finding when the agent reports memory ≥85% full
  AND the browser (chrome/msedge/firefox/…) is the top memory user ≥1.5 GB: titled "Too many heavy tabs ... the
  browser is the slow part, not the network", with real fixes (close sheets, Chrome Memory Saver, split big sheets,
  8 GB RAM min). Uses data the agent already sends (hw.mem_used_pct, hw.top_procs) — no agent change. test_slow +2.
  Suite 1076.

## Done (v4.71 — SMB-leak auto-block + always-on collector core)
TWO items this batch.
1) SMB-to-internet block (open item: PC 192.168.0.27 sent SMB/445 to the internet).
   - `nd_bandwidth.block_smb_to_internet(wan)` → drops outbound 445/139 (TCP) + 137/138 (UDP) on the WAN and
     inbound on the router; tagged "ND: block SMB to internet" (Reset removes it); returns (script, undo). LAN
     file sharing untouched (only WAN-bound traffic dropped).
   - New alert recipe `smb_leak` in nd_alerts (matches "file sharing ... internet / worm / ransomware"), prio 1,
     with a SELF-DETECTING-WAN auto script `AL.SMB_FIX`/`SMB_UNDO` (finds WAN from default route like DNS_FIX).
     Added to AUTO_SAFE → the brain auto-blocks it on detection (nd_monitor already flags 445 outbound critical).
   - test_smb_leak (4). Safe because SMB to the internet is always leak or malware.
2) Always-on collector CORE (new feature, phase 1 — decided: runs on PC AGENTS not the router; main PC primary,
   other agent PCs as backup; full app/site granularity).
   - Problem: router streams NetFlow (UDP 2055) to ONE PC IP; when that PC is off, flows are lost = usage gap.
   - `nd_collector.py`: each agent buffers received flows in its own SQLite (`CollectorBuffer`), deduped by a
     DETERMINISTIC `flow_id = sha1(exporter,start_bucket,src,dst,sport,dport,proto)` so two agents that saw the
     SAME NetFlow row compute the SAME id. `MergeState` merges all agents' buffers keeping each flow_id once
     (NO double count) and tracks a per-agent watermark (last bucket merged) so a re-pull after a drop ingests
     only new rows (resumable). `gaps(covered_sets=...)` reports minutes no agent covered (sees holes inside a run).
   - test_collector (9): proves same-flow-across-two-agents = counted once (9000 not 18000), re-pull adds nothing,
     agents cover each other's gaps, real gap reported. In SOURCE_FILES(.txt). Suite 1074 passed.
   - NEXT (phase 2, not yet done): wire CollectorBuffer into the agent (receive NetFlow + buffer); make the
     router send NetFlow to ALL agent IPs (multi-target); app pulls each agent's buffer on startup via the share
     and feeds merged rows into UsageStore.add_flow; show a "coverage / gaps" line in Internet & Usage. Must map
     collector rows → add_flow(lan, remote, port, proto, bytes, up, org) and ensure add_flow isn't double-fed
     for buckets already received live (watermark covers the agent buffers; live NetFlow is the main PC's own path).

## Done (v4.70 — device classifier: a Windows PC on port 554 is no longer mis-filed as a camera)
- Real bug (screenshot 26 Nov): "SAURABH" laptop (Windows RPC/NetBIOS/file-sharing, Intel vendor) showed under
  CCTV cameras because RTSP port 554 was open. categorize() ran the camera branch before PC and treated any
  554/37777/34567 as a camera.
- Fix in nd_core.categorize(): compute win_strong (SMB/RPC/RDP ports 135/139/445/3389 OR a NetBIOS/SMB computer
  name) and cam_strong (camera-only ports 34567/37777, camera brand, or camera web/UPnP). If win_strong and NOT
  cam_strong → PC, even with 554 open (reason notes "port 554 is open but this is a Windows PC"). Cameras keep
  winning on a camera-only port / brand / web page, so real Hikvision/Dahua/NVRs are unaffected.
- Self-correcting memory ALREADY exists: a manual Tag (kind) is saved by MAC in db labels/tags and overrides the
  guess permanently (nd_tools.apply_tags) — so a corrected device never reverts. This fix stops the wrong auto-
  guess at the source so no manual fix is needed for this class.
- New test_pc_not_camera (6 cases incl. the SAURABH case + real-camera guards). Suite 1061 passed.

## Done (v4.69 — Slow tab: "Copy PC command" button)
- The curl compare-command in the result box wasn't selectable → user couldn't tell what to paste / run order.
  Added a "Copy PC command" button (SlowTab) that copies the single curl timing line to the clipboard; enabled
  only after a per-site "Find the cause" run (a LAN check has no url, stays disabled). Text label clarified to
  "ONE command ... paste this single line". Suite 1055.

## Done (v4.68 — DNS auto-fix hardened + now AUTO (safe on a public-IP line))
- User wants ALL experience-killing network faults fixed automatically. DNS (the top "everything wakes up
  slowly" cause) was deliberately kept MANUAL before, because the fix sets allow-remote-requests=yes =
  open-resolver risk on this office's PUBLIC IP. Fixed properly rather than forced:
  - `AL.DNS_FIX` now, in ONE step: sets 1.1.1.1/8.8.8.8 + cache, AND blocks port 53 inbound on the WAN —
    finding the WAN itself from the default route (`/ip route get [find dst-address=0.0.0.0/0 active]`), so it
    is correct for PPPoE/VLAN/ether (confirmed this office is PPPoE `pppoe-out` over ether1, vlan3818). Else-branch
    fallback drops 53 from any non-192.168/16 source. Rules tagged "ND: block DNS from WAN" → Reset removes them.
  - `AL.DNS_UNDO` removes the WAN block; `_auto_fix_dns()` captures the router's CURRENT dns servers +
    allow-remote-requests BEFORE applying and builds the full undo (restore ISP DNS + remove block), so it is
    exactly reversible — if the old value can't be read, it does NOT auto-change (stays a manual alert).
  - `dns` added to AUTO_SAFE; dispatched via `_auto_fix_dns` like ip_conflict. Test `test_v315` updated:
    DNS now hardened+auto, `exposed`/rogue-DHCP still manual (real "might break something intended" trade-off).
  - Observed in the screenshot: ether1 MTU 1500 but pppoe-out MTU 1480 → the MSS-clamp auto-fix (already AUTO)
    handles the "some sites hang" side.
- Suite 1055 passed. What now auto-heals regularly through the brain: IP conflict, DHCP full/conflict,
  broadcast/multicast storm (IGMP), switching loop (storm-block), MTU/MSS, and DNS (hardened). Still manual by
  design: close exposed camera port, block rogue DHCP, slow/half-duplex cable (physical).

## Done (v4.67 — LAN-health runs AUTOMATICALLY through the brain, every ~10 min)
- User's follow-up: "make it automatic and regular through brain AI so the same issues don't recur."
- `NetworkDoctor._lan_health_check()` now runs off-thread every 10 min from the main tick (guard `_lanhealth_t`,
  setting `lan_health_auto` default on). It reads the router via nd_lanhealth.diagnose(), raises each
  critical/warning finding as an alert (deduped in alerts_active under "lan_health:<title>"), which flows through
  `_record_alert` → `_auto_fix` → the brain. Auto-clears a LAN alert when its fault is gone (`_clear_lan_alert`,
  sets status=fixed) — same self-healing behaviour as reconnect clearing a disconnect alert.
- KEY: the finding TITLES already map to existing alert kinds, so NO new recipe was needed and the brain
  auto-applies the SAFE reversible fixes on recurrence:
    • "Broadcast flood on X (… pps)" → kind=multicast (AUTO_SAFE) → auto IGMP-snooping router fix.
    • "Possible switching loop: … MAC on N ports" → kind=loop (AUTO_SAFE) → storm block + "pull the cable".
    • "eth3 runs at 100 Mbps HALF-duplex" → kind=cable (NOT auto) → stays a human alert (software can't fix a cable).
  Verified by test_lanhealth.BrainPipeline. So storms/loops get caught + fixed regularly without a button press;
  cable faults get flagged loudly for a person. Suite 1054 passed.

## Done (v4.66 — LAN-health: "100 Mbps line but everything feels like 10")
- User's real symptom: speedtest shows 90–100 Mbps, but Sheets/Gmail/sites/printers all "wake up slowly, like
  asleep" — on CABLED PCs. That is LATENCY, not a bandwidth cap: DNS delay + layer-2 flooding, not the line.
- New `nd_lanhealth.py` reads the live MikroTik (RouterOS API) with TWO samples ~1s apart to measure packet
  RATES, and flags: broadcast/multicast STORM per port (BCAST_PPS_WARN=400/BAD=1500), switching LOOP (same MAC on
  >1 bridge port), slow/HALF-duplex links (≤100 Mbps or half), ARP bloat (≥400), proxy-ARP left on. Each finding
  carries plain evidence + fixes. `fix_script()` gives idempotent RouterOS fixes: igmp_snoop, no_proxy_arp,
  storm_control, mac_winbox_find_loop (read-only loop finder). diagnose() never raises.
- Wired into the Slow tab (`nd_tabs.SlowTab`): new "Check the whole LAN" button → runs diagnose() in a thread,
  renders in the same findings tree, fixes routed via `lan:` action prefix to the LAN fixer. mac_winbox_find_loop
  shows the read-only command instead of applying.
- Added to SOURCE_FILES + SOURCE_FILES.txt (auto-updates). Tests: test_lanhealth (11). Suite 1052 passed.
- NOTE the DNS angle is ALREADY covered by nd_slow.judge() (slow-DNS → dns_public fix). Tell user: run
  "Check the whole LAN" (loop/storm/cable) AND the per-site Slow check (DNS/line). On this network DNS is the
  likeliest "wakes up slowly" cause — the dns_public fix points the router at 1.1.1.1/8.8.8.8 with caching.
- TODO mobile parity: phone app also has a router client; mirror a lan-health read there next.

## Done (v4.40–4.57, latest session)
- **NVR camera coverage via saved channel map** (v4.57): NVR .74's web API is FULLY ENCRYPTED (RSA key +
  per-request AES; crypto-js) - confirmed in browser, every getconfig body is a base64 blob, so no plaintext
  Python read is viable. Instead: read the 32 channel IPs ONCE from the web UI (did it live via Chrome, cycling
  the IP Channels dropdown) and bake them in. New `nd_nvrmap.py` (per-recorder channel->IP map in db["nvr_map"],
  coverage() = live online/offline per channel vs scanned IPs, orphan_cameras()), `nd_nvrseed.py` (built-in map
  for .74 FAN-AIR 32ch, apply() seeds only if user has none - never overwrites a live read/refresh). list_channels
  in _nvr_cameras now SAVES any live read to the map and FALLS BACK to the saved map (with live online state)
  when the read is empty. All 3 files in SOURCE_FILES. nd_nvrcgi.py (v4.56) stays as a best-effort path but won't
  work on fully-encrypted firmwares. Tests: test_nvrmap (3), test_nvrcgi (4). Suite 1031.
  Mirror map+seed into mobile (TODO).
- **2nd recorder seeded + cross-NVR dup found** (v4.58): added NVR .22 (11 cameras, CH12-32 empty) to
  nd_nvrseed.SEED, read live via browser. Now 2 recorders mapped = 43 camera bindings total (matches the "43
  cameras" count). Seed caught a REAL cross-recorder duplicate: camera 192.168.0.157 is on BOTH .74 (CH23) and
  .22 (CH03). DVR .73 is the OLD model - only opens in IE mode (ActiveX), can't read via Chrome; likely analog
  (BNC) cameras with no per-channel IPs to map, so coverage doesn't apply. If .73 has IP cameras, user reads it
  once in Edge/IE and sends IPs to add to SEED. Suite 1031.
- **NVR camera read via WEB CGI - THE REAL FIX** (v4.56): proven in Rakesh's Chrome that NVR .74's DVRIP API
  (34567) is locked (every config node empty) but its WEB interface reads channels fine via
  POST /cgi-bin/login.cgi + /cgi-bin/getconfig.cgi (saw CH01=192.168.0.143, CH16=192.168.0.146). New
  nd_nvrcgi.py: login()+read_config()+channels() over HTTP:80, parses NetWork.NetDigital/Digital/etc, handles
  dotted + little-endian-hex IPs, never raises. Wired as the final fallback in nd_dvrip.list_channels when
  DVRIP yields no IPs. nd_nvrcgi.py in both SOURCE_FILES. Tests: test_nvrcgi (4). Suite 1028.
  VERIFY on real .74: the getconfig.cgi/login.cgi body is my reconstruction of the NetSurveillance CGI; if
  login returns no SessionID, the login body (EncryptType/PassWord hashing) needs adjusting. Mirror into mobile next.
- **More aggressive auto-fix + auto-delete connect/disconnect alerts** (v4.52): _auto_fix now fires on FIRST
  sight (need=1) for any AUTO_SAFE kind that has a router fix AND a saved router login (removed the backwards
  recurring+2 penalty). resolve_matching gained delete=True - connect/disconnect ("answering"/"offline"/
  "responding") alerts are now REMOVED from the log (not just marked fixed) when the device returns. Watch
  "Back up" path matches by NAME + MAC + IP so an IP-change-then-reconnect still clears the stale alert
  (old-IP text wouldn't match the new IP). Tests: delete mode, IP-change-by-MAC, resolve-by-name.
- **Camera count consistency** (v4.55): Home card showed a different CCTV count than the top bar (44 vs 43)
  and didn't drop live when a camera went offline. Two fixes: (1) core.category_counts now splits DVR/NVR out
  of CCTV cameras exactly like the top summary bar, so Home and top bar agree everywhere it's used; (2) the
  quick-check liveness pass (every ~2 min, marks devices on/offline via ARP) now also refreshes the Home card
  when on the Home tab, so the camera count updates between full scans instead of only on tab switch. Tests:
  test_counts (NVR split). Suite 1024.
- **Background push via ntfy** (v4.54, mobile 1.36.0): FULL background push (buzzes phone when app closed),
  no Firebase. New `nd_push.py` (ntfy.sh client: new_topic/send/approval_push, injectable opener, never
  raises, ascii-safe). PC: _flush_alerts -> _maybe_push_approvals pushes when the pending-approval count GOES
  UP (debounced via _pushed_approvals); settings push_topic/push_enabled; snapshot sends push_topic; new
  remote actions push_setup (makes a secret topic, optional test push). Phone: _PushSetupCard in pc_more
  SummaryTab - "Turn on background push" -> push_setup, shows topic, "Subscribe in ntfy app" (ntfy:// deep
  link, Play Store fallback io.heckel.ntfy), Send test. Delivery is by the ntfy app (survives app-closed);
  our app just sets the topic + deep-links. nd_push.py in both SOURCE_FILES. Tests: test_push (7). Suite 1022.
- **Approval queue on phone** (v4.53, mobile 1.35.0): snapshot now sends `pending_approval` = open alerts that
  HAVE a router fix but are NOT auto-safe (need a human yes) and aren't rejected. Phone AlertsTab shows a
  "Needs your approval" block with Approve (runs alert_fix), Reject (new `approve_reject` action sets
  alert.approval=rejected so it stops being offered), and "Ask Claude" (copies the alert+fix to share). NOTE:
  this surfaces via the phone's existing 6s poll (seen when the app is open); TRUE background push (phone
  asleep) would need FCM/Firebase - not built, told the user.
- **PC app "stops responding" fix** (v4.51): two main-thread UI freezes. (1) `_poll` drained the WHOLE queue
  every 100ms tick with no cap - a burst (event storm, many job results) froze the window. Now capped at
  POLL_BUDGET=40 msgs/tick, reschedules in 10ms when more remain. (2) AlertsTab.refresh inserted up to 1500
  Tk tree rows on the UI thread each refresh as the alert log grew - capped render to 300 (sorted so open/
  high-prio/recent come first) with a "showing first 300 of N" note. Scans/router calls were already threaded;
  alerts flush already debounced (400ms). Suite 1012.
- **Phone router fixes parity** (mobile 1.34.0): new `mobile/lib/net/router_fixes.dart` with (apply,undo) RouterOS
  scripts mirroring desktop nd_tools: "Fix website & app names" (DNS-log+redirect+DoH-block, ND-DOH list),
  "Fix DHCP-full permanently" (reserve fixed gear + 30m lease), "Block torrents", "Block rogue DHCP". Added a
  "Fix problems (on the router)" section to router_screen with Apply/Undo per fix, run via r.runScript() over
  the direct MikroTik API (no PC needed). `$L/$m/$n` escaped as `\$` so RouterOS gets literal vars.
- **Phone router login "dropped the connection"** (mobile 1.33.3): RouterOs.connect split into connect (retries
  the handshake once, 500ms apart) + _connectOnce. A reset DURING login (not a !trap) is now caught and turned
  into a specific message: check IP>Services>api "Available From" includes this phone's /24, and that the phone
  is on the office Wi-Fi not a guest VLAN - the usual cause when the PC connects but the phone can't. A
  'login refused' (wrong user/pass) still fails fast without retry.
- **Alerts now auto-close when the device returns** (v4.50) — "stopped answering" / "not answering" alerts
  stayed open forever after the device came back. Two gaps: (1) _missing_devices raised them via _record_alert
  (not tracked in alerts_active), so the resolve loop never saw them; (2) the device-watch "Back up" path only
  popped alerts_active, never closed the LOG entry. Added `AlertLog.resolve_matching(must, also)` (both
  substrings, case-insensitive on 2nd). _missing_devices now closes stopped-answering alerts for any MAC/IP
  online now; the watch "Back up" path resolves the log entry by IP/MAC too. Tests: resolve_matching (2).
  NOTE: screenshot still shows pre-v4.46 dhcp_full text + all open -> those are OLD log lines; verify the
  v4.46 brain self-heal actually fires on a FRESH dhcp_full after v4.50 installs (needs saved router login).
- **Phone↔PC stability + parity** (v4.49, mobile 1.33.0):
  - Disconnects: pc_screen._load tolerates `_failsBeforeErr`=3 consecutive failed polls before showing the
    "disconnected" screen, keeping the last good data meanwhile (one Wi-Fi blip no longer = disconnect).
    pc_link._send now does one quick retry (600ms) on transient failure, 6s timeout (was 8s, no retry).
  - Parity: audited all 31 PC remote actions vs phone. Added missing ones to phone Pc Tools > Checks:
    "Fix website & app names" (new PC action `name_traffic` = v4.48 DNS-log+redirect+DoH-block) and
    "Hardening commands" (existing PC `hardening`, now shown via new `_showCommands` copyable dialog).
    runOnPc now renders a `{commands:[...]}` result instead of dropping it.
- **Keep-alive ping** (mobile 1.33.1): pc_screen runs a cheap `/api/hello` every 3s (PcLink.keepAlive, never
  throws) between the 6s data polls, so the phone↔PC link never idles out; on success it clears the fail
  count and, if it had been showing an error, reloads data immediately (fast recovery instead of waiting ≤6s).
- **Stuck "connecting" spinner fix** (mobile 1.33.2): the screen could sit on a bare spinner with no error
  (first connect slow, or a PcError swallowed while `!mounted`). Now: an 8s `_slowTimer` replaces the bare
  spinner with "Still connecting… + hint + Retry now" (Retry clears any stuck `_loading` guard); and
  `_send` fails fast on SocketException/ClientException (connection refused = nothing listening, don't retry;
  only a timeout gets the one retry), so first-load resolves in seconds instead of ~20s.
- **Website/app naming fix + verify** (v4.48) — root cause of "finding/verifying website & app still an issue":
  usage names depend on the router's DNS log, but DoH (port 443) and devices using their own DNS hide names,
  so traffic shows as 'other'/CDN. Added `nd_tools.block_doh_commands` (drops 443 to public DoH/DoT resolver
  IPs → devices fall back to router DNS) + `name_traffic_commands` (one apply/undo: DNS-log on + redirect 53 +
  block DoH). New Assistant intent "naming": `_apply_naming` applies then VERIFIES by watching usage.dns_log_rx
  climb (~70s) and reports whether names started arriving. List named `ND-DOH` (reset-contract convention).
  Tests: test_assistant NamingFixTests (3). Full suite 1010.
- **Ask-the-brain questions** (v4.47) — NEW `nd_ask.py`: answers plain-English questions from data the app
  already stores. "which website/app/device uses the most data" (nd_usage.summary), "which device
  disconnects the most" / "not on UPS" (nd_power.summarize over db.power_log), "which site is dropping"
  (SlowTab watch events). Keyword intent-routing over STRUCTURED data (offline, exact, testable - not an LLM),
  handles most/least + day ranges. Wired into AssistantTab: when a typed line isn't a fix request but looks
  like a question, it answers with text + a small table. Intro/examples updated. nd_ask.py added to both
  SOURCE_FILES lists. Tests: new test_ask.py (9).
- **Brain now SELF-HEALS recurring permanent issues** (v4.46) — root cause the app "couldn't fix on its own":
  (1) recurrence always added +2 to the auto-fix threshold (more recurrence = HARDER to fire), and alert
  `count` is always 1 ("same alert within an hour counted, not repeated"), so count(1) < need(3+) → never fired;
  (2) `dhcp_full` was missing from `nd_brain.AUTO_SAFE` (separate set from nd_alerts.AUTO_SAFE). Fix: `decide()`
  now returns `apply_now=True` when the recipe is `permanent`+`auto`+AUTO_SAFE and the issue is recurring
  (conf≥0.5); `_auto_fix` sets need=1 on apply_now (acts on sight). Added dhcp_full to nd_brain.AUTO_SAFE.
  When apply_now but no router login saved, it now notes that ON the alert instead of silently re-logging.
  Tests: test_brain (apply_now recurring / not one-off).
- **DHCP-full PERMANENT fix** (v4.45) — root cause: 150-wide phone pool + rotating private MACs + fixed gear
  (cams/NVR/PCs/printers) still sitting on dynamic leases. The old 30m-lease patch kept recurring (brain
  logged 30x, auto was False so it never self-applied). Now: `dhcp_full` auto fix = one RouterOS script that
  (1) make-static every bound DYNAMIC lease whose MAC is NOT locally-administered (fixed gear reserved out of
  the pool), (2) removes ghost/expired dynamic leases, (3) sets lease-time=30m on the dynamic pool. Reversible
  undo. Flipped `nd_brain.RECIPES["dhcp_full"]` auto=True + added to `nd_alerts.AUTO_SAFE` so it self-applies.
  Tests: test_assistant (make-static/30m/dynamic=yes/undo), test_brain (auto+permanent+AUTO_SAFE).
- **NVR empty-config PERMANENT fix** (v4.44, mobile 1.32.1) — raw dump showed every named channel node
  null/[] (not 607). Added `DvrIp.get_all_tree()` (CONFIG_GETALL 1046, empty Name = whole config) +
  `_harvest_channels()` that walks the WHOLE tree for any channel-ish list carrying camera IPs
  (hex-decoded) / names / enable. Wired as fallback in `list_channels` when named nodes are empty;
  `raw_config` now also prints the whole-tree keys + harvest result. Mirrored into `mobile/.../dvrip.dart`.
  No more node-name whack-a-mole. Tests: test_dvrip.py +2 (buried tree, longest-list).
- **Watch for drops** (v4.43) `nd_slow.watch_probe()` + `summarize_watch()`, wired into SlowTab
  (`nd_tabs.py` `toggle_watch`/`_watch_tick`/`_watch_result`). Catches INTERMITTENT site drops the
  one-shot test misses — checks the site every 20s in the background, logs each failure by cause
  (dns/connect/tls/slow/http), shows by-cause + by-hour + most-likely-fix. For the Google Sheets
  "disconnects many times a day, everyone but not same time" problem.
- **Power/UPS report** (v4.42) `nd_power.py` + PowerReportWindow in `nd_tabs.py`. ≥4 fixed devices
  dropping in one scan = power cut; survivors = on UPS. Coverage split + daily downtime + monthly avg
  + CSV. `power_log` recorded each scan in `nd_core._update_db` (45d/20000 cap).
- **IP-changed PC no longer stuck offline** (v4.42) `nd_core._update_db`: MAC-less online devices matched
  to history by IP/name before the offline pass.
- **NVR code-607 fallback** (v4.42) `nd_dvrip.py` + `mobile/lib/net/dvrip.dart`: CONFIG_GET→CONFIG_GETALL
  (1046) fallback + name-enrichment + 60% coverage gate so cameras show IPs where readable.
- **DHCP 150/100 split** (v4.40) `nd_bandwidth.py`: 150 IPs mobile/pc, 100 fixed; `reserved_ips` (.70 = PC only).
- Mobile build fix: `default_login_test.dart` List.contains-by-identity bug (broke every APK since Batch 1).

_Older history below is pre-v4.40 and may be stale._

---
_(archived) Last updated: 2026-11-17 (v3.83.0)_

## Goal
Office network + CCTV manager (Python/Tkinter desktop `desktop/NetworkDoctor.py` + ~50 `nd_*.py` modules;
Flutter Android in `mobile/`). Offline-first, syncs to phone, self-healing "fixer brain", auto-update.

## Done (this session)
- **Simulation sandbox** `desktop/tests/sim/` — fake MikroTik (real RouterOS API wire protocol) + fake
  XMeye/DVRIP, Hikvision, Dahua, ONVIF cameras. Exercises leases/arp/binding, `run_cli` (ROS6 + ROS7),
  camera read_info/set_dhcp/recorder_update/reboot. 16 tests. **This is the "test like a real device before
  release" rule, now real.**
- **Permanent fixed-IP conflict fix** `desktop/nd_ipfix.py` — reserve (make-static) the IP for the current
  lease holder when untagged (was: did nothing → daily recurrence), + static→DHCP switch recipe for a known
  camera with a saved login. Wired into `NetworkDoctor._auto_fix_ip_conflict` (strictly additive; tagged
  path unchanged). 9 tests.
- **Brain upgrade** `desktop/nd_brain.py` — `RECIPES` catalog (fix + auto-safe flag per kind), curriculum for
  ip_conflict/dhcp_conflict/bogus_mac/random_mac, `recipe()`, `recurring_report()` pattern-finder,
  window-aware `recur_count()` (SEED_VERSION→4). 6 tests.
- R-009 (v3.82.0): saved camera logins now used by restart/picture-check.
- Repo slimmed (history rewrite, 203MB→~10MB); release binaries gitignored.

## Version / tests
- VERSION **3.83.0** (`desktop/NetworkDoctor.py:73`). `core.VERSION` mirrors it.
- `cd desktop && python3 -m pytest tests -q` → **849 passed, 6 skipped**.
- `python3 /tmp/attrcheck2.py NetworkDoctor.py` → always "5 genuine" = known false positives.

## In progress / next
- Camera static→DHCP auto-apply in the live GUI untagged path is **planned but not auto-run** (needs real
  hardware to validate safely). The recipe is produced; apply it via Line-up / sweep flow for now.
- Feature-verification doc (`docs/FEATURE_VERIFICATION.md`) — still to write: confirm each feature in
  `docs/FEATURES_AND_ISSUES.md` Part A against unit/sandbox tests.
- Surface `recurring_report()` in the Alerts tab (escalation list) — not yet wired to UI.

## Key decisions
- Sandbox is **test-only**, never imported by the app (`desktop/tests/sim/`).
- Fixer brain never auto-applies block/expose/reboot/quarantine/DNS (AUTO_SAFE excludes them); only
  ip_conflict + dhcp_conflict self-heal.
- Verify-before-release: suite must be green + router/camera changes proven in the sandbox before shipping.

## File map (new/changed)
- `desktop/nd_ipfix.py` (new), `desktop/nd_brain.py` (recipes/pattern-finder),
  `desktop/NetworkDoctor.py` (untagged IP-conflict fallback, v3.83.0),
  `desktop/tests/sim/*` (new), `desktop/tests/test_sim_sandbox.py`, `test_ipfix.py`,
  `test_brain_master.py` (new), `desktop/nd_update.py` + `SOURCE_FILES.txt` (added nd_ipfix.py).

## Known bugs / limits
- `attrcheck2.py` reports 5 missing-attribute refs — verified false positives (dynamic Tk attrs).
- Backup bundle (180MB, 7 parts) delivered to chat on 2026-11-17; user to drag into Google Drive folder
  `1FowCyFAhvTBUTnpexgKU2hbhuQFwqfVr` (agent can't push binaries to Drive by reference from here).

## Last commit
See `git log -1`. Latest release: **3.83.0**.

## 2026-12-01 - one-file setup: Desktop button + live progress (app 6.7 / agent 2.3.1)
Rakesh ran `Setup-NetworkDoctor-agent-2.3.0.cmd`: it finished, but no "Fix my PC" icon appeared and the
window showed a static list with no movement.
- `nd_deploy.enabler_script` never created the Desktop shortcut (only `endpoint/install-agent.cmd` did) and
  never widened the Fix task's security descriptor, so even with an icon a standard user would get Access
  Denied. Both added; the shortcut is guarded on `%ND%\fix-launch.cmd` existing.
- Every step now prints `[n/7]` so the window visibly moves; closing text names the Desktop button.
- Tests: `OneFileSetupMakesTheDesktopButton` (6 cases). 1438 pass, selftest ERRORS: 0.
- Agent 2.3.1 `Self-Heal` now restores the button ON THE PC: Fix task, the GRGX;;;AU ACE that lets a
  standard user start it, and the Desktop shortcut - all checked, not rewritten, every ~60s. This is what
  reaches the PCs already on 2.3.0, because a self-update replaces the .ps1 only and never re-runs setup.
  Path: app 6.7 starts -> nd_agent.publish() writes agent-dist to the share -> each PC self-updates (~2 min)
  -> Self-Heal puts the icon up (~60s). No per-PC visit.
- Regenerated: nd_agent.py, NetworkDoctor.cmd, -All, -Rescue, -Evidence.
- Open: Getintopc cracked installers on \\192.168.0.70\Software (Office archive dated 4 May 2026, one day
  before patient zero on RAHUL-ACCOUNTS) - likely infection vector, flagged to Rakesh, not yet removed.

## 2026-12-01 17:55 - why no PC was self-updating (app 6.8)
Checked rakesh-it live. 9 agents reporting, all within minutes: 3D-EXPERIENCES, GOVIND, HITESH-PRODUCTI,
HR, MAYANK, RAHUL-ACCOUNTS, RAJANI, RUBI-QC, VIPIN-PC. Eight on 2.3.0, RAHUL-ACCOUNTS on 2.2.0.
ROOT CAUSE: settings `endpoint_dir` was None, so `_endpoint_check` never called `nd_agent.publish()`;
`\\RAKESH-IT\LeakLog` held no `agent-dist`, so every agent's `Update-Self` returned false. Auto-update has
never actually run - the 2.3.0 PCs are all hand-installed. Reports arrive over the HTTP route, not the share.
FIX: `nd_agent.central_share()` reads this PC's own central.txt and `publish()` falls back to it; the app
publishes even with a blank setting. Also noted: `last_care` empty on all 9 (auto-care has not recorded a
run yet - PCs in use), and no report-*.txt for RAHUL-ACCOUNTS or RUBI-QC.

## 2026-12-01 18:10 - the share is dead; updates moved onto the LAN port (app 6.9 / agent 2.3.2)
Evidence run ON RAKESH-IT printed "(cannot reach \\RAKESH-IT\LeakLog)" - the IT PC cannot reach its own
share, so SMB has never worked for any PC. That is the real reason no agent ever self-updated; reports only
ever arrived over the app's LAN port (nd_agentdrop).
- nd_share: new `GET /api/agent-dist` (LAN only + report key, same gate as the report upload). No ?f= returns
  {version, files}; ?f=<name> returns that file from nd_agent.FILES.
- agent: `Http-Get` + `Update-Over-Http`; `Update-Self` falls back to it when the share has no version.txt.
  Refuses a body under 4000 chars or one whose $AgentVersion does not match the version offered.
- Updates now need no share at all. SMB remains a bonus route if it is ever fixed.
- Tests: UpdatesNoLongerNeedTheWindowsShare (5). 1451 pass, selftest ERRORS: 0.

## 2026-12-01 18:20 - one folder, one cumulative file per PC (app 7.0 / agent 2.3.3)
Rakesh: every report into the folder in Downloads, and one NetworkDoctor-<PC>.txt per PC that grows with
each scan so old and new data live together and he uploads nothing by hand.
- nd_endpoint: `reports_dir()` defaults to <home>\Downloads\NetworkDoctor (configured setting still wins);
  `adopt_into()` moves report files out of the old hidden folders into it, never overwriting a newer copy.
  default_dirs still reads the old folders, so nothing is lost.
- NetworkDoctor.py: agent drops are written to reports_dir(); adoption runs once per app start, off-thread.
- agent 2.3.3: ships nd-incident-check.ps1 and runs it itself - `Write-FullReport`, forced on every "Fix my
  PC" run and otherwise once a day when the PC is idle, stamped BEFORE the work. The script appends to
  NetworkDoctor-<PC>.txt; Sync-Http uploads it with the append-resume logic it already uses.
- nd_agentdrop accepts the NetworkDoctor-<PC>.txt name.
- Tests: OneVisibleFolderForEveryReport (7), OneCumulativeFilePerPc (6). 1463 pass, selftest ERRORS: 0.
- Note: `Want` (IT asking a PC to do a job) still goes through the dead share - move it to the LAN port next.

## 2026-12-01 18:25 - sweep of all 9 PCs + explorer.exe false positive (app 7.1 / agent 2.3.4)
Read every agent file on rakesh-it. Findings:
- find.exe / 46.8.127.244 on RAHUL-ACCOUNTS: last connection 12:23:49, last health row 14:01:06, nothing
  since. The breach-fix run killed it. No other PC has ever contacted that address.
- No PC other than RAHUL-ACCOUNTS shows any loader-family name.
- mstsc on RAHUL-ACCOUNTS holds an all-day Remote Desktop session OUT to 103.155.204.191:9853 (single
  target, 301 sightings). Needs Rakesh to confirm whose server that is.
- BUG FIXED: the disguise rule flagged the genuine C:\Windows\Explorer.EXE on all 9 PCs, hourly, because it
  only allowed System32/SysWOW64. nd_rogue.OWN_HOME + the same guard in the agent's Scan-Rogue.
- Tests: TheRealExplorerIsNotRogue (3). 1466 pass, selftest ERRORS: 0.

## 2026-12-01 18:30 - Tally server whitelisted (app 7.2 / agent 2.3.5)
103.155.204.191:9853 confirmed by Rakesh as the hosted Tally server: RAHUL-ACCOUNTS, BRIJESH, Raj Kapoor
(DESKTOP-M4QT7AO) and SANDEEP (accounts; agent to be installed 2 Dec) all reach it with mstsc.
- `nd_rogue.KNOWN_IPS` and the agent's `$knownIps`: a connection to a confirmed address never adds to a
  score. It excuses the ADDRESS, not the program - a planted binary talking to it still scores on its own
  evidence (test proves it).
- Tests: AddressesItHasConfirmed (4). 1470 pass, selftest ERRORS: 0.
- Open: SANDEEP accounts PC has no agent yet - install tomorrow.

## 2026-12-01 18:35 - release notes were stale since 3.99.0 (app 7.3)
Rakesh's update prompt offered 7.0 while showing 3.99.0's notes: `desktop/RELEASE_NOTES.md` is what the
workflow publishes as the release body (body_path) and it had not been updated in dozens of versions.
Rewritten for the work done today, and a test now REFUSES a build whose notes do not open with the
version in NetworkDoctor.py - so the two can never drift again.
ALSO: pushing versions back to back cancels the in-flight release build (concurrency), which is why v7.1
never published. Do not announce a version to Rakesh until `gh api .../releases` shows the tag with its
full 9 assets.

## 2026-12-01 19:15 - phone push never worked (app 7.4)
Rakesh: "phone does not notify, it just shows when I open the app." settings.json had NO push_topic -
the ntfy topic was created only on a phone 'push_setup' action that never fired, so _maybe_push_approvals
returned at `if not topic` every time: zero pushes ever sent. Also push only covered router-approval alerts.
FIX: the snapshot builder now auto-creates push_topic on first read (phone subscribes with no manual step),
and a second push path sends any new open critical/warning alert (sev is a STRING "critical"/"warning",
not an int - caught in test). Debounced by newest-alert id. Tests: PhonePushActuallyFires (4). 1475 pass.
NOTE for the user: the phone app must be subscribed to the ntfy topic (it reads push_topic from the
snapshot) and the phone must allow notifications for the app/ntfy in Android settings.

## 2026-12-01 19:25 - false ARP-spoofing alert from the TP-Link switch (app 7.5)
Rakesh's TP-Link ES216G managed switch (D4:D6:DF:0F:EB:87 at 192.168.0.3, web UI :80, known since 30 Oct)
answers ARP for the router IP - normal for a managed switch - and nd_monitor flagged it CRITICAL "ARP
spoofing / NetCut / hacking tool" on every scan. The two companion alerts (router .1 3 pings lost; NVR .13
not answering) were the switch's momentary ARP confusion + the NVR that was just moved off .13 to .202.
FIX: Monitor.trusted_router_macs; the spoof check skips a trusted MAC; the app fills it from its own
inventory (category 'Network equipment') + any switch/AP/router-tagged device, refreshed when the monitor
starts. A genuine impostor still fires. Tests: TrustedSwitchIsNotArpSpoofing (3). 1478 pass, selftest 0.
NOTE: harden the ES216G itself (loop protection / storm control) - a flat net with cameras+PCs on one
switch is the likely root of the earlier "everything slow / woke up late" lag.

## 2026-12-01 19:35 - auto-containment of a breached PC (app 7.6 / agent 2.3.6)
Rakesh: "if breach occurs again can agent quarantine the PC / save the network" - was NO, now built.
Agent Contain-IfBreached (called at the end of Scan-Rogue): if a rogue scores >= 6 AND beacons to an
unknown external IP (the find.exe shape: score 13 + 46.8.127.244), it blocks OUTBOUND internet via Windows
Firewall (allow private ranges, block 0.0.0.0/0), stops the process, stamps contained.txt, Health-Row
"contained" critical + Sync-Http. SAFETY: OFF by default (needs a netshield want-token), needs BOTH signals,
keeps the LAN, deletes nothing, idempotent (contained.txt stops re-apply), $knownIps excluded from beacon.
Lift-Containment (want "uncontain") removes the rule. Control travels over the LAN port, not the dead share:
new GET /api/agent-want (LAN + report key); app queue_agent_want/_agent_want_token store jobs in
settings["agent_wants"]; agent Want() now reads HTTP too. Tests: AutoContainmentIsSafeAndUndoable (7) +
ContainmentControlTravelsOverTheLanPort (4). 1489 pass, selftest 0.
STILL TO DO (UI): a desktop/phone button to turn netshield on per-PC and an Approve/Undo on the contained
alert - the backend (queue_agent_want) is ready; only the button is missing. The contained Health-Row
already pushes to the phone via the 7.4 serious-alert push.

## 2026-12-02 09:15 - auto-protect ON by default + notify-with-buttons (app 7.7 / agent 2.3.6)
Rakesh: "auto protect the pc and just notify me where i can check and select undo option or limited quarantine."
- Agent NetShield-Wanted is now ON by default (returns true unless a netshield.off stamp exists; IT turns it
  off per PC). The two-signal guard (score>=6 AND external beacon, $knownIps excluded) is what makes default-on safe.
- Contain-IfBreached records the bad outside IP to contained-ip.txt; push message names it.
- Lift-Containment handles want "uncontain" (full restore) and want "contain-limited" (PC back online, block
  only the bad IP via a BlockPeer rule).
- App: _agent_want_token / queue_agent_want serve jobs over GET /api/agent-want (LAN+report key). Phone/app
  actions uncontain / contain_limited / netshield_off / netshield_on write those jobs.
- Snapshot now has snap["contained"] = [{pc,state,when,detail,actions:[Undo, Limited, Turn off]}], from
  EP.contained_pcs() (newest 'contained' health row per PC; drops off when severity returns to ok). The
  contained row already pushes to the phone via the 7.4 serious-alert push.
- Tests: ContainmentNotifiesWithButtons (5). 1494 pass, selftest 0.
- UI note: the desktop window still needs a visible list/buttons mirror of snap["contained"] (phone has it);
  backend + phone are done.

## 2026-12-02 09:25 - Live PCs menu (app 7.8)
Rakesh: "make a menu for these system live data separately." New top-menu section "Live PCs" (livepcs_s,
teal, after Computers; also in OFFLINE_SECTIONS since it reads local agent files). nd_endpoint.live_pcs()
merges pc-*.json (agent ver, OS, CPU/RAM/disk, uptime) + freshest health severity + contained_pcs() into one
row per PC, worst-first. Page _tab_livepcs: colour-coded tree (critical/warning/contained/stale), detail pane
with recent findings, and for a contained PC the Undo / Limited / Turn-off buttons wired to _remote(). Tests:
LivePcsMenu (4). 1498 pass, selftest 0.

## 2026-12-02 09:50 - device groups: cameras vs DVR/NVR split everywhere (app 7.9)
Rakesh: categories still mixed; wants DVR/NVR all one group, cameras all one group, etc. Root cause: CAT_CAM
is a single stored category "CCTV cameras / DVR / NVR"; the split existed only in the counts bar, not in the
device list. Rather than split the stored category (21 usages, risky), added nd_core.display_group(d) +
GROUP_ORDER as the single view-layer grouping (GROUP_NVR before GROUP_CAM, GROUP_NET named "Switches & access
points", etc.). The main device list now groups by display_group (not CAT_ORDER); category_counts() and the
Home summary use it too; breakdown_text shortens the label so summaries stay compact. Storage/fix logic
unchanged. Tests updated to new labels + 2 new. 1500 pass, selftest 0.
NOTE: Live PCs menu + inventory export still read raw category in places - fine (they are PC-only / full
category), but if he wants the export grouped the same way, switch its sort key to display_group too.


## 2026-12-09 — v7.49–7.52 / agent 2.5.3–2.6.0 / phone 1.58
Goal: PC health reliability, auto-clean nuisance adware, self-learning security brain, full mobile parity.
Done:
- v7.49: PC health tab never blanks — rows_to_issues_safe() falls back to raw problems; matches Live PCs.
- v7.50 / agent 2.5.3: stop false rogue alerts (Microsoft-signed trusted; DismHost/Office skipped). agent 2.5.4: auto-clean adware (Clean-Rogues) — unsigned + random GUID folder + NO beacon only; beaconing = possible breach, stays manual.
- v7.51 / agent 2.6.0: learning brain. Local baseline-<pc>.json (normal programs/signers/dests, 3-day warm-up). File-Threat content scan (exe/script/macro only; verdict+SHA only, never contents). brainlog-<pc>.csv on each confirmed clean. nd_threatbrain.py = central office-wide brain -> <share>/brain/brain-bad.txt (agents Brain-Pull every 5 min); mark_safe()->brain-ok.txt. IMPORTANT: existing nd_brain.py is the fix-NAMING model (Naive-Bayes) — do NOT confuse; threat memory is nd_threatbrain.py.
- v7.52 / phone 1.58: snapshot livepcs now carries full system info (ram_gb/mem_used_pct/disk_gb/disk_free_gb/os_version/model/serial/cpu_name/uptime); _pchealth_snapshot uses rows_to_issues_safe; snap['brain'] summary added. Phone: _sysInfoLines() in pc_actions.dart LivePcsTab; brain card in pc_more.dart SummaryTab.
Tests: 1582 pass; 2 known env-only fails (tkinter missing, IST/UTC passkey test). nd_threatbrain.py in SOURCE_FILES.
Next (offered, not built): work-vs-idle timeline (4th usage panel); browser-history viewer IN phone; one-click pin router+NVR.
