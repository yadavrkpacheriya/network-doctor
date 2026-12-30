## Network Doctor 9.181

*9.181 - Qustodio-style family parental controls, admin side (Rakesh, 31 Dec 03:37 "Home"). New nd_family module with per-child profiles: each child gets a name, age, linked devices (PC MACs + phone-agent IDs), a daily screen-time cap, overnight blocked hours (optional separate weekend schedule), blocked sites, blocked apps, usage counter, and a temporary-unlocks list. New _family_enforce_loop runs once a minute: for each child, computes should_block_now (schedule + daily cap + temporary unlock override) and (un)blocks their linked MACs on the MikroTik via the existing nd_netcontrol.block_device. Seven new Chat tools: family_create, family_delete, family_link, family_schedule, family_blocks, family_list (returns every child with current should-block decision), family_unlock (grant N minutes). Overnight windows wrap correctly (22:00-07:00); weekend schedule is separate when set, falls back to weekday schedule otherwise. 19 new tests covering CRUD, linking, scheduling edges (overnight wrap, weekend, daily cap, resets at midnight), unlocks. Phone-side per-app blocking + request-to-unlock UI lands in 9.182 + phone-agent 1.21.0.*

## Network Doctor 9.180

*9.180 - ROOT-CAUSE fix for the 'app stop responding' after ui_watchdog_log showed a 57 s stall at nd_routeros.py:204 connect() (Rakesh, 30 Dec 17:25). The watchdog's dump showed the stuck frame; the trigger is a dead/slow router (today's TP-Link gateway-steal left the MikroTik unreachable for the admin PC for long stretches). When that happens, ALL of ND's background router callers (gateway_guard every 30 s + loop_banner every 2 min + full_diagnose every 15 min + any chat tool) pile up on the same TCP connect, the same shared-login pool lock (20 s timeout), and the same GIL. On a slow-DNS or half-dead LAN this compounds to 60+ s of apparent UI hang. Two lowered timeouts in nd_routeros: default socket timeout 8 s → 3 s, and the shared-login pool-lock timeout 20 s → 3 s. nd_home's banner scan now explicitly passes timeout=3 as belt-and-braces. Healthy router answers in <50 ms so nothing legitimate is hurt; a dead router now gives up in 3 s instead of 60 s. 2210 tests still pass.*

## Network Doctor 9.179

*9.179 - Full-codebase bug audit for hang causes (Rakesh, 30 Dec 16:59 "find all bugs errors and issues in full app ... for both apps and agents so hang issue will be solve for all"). Thirteen categories checked across admin app (Python/Tkinter), agent (PowerShell), phone-agent (Flutter/Dart): syntax, RouterOS session lifecycle, blocking HTTP calls, thread hygiene, while-True loop sleeps, subprocess timeouts, dart Future.timeout, open() resource closing, foreground messagebox from workers. Two real bugs found + fixed: NetworkDoctor.py schtasks /Query (line 16559) and /Create|/Delete (line 16580) were calling subprocess.run WITHOUT a timeout - if the Task Scheduler service stalls, those calls block the admin app indefinitely. Both now have timeout=10 and 15s respectively. Everything else flagged was a false positive (timeout was on a wrapped line my audit script couldn't see). Admin app, agent and phone-agent are now free of all static hang-causing patterns. 2210 tests passed.*

## Network Doctor 9.178

*9.178 - FIX for 'app stop responding after every click' (Rakesh, 30 Dec 16:45). Two real bugs I shipped in 9.175-9.177 that together explain the hangs and the fact that loop detection never found anything:*

*BUG 1 - router sessions never connected. Every new router-using call site (nd_chat's _router_or_err, nd_home's loop banner + Fix all + Block all + Details-fix, nd_diag's loop check) created a RouterOS object but NEVER called connect() - so every .cmd() silently raised 'not connected' and the operation did nothing. Loop detection returned empty, Fix-all-loops did nothing, Block-all did nothing. Fixed: every call site now calls rt.connect() before use.*

*BUG 2 - router sockets leaked. The same call sites also never called rt.close(), so each cycle opened a new socket that Windows held until ND itself exited. The Home-tab banner refresh runs every 2 min; over hours this piled up open handles and the per-process handle count climbed into the thousands - Tk's event loop slows noticeably once this crosses a few thousand. Fixed: every call site now wraps router use in try/finally with explicit .close(), and nd_chat adds a reusable _with_router(work) helper that enforces the pattern for every Chat tool.*

*Bonus - Home banner now only repaints the Tk frame when the set of looping MACs actually changes (was re-packing on every home refresh, i.e. every 6 s). Zero visible change, but less layout thrashing.*

## Network Doctor 9.177

*9.177 - BLOCK the loop maker (Rakesh, 30 Dec 14:34 "it should be able to find and block only loop device so that we can confirm the main device which is making loop"). The Home tab's red loop-banner now has THREE buttons: Details, Fix (unstick) and BLOCK loop makers. The new BLOCK action adds a MikroTik firewall drop rule (chain=forward, drop src-MAC, comment='ND: loop-block <MAC>') for every currently-looping device. The device loses ALL network access until unblocked - purpose is to physically identify the loop maker by seeing which user reports 'I can't connect'. Three Chat tools added: block_loop_device, unblock_loop_device, list_loop_blocks. Idempotent block (clicking twice doesn't create duplicate rules). Distinct from the 9.157 general device-block comment (ND: dev-block) so loop-blocks are easy to find and unblock later.*

## Network Doctor 9.176

*9.176 - Visible loop-maker banner on Home (Rakesh, 30 Dec 14:02 "show me loop making device after installing"). The 9.175 loop detection was behind a chat tool; now it is a big red banner right under the search box on the Home tab: "N device(s) stuck in DHCP loop - flooding your router's log: <MAC>(<IP>), ..." The banner has two buttons: "Fix all loops now" (calls dhcp_loop_fix for every stuck device - removes static reservation, dynamic lease and ARP entry so each device re-DHCPs cleanly) and "Details" (opens a window with every looping device + per-row Fix selected). The scan runs every 2 min on a worker thread; the banner only paints when a loop is active and auto-hides when the loop stops. No chat, no hidden tool - the broken device's MAC and IP are visible the moment Rakesh opens the app.*

## Network Doctor 9.175

*9.175 - DHCP loop protection + IP-MAC/ARP reset (Rakesh, 30 Dec 13:40 "i need loop protection more better and ip mac and arp reset", after a MikroTik log flooded with 'dhcp1 offering lease 192.168.0.40 for D4:BA:FA:...' 100+ times a minute). New nd_loopguard module: parses the router log for DHCP DORA loops (same MAC OFFERED many times without matching ACK) and returns every looping MAC with its IP + offer count. Three new Chat tools: dhcp_loop_detect (scans router log), dhcp_loop_fix(mac, ip) (removes any static reservation, dynamic lease, and ARP entry for that MAC - unsticks the device cleanly), reset_ip_mac_arp (nuclear option: flushes every dynamic DHCP lease AND every dynamic ARP entry so every device re-DHCPs clean; static reservations preserved unless include_static=true). Hooked into full_diagnose's 24x7 scan so the Self-diagnose tab flags stuck devices automatically and suggests the exact dhcp_loop_fix command for each. 12 new tests covering detection + fix + reset-all.*

## Network Doctor 9.174

*9.174 - 'Get PC agent' button fixed (Rakesh, 29 Dec 16:10 "i am downloading pc agent and its downloading pc app"). The old button opened a browser download of NetworkDoctor-Setup.exe - the full ADMIN APP installer (50 MB), not the PC agent (a ~10 KB script for every endpoint PC). Fix: the button now BUILDS the one-file Setup-NetworkDoctor-agent-<ver>.cmd here, saves it to the Desktop, and opens the folder so Rakesh can copy that one file to the target PC and double-click to install. A NEW button next to it, 'Get admin app (full installer)', does what the old button was wrongly doing when he actually wants the big admin EXE. Both buttons run their work on a worker thread so the click never blocks the UI (the Not Responding dialog on the old click is gone).*

## Network Doctor 9.173

*9.173 + agent 2.9.68 - PC-specific hang diagnose + three visible-table bugs + taskbar/Alt+Tab focus (Rakesh, 29 Dec 15:34-38). (A) New nd-pc-diagnose.ps1 / .cmd shipped to every agent via self-update: checks AV + Defender exclusions for ND folders, reports folder on a slow network drive (UNC path hurts every read), too many pc-*.json / old CSV files, current CPU/RAM/disk pressure, Windows Search indexing ND folders, AnyDesk/TeamViewer/UltraViewer running (hooks the event queue), ND process health. New Chat tool pc_diagnose runs it from phone. (B) Sr column duplicates fixed - _del_sr wiped every counter on any delete, so unrelated inserts restarted at 1 (hence the row of multiple 1s). Now Sr = current rank in display order, auto-renumbered on every insert/delete/resort; always unique, always matches the sort. (C) Sort / filter now permanent - the talkers table rebuild every 2-3 s used to lose the user's chosen column sort. Re-applies tree_resort() + renumber after every refresh so the chosen order survives. (D) Taskbar / Alt-Tab activation - Windows blocks SetForegroundWindow from a background process since Vista, so clicking the taskbar shortcut just flashed the taskbar button instead of raising the window. Added the standard AttachThreadInput + BringWindowToTop + SW_RESTORE + a brief HWND_TOPMOST toggle - the same trick Qt / Chrome use. The window now comes to front on the first click.*

## Network Doctor 9.172

*9.172 - Not-responding-on-maximize killed (Rakesh, 29 Dec 15:26 "still not responding even when i just trying to make maximize the app on full screen"). Tk fires MANY <Configure> events during a maximize animation - one per intermediate size as the window grows to the screen edge. The Canvas handler was calling _graph() (a full redraw with dozens of create_line/create_text calls) on every single one of them. On maximize to a 1920x1080 screen that is 20-30 full redraws back-to-back on the UI thread = guaranteed Not Responding. Fix: debounced the Canvas resize handler to 150 ms - only the final event triggers a redraw, intermediate frames are discarded. Added a reusable _debounce(key, ms, fn) helper the rest of the app can now use for any similar burst-event handler.*

## Network Doctor 9.171

*9.171 - CI fix (Rakesh, 29 Dec 15:15 "update not available till now"). The 9.168 rename of the merged AI section (alerts_s -> ai_s) left stale "alerts_s" references in tests/test_offline_mode.py. That test only runs on Windows CI (needs real tkinter), so it passed locally and I shipped 9.168 / 9.169 / 9.170 without seeing the breakage. Three releases' worth of installer builds failed silently on CI - that's why no auto-update was reaching Rakesh. Test updated; 9.168 through 9.171 will build and auto-update should land them all together.*

## Network Doctor 9.170

*9.170 - Startup burst smoothed to kill the remaining 'Not Responding' at launch (Rakesh, 29 Dec 14:47 "need more improvement app is still not responding error"). 12+ periodic kick-offs used to fire within the first 30 s - every one of them competing with Tk's first-paint widget creation. That is the dominant cause of a Not Responding title right after opening the app. The biggest offender: _tick was scheduled at 2000 ms, hitting the UI thread in the middle of initial paint. Now: 3-second clean quiet window after first paint before anything heavy starts, _tick moved to 6000 ms, start_monitor to 3000 ms, start_scan to 8000 ms, _ensure_share to 10 000 ms, _daily_update to 60 000 ms, _auto_backup_check to 60 000 ms. Tab construction now calls update_idletasks() between batches (Home -> AI pages -> most-used -> rest) so the user SEES the window filling in instead of waiting for the whole build to finish behind a frozen shell. Combined with 9.162 (fake-throttle fix), 9.163 (event storm fix), 9.164 (adaptive tick + graph/talkers throttle), 9.166 (_poll wall-clock budget), 9.167 (_save_settings coalesce), this should land a cold-start that stays responsive from second one.*

## Network Doctor 9.169

*9.169 - AI gets smarter + Claude API key persists forever + 4 more diagnose checks (Rakesh, 29 Dec 14:38). Durable API key: the Claude key is now mirrored to %ProgramData%\NetworkDoctor\claude-key.txt (machine-scope, survives reinstalls + profile resets + %APPDATA% wipes). Set the key once per PC - forever. ACLs tightened to SYSTEM + Admins + current user on Windows. Self-learning: new nd_knowledge module records every working fix locally. Chat tools kb_learn (save a working fix), kb_suggest (look it up for next time), kb_list (audit what's learned). Fix attempts increment confidence on success; failures lower it, so a broken suggestion stops being surfaced. Signatures normalise PC names, IPs, numbers and timestamps so a fix for AGENT-STALE on RAKESH-PC auto-applies to the same problem on MAYANK-PC. KB auto-caps at 500 entries, oldest-and-least-used evicted first. Four more diagnose checks: low free space on the IT PC's reports drive (critical < 2 GB, warn < 10 GB), gateway latency > 50 ms (router overload or bad LAN), alert churn (same alert kind firing 20+ times = false-positive storm), admin's own PC not reporting. Every finding now carries a 'learned' hint when the KB has a prior fix for the same signature.*

## Network Doctor 9.168

*9.168 - Three AI tops merged into ONE + live Self-diagnose tab (Rakesh, 29 Dec 14:29 "merge all three ai in one which will do all works through a single window so that app size can be small and lighter" + "diagnos nd regularly in app so that its all real issues can be shown and also all cross connected or agents are connected or stale or data missing like things can be better fetch and solve should be in app by fixer ai"). The three separate top-level menus - Chat (AI), Assistant, Fixer AI - are now one "AI" menu carrying every AI/fix page: Chat, Self-diagnose, Alerts & Fix all, Root cause, Problems, Commands, PC Care, Health checks, History, Assistant wizard, Packet capture. One click to any of them. Self-diagnose (live) tab added: shows every finding from the 24x7 _diag_auto_loop (already running since 9.158), colour-coded by severity. Each row has 'Ask AI to fix' (sends to Chat) and double-click to send that single finding to Chat. Run-now button for on-demand re-diag. nd_diag.full_diagnose() adds four new checks on top of analyze(): per-agent connectivity (stale, old-version), per-PC data freshness (missing health-*.csv / conn-*.csv in 24h), ND's own UI-watchdog stall count this session, Fix-my-PC status-file lag. New Chat tool nd_health_full returns the whole list structured.*

## Network Doctor 9.167

*9.167 + agent 2.9.67 - More weight off both sides (Rakesh, 29 Dec 14:22 "need more improvement in both app and agent"). Admin: _save_settings now COALESCES. It is called 89 times across the codebase - from hot paths every tick, from click handlers, from auto-loops. Each call wrote JSON + fsync to disk. Now a 400 ms coalescing timer collapses a burst into one actual disk write. Atomic-replace guarantee unchanged. On-close path flushes any pending write so nothing is lost on exit. Agent: hardware/OS WMI fields (computer-system, BIOS, CPU, GPU, OS version/build, product ID, install-date, Pen&Touch, system type) now CACHED for 1 hour. These fields barely change but the old code re-queried all of them every minute via WMI/CIM. WMI can hang 30-60 s when the service is degraded, which stalled the whole agent tick. Only the lightweight per-tick fields (adapter state, IP, disk free) are re-fetched every minute now.*

## Network Doctor 9.166

*9.166 + agent 2.9.66 - Two real fixes for the problems in Rakesh's screenshots (29 Dec 14:02 "not responding again and again also fix my pc is also not working properly"). _poll wall-clock budget: a single "call" callback that takes 500 ms was freezing the window for that long, even under the message-count cap. Now the poll loop breaks out as soon as ANY pass exceeds 30 ms wall-clock and comes back in 10 ms, so one slow callback = one small stutter, not a Not Responding dialog. fix-launch.cmd cleaned up: was being written with LF line endings instead of Windows CRLF, so cmd.exe echoed every command as it ran (the wall of raw commands in the screenshot). Rewritten with CRLF, cls-refresh-in-place display (no more infinite scrolling), 20-min cap instead of 40-min, and better status/elapsed-time view. Both gen_agent.py publish() and the agent's own self-update now force CRLF for .cmd files so the fix cannot regress.*

## Network Doctor 9.165

*9.165 + phone-agent 1.19.0 - Silent-but-complete phone agent (Rakesh, 29 Dec 11:46 "make the agent more better so its presence will be minimum but functions and data share will be best"). Kotlin heartbeat upgraded from a bare ping to a full data payload: battery level, charging state, network type (wifi/cell/eth), and the NEW notification-history entries since the last Kotlin push (offset-tracked in SharedPreferences, 32 KB cap per wake, at-least-once delivery). Means the admin PC gets fresh notification data even while Flutter is killed by the OS. The foreground-service notification is now IMPORTANCE_MIN - silent, no badge, no sound, collapsed to a single greyed line at the bottom of the notification shade (Android requires it to be visible for MediaProjection, but this is the least-visible it allows). Admin side: new /api/phone/heartbeat endpoint lands the Kotlin payloads into the same phones folder the full agent writes to, appends notif deltas to phone-<id>.notif.jsonl.*

## Network Doctor 9.164

*9.164 - Four more weight-reductions on the UI thread (Rakesh, 29 Dec 11:11 "need more improvement for hang issue, make app more lighter"). Adaptive tick: when the ND window is minimised to the taskbar the tick slows from 2 s to 10 s, when ND is behind another window it drops to 5 s - the UI has nothing to repaint in those states. Background threads keep running on their own schedules. _graph() skip: skips the Canvas redraw if the monitor's sample set has not actually changed since the last draw - stops a few hundred create_line/text calls every 2 s on an idle network. _talkers() throttle: was running every 2 s when the Monitor page is open; it's the heaviest UI-thread call we have (30 IPs x up to 300 remotes each, Counter builds, org lookups). Now held to at most once per 5 s on Monitor, 15 s elsewhere. _update_bw_column() throttle: was running every tick when sort-by-bandwidth is on - visible stutter on a long device list. Now once per 3 s.*

## Network Doctor 9.163

*9.163 - Two real UI-thread blockers removed (Rakesh, 29 Dec 11:05 "my pc is not hanging much nd is hanging"). Event-storm drain: _tick_once used to re-schedule itself via after(1,..) until the entire event backlog was drained - during a real storm (broadcast loop, ARP flood, hundreds of events a second) this pinned the UI back-to-back for the full storm. Now: per-tick insert cap down from 150 to 50, hard-cap the ever-processed backlog to the newest 1500 (older events are marked seen but NOT inserted - the Events table only keeps 1500 rows anyway), and NO self-scheduled follow-up - the natural 2 s tick drains the rest. Home tab refresh: _fill_threats + _needs_claude_rows do file I/O (reading brain files, scanning repeat-offender history) and were running on the UI thread every 6 s. Now moved to a daemon thread with a 20 s result cache - the UI render uses the cached snapshot while the worker refreshes it for the next tick.*

## Network Doctor 9.162

*9.162 - Found a real contributor to the hangs + added diagnosis + remote restart (Rakesh, 29 Dec 11:02 "my own pc is hanging even after update the app, even network doctor is hanging mostly"). _pc_is_busy() was itself part of the problem: it called psutil.cpu_percent(interval=0.2) on every check, which BLOCKS the calling thread for 200 ms. With multiple background loops each sampling independently, that was seconds of GIL contention per minute. Now cached: one sample is taken with interval=None (non-blocking, returns since-last-call) and shared across every loop for 15 s - the gate is now essentially free. UI-thread watchdog (new): the UI bumps a heartbeat every 2 s; a daemon thread checks every 5 s and when the heartbeat is >12 s stale, DUMPS every thread's current stack to the Watchdog log so we can see WHICH thread was holding the GIL during a freeze. Two new Chat tools: admin_app_restart (kill + relaunch NetworkDoctor.exe from Rakesh's phone without touching the frozen window), ui_watchdog_log (return the most recent freeze stack dumps for debugging).*

## Network Doctor 9.161

*9.161 + agent 2.9.64 - Never slow the system, make it faster (Rakesh, 29 Dec 10:34 "no app no agent should make the system slow or hang, instead it should make systems faster with better background service control better system control better ram and data control"). Three shipped: (1) Admin side drops its own process to BELOW_NORMAL priority + background I/O mode on startup - the Windows scheduler itself now deprioritises every thread of NetworkDoctor.exe whenever the user's apps want the CPU or disk. (2) PC agent's per-minute tasks (Get-TcpHealth, Send-Connections, Sync-Http, recorder check, Send-Auth, Send-Passkey) now ALL run under one overload gate - when HiCpu/HiRam/HiDisk is tripped, every non-essential task is skipped, including the 10-30 MB csv report push that would otherwise go up while the user's PC is already stuck at 100%. (3) Weekly deeper clean Sundays 13:00-13:30 (same idle-gate): Windows Update download cache, Delivery Optimization cache, and old crash dumps (>7 days). The daily 1 PM clean still runs; this is the Sunday-only addition that reclaims gigabytes. Full Fix-Slow / Fix-Disk still manual for the heavy repair jobs.*

## Network Doctor 9.160

*9.160 + agent 2.9.63 - Auto-clean moved from 2 AM to 1 PM (Rakesh, 29 Dec 10:29 "made the cleaning 1 to 130 in day because in night pcs are off mostly"). Window is now 13:00-13:30 Asia/Calcutta local, which matches the office lunch slot. The idle-gate (Pc-Is-Busy) still protects an active user - if someone is working through lunch the clean skips for that day and runs tomorrow when they're idle. Once-per-day guard unchanged. Log tag renamed day_clean (was night_clean).*

## Network Doctor 9.159

*9.159 + agent 2.9.62 - Admin unresponsiveness fix + nightly auto-clean on every PC (Rakesh, 29 Dec 10:22 "app is stop responding again and again and not properly working it should have auto clean cache and temp files in system so that pc can run faster and faster with the time"). Admin side: new _pc_is_busy() gate (cpu > 60% OR mem > 85%) now short-circuits the three auto-loops Rakesh noticed were piling up during busy moments - _diag_auto_loop, _lease_dedup_loop, _agent_audit_auto_loop all skip the tick when the admin PC is already under load, so ND no longer adds to a freeze. Agent 2.9.62: nightly auto-clean. Between 02:00 and 02:30 local, if the PC is IDLE (Pc-Is-Busy returns false) and the clean hasn't already run today, the agent silently purges files older than 24 h from %TEMP%, INetCache, CrashDumps, Windows Temp and flushes DNS. Light enough that the user never notices, but compounds over weeks so the PC stays fast. Full Fix-Slow / Fix-Disk stays on-demand for the heavy work.*

## Network Doctor 9.158

*9.158 - Granular reset + 24x7 background self-diagnose (Rakesh, 29 Dec 10:17 "need reset button for these everything or specific things like if i only want to reset everything or just blocked device or blocked sites or mac ip bind etc, and ai should be able to do that and diagnose also working 24X7"). New nd_router_reset.reset_category(cat) with these slices: all | leases (IP-MAC bindings) | site_blocks | device_blocks | bandwidth_limits | dns | firewall | queues | arp. Aliases ('websites' -> 'site_blocks', 'throttles' -> 'bandwidth_limits', 'ip_mac_bindings' -> 'leases', etc.) so natural phrasing works. Only ND-tagged items are touched - hand-made rules never removed. New Chat tool reset_category exposes the same from the phone. New background thread _diag_auto_loop runs nd_diag.analyze(self) every 15 min, caches the findings, and raises an admin alert (kind=ai_diagnose) for any NEW critical/warn finding - deduped by (severity, title) so a persistent problem alerts once, not every 15 min. The existing app_diagnose chat tool now prefers the cached findings (fresh within 15 min) to save a redundant pass. Zero LLM tokens burned - this is the rules-based diagnostic engine running on a schedule.*

## Network Doctor 9.157

*9.157 - One-click site block + one-click device block (Rakesh, 29 Dec 10:11 "block sites in a single click for all or a single user... blacklist or white list a device easily"). Six new Chat tools: block_site(domain, scope), unblock_site, list_site_blocks, block_device(mac), unblock_device, list_device_blocks. Site blocks use MikroTik address-list with DNS resolve (comment ND: site-block <domain>) + a firewall drop rule, scope='all' for fleet-wide or scope='mac:...'/'ip:...' for one device. Device blocks are a MikroTik firewall drop by src-mac. All ND-tagged - Router Reset removes them cleanly. Honest limit noted in tool description: for phones with MAC randomization (Android 10+), the block covers the ONE MAC currently seen; rotation-tracking is a separate build.*

## Network Doctor 9.156

*9.156 - Per-device bandwidth throttle + switch-port block + topology (Rakesh, 29 Dec 10:00 "networking and usage control more better and also need device block from switches and network map more better"). New nd_netcontrol module with three capabilities: (1) set_bandwidth_limit(ip, mbps, label) adds /queue/simple ND: bwlimit for one device (idempotent - replaces any existing ND queue for that IP), with clear_bandwidth_limit + list_bandwidth_limits to inspect/undo; (2) block_switch_port via /interface/bridge/host lookup: finds the MikroTik bridge port the device sits behind and disables it - cuts the device off the LAN at the router side even when the downstream TP-Link switch has no API we can drive. The lookup ALSO reports "siblings" on the same port and flags switch_uplink=true when >=3 devices share it, so Rakesh is warned before blocking a port that would also kill a whole switch's worth of devices; (3) network_topology returns LAN grouped by MikroTik bridge port - the data the next Network Map rev will render visually. Seven new Chat tools: set_bandwidth_limit, clear_bandwidth_limit, list_bandwidth_limits, locate_switch_port, block_switch_port, unblock_switch_port, network_topology. Every change is ND-tagged so the existing Router Reset can remove them cleanly, and the deny-list from 9.153 still blocks the truly dangerous paths. Honest limit noted in the module header: the TP-Link ES216G itself has no public API, so block is at the MikroTik side of the uplink, not per-port on the switch.*

## Network Doctor 9.155

*9.155 - Reset ALL reserved IPs button (Rakesh, 29 Dec 09:10 "i want a button which will reset all reserved ip"). New Setup button next to the existing "Reset ND changes" one that wipes EVERY static DHCP reservation on the MikroTik (including hand-made ones), not just the ND-tagged ones. Two confirmation dialogs because this disrupts cameras / NVR / printers / fixed-IP PCs - they'll get new IPs on next DHCP renew, and the NVR's camera list, bookmarked IPs and hard-coded addresses will need re-pointing. Dynamic leases are left alone (RouterOS re-creates them anyway). Not safe-mode-gated (safe mode is about background writes; this is explicit user-click). Chat tool router_wipe_all_reservations exposes the same from the phone, and the system prompt tells Claude to only call it on explicit "wipe all reservations" / "reset all reserved ip".*

## Network Doctor 9.154

*9.154 - Installer fix: no more "CreateProcess failed; code 740" (Rakesh, 28 Dec 17:47). The Finish-page "Launch Network Doctor now" tried to spawn the EXE directly. Because NetworkDoctor.exe is manifested requireAdministrator (needed for schtasks / firewall) and the installer runs per-user (PrivilegesRequired=lowest), Windows refused with elevation-required. Added shellexec + runasoriginaluser flags so Inno uses ShellExecute, which honours the EXE's manifest and triggers UAC properly. No functional change to the installed app.*

## Network Doctor 9.153

*9.153 - MikroTik safety audit, every write-path proven safe (Rakesh, 28 Dec 17:36 "make sure microtik stay safe with cmds which will not make things worse again"). Found the last two background router-writes that bypassed safe mode: _cleanup_stale_reservations and _auto_reserve_stable_ips, both called hourly from _agent_revival_loop. Both now check router_safe_mode first - the ONLY router-writes that still run on their own are the hand-made ones the user explicitly pins via Setup clicks. Also added a hard deny-list in nd_routeros.RouterOS.cmd that refuses /system/reset-configuration, /system/routerboard/reset, /system/shutdown, /ip/route/* (routing changes), /interface/pppoe-client/* (the WAN link), /interface/ethernet/set (the WAN ether), and /user/* (admin users). The app has never sent these, but the deny-list closes the door against a future regression or a chat-tool mistake. /system/reboot is NOT on the deny-list - the one-click "Fix + reboot MikroTik" flow needs it, with its two-click user confirm.*

## Network Doctor 9.152

*9.152 - Agent audit + auto-fix runs automatically (Rakesh, 28 Dec 17:31 "do it"). New background thread kicks in 2 minutes after app startup, then every 30 minutes: runs the full agent audit (stale / old / missing data / self_check_fail / ok), queues update-now on every non-OK PC, queues self-heal on every PC whose self_check shows a missing task, and pushes the Setup enabler to the Startup folder of pre-2.3.2 PCs that can't self-update. Each pass writes one line to the Watchdog log naming the verdict counts and how many fixes were queued, so there is a real audit trail. Nothing to click - as long as the admin app is running, the fleet stays current by itself.*

## Network Doctor 9.151

*9.151 + agent 2.9.61 - Make the agents actually do what they're meant to (Rakesh, 28 Dec 17:22 "make the agents more better so that it can do which meant to done by it"). Three agent-side improvements. (1) Every pc-*.json now carries a self_check block: agent_up_s, send_ok, send_fail_last, task_keep_ok, task_boot_ok, task_watch_ok, wmi_ok, ps_version, is_system - so the admin's Agent Audit sees per-PC diagnosis instead of just "last report time". (2) Cheap task-health probe every 60 s in the background loop: four schtasks /Query calls - if any of the four core tasks is MISSING (someone deleted it, GPO disabled it, Windows task-scheduler corruption), Self-Heal fires immediately instead of waiting up to 10 min. (3) New agent-want 'self-heal' handler: the admin audit queues this for any PC whose self_check shows a missing task, and the agent repairs its own tasks on the next poll. Admin-side Agent Audit now ALSO reports a new 'self_check_fail' verdict that surfaces these specific agent-side problems (http-send-fail / task-*-missing / wmi-broken / not-running-as-SYSTEM / no-report-url). Fix-all now queues self-heal for those PCs.*

## Network Doctor 9.150

*9.150 - One-click agent audit + fix (Rakesh, 28 Dec 17:17 "check all agents which are stale or many things are missing from them. they are still not sending many data"). New nd_agent_audit.py reads every pc-*.json on file and gives each PC one of four verdicts: stale (no report in >1 h), old_agent (below current agent version), missing (fields the admin UI needs are empty - CPU name, RAM/disk size, encryption/firewall state, IPv6, Windows user), or ok. New Setup card "Audit every PC agent" with Audit now (shows each PC's state in a scrollable window) and "Fix all non-OK PCs" (queues update-now on the LAN for every non-OK PC; for pre-2.3.2 PCs that can't self-update, ALSO pushes the Setup enabler to their Startup folder so they install the current agent at next login). Two Chat tools agent_audit and agent_audit_fix expose the same from the phone. Registered in SOURCE_FILES + CI hidden-imports so auto-update ships it.*

## Network Doctor 9.149

*9.149 - Watched switches: make sure the Save-Config stays applied (Rakesh, 28 Dec 17:11 "done but make sure it will stay like that"). New Setup card "Watch my TP-Link switches - alert me if their IP changes". After Rakesh sets his ES216G to 192.168.0.3 + presses Save Config in its web UI, he clicks "Add this switch..." and gives the IP + MAC + a label. The existing 30 s gateway-guard loop now ALSO checks the MikroTik's ARP table for every watched switch and alerts on any state change: P1 "Watched switch reverted to the gateway IP" (the Save Config was lost or someone pressed reset), P2 "Watched switch IP changed" (moved to a different IP), P2 "Watched switch is offline" (not answering ARP). Alerts are deduped per switch so one state change fires one alert, not one per tick. New Chat tool switch_check runs the same check on demand from the phone. Zero config changes to the switches themselves - we just watch, so there's no way for this to make things worse.*

## Network Doctor 9.148

*9.148 - One-click "Fix my network" (Rakesh, 28 Dec 17:01 "it should have a simple button where i clicked on it and this type of issue will solve in 30 seconds"). New Setup card with two buttons: "Fix my network now" (cleans every duplicate IP-MAC bind on the router keeping the newest per device, pins admin PC's ARP to the real MikroTik if impersonated, flushes DNS + /release + /renew on admin, queues net-renew fleet-wide - ~30-60s total, no MikroTik config changed) and "Fix + reboot MikroTik" (same + router reboot, second confirm because the whole office is offline for ~45s). New background loop runs the duplicate-lease dedup every 5 minutes so the Mukesh double-bind never silently returns. Chat tool fix_network_now exposes the same from the phone. Honest limit in the card: the TP-Link ES216G cannot be reconfigured from software - its IP is set in its own web UI and needs Save Config pressed, that's the one-time hardening that prevents it reverting to .1 on the next power cut.*

## Network Doctor 9.147

*9.147 - Audit sweep of the whole recovery chain (Rakesh, 28 Dec 16:58 "then double check everything all interconnected and related functions are parts which can make things worse or good both and update the app"). Four real risks found and fixed. (1) _autoreserve_fixed now refuses to create an IP conflict - if the target IP is already held by a different MAC, it skips and logs "ip-conflict-skip" instead of creating the double-bind Mukesh had. Also cleans up its OWN duplicate leases by MAC on each pass (keeps the newest ND lease, removes older ND duplicates - hand-made leases are never touched). (2) Gateway Guard now invalidates its cached router MAC when the gateway comes back from an outage, in case the MikroTik was replaced or had an interface swap - trusting a stale MAC and pinning it would strand the admin PC permanently. (3) Any static ARP pin auto-expires after 24 h of no conflict, so a router hardware swap can never be locked out by a stale defence. (4) New installs now default to router_safe_mode=True so brand-new users start protected - existing installs keep their saved choice. No version bump of the agent.*

## Network Doctor 9.146

*9.146 + agent 2.9.60 - Safety gate for router-down case (Rakesh, 28 Dec 16:53 "what will happen if 192.168.0.1 will unreachable"). Caught a dangerous bug in the 9.145 auto-recovery: if the MikroTik itself is unreachable (rebooting, powered off, uplink cut) the recovery would run ipconfig /release on admin PC + queue net-renew fleet-wide, but the subsequent /renew would never complete (the MikroTik IS the DHCP server) and every PC would end up stranded with no IP. Now both the admin recovery AND the agent handler ping the gateway first; if unreachable they only flush DNS and wait, skipping release/renew entirely. Also added a safety for the ambiguous "gateway pings but RouterOS API is silent" case (could be a switch impersonating the router while the real router is down) - same skip-release-but-flush behaviour. The next watchdog tick retries the full recovery once the gateway answers again. Agent 2.9.60 handles the same gate on each PC.*

## Network Doctor 9.145

*9.145 + agent 2.9.59 - Automatic internet-outage recovery (Rakesh, 28 Dec 16:34 "it should be done automatically after whenever more than 10 seconds internet can not access"). The WAN watchdog already pings 1.1.1.1 + 8.8.8.8 every 10 s; now the FIRST confirmed miss (~10 s of real outage) fires _wan_auto_recover in a background thread: (1) gateway-guard learns the MikroTik's real MAC and pins the admin PC's ARP if a device stole the gateway IP (the TP-Link-at-.1 case); (2) admin PC runs ipconfig /flushdns + /release + /renew; (3) 'net-renew' is queued fleet-wide on the LAN agent-want channel so every PC on agent 2.9.59+ refreshes DHCP/DNS without waiting for a reboot. Agent 2.9.59 handles 'net-renew' with ipconfig /flushdns + arp -d * + /release + /renew. Everything is logged to the Watchdog log for audit. The P2 alert still waits for the 2nd miss (~20 s) so a transient 10 s hiccup doesn't ping Rakesh for nothing; auto-fix is safe to run even on a transient.*

## Network Doctor 9.144

*9.144 - Gateway Guard: detects + mitigates the "TP-Link switch stole 192.168.0.1" outage (Rakesh, 28 Dec 16:26 "today is the second time tp link switches ip changed to 0.1 automatically and my whole internet goes down... i don't want to see that again and feel helpless for an hour"). New nd_gateway_guard.py runs a background thread in the admin app: learns the MikroTik's real MAC once per hour via RouterOS, then every 30 s compares that to what the admin PC's ARP cache resolves 192.168.0.1 to. On mismatch it (1) PINS the admin PC's ARP with netsh static-neighbor so the admin app itself keeps working through the conflict, and (2) raises a P1 alert naming the imposter MAC + its OUI vendor hint (TP-Link / Realtek-switch / Cisco / HP / Ubiquiti). New Chat (AI) tool gateway_check runs the same check on demand, so Rakesh can ask "is tp link stealing ip again" from his phone when the office is dark. Registered in SOURCE_FILES + CI hidden-imports so the auto-update ships it.*

## Network Doctor 9.143

*9.143 - Safe mode: never change the MikroTik from any automated path (Rakesh, 28 Dec 16:19 "main microtik will be safe and we can control tp link routers transfer to dhcp and make internet stop again in future"). New Setup toggle "Safe mode - never change the MikroTik unless I click a button". When on: the hourly auto-pin of permanent devices + the auto-DNS pin + every other background router-write are all skipped. Setup buttons (Pin my PC, Pin all now, Reset ND changes) still work when the user clicks them - nothing is taken away; what changes is that ND can never again edit the router on its own. Honest note in the card: the TP-Link ES216G is a Layer-2 Easy Smart switch (VLANs + port control + simple QoS) - it cannot run DHCP, so DHCP always stays on the MikroTik; safe mode is what gives Rakesh the peace of mind he was asking for.*

## Network Doctor 9.142

*9.142 - Router reset + visibility (Rakesh, 28 Dec 16:07 "make a reset button which directly reset every cmd given by network doctor to microtik router... it stopped my whole internet for an hour because of ip mac binding, tp link routers are auto changing in dhcp even they are managed switches, mukesh pc is getting two ip bind"). New nd_router_reset.py + a Setup card ("Reset every change Network Doctor made on the router") with Preview + Reset buttons. Preview lists every ND-tagged item (DHCP reservations, firewall rules, mangle, address-list, queues, static ARP, DHCP DNS pins) AND the three bad states Rakesh named: one MAC with 2+ leases (the Mukesh case), one IP with 2+ MACs, and a managed switch sitting in DHCP (why TP-Link switches keep "auto-changing" in his lease list). Reset removes only the items NetworkDoctor added - items set by hand on the router are never touched. The bad-state issues are reported but not auto-removed because they need per-item decisions (deleting a switch's DHCP lease without first setting it static in its own web UI would drop it off the network). Two new Chat (AI) tools: router_changes_preview and router_reset_nd_changes, so Rakesh can run the whole flow from Chat too.*

## Network Doctor 9.141

*9.141 - Hide the View (Table/List) dropdown on pages where it does nothing (Rakesh, 28 Dec 16:01 "same look everywhere if anyone is selected then what is the use for that"). The dropdown toggles columns-vs-one-line on Treeview-based pages (Devices, Cameras, Computers, Alerts, Usage, ...); on Home / Chat (AI) / Assistant / Setup the layout is cards or custom widgets and the choice is ignored. show_view() now detects whether the current page has any registered Treeview and packs/unpacks the dropdown accordingly, so the control only appears where it actually changes the display.*

## Network Doctor 9.140

*9.140 - Stale-PC heal loop + revive_stale_pc chat tool (Rakesh, 26 Dec 11:51 "stale pc issue is still not solved"). The admin PC self-heal used to run ONCE at startup, 30 s after the GUI came up - if the SYSTEM agent died again later, the IT PC went stale again and nothing kicked it until the next app restart. Now it loops every 10 min, VERIFIES by watching the local pc-<OWN>.json mtime for 90 s after schtasks /Run, and escalates to re-creating the scheduled task + re-writing the bundled agent when /Run didn't produce a fresh report. Chat also learns a new revive_stale_pc tool: for the IT PC it kicks the self-heal immediately; for any other PC it queues update-now on the LAN + pushes the Setup enabler to that PC's Startup folder.*

## Network Doctor 9.139

*9.139 - Chat (AI) tab improvements (Rakesh, 26 Dec: "need lots of improvements"). Three fixes to Chat: (1) new push_agent_update tool so "update all pc agents" actually works instead of answering "I can't push agent updates"; (2) new fix_everything_now tool so "fix everything" triggers the admin UI's own Fix-everything flow; (3) list_pcs rows now carry is_old / is_stale / last_age_minutes / current_agent_version so Claude stops saying contradictory things like "agent 2.9.48, not flagged as old, but offline for 3 days". run_pc_care also stopped lying about cloud failures: it tries the LAN queue first (which is what actually reaches the PC on this LAN) and only falls back to the admin cloud when the LAN queue fails.*

## Network Doctor 9.138

## Network Doctor 9.93 + mobile 1.111.0 + phone agent 1.13.0

*Phone agent 1.13.0 - MONITOR-ONLY: never blocks or filters any app.* Track & trace only (location, app usage time+data, call/SMS metadata, screen checks). All app-blocking, bedtime/time limits, adult-app blocking and the safe-content DNS VPN are turned OFF - YouTube, Play Store, UPI and every other app stay fully working. Any previously-running safe-content VPN is torn down automatically.


*Phone agent 1.12.0 - FIX: safe-content VPN no longer breaks internet.* The safe-DNS VPN now actually forwards DNS queries to the filter (it used to route them with nothing relaying them, which killed all name resolution). Only DNS enters the tunnel; everything else is untouched; if forwarding ever fails it tears itself down so the phone always keeps internet.

*Phone agent 1.11.0 - whole-app PIN lock:* once the parent sets a PIN, the agent itself is locked - the child can't open it to change the office address, stop reporting or touch the controls. It re-locks when the app leaves the screen. Monitoring keeps running while locked.

**Cloud phone tracking + Google sign-in (no PC).**
- New Cloudflare backend in the repo (`cloud/`): the phone agent reports to the cloud (set its address to your cloud URL - no app change), and the admin app reads from the cloud. Deploy guide in `cloud/README.md`.
- The Phones menu now signs in with **Google, in the browser - no email, no activation secret** (the old secret box is gone). One-time Cloud setup (menu > Cloud setup): cloud address + your Google Web client id.
- Everything (location, screen checks, controls, remote actions) runs against the cloud; the fingerprint/screen-lock gate still applies.

**Get agents from inside the apps - no files passed by hand.**
- **Admin app -> About -> Install agents:** the **phone agent** downloads from here (open the link on the child's/family phone, or Copy link to send it there), and the **PC agent/app** too (download on any PC). Both always fetch the newest build from GitHub.
- **PC app -> Setup -> "Get PC agent (download)":** opens the latest PC installer in the browser; push-install is still the hands-off way for office PCs.
- With auto-update already on, you install once and the apps keep themselves current.

## Network Doctor 9.92 + mobile 1.109.0

**All three apps auto-update, no repeated permission.**
- The **admin app** now auto-downloads, checksum-verifies and launches each new version itself (it used to only show a banner). The **phone agent** (since 1.9.0) and the **PC app** already self-update. New features ship the same way - the updater just pulls the latest release, whatever was added.
- Honest OS limits that no app can remove: Android shows one **Install** tap per update (only device-owner/factory-reset enrolment removes it), and Windows shows the **UAC** prompt when the PC installer runs elevated.

**Backup so nothing is ever lost.**
- **Full reset now backs up first:** it makes a complete zip of everything the app stored and only deletes once that backup exists - if the backup fails, it stops and deletes nothing. The reset message shows the backup's path.
- **Backup now** button (Setup) - a full, verified backup zip anytime.
- **Auto-backup every 3 days** into your backup folder, keeping the last 10.
- **Backup folder...** lets you point backups at a folder inside your **Google Drive** - then every auto-backup is on your Drive automatically, no password/OAuth. Default: ~/NetworkDoctor-Backups.

## Network Doctor 9.91 + mobile 1.108.0

**Phone tracking is now private to your account + lockable.**
- The **Phones** menu only opens after you **sign in with your owner email** in the admin app (a Sign-in gate; the top-right menu has Sign out). A non-signed-in admin app sees nothing, and the phone endpoints already refuse without your session.
- New **"Require fingerprint / screen lock"** option (Phones menu, top-right) - the menu then opens only after your fingerprint or phone screen-lock.
- **Off the PC entirely:** a child's phone screen checks are stored in a separate `phones` folder, so the PC app's own screenshot viewer never shows them; phone data lives only in your logged-in mobile app.

## Network Doctor 9.90 + mobile 1.107.0

**Glance at recent screens (not a file copy).**
- The **Screen check** button on a phone card now opens a **swipeable gallery of the recent screens** (newest first, with times) - so you can randomly check what game he's playing, what video/photo he's viewing or what music is on, across the last several checks, not just the latest one.
- These are the transparent screen checks the agent already takes (recording indicator shown) - still screenshots of the moment, never files pulled from his gallery. Combine with **app usage** (which games/apps, how long) and **Screenshot now** (peek this instant).

## Network Doctor 9.89 + mobile 1.106.0

*Admin app 1.106.0 - People & numbers:* every number the child calls/texts, **sorted by who contacts most** (saved contacts included, so a friend calling too much rises to the top), each with call/text counts, total talk time and an "a lot" badge at 10+. **Tap any name for the full call list** - every call in/out/missed with its time and length. Saved = green, not-in-contacts = orange. Metadata only.

*Earlier - People & numbers:* each phone card now lists who the child calls/texts by **saved contact name** (known friend, green) vs **a number not in contacts** (orange, floated to the top), with call/text counts - so you can tell a friend from a stranger at a glance and ask about the unknown ones. Metadata only.

*Phone agent 1.10.0 - child fraud safety:* flags a call or text from a **number the phone has never contacted before** (the usual shape of a fraud/grooming first contact) in the Activity log - metadata only, never message text. **Scam/phishing/malware sites are already blocked** by the safe-content filter (CleanBrowsing Family blocks malicious + phishing domains alongside adult content), so no change was needed there.

*Phone agent 1.9.0:* **self-updates automatically** - like the PC agent, it checks GitHub once a day, downloads and checksum-verifies the new APK and launches the installer (one Install tap; fully silent needs device-owner). A **Check now** button is on the agent screen.

**Full reset / change device.**
- **PC app:** Setup -> "Reset / change device" -> Full reset. Wipes everything this PC saved - paired phones, report key, Pro sign-in, device tags & logins, phone controls + queued commands, and all stored screenshots/history/logs - then asks you to reopen (a fresh report key is made on first start). Two confirmations; does not touch PCs, cameras or the router.
- **Admin app:** About -> "Reset / change device" -> Full reset. Forgets every paired PC, sign-in, remembered address and setting, back to a fresh install. Two confirmations; the office PC and its data are untouched.

## Network Doctor 9.88

#### agent version 2.9.47   ·   mobile 1.102.0   ·   phone agent 1.8.0

**Phone agent: much more advanced.**
- **Tougher connection + offline**: the agent tries the internet address AND an optional office-Wi-Fi address (works with no internet on the LAN), remembers whichever worked, retries a backlog every 45s, and sends small location reports ahead of big screenshots on a slow link.
- **Works with no office network at all (home / child phone)**: set limits, bedtime, safe content, screen check and uninstall-lock ON THE PHONE behind a parent PIN - the agent enforces them fully offline; app-blocking and safe-content DNS need no server.
- **Idle phones are skipped**: automatic screen checks only fire while the phone is actually in use (screen on + unlocked); no useless lock-screen shots, less data and battery.
- **Remote actions** from the admin app (Phones card): Locate now, Screenshot now, Lock now, Ring (find the phone), Stop ring, and push a full-screen Message. The agent picks these up within ~15s.
- **Live location & geofences**: arrive/leave a saved place is logged; each phone card shows a recent trail plot and an "Open in Maps" button for the exact spot.
- **Reliability (never stops)**: restart after reboot + a one-tap "keep running" battery-optimisation exemption. Honest limit: a deliberate force-stop in Settings still halts it until the next boot/open; only device-owner enrolment (factory reset) closes that fully.
- **Activity log** per phone: app opens, blocked attempts, and arrive/leave, newest first. (Domain-level web history needs the safe-DNS filter to log names - a tested follow-up, not shipped blind.)
- Device lock and ring need the uninstall lock (device admin) on; Locate/Screenshot need their one-time approvals already given.

## Network Doctor 9.87

#### agent version 2.9.47   ·   mobile 1.101.0   ·   phone agent 1.5.0

**Screen check: now on every app open + every minute.**
- The managed phone takes a screenshot the moment any app comes to the front (debounced ~8s), and on a timer you set down to **every 1 minute** (default 1 min).
- Phone shots now use the **same name and folder as PC screenshots** (shot-<device>-YYYYMMDD-HHMMSS.jpg in the owner-only private folder), so they appear in the same screenshot viewer, delivery-health and keep/expire as every PC.

## Network Doctor 9.86

#### agent version 2.9.47   ·   mobile 1.100.0   ·   phone agent 1.4.0

**Screen check for managed / children's phones (one-time approval).**
- The phone agent can take a screenshot every few minutes after the phone allows it **once** - the child is never asked again (until the phone restarts, when a single notification asks once more). Android always shows a recording dot while it is on; that cannot be hidden without full device enrolment.
- Turn it on per phone in the admin app: **Phones -> Parental controls -> Screen check**, and set how often (5-60 min).
- View the latest screen from each phone's card: **Phones -> Screen check**. Only the newest few are kept; nothing piles up on the phone or the PC.
- Still metadata-only everywhere else: no message text, no WhatsApp/Instagram chats, no call recording.

**Stop uninstall (managed / children's phones).**
- The agent can be locked on the phone so it cannot be uninstalled directly. The phone turns on device admin **once** (one tap); after that Android blocks removal until device admin is turned off again.
- Turn it on per phone: **Phones -> Parental controls -> Stop uninstall**.
- Honest limit: this blocks a direct uninstall. Fully locking the "turn off device admin" screen behind your approval would need full device-owner enrolment (a factory reset), which we are not doing; no uninstall-evasion trickery is used.

## Network Doctor 9.85

#### agent version 2.9.47   ·   mobile 1.98.0   ·   phone agent 1.2.0

- **Parental / device controls for the phone agent, set from the admin app.** On the Phones tab, each phone now has a "Parental controls" sheet: turn controls on, a daily screen-time limit, a bedtime window when the phone rests, per-app daily limits (YouTube, Instagram, WhatsApp, Facebook), and "safe content" which blocks adult apps and forces a family-safe DNS (adult websites blocked, Google/YouTube safe-search on). The decision of what to block lives in the agent's tested rule engine; the phone shows a plain block screen with the reason, and the agent itself and the system UI can never be blocked, so a phone is never bricked. The PC stores each phone's policy and serves it to the agent over the tunnel; only a signed-in Pro user can change it. Works for company handsets and, openly installed, a child's phone.

