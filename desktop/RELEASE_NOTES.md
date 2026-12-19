## Network Doctor 9.77

#### agent version 2.9.47   ·   mobile 1.95.0

- **"Fix all" and "Fix & clear everything" now really clear the list.** An alert the app cannot fix by itself (a breach with real proof, a failing disk, a port forward only a person should close) was counted and then left **open**, so the same rows sat on the list however often the buttons were pressed, and every later report counted up on them (Times: 7868). Now the row is always closed to a definite state: plain **Fix all** marks it **Needs you** - still listed under "Real issues only" so you act on it, but it stops re-opening and re-counting; **Fix & clear everything** takes it off the alert list as its confirmation promises, with the condition still shown on the Computers / Security pages.
- **A PC whose issues are all handled no longer says "Noted - needs you".** A one-line-per-PC row whose own Fix column read "No action needed - all 13 items on this PC are handled" still showed the status "Noted - needs you" next to it, which looked as if nothing had been fixed. Such a row now reads **Handled - nothing to do (13)** (or "Fixed (all 13)").
- **The "keeps coming back - needs a permanent fix" banner only counts what still needs you.** It treated every alert that was not literally "fixed" as still open, so two problems whose every log entry already read *acknowledged* kept the banner (and its Send-to-Claude button) alive.
- **DVR / NVR recorders are listed apart from the cameras again.** A recorder that serves no readable web page (XMeye / DVRIP only) and is named or tagged like a camera was grouped with the 46 cameras it records. The app already knows its recorders - anything with a saved channel map is one - so that proof now decides: recorders go in **DVR / NVR recorders**, and a camera sitting on a recorder's channel is a camera, whatever it is called.
- **New: "Stop cameras changing their IP" (Cameras & DVR / NVR page).** Cameras here keep moving to a different address, which breaks the recorder channel pointing at them. A router reservation cannot hold them - most of these boards invent a new (locally administered) MAC on every boot, and some ship with a cloned / blank MAC shared by several cameras, and a reservation is keyed by MAC. The new screen lists every camera and recorder with **why** its IP moves, then writes the address **inside the camera** (DHCP off) one at a time, verifying each. Nothing moves to a new address - every camera keeps the IP it has today, so recorder channels, saved maps and tags all stay correct.

## Network Doctor 9.76

#### agent version 2.9.47   ·   mobile 1.95.0

- **Phone now keeps working from outside the office after a restart.** The remote (internet) address a phone uses can change when the PC's tunnel restarts, which left the phone able to connect on office Wi-Fi but not from outside (Rakesh, 17 Dec). The PC now tells the phone its current remote address every time they talk on the LAN, and the phone adopts it automatically - so being on Wi-Fi once refreshes outside access. (Remote access still needs Pro ON and at least one user added in Setup > Users & sign-in; without a user the PC refuses outside connections by design.)

## Network Doctor 9.75

#### agent version 2.9.47   ·   mobile 1.94.0

- **Detects the three connection problems that make apps stall and crash** (Rakesh, 17 Dec: websites stuck on "Connecting...", slow downloads, apps/browser crashing again and again). Each PC's agent now watches for: (1) **handshake stall** - many connections stuck opening, so apps sit on "Connecting..."; (2) **overload / TCP ZeroWindow** - CPU and memory both maxed, so the PC tells servers to pause and every transfer freezes; (3) **connection resets** - a jump in dropped/reset connections, the "connection lost (10054)" that crash-loops apps. They show up per PC with a plain cause and the fix (usually Free CPU/RAM on the overloaded PC).

## Network Doctor 9.74

#### agent version 2.9.46   ·   mobile 1.94.0

- **Compliance list finally shows the PCs (real root cause found).** The per-PC list under the cards was blank because the code called .pack() on a table that was already grid-placed - that raised an error mid-build and left the list empty while the cards still showed counts. Removed that one call; clicking "Must replace" / "Need a fix" / "Fully compliant" now lists the PCs as it should.

## Network Doctor 9.73

#### agent version 2.9.46   ·   mobile 1.94.0

- **Google sign-in Pro activation is now on the Pro / Activate tab** (where you look for it). Setup > Pro / Activate now has "Sign in with Google (Pro)" at the top - activate with the owner Google account, no licence key. It reads the account already signed into Chrome; instant if it matches. The licence-key box is still there as an alternative.

## Network Doctor 9.72

#### agent version 2.9.46   ·   mobile 1.94.0

- **No more pointless "admin login" prompt when agents are already current.** "Fix everything + update agents" now checks first whether any PC actually runs an OLD agent that can't self-update. If every agent is current (they self-update over the network), it just nudges them and asks for nothing. The admin login is requested only when a genuinely old agent remains, and the message now names those PCs instead of asking blindly.

## Network Doctor 9.71

#### agent version 2.9.46   ·   mobile 1.94.0

- **Camera / NVR / DVR tags now survive a reinstall or PC wipe.** Device tags, names and departments are mirrored to the shared folder and restored automatically on a fresh install - you never have to re-tag after reinstalling.
- **Scan band is back on the upper side on Home.** A bug packed it at the bottom when returning to Home (the nav anchor was wrong); it now sits at the top as intended. This also removes the empty band that was appearing under the menu.

## Network Doctor 9.70

#### agent version 2.9.46   ·   mobile 1.94.0

- **Pro activation by Google sign-in - no key to type.** Setup > Pro now has "Sign in with Google (Pro)". It reads the Google account already signed into Chrome on this PC; if it's the owner account, Pro turns on instantly and stays on - no licence key, works offline afterwards. If no owner account is signed into Chrome yet, it opens Google sign-in and you confirm the email once. The email is matched locally against the built-in owner account; nothing leaves the PC.

## Network Doctor 9.69

#### agent version 2.9.46   ·   mobile 1.94.0

- **DPDP compliance now follows the machine, not the PC name.** Each computer is identified by its stable hardware ID (Windows MachineGuid / BIOS serial) instead of its name, so when you rename a PC or replace it for DPDP, it keeps a single compliance row with its current name and OS - the old name no longer lingers as a duplicate, and nothing has to be set up again. A very old agent with no hardware ID still falls back to its name.

## Network Doctor 9.68

#### agent version 2.9.46   ·   mobile 1.94.0

- **Browser history now really captures today's visits.** The diagnostic added last build confirmed the cause: the agent read the History DB but found "no visits in the last 7 days" even when the PC browsed all day, because Chrome keeps the day's visits in a write-ahead log that hadn't been merged into the copied database. The agent now checkpoints (merges) that log before reading, so same-day Google Sheets / web visits show up.
- Hardened the scan band so returning to Home always re-shows it correctly.

## Network Doctor 9.67

#### agent version 2.9.45   ·   mobile 1.94.0

- **The repeating "photolaunch.exe breach" is fixed - it was a false alarm.** photolaunch.exe is part of WPS Office - a legitimate, signed program. It kept getting flagged (56 times on HITESH-STORE) because it calls WPS's own cloud, which the agent didn't recognise, and a "Security clean" could never remove a genuine signed app, so the alert never cleared. Now: a validly-signed program from a real publisher (WPS, Tally, Adobe, Google...) calling its own cloud is no longer scored as a breach - only living-off-the-land tools (rundll32, mshta, powershell, etc.) still score even when signed, so a real abuse can't hide. WPS helpers (photolaunch and friends) are also on the known-safe list. Existing photolaunch alerts will auto-clear within a few minutes and won't come back.

## Network Doctor 9.66

#### agent version 2.9.44   ·   mobile 1.94.0

- **A single place that explains every blank page.** Computers > Diagnose all agents now opens with a "Data feeds received" panel: one line per feed the tabs read (Screenshots, Website history, Apps & usage, PC health, Connections, Logins, Self-heal, Activity timeline, File events, Data-copy) showing how many PCs delivered it, how many files, and how fresh. A feed at 0 PCs (red) is exactly why that page looks blank - so you can see the cause at a glance instead of checking each tab.
- Verified end to end that the agent writes, syncs and the app reads the same set of files for every feed - no feed is missing from the upload filter.

## Network Doctor 9.65

#### agent version 2.9.44   ·   mobile 1.94.0

- **Compliance list no longer looks blank.** Clicking a card (Need a fix / Must replace / Fully compliant) now always fills the list below, and if there is genuinely nothing to show it says why ("press Refresh", "no PC has this verdict") instead of an empty panel. The list is also tolerant of the report shape so a mismatch can't silently blank it.
- **Blank browser-history now explains itself.** When a PC's history is empty, the message now says the actual reason the agent reports (no browser profile, file was locked, or no visits in the last 7 days) instead of a generic line.

## Network Doctor 9.64

#### agent version 2.9.44   ·   mobile 1.94.0

- **Website history & full URL history now actually fill in.** The Day-timeline + screenshots already worked, which showed browsing was happening - but the Websites and Full-history tabs stayed blank. Cause: Chrome/Edge keep recent visits in a write-ahead log (History-wal), and the agent copied only the main History file, so the newest visits were invisible and the query often came back empty. The agent now copies the History DB together with its -wal/-shm siblings using a lock-proof read (so a running browser no longer blocks it) and computes the time window in UTC. Browser history will appear on the next agent report.

## Network Doctor 9.63

#### agent version 2.9.43   ·   mobile 1.94.0

- **A "Fix" button on every computer row.** The Computer list now has a last column that shows **⚡ Fix** on any PC that is reporting and has something the agent can actually fix (a warning/critical finding, or heavy CPU/RAM/disk). Click it to run the full fix on just that one PC - free CPU/RAM, clean & check the disk, repair slow/hang, security clean - so you fix PCs one by one without opening each. A stale/off or quarantined PC shows "-" (can't be fixed from here). The same action is in the right-click menu too. For alerts, keep using **Fix all** on the Alerts list.

## Network Doctor 9.62

#### agent version 2.9.43   ·   mobile 1.94.0

- **Computer list colours now tell the four states apart at a glance.** Before, a stale PC that still carried an old finding was painted red like a live critical PC, and a stale PC with no finding was an almost-white grey that looked like an OK row. Now: red = a live critical PC, amber = a live warning, blue-grey with dimmed text = not reporting (stale/asleep), indigo = quarantined. A PC that isn't reporting is always coloured stale - never red - because its health reading is old, so it can't be trusted as "critical".

## Network Doctor 9.61

#### agent version 2.9.43   ·   mobile 1.94.0

- **Grey gap between the menu and the list is gone for real.** The real cause: the sub-tab row kept the reserved height from the previous section (e.g. Fixer AI's two rows of sub-tabs), so a one-sub-tab page like Computers showed an empty band. The sub-tab row now resets its height on every section, so the list starts right under the menu.

## Network Doctor 9.60

#### agent version 2.9.43   ·   mobile 1.94.0

- **Act on an alert without opening its page.** Right-click any alert (or a "Needs action" row) for Fix this now, Troubleshoot, Quarantine, Clean/repair, Whitelist, Mark fixed and Re-open. "Fix this now" auto-fixes the safe ones and quarantines a genuine breach on the spot, so a critical alert is contained in one click.
- **Screenshots recover on their own.** The agent now re-checks its screenshot task every capture and recreates it if it was deleted or stopped - blank screenshots on a signed-in PC fix themselves instead of staying blank "again and again".
- **"More" menu** no longer shows a double arrow.
- **Removed the grey gap** between the toolbar and the computer list (the button bar was reserving space for a second row it didn't need).

## Network Doctor 9.59

#### agent version 2.9.42   ·   mobile 1.94.0

- Fixed the phone not reaching the PC even on the same network. The Windows Firewall rule for the phone link (TCP 8787) was limited to the exact subnet, so a PC on 192.168.0.x and a phone on 192.168.1.x (or a separate Wi-Fi / guest range) couldn't connect; it now allows the whole private LAN (10.x, 172.16-31.x, 192.168.x). And if the app isn't running as administrator - which means it can't open the firewall at all - it now says so plainly ("restart as Administrator once"), instead of the phone just showing "PC not reachable".

## Network Doctor 9.58

#### agent version 2.9.42   ·   mobile 1.94.0

- New "Fix & clear everything" button on the Alerts page: it auto-fixes every safe issue, closes the false alarms, AND takes the rest off the list too - including the hardware items it can't fix itself (worn disk, low RAM) and the ones it had only "noted". Those stay visible on the Computers list with their Replace / Upgrade verdict, so nothing is lost; the alert list simply empties. Plain "Fix all" still works the old way (leaves the few that need your decision).

## Network Doctor 9.57

#### agent version 2.9.42   ·   mobile 1.94.0

- Screenshots and browser history now attach to the right PC. A parsing bug was filing each PC's screenshot/screen-name records under a made-up name built from the month (e.g. "RAHUL-ACCOUNTS-202612"), so the real PC looked like it had none - that's why the pictures and website history were blank. Fixed, including for PC names that contain a hyphen.
- The Alerts list now hides the "all clear / nothing needed" and repeat-noise rows: it shows only the issues that actually need you, so the list is short and real.

## Network Doctor 9.56

#### agent version 2.9.42   ·   mobile 1.94.0

- New **Loop rescue** (search "loop rescue", or Computers > More): the fix for when a looped cable floods the office, your own internet drops, and the app feels stuck. It talks to the router with short, repeated tries so it gets through even while the link is flooded, finds the exact looping port, and lets you block that one port - or turn on loop protection - in a click. It runs completely in the background, so the window stays responsive during the storm.

## Network Doctor 9.55

#### agent version 2.9.42   ·   mobile 1.94.0

- One-click fixes for the worst network faults. "Check the whole LAN" already finds a switching loop or a broadcast flood and names the exact port and device MAC causing it; now a single click fixes it live on the router - "Block the looping port (etherX)" disables just that port immediately (reversible - re-enable it after you pull the duplicate cable), or "Turn on loop/storm protection" applies loop-protect / storm-control / IGMP snooping so it's fixed for good without disabling anything. No more copying a script into WinBox.

## Network Doctor 9.54

#### agent version 2.9.42   ·   mobile 1.94.0

- Updates reach the PCs faster. Each PC's agent now checks for a new version about every 45 seconds instead of every 2 minutes, and the moment the app sees any PC on an older agent it automatically tells every PC to pull the latest - you no longer have to click "Update all agents". The IT app also checks for its own new version about every 20 minutes instead of hourly, so a new build lands sooner.
- Website history and screenshots now arrive for every PC. On workgroup PCs these were written on the PC but never uploaded to the IT PC (the delivery list left them out), so the Websites / Full-history tabs were blank for everyone - fixed.
- The Computers page is tidier: the "N PCs reporting | M stale" line moved to a thin strip at the bottom of the list (it was taking more room than the submenu), freeing the top for the toolbar and the list.
- New "Shot" column on the Computers list: a green / amber / red dot shows whether each PC is sending screenshots regularly (green = within ~10 min, amber = within the hour, red = none or old).
- Right-click any PC in the Computers list and choose "Remote desktop - connect to this PC now" to open it directly.
- A PC that is live no longer shows stale: the freshness check now counts every kind of report a PC sends (including self-heal, history, screenshots and events), so a reporting PC stays on the live list.

## Network Doctor 9.53

#### agent version 2.9.41   ·   mobile 1.94.0

- The alerts / Fixer list no longer shows 100+ rows. Likely-false and environmental noise is now hidden from the list by default (it was only being counted before), so the full list shows the real issues that need you. Tick "Show likely-false too" if you ever want to see them.
- The app is more compact: table rows and column headings are tighter, so every list fits more on screen without scrolling.

## Network Doctor 9.52

#### agent version 2.9.41   ·   mobile 1.94.0

- More room for your lists. The scan toolbar, progress bar and summary now show only on the Home page; every other tab (Computers, Cameras, Compliance, etc.) gets that whole strip back for its own data. The menu and submenu bars and the page titles are more compact, and the empty band between the menu and the list is gone - the important lists now fill the screen.

## Network Doctor 9.51

#### agent version 2.9.41   ·   mobile 1.94.0

- Self-healing now runs on **every PC's agent too**, not just the IT app. Each PC fixes its own problems by itself, with no IT PC and no AI: if it loses internet it flushes DNS and renews its address; if DNS alone is broken it flushes it; if the agent's auto-start task was disabled it re-enables it; if it can't reach the IT PC it re-learns how. Everything a PC fixes by itself is reported, so you see "PCs that fixed themselves" in the Self-healing window.
- The **phone app** gets the Fixer AI too (Fix & Commands > Fixer AI / self-heal): an Ask box that answers problems from the built-in guide offline, a "Check outages" button that tests services and your line from the phone, a list of what the app and the PCs have self-healed, and a "Run a fix now" button - all free internet only, no paid AI.
- No more blank pages. Every table in the app now shows a clear "nothing to show yet" message when it's empty instead of blank white space (the History & usage window's empty Websites / Full-history tabs were the worst offenders). The remote-desktop window always shows a status ("waiting for the PC to start streaming...") instead of a blank canvas, and the screen-image library is now bundled so live frames actually draw.

## Network Doctor 9.50

#### agent version 2.9.40   ·   mobile 1.93.0

- The Fixer AI now answers questions and checks outages - using only free internet, no paid AI and no key. An **Ask box** lets you type a problem (an error code, a symptom, a message) and get the likely cause and the exact fix instantly from a built-in guide that ships inside the app and works offline. A **"Check outages (is it down?)"** button reaches common services (Google, Microsoft 365, GitHub) and your own line directly and tells you plainly whether it's an outage on their side or a problem with your connection. The app also keeps **your own outage history** - whenever your line, the router feeds or the app itself had trouble - so you can see a 30-day history of problems and what fixed them.

## Network Doctor 9.49

#### agent version 2.9.40   ·   mobile 1.93.0

- New **Self-healing (Fixer AI)** - search "self healing" or "fixer ai". Network Doctor now watches its own health and the network and fixes the routine problems by itself, with no internet and no AI: it restarts the live monitor or the reporting server if they stop, re-arms the router feeds if they go quiet, recreates its data folder if it can't write, flushes DNS and renews this PC's address if the network drops, and asks stale PCs to restart and update their agent. Risky fixes that could disrupt a device (like changing a conflicting IP) are only suggested, never run on their own. A fix that keeps failing is paused and surfaced to you instead of retried forever. Turn automatic healing on or off, run a check now, or do a dry run to see what it would fix - all from the Self-healing window. Everything it does is written to the health log.

## Network Doctor 9.48

#### agent version 2.9.40   ·   mobile 1.93.0

- When someone is guessing a PC's password, the Login attempts page now spells out **who and how** for each attempt, not just a count: whether it's someone **physically at the keyboard**, a **remote desktop (RDP)** attempt, a **network / share** login, or a background service - plus the exact source (device name or IP). An outside IP is looked up (ISP, country, data-centre) and anything that is actually your own PC, router or Network Doctor is labelled as such, so you can tell a real attacker from the app or a normal user straight away.

## Network Doctor 9.47

#### agent version 2.9.40   ·   mobile 1.93.0

- New **Remote desktop** (search "remote desktop", or the button on the Computers page): view a PC's screen live, and - only for PCs you explicitly allow - take over mouse and keyboard, send files, and run "Fix my PC" remotely, over the office network or from anywhere through your secure tunnel. Built into the agent, so there is nothing extra to install and it auto-updates.
- Safe by design: no PC can be controlled until you tick "Allow control of this PC"; every session needs a one-time token on top of the report key; the controlled PC shows a visible "IT is viewing/controlling this PC" banner; and every view, control, file transfer and command is written to an audit log. Control is off by default and a session auto-closes when idle.

## Network Doctor 9.46

#### agent version 2.9.39   ·   mobile 1.93.0

- Fixed the device count disagreeing between the top bar and the Home card (e.g. 96 vs 103). After a scan finished, a few more devices kept coming online in the background (phones that answer late, devices waking up); the Home card picked them up but the top bar stayed frozen at the scan-end number. The top bar now stays in step with the live count, so both always show the same total.

## Network Doctor 9.45

#### agent version 2.9.39   ·   mobile 1.93.0

- New **Full IP map** (search "ip map", or the button on the IP-MAC binding page / Free IPs window): one row for every address in your range, used and free side by side. Each used IP shows the device name, type, MAC, maker, department, location, router port, last-seen, and - for devices online now - where it connects to. Free and reserved addresses are listed too, so you can see at a glance which IPs are taken and which you can safely assign.
- Filter the map by Used / Free / Reserved, search any column, and **export the whole thing to Excel**.

## Network Doctor 9.44

#### agent version 2.9.39   ·   mobile 1.93.0

- The Login attempts page now shows the router's own brute-force attacks (the "login failure for user admin ... via web" lines in the router log), grouped by attacking IP so 300 identical tries read as one attacker with a count, newest and worst first.
- Every attacking IP gets a plain verdict so you know at a glance what it is: **Network Doctor (this PC)**, **your router**, **a device you know**, **inside your network**, **your office's own public IP**, or **OUTSIDE / internet**. No more guessing whether it's the ISP, the app, or a real outsider.
- "Look up outside IPs" fetches each outside attacker's ISP, country, city and ASN, and flags whether the IP is a **data-centre / hosting / proxy** address (a rented attack server, not a home or office line) - e.g. it tags Tcloudnet / OVH as hosting but leaves Airtel / Jio as normal ISPs. Results are cached for a week and work offline from the cache.
- The page also shows the exact router steps to stop the attack (lock IP > Services to your LAN, rename the admin user, update RouterOS).

## Network Doctor 9.43

#### agent version 2.9.39   ·   mobile 1.93.0

- Home search now understands you, not just exact words. It handles small spelling mistakes ("camra", "conected", "scren shot" still find the right menu), similar words and meaning ("connected phones", "mobiles", "offline", "antivirus" and so on all map to the right place), and it opens the actual list, not just the tab: searching "connected phones" (or "mobiles") opens Inventory already filtered to phones, and the same for "printers" and "biometric".

## Network Doctor 9.42

#### agent version 2.9.39   ·   mobile 1.93.0

- Device classification now cross-checks the maker against the ports instead of trusting the first matching port. A single-purpose brand MAC (a phone, camera, printer or biometric maker) decides the device type and a lone stray port can't flip it into the wrong box - so a phone with a management or web port stays a phone, a camera with an odd port stays a camera, and so on. Genuine type signals still win: a real router API port (MikroTik 8291/8728) or a UPnP router type keeps a device as network equipment, a camera's own video port keeps it a camera, etc.
- Home search is more forgiving and finds more. It now ranks results by how many of your words match (instead of needing every word), so near-misses still return something, and "free ip" (and spare / available / unused IP, IP pool, range) now jumps to IP-MAC binding.

## Network Doctor 9.41

#### agent version 2.9.39   ·   mobile 1.93.0

- A phone is no longer mistaken for a router. A device whose network-card maker is a phone brand (Google, Apple, Samsung, Xiaomi, OnePlus, etc.) is now filed as a phone even if a management-style port (TR-069 / 7547) looks open - that port alone was wrongly tagging phones as "Network equipment - router management port". Real networking gear is unaffected: a MikroTik/Winbox API port (8291/8728) or a UPnP router type still keeps a device as network equipment, which a phone never exposes.

## Network Doctor 9.40

#### agent version 2.9.39   ·   mobile 1.93.0

- A search box on the Home tab. Type what you want - "screenshot", "compliance", "backup", "firewall", "wake", "login attempts" - and matching menus appear as clickable chips; click one (or press Enter for the first) to jump straight there, instead of hunting through the tabs. Covers every page and the DPDP tools.

## Network Doctor 9.39

#### agent version 2.9.39   ·   mobile 1.93.0

- Screenshots are easy to reach on the phone now. "Day timeline & screenshots" is a one-tap item under Internet & Usage, instead of being buried under Devices > Live PCs > a PC.
- Remote access from outside the office is stable now. The phone was auto-adopting the OLD direct public-IP (which was unstable) and never switching to the Cloudflare tunnel. The PC now advertises the tunnel (https://nd.pacheriya.com) as its preferred remote address, and the phone upgrades an old IP:port remote to the https tunnel automatically.

## Network Doctor 9.38

#### agent version 2.9.39   ·   mobile 1.92.0

- The phone app now has a Compliance view too (DPDP cards, per-PC verdict list with tap-to-filter, and the breach register), matching the desktop. The IT PC includes the compliance data in the snapshot the phone already pulls, so nothing extra to set up.

## Network Doctor 9.37

#### agent version 2.9.39   ·   mobile 1.91.0

- The Compliance page now shows the actual PCs, not just the numbers. Clicking a card (Fully compliant / Need a fix / Need upgrade / Must replace) filters a per-PC list to exactly those PCs, with each one's verdict, Windows version, Win11-CPU status and what to do; double-click a PC to open its full window. The per-PC list and breach register are always visible (they were collapsing to an empty band before, because the page was wrapped in an outer scroll that squeezed the tables to zero height).

## Network Doctor 9.36

#### agent version 2.9.39   ·   mobile 1.91.0

- A camera / recorder that moved to a new IP (or came back with a new MAC) no longer shows twice. It was listed both as a live device at the new address AND as a stale "offline" ghost at the old IP. Now, when an online device in the list has the same name or identity, the offline ghost is hidden - so a relocated camera shows once. A genuinely dead device with no live twin is always kept, so a real outage is never hidden.

## Network Doctor 9.35

#### agent version 2.9.39   ·   mobile 1.91.0

- Fixed a wrong time on the day timeline: it could show a "last seen" in the future (e.g. "last 21:46" when it was only 16:19). The agent was writing the activity log's time with a function that returns LOCAL seconds on some Windows builds, so on an IST PC every timeline time was 5.5 hours ahead. It now writes a true UTC timestamp, so first-seen / last-seen and the per-minute rows read correctly. (The same fix was applied to the Fix-my-PC progress timestamps.)

## Network Doctor 9.34

#### agent version 2.9.38   ·   mobile 1.91.0

- One identity per device across name / IP / MAC changes. A renamed PC or a phone that randomized its Wi-Fi MAC now updates the SAME device in place instead of showing as a new or stale one: each device gets a stable id (a fixed network card, else the hostname it announces), and a rotated MAC is linked back to the same device so its tags and first-seen date carry forward.
- Scan & Devices and Inventory are merged into one section, "Scan, Devices & Inventory" (they showed the same data) - All devices, Inventory, Network map, Login sweep, Guests and IP-MAC binding are now under one menu.
- New "Compliance" menu: DPDP + IT-compliance in one compact view - headline cards (how many PCs compliant / need a fix / upgrade / replace, incidents logged and in the last 72h), the safeguard-control pass rates, the breach register, and an Excel export.
- The Computers list keeps your chosen column sort after the 30-second auto-refresh (it used to snap back to the default every half-minute, so a filter/sort never stayed).
- Less empty space above the Computers list: the toolbar buttons re-pack to the rows they actually need when the page opens, instead of leaving a tall blank band.

## Network Doctor 9.33

#### agent version 2.9.38   ·   mobile 1.91.0

- The device export now cross-checks whether each device filed as a PC really is one ("PC verified?" column): Confirmed (agent) when the Network Doctor agent reported Windows hardware, Likely (Windows signals) when it shows Windows file-sharing ports or a Windows computer name, or Unverified - check when it was filed as a PC only on a soft guess (name/vendor/TTL) with no agent - which could be a non-PC mislabelled or a real PC missing the agent.

## Network Doctor 9.32

#### agent version 2.9.38   ·   mobile 1.91.0

- The signed-in user is now tracked correctly. The agent runs as SYSTEM, so it used to record the user as "SYSTEM" instead of the real person at the PC. It now resolves the actual console user (e.g. RAKESH-IT shows user IT), so each PC shows both its name and its user - better for tracking and for spotting a rename.
- New "DPDP dashboard + breach register" (Computers > More). One office-wide view for records and management: how many PCs meet every security safeguard, each control's pass rate (encryption, firewall, antivirus, screen-lock, supported OS), and a breach register listing every real security incident the app detected with date, PC, severity and action - the record the Act's 72-hour breach-report duty expects. Exports to Excel. Internal readiness aid, not legal advice.

## Network Doctor 9.31

#### agent version 2.9.37   ·   mobile 1.91.0

- The agent now captures activity the moment it happens, so nothing slips between the per-minute samples. Every ~3 seconds it watches for a new app or window the user opened, a new program that started, and any new download - and the instant one happens it writes it to a complete event log (events-<PC>-<date>.csv: time, kind, what, detail) AND takes a screenshot right then. Screenshots are rate-limited (about one every 8 seconds) so a burst of changes can't flood the PC, and the whole thing backs off while a PC is overloaded. The event log is stored IT-PC-only like the other monitoring records. This gives a clear-proof, DPDP-style record of what was opened, run and downloaded, with a picture to match each event.

## Network Doctor 9.30

#### agent version 2.9.36   ·   mobile 1.91.0

- The agent auto-updates whenever it is run by hand. Running "Fix my PC" (or the agent script from a command prompt) now first checks the IT PC for a newer agent, pulls it over the local network, and continues on the new version - so simply running the agent is also how it updates, with no IT visit and no shortcut to click. A new "-Mode update" also lets you force just the update from a command prompt.

## Network Doctor 9.29

#### agent version 2.9.35   ·   mobile 1.91.0

- Duplicate PC rows for one physical machine are gone. When a PC is renamed (SUMIT -> SUMIT-DESIGN, Rahul -> RAHUL-ACCOUNTS), the old name used to linger as a separate blank/offline row. Now the device export and the fleet list merge names that share a network card (MAC) into one row - the real PC, with its full specs - and auto-retire the stale old name even when the old agent never reported a machine_id.

## Network Doctor 9.28

#### agent version 2.9.34   ·   mobile 1.91.0

- Permanent fix for "stale agent" / "agent stopped while the PC was on". The keep-alive now relaunches the agent every 1 minute instead of every 5, so a killed agent revives within about a minute. The keep-alive, watchdog, boot and logon tasks are also hardened so Windows Task Scheduler can never quietly disable or throttle them: they start as soon as a missed run is possible, run on battery, don't stop on idle-end, and restart themselves on failure. Net effect: an agent on a powered-on PC stays live until the PC is switched off. (PCs on the very old 2.3.0 agent still need one manual update first - they have none of this.)

## Network Doctor 9.27

#### agent version 2.9.33   ·   mobile 1.91.0

- The alerts list no longer shows 300+ rows. "One line per PC" now collapses EVERY alert for a PC into one row whatever its status (open, needs you, reviewed, fixed) - before, it only grouped open/needs-you alerts, so hundreds of past reviewed/fixed rows stayed separate under "All alerts". Each PC row shows its live severity counts (e.g. "2 critical, 10 medium"), or "all clear" when every item on that PC is handled. So ~24 PC rows instead of 300+, and the real count (e.g. "3 real issues need you") is what matters.

## Network Doctor 9.26

#### agent version 2.9.33   ·   mobile 1.91.0

- Remote reporting "Test" button no longer reports a working tunnel as failed. The app answers a keyless test ping with 403/401 (correct - it refuses a ping with no real report), which the Test button was wrongly showing as "Could not reach". It now treats the app's own 403/401 as proof the tunnel reaches the app, and only a real connection error (wrong tunnel / 502 / 1033) counts as failure.

## Network Doctor 9.25

#### agent version 2.9.33   ·   mobile 1.91.0

- Remote PCs report home even when their setup file only had the office LAN address: the agent now carries a built-in public tunnel URL (nd.pacheriya.com) as an automatic last-resort report target, appended after the LAN URL so office PCs stay on the fast LAN path. Fixes director/remote PCs set up by USB or AnyDesk that never received the public address.

## Network Doctor 9.24

#### agent version 2.9.32   ·   mobile 1.91.0

### Export spells out WHY each PC needs replacing - ready for management

The device CSV now has a **"Replace / upgrade reason"** column that states the exact reason in plain words next to each PC - for example "Replace this PC - it cannot run Windows 11 (Intel Core 7th-gen - too old)", "no TPM 2.0", or "Turn on BitLocker drive encryption; set the screen to lock". So you can hand the list straight to management and they see, per machine, why it is REPLACE, UPGRADE or FIX - no need to explain it yourself. Compliant PCs show "Compliant - no action needed".

---

## Network Doctor 9.23

#### agent version 2.9.32   ·   mobile 1.91.0

### Device export now has user, department, serial, warranty and agent too

The device CSV now includes, for each PC, its **Serial, User, Department, Purchase date, Warranty until, Agent version and Last reported** - the same details that were only in the separate full-fleet export. These come from the PC's tags, so they appear even when the PC is on an older agent that can't report its hardware yet. (A field stays blank only when neither a tag nor a report has it.) Combined with the one-row-per-PC merge, this one CSV now gives the whole picture per machine.

Note on the "Why category" column: "tagged as PC" does not mean the app is unsure - it means the device was confirmed as a PC by a manual tag. Auto-detected PCs read "Windows services... answers with a Windows computer name", and an offline one reads "not answering now".

---

## Network Doctor 9.22

#### agent version 2.9.32   ·   mobile 1.91.0

### Device export: one row per PC, not one per network card

PCs were appearing twice in the exported list because many have two network cards (Ethernet and Wi-Fi), each with its own IP and MAC - so the same PC showed up as two devices. The export now puts **one row per PC**: it groups by computer name and lists all of that PC's IPs and MACs together on a single line, shows it as Online if any of its cards are online, and keeps its full hardware/DPDP details. So ~24 PCs give ~24 rows. Cameras, phones and other unmanaged devices are never merged - each stays its own row.

---

## Network Doctor 9.21

#### agent version 2.9.32   ·   mobile 1.91.0

### Scans by real malware behaviour - to stop breaches and data leaks

Following on from stopping the false file alerts: the scan now looks at what a file actually DOES, not just its name or extension. It reads scripts (.ps1, .js, .bat, .hta and the like) and flags one only when it behaves like real malware - downloading and running hidden code, turning off the antivirus, making itself start automatically, stealing passwords, or mining crypto. It needs two of these signs together before flagging, so a normal admin script that just downloads a report is left alone, and renaming a malicious file no longer hides it (the behaviour is what's caught). This is aimed squarely at breaches and data leaks - a wrongly-named or corrupted document is never treated as a threat.

---

## Network Doctor 9.20

#### agent version 2.9.31   ·   mobile 1.91.0

### Stop flagging harmless files as threats - only real malware now

The alert list was filling up with ordinary files - Office lock files like "~$Purchase.xlsx", old .xls files, and Office/Adobe images inside Program Files - flagged only because the file's contents didn't exactly match its extension. That is not a virus, and it was never your decision to make. The agent no longer quarantines a file just because its format doesn't match its extension; a corrupted or odd-format document is not a security threat. Any such alerts already on your list are now recognised as false alarms and clear by themselves. Fixer AI now holds only genuine malware and viruses - known bad-family files, double-extension tricks (like invoice.pdf.exe), and unsigned programs calling out - which is what actually needs your attention.

---

## Network Doctor 9.19

#### agent version 2.9.30   ·   mobile 1.91.0

### Alerts grouped per PC with counts, and network issues settled by Fix all

**One row per PC, with its problem counts.** With "One line per PC" on (the default), each PC now shows a single row reading like "MUKESH-DESIGN - 1 critical, 3 medium, 6 low" instead of ten separate lines. So ~24 PCs give ~24 rows, and you see at a glance how serious each PC is. This now also groups the "Needs you" items (a slow PC, a worn disk) that were staying on their own lines before.

**Fix all now settles the network issues too.** As well as clearing the safe alerts, Fix all refreshes which device owns each IP, so the "this IP is now used by a different device" note stops reappearing every scan. Real IP conflicts are still bound permanently on the router (using the keeper logic that ignores phones' rotating MACs, so they don't come back). A device's name, owner and department tags are tied to its hardware, so they already follow it to a new IP automatically - nothing to move by hand. This IP-ownership refresh also runs by itself every few minutes, so these notes settle without you pressing anything.

---

## Network Doctor 9.18

#### agent version 2.9.30   ·   mobile 1.91.0

### Remote reporting actually works end-to-end now

A remote laptop reporting over the internet (through an HTTPS tunnel / public address) was being refused by the PC because the reporting and update routes only accepted connections from the office network. They now accept a remote agent as long as it has the correct report key - which is the real security check - so laptops outside the office can both report their data and self-update. Office PCs are unchanged, and a connection without the right key is still rejected from anywhere. This is what makes the "Remote reporting" setup (Setup > Remote reporting) work from any location.

---

## Network Doctor 9.17

#### agent version 2.9.30   ·   mobile 1.91.0

### One export with EVERY PC (office + remote) and its DPDP status

The full-fleet export (Computers > More > "Export full fleet details + DPDP") now gives you everything in one Excel file: every PC that has ever reported - including remote laptops reporting over the internet, not just the ones on the local network scan - with full hardware (user, department, make/model, CPU, RAM, storage, graphics, OS edition/version/build, serial, product ID, warranty, agent, last reported) AND the DPDP compliance columns: verdict (OK/FIX/UPGRADE/REPLACE), Win11-CPU, DDR4+, RAM 16GB+, SSD, TPM 2.0, Secure Boot, encrypted, antivirus, firewall, updates, screen-lock, and the next step. So you can sort and decide the whole fleet from a single sheet.

---

## Network Doctor 9.16

#### agent version 2.9.30   ·   mobile 1.91.0

### The device CSV export now includes CPU, RAM, Windows & DPDP

The "Export devices (Excel CSV)" button gave only the network details (name, IP, MAC, category) - not each PC's hardware. It now also adds, for every reporting PC, the **CPU, RAM, Windows version, disk size, disk list, firmware/BIOS, and the DPDP verdict (OK/FIX/UPGRADE/REPLACE) with the reason and next step** - all in the one file. Devices that aren't reporting PCs (cameras, phones) just leave those columns blank. So a single export now has both the network view and the compliance/hardware view together.

---

## Network Doctor 9.15

#### agent version 2.9.30   ·   mobile 1.91.0

### The REPLACE/UPGRADE reason now shows on each PC's own page - and a 16 GB RAM fix

The Computers list shows a DPDP verdict (OK/FIX/UPGRADE/REPLACE), but opening a PC gave no reason for it. Each PC's full-details window now has a **"DPDP & Windows 11 readiness"** section with the verdict and the reasons behind it: the Windows version, whether the CPU supports Windows 11 (with the exact reason, e.g. "Intel Core 7th-gen - too old for Windows 11"), DDR4/DDR5, RAM 16 GB+, SSD, TPM 2.0 and Secure Boot, plus the plain next step (replace it, or upgrade and add RAM/SSD). So when the list says REPLACE, the PC page tells you why.

Also fixed: a 16 GB PC shows as about 15.9 GB in Windows (some RAM is reserved for hardware), which was wrongly being marked "RAM 16GB+ : NO". It now counts to the nearest real size, so genuine 16 GB (and 32 GB, etc.) machines read "yes".

---

## Network Doctor 9.14

#### agent version 2.9.30   ·   mobile 1.91.0

### Clearer when a renamed PC is stale

When you rename a PC in Windows, the new name reaches Network Doctor only when that PC's agent next reports it - matched by the PC's hardware ID so your tags (owner, department, serial) carry across automatically. If the PC is stale (its agent hasn't reported for a while), it can't send the new name, so the old name keeps showing. The right-click menu on a stale PC now says this plainly and offers to rename it here by hand, so you're not left wondering why the name didn't change. (Note: a Windows rename only takes effect after that PC restarts - until it reboots, Windows itself still reports the old name.)

---

## Network Doctor 9.13

#### agent version 2.9.30   ·   mobile 1.91.0

### Remove the blank band above the computer list

The toolbar buttons wrap onto a second row when the window is narrow and back to one row when it's wide. When they moved back up, the toolbar kept reserving the taller height, leaving an empty band between the buttons and the computer list that shrank the space for the list. The toolbar now shrinks back to exactly the rows it's actually using, so the list starts right under the buttons and gets the full height.

---

## Network Doctor 9.12

#### agent version 2.9.30   ·   mobile 1.91.0

### Real problems stay on the list until you deal with them

You asked the right question: if an alert isn't open and isn't fixed, why is it on the list? The answer was that a real problem software can't fix on its own - a slow PC that needs more RAM, a worn disk that needs replacing - used to be marked "acknowledged" (closed) just so it wouldn't nag every scan. That hid it. Now those stay as **"Needs you"** and remain on the default **Real issues only** view, so they don't disappear - but they still don't re-nag, because the agent re-reporting the same thing just updates the one row instead of making a new one. True false alarms and background network chatter are the only things closed off the list. So now the list means what it says: everything on **Real issues only** is something you can act on, and nothing real is hidden. (Closed items are still viewable any time via the "Show: All alerts" dropdown.)

---

## Network Doctor 9.11

#### agent version 2.9.30   ·   mobile 1.91.0

### Status now says whether a closed alert still needs you

Following on from the clearer wording: a closed alert now tells you honestly whether anything is left to do. A false alarm or background network chatter reads **"Reviewed - false alarm"** - there is genuinely nothing to fix. But a real condition that was only set aside so it stops nagging every scan - a slow PC, a worn disk, a low-RAM machine - now reads **"Noted - needs you"**, because "Fix all" can't fix those by itself; they need a person (add RAM, replace the disk) or hardware. This answers the obvious question: "Fix all" only works on alerts marked **Needs action** (open). It auto-fixes the safe ones, marks true false alarms as reviewed, and leaves the "Noted - needs you" ones for you - it was never able to buy RAM or swap a disk. So if something still needs doing, it now says so plainly instead of hiding behind "acknowledged".

---

## Network Doctor 9.10

#### agent version 2.9.30   ·   mobile 1.91.0

### Clearer alert status - no more vague "acknowledged"

The Status column used the word "acknowledged", which didn't tell you whether a problem was dealt with or still waiting. It now reads in plain words: **Needs action** (still open, do something), **Fixed** (resolved), **Reviewed - no action** (the app looked at it and it needs no fix - a false alarm, an environmental network beacon, or a handled recurring lead), and **Blocked (contained)** (the device was quarantined). The same clear words appear in the Excel and web exports. Nothing about which alerts are open or fixed changed - only the wording is clearer.

---

## Network Doctor 9.09

#### agent version 2.9.30   ·   mobile 1.91.0

### Get data from laptops OUTSIDE the office (remote reporting)

Laptops used away from the office could only report when they were on the office network. Now you can set a **public HTTPS address** under **Setup → "Remote reporting"**, and remote laptops report their details and usage over the internet to that address. The agent tries the fast office network first and only falls through to the public address when it can't reach the office - so one agent works both in-office and remote, with no change for the PCs that stay in the building. The connection uses HTTPS with your report key, and the certificate is fully checked so no one can impersonate your office. A "Test" button confirms the address reaches this PC before you deploy to all the laptops.

Setting up the public address itself (a secure tunnel or reverse proxy to this PC) is a one-time step - ask and you'll get the exact instructions for your setup.

---

## Network Doctor 9.08

#### agent version 2.9.29   ·   mobile 1.91.0

### Smooth-use bar raised: 16 GB RAM and DDR4/DDR5 only

Real-world tuning: 8 GB and an old DDR3 board still hang and frustrate the user. So the smooth-use recommendation is now **16 GB+ RAM** (a Win11-capable PC with 8 GB is told to go to 16 GB), and the check adds a **DDR4+** column. A DDR3-era PC (any CPU too old for Windows 11) is marked **REPLACE** with a clear note that adding RAM won't help - it needs a DDR4/DDR5 machine. The window now spells this out: Windows 11 minimum vs "for smooth use: 16 GB+ RAM, an SSD, and a DDR4/DDR5 PC." So the buy-list separates "just add RAM/SSD" PCs from ones that must be replaced outright.

---

## Network Doctor 9.07

#### agent version 2.9.29   ·   mobile 1.91.0

### Upgrade advice that keeps PCs fast - RAM and SSD, not just "it boots"

Passing Windows 11's bare minimum isn't enough: a PC with 4 GB RAM and an old hard disk will hang constantly after upgrading, and productivity drops to zero. So the DPDP check now also looks at **RAM** and **disk type** and, for every PC marked **UPGRADE**, adds plain advice - "add RAM to at least 8 GB", "replace the hard disk with an SSD", "free up disk space" - so you buy the right parts at the same time as the upgrade. Two new columns show **RAM 8GB+** and **SSD** at a glance, and the window states the Windows 11 minimum requirements alongside the "for smooth use" recommendation (8 GB+ RAM and an SSD). A PC that already has enough RAM and an SSD gets a clean UPGRADE with no extra warnings.

---

## Network Doctor 9.06

#### agent version 2.9.29   ·   mobile 1.91.0

### A clear OK / Fix / Upgrade / Replace verdict for every PC

The DPDP check now gives a definitive answer instead of leaving things as "?":

- It checks the **CPU generation** - the real reason a PC can or can't run Windows 11 (Intel 8th-gen or newer, AMD Ryzen 2000 or newer) - alongside TPM 2.0 and Secure Boot, and shows a **"Win11 CPU"** column saying yes / no.
- The verdict is now one of four: **OK** (safe), **FIX** (turn on a safeguard like BitLocker or screen lock), **UPGRADE** (out-of-support Windows but the PC can run Windows 11 - upgrade in place, keep the PC), or **REPLACE** (the CPU or TPM can't run Windows 11 - new PC needed). So you know exactly which PCs to upgrade and which to replace.
- This **verdict also shows in the Computers list** in a new "DPDP" column, so you can see each PC's status at a glance without opening the check.

The remaining "?" marks are simply PCs whose agent is too old to report those fields (activation, encryption, TPM, etc.) - they fill in automatically as those PCs come back online and update their agent.

Also fixed the blank band that sometimes appeared between the toolbar buttons and the computer list.

---

## Network Doctor 9.05

#### agent version 2.9.28   ·   mobile 1.91.0

### Inventory: readable disk details, firmware, and last Windows update

The Inventory **Disks** column was showing raw code (like `{'smart': 'Healthy', ...}`). It now reads in plain words - for example "Samsung SSD 500GB - Good; ST1000 HDD 1000GB - Replace (55% health, 10 bad sectors)". The **Firmware** column now shows each PC's BIOS/firmware version (it was blank before), and a new **Last Windows update** column shows the date each PC last took a Windows update. PCs fill these in as they update to agent 2.9.28.

Where to find the rest: the **DPDP compliance check** (which PCs are safe / need fixing / need replacing, including OS support, activation, updates, TPM and Secure Boot) is under **Computers → More ▾ → "DPDP compliance check"**, and a full per-PC export is under **Computers → More ▾ → "Export full device details"**.

---

## Network Doctor 9.04

#### agent version 2.9.27   ·   mobile 1.91.0

### The agent never stops while the PC is on

Until now the agent started only when a PC logged in or booted. If its background process ever died in between - a crash, antivirus killing it, or someone ending the task - it stayed dead until the next logon or restart, so a PC used every day could show "Agent stopped" for days with no usage data and no self-update (you saw this on MAYANK, PJ, VIPIN-PC and others). Now a keep-alive check runs every 5 minutes as the system account and relaunches the agent if it isn't running. It's safe to run even when the agent is alive - a built-in lock means only one copy ever runs - so from now on the agent revives itself within 5 minutes and only stops when the PC is actually switched off. PCs pick this up as they update to agent 2.9.27 (automatically, within a couple of minutes of this release; a PC whose agent is already dead revives at its next login, then stays up on its own).

---

## Network Doctor 9.03

#### agent version 2.9.26   ·   mobile 1.91.0

### Stop false "malware" alerts from the Recycle Bin, and don't nag about full data drives

Two recurring false alarms are fixed:

**Recycle Bin "malware".** Files sitting in the Recycle Bin were being scanned and flagged as possible malware - but a file in the Recycle Bin is already deleted and cannot run, so it is never a live threat. These were harmless WebView2 / Office leftovers (like adblock_snippet.js and some Office .dll files) that someone had deleted, re-reported hundreds of times. The agent no longer scans the Recycle Bin at all, and any such alert already on your list is now marked a false alarm and drops off the banner. (The weekly clean-up still empties the Recycle Bin as before.)

**Full data drives.** A nearly-full drive was alerted the same way whether it was the Windows drive or a data drive. But only the **Windows drive** (usually C:) being full slows the PC - a full D:/E:/F: just means that drive can't take more files. Now a full Windows drive stays a proper alert, while a full data drive is only a quiet note that says plainly it won't slow the PC.

---

## Network Doctor 9.02

#### agent version 2.9.25   ·   mobile 1.91.0

### Build fix - the 8.97-9.01 updates can now reach your app

A test was failing only on the build server (not locally), which quietly blocked every release from 8.97 onward - so the app stayed on 8.96 and none of the recent fixes (downloads viewer, time wasters, stopped-agent fix, random-MAC conflict fix, self-healing notice) could install. That's fixed; this build carries all of them. After updating to 9.02 you have the full set.

---

## Network Doctor 9.01

#### agent version 2.9.25   ·   mobile 1.91.0

### Self-healing is on - and it tells you the one setting it needs

Network Doctor already fixes repeat problems (IP conflicts, DHCP, DNS) on the router by itself the moment it sees them - and the fix it writes is permanent, so they don't come back. The only thing it needs to do this is your **router login saved** (Setup > Router login). Until now, if that wasn't saved, the fix just quietly waited. Now the Computers header says it plainly: *"auto-fix is waiting for your router login - add it once in Setup > Router login and repeat conflicts fix themselves."* Add the login once and every future conflict - including the random-MAC kind from 9.00 - is bound permanently on its own, with no clicks and no repeat alerts.

---

## Network Doctor 9.00

#### agent version 2.9.25   ·   mobile 1.91.0

### IP conflicts that kept coming back on phones/cameras are now fixed for good

Some IP conflicts returned every day no matter how often you cleared them. The cause: the other device used a **random (rotating) MAC** - the kind phones and some cameras use for privacy - and the auto-fix was reserving the IP for that rotating identity, which then changed, freeing the IP and bringing the clash straight back. Now Network Doctor recognises a random MAC and never gives it a reserved IP: when a steady device (like a reserved PC or camera) clashes with a device on a rotating MAC, the **steady device keeps the IP** and the rotating one is moved to another address - so the conflict stops returning. An explicit "Default device for its IP" tag still always wins if you set one. (Example: 192.168.0.89 reserved for RUBI-QC vs a device on a 7A:.. random MAC.)

Note: the permanent fix is written on the router, so it needs your **router login saved** (Setup > Router login) with write rights. If it isn't saved, the alert now tells you that's the one thing to add.

---

## Network Doctor 8.99

#### agent version 2.9.25   ·   mobile 1.91.0

### A PC with a stopped agent now says so - and one click fixes it

A PC that is used every day but shows no usage data and won't update almost always has one cause: its agent has stopped running, so it can't report, update, or collect usage. Until now the list just showed "STALE" with no clear action. Now, if a PC is reachable on the office network but silent, its **State says "Agent stopped - right-click to fix"** and the agent column shows "update agent". Right-click it and choose **"Fix / restart this PC's agent now"** - Network Doctor re-installs the agent into the PC's Startup folder (no command to type on that PC), which also restarts it. Because a PC that stays logged in won't pick that up until it restarts, the message now tells you to have the user restart or sign out/in once; then it starts reporting within about 2 minutes.

---

## Network Doctor 8.98

#### agent version 2.9.25   ·   mobile 1.91.0

### "Time wasters" view - find who is watching/gaming even when data is low

Online movies, reels and games use very little data, so they never show up as "big downloads" - which is exactly why it was hard to tell who was wasting time. The Usage tab now has a **"Time wasters"** sub-tab that ranks people by how much **active time** they spent on personal / entertainment sites in the chosen period, worst first. It shows each person's personal time vs work time, what share of their active time was personal, and their top time-wasting site. People over half their time on personal sites (or 2+ hours) are flagged in red. Change the period at the top (Today / 7 days / 30 days) to see a day or a whole month. Now you can point to the list instead of guessing - which keeps it fair to the people who are actually working.

---

## Network Doctor 8.97

#### agent version 2.9.25   ·   mobile 1.91.0

### "Big downloads" view - spot movies and large grabs, phones included

The Usage tab has a new **"Big downloads"** sub-tab. It lists any device that pulled a lot of data in a short burst over the last 14 days - the likely signature of a movie, game or large file - with the size in GB, how many days it spanned, the active hours, and the top site of the burst. Phones count too, as long as they were on office Wi-Fi. Rows worth blocking are shown in red.

A note on what's possible: on office Wi-Fi the network can see **which site** a phone talked to and **how much data** it moved, so heavy streaming (Netflix, YouTube) or a big download stands out. It cannot see the actual file or page - web traffic is encrypted - and it sees nothing at all when a phone is on mobile data (4G/5G) instead of the office Wi-Fi.

---

## Network Doctor 8.96

#### agent version 2.9.25   ·   mobile 1.91.0

### See what staff downloaded, and one clear "Remote access" card

Right-click any PC in the live list and choose **"See downloaded files (movies / big / risky)"** to see every file downloaded on it in the last 30 days - who downloaded it, the type (video / audio / archive / installer / document), its size, and when. Movies and installers stand out in colour so you can spot a staff member pulling down films or large files at a glance. Export the list to Excel with one click. (Only file names and sizes are read - never the contents.) PCs need agent 2.9.25, which installs itself within a few minutes.

Remote access used to show two cards that both said "from anywhere", which was confusing. They are now **one "Remote access" card**: the recommended direct method on top, and Tailscale as the alternative below - same options, no duplication.

---

## Network Doctor 8.95

#### agent version 2.9.24   ·   mobile 1.91.0

### Fewer false "program hiding" alerts, and a Dismiss button

Two Windows/office programs that kept raising false "a program is hiding" alerts are now trusted: DismHost.exe (and other Windows Update/servicing helpers, which run from a temporary folder and delete themselves - normal for Windows), and Tally run from a shared network folder (\\PC\Data Share\Tally9). They no longer appear on the "Send to Claude" banner. And when an issue there is one you've decided is acceptable or already handled, the new "Dismiss (don't show again)" button hides it for good - it stays in the full alert list but stops nagging on the banner. You can bring dismissed issues back from Setup > "Reset dismissed issues".

---

## Network Doctor 8.94

#### agent version 2.9.24   ·   mobile 1.91.0

### DPDP check now covers TPM, activation, auto-login and more

The DPDP compliance check now also reports, per PC: whether Windows is activated (genuinely licensed), whether security updates are current, whether automatic login is on (which stores the password in plain text - a real risk), and whether the PC has TPM 2.0 and Secure Boot. TPM and Secure Boot are shown as readiness info - they decide whether a Windows-10 PC can be upgraded to Windows 11 or has to be replaced, so the "Replace" advice now tells you which it is. Activation, up-to-date patches and auto-login count as fixable safeguards. All of it is in the on-screen table and the Excel export.

---

## Network Doctor 8.93

#### agent version 2.9.24   ·   mobile 1.91.0

### DPDP compliance check for every PC

Computers > More > "DPDP compliance check" sorts every PC into three groups: OK (its security safeguards are in place), Needs a fix (a safeguard is off and can be switched on - disk encryption, antivirus, firewall, Windows Update or screen auto-lock), and Replace/upgrade (the PC runs a Windows that no longer gets security updates, like Windows 10 after October 2025). It shows each PC with a yes/no for every check and what to do, and exports to Excel for your records. The agent now also reports whether the drive is encrypted, the firewall is on and the screen locks itself, so the check uses real data. (This is an internal readiness aid for the DPDP Act's "reasonable security safeguards", not legal advice.)

---

## Network Doctor 8.92

#### agent version 2.9.23   ·   mobile 1.91.0

### Check warranty in one click

Open a PC's full window (or right-click it) and press "Check warranty online": the app copies that PC's serial number and opens its manufacturer's warranty page - for Dell and Lenovo the serial is already filled in; for HP, Asus, Acer and others it opens the right lookup page and the serial is on your clipboard ready to paste. There's also a "Copy serial" button. Once you see the warranty start and end dates, press "Set warranty dates..." to save them on that PC - and they then appear in the full Excel export for every PC, so you have a permanent warranty record.

---

## Network Doctor 8.91

#### agent version 2.9.22   ·   mobile 1.91.0

### Save every PC's full details as an Excel file

Computers > More > "Export full device details (Excel .xlsx)" saves one permanent Excel file with every reporting PC on its own row and all the columns from your device sheet: user, department, PC name, make and model, processor, RAM, storage, graphics, system type, pen & touch, Windows edition, version (like 23H2), build, product ID, device ID and serial number - plus warranty start/end, which come from what you've tagged on each PC. To fill the new fields, the agent now also reads the Windows version, build, product ID, graphics card, system type and install date from each PC, so the next report completes the sheet. (Warranty dates aren't on the PC itself - tag them once per PC and they carry into every future export.)

---

## Network Doctor 8.90

#### agent version 2.9.22   ·   mobile 1.91.0

### Every reachable PC now gets the agent by itself

The automatic agent install (Setup > "Auto-install on permanent PCs") now also handles the PCs the direct push can't reach: it drops the one-file setup into each one's Startup folder, so they install the current agent by themselves at next login - no command, no visit. With this switched on, old and stale PCs come current on their own as soon as they are next online. Only PCs with Windows File & Printer Sharing switched fully off still need a one-time USB/AnyDesk copy, and the app names those.

### Deploy buttons no longer cut off

On Setup > "Deploy the PC agent", the row of buttons (including "Allow agent removal", which showed as "Allo") now wraps onto a second line when the window is narrow, so every button shows in full.

---

## Network Doctor 8.89

#### agent version 2.9.21   ·   mobile 1.91.0

### The app stays responsive while fixing PCs

The fix-progress bar was reading every PC's report files on the main screen every few seconds, which made the app say "Not Responding" while a fix ran - you couldn't open screenshots or move around. That reading now happens quietly in the background, so the progress bar keeps updating while the rest of the app stays fully usable. "Fix everything" also no longer pauses the window while it works out which PCs to fix.

---

## Network Doctor 8.88

#### agent version 2.9.21   ·   mobile 1.91.0

### Old PCs now update themselves - no command to run on them

PCs on a very old agent (2.3.0) couldn't update themselves and couldn't take a direct push, so they stayed stuck. Now the app handles them automatically: when a direct push can't install, it quietly places the one-file setup into that PC's Startup folder, and the PC installs the current agent by itself at its next login or reboot - nothing to type or run on that PC. This happens both for "Update this PC's agent now" (right-click a PC) and for the fleet "Fix everything + update agents". The only PCs that still need a manual copy are ones with Windows File & Printer Sharing switched fully off, which nothing on the network can reach - the app names those so you know which few to handle by USB/AnyDesk.

---

## Network Doctor 8.87

#### agent version 2.9.21   ·   mobile 1.91.0

### Update a single PC's agent directly (e.g. ANKIT, PJ)

Right-click any PC on the Computers list for "Update this PC's agent now (direct push)". It pushes the newest agent straight to that one PC and, if that PC had been skipped before because its share once refused, it retries it and clears the skip so the fleet update stops ignoring it. Very old agents (2.3.0) genuinely cannot update themselves and the admin-share push doesn't work on workgroup PCs - so if the direct push can't get through, the app offers the one-time command to run once on that PC (after which it self-updates forever). The old-agent line now says this plainly instead of "app will re-push".

---

## Network Doctor 8.86

#### agent version 2.9.21   ·   mobile 1.91.0

### The app no longer freezes while Windows works

"Allow in Windows Firewall" used to lock up the whole app for a minute or two - you couldn't scroll or change menus until it finished. It now runs in the background: you see "Updating Windows Firewall... (you can keep using the app)" and everything else keeps working while Windows does its part, then it tells you the result.

### Crash alerts now show the actual stop code and cause

A "this PC is crashing" alert used to say only how many blue screens there were. It now includes the real Windows stop code (for example 0x00000124), its plain-English name (like WHEA_UNCORRECTABLE_ERROR - hardware: CPU/RAM/heat), and the blamed driver file when Windows recorded one - so you know whether it's a driver, memory, disk or hardware fault instead of guessing.

---

## Network Doctor 8.85

#### agent version 2.9.21   ·   mobile 1.91.0

### Catches web-server break-ins (web shells)

Added detection for the way servers are taken over by flaws like NemesIIS (CVE-2026-142748): the agent now raises a breach alert when a web or database server process (IIS's w3wp.exe, Apache, Tomcat, SQL Server, PHP, Node...) launches a command shell, and when a new web-shell file (.aspx/.ashx/.php/.jsp...) appears in a website folder - the two classic signs of a hacked server. It only looks on PCs that actually run a web server, so ordinary PCs do no extra work. The daily threat feed also now flags IIS / ASP.NET / .NET web-server advisories as "affects you", since the office Tally server is web-hosted.

---

## Network Doctor 8.84

#### agent version 2.9.20   ·   mobile 1.91.0

### Renamed PCs ask you what to do, right from the list

When a PC is renamed (same machine, new name), it now shows up in violet on the Computers list with "(was OLD - right-click)" instead of silently changing. Right-click it for two clear choices: "Keep the old details, use the new name" (owner, department, serial, purchase date all stay), or "Edit details..." to change the user, owner or department on the spot. You can also right-click any PC to edit its details directly, without opening its full window. The same physical machine is recognised by a stable hardware ID, so a rename or even a new network card is matched correctly. (Prefer the old automatic behaviour? Turn on "Apply PC renames automatically" and it keeps the details without asking.)

---

## Network Doctor 8.83

#### agent version 2.9.19   ·   mobile 1.91.0

### A real progress bar when you fix PCs

"Fix everything" used to just say "queued" and leave you guessing - no sign of how many were done, how many were left, or whether one had hung. There is now a live progress bar on the Computers page, like the scan bar: it shows "Fixing N PCs: X done, Y in progress, about Z min left", fills as each PC's agent applies the fix and re-checks itself, and when it finishes it tells you how many were fixed and names any PC that did not report back (so you know which ones may be off, slow, or need a restart). No more clicking Fix again and again with nothing on screen.

---

## Network Doctor 8.82

#### agent version 2.9.19   ·   mobile 1.91.0

### Opens faster, no more blank screen or double windows

The app now shows its full window immediately instead of a blank white screen while it starts - finding your network (which could take a few seconds when the PC was busy) now happens in the background after the window is already up. Clicking the icon again while it is still opening no longer launches a second or third copy: if Network Doctor is already running, the existing window is brought to the front instead.

### Menu names and buttons no longer get cut off

The tab names across the top (Home, Cameras, Computers, Setup...) and the action buttons on each page now wrap onto a second row when the window is narrow, so names like "Disk health" and "Cameras NOT recorded on any NVR" are shown in full instead of being clipped at the edge.

---

## Network Doctor 8.81

#### agent version 2.9.19   ·   mobile 1.91.0

### A renamed PC keeps all its tag details

When a PC is renamed (for example Sanju's PC renamed to FANAIR), the app now moves its full tag - owner, department, type, serial number, purchase date and warranty - onto the new name automatically, instead of showing the new name with blank details. It recognises the same physical machine by a stable machine ID that survives a rename or even a new network card, so the details follow the PC wherever its name or card changes. The old name retires on its own as before.

---

## Network Doctor 8.80

#### agent version 2.9.19   ·   mobile 1.90.0

### Cameras that keep changing IP are now pinned even while offline

The auto-reserve ("pin permanent devices to a fixed IP") used to skip any device that was offline at that moment, so a camera that had gone offline or moved (like the one on .28) never got a reservation and kept drifting to a new address. It now reserves an offline camera, NVR, switch or printer at its last-known IP too - as long as it has a stable MAC and nothing else is using that address - so it comes back to the same IP every time and the saved login keeps working. Randomised-MAC and manually-fixed devices are still left alone.

---

## Network Doctor 8.79

#### agent version 2.9.19   ·   mobile 1.90.0

### "Not Responding" freeze fixed when a camera or NVR goes offline

When a recorder went offline or its IP changed (for example, a camera that moved from .28), the app tried every saved and default login against the dead address, each waiting the full 6-second connect timeout. Stacked up across the recorders, this froze the window into "Not Responding". The app now does a fast one-second reachability check first and skips a recorder instantly if its port doesn't open - so an offline or moved camera no longer hangs the app. The permanent cure for a recorder that keeps changing IP is still a fixed-IP (DHCP reservation) on the router by its MAC.

---

## Network Doctor 8.78

#### agent version 2.9.19   ·   mobile 1.90.0

### Phone app: removed all storage/media permissions for the Play Store

The phone build no longer requests "All files access" (MANAGE_EXTERNAL_STORAGE), the old read/write storage permissions, or any photo/video/audio media permissions. Some of these were pulled in automatically by plugins during the build; they are now explicitly stripped so the app ships with a minimal, honest permission set (network, Wi-Fi, notifications). This clears the Play Store submission, which was blocked by the restricted "all files access" permission. The whole-phone clean-up tile that used them is hidden; the real deep scan and clean still run on the office PCs through the agent, unchanged.

---

## Network Doctor 8.76

#### agent version 2.9.19   ·   mobile 1.88.0

### Phone app: one-time setup tidied away

The Home tab's one-time setup items - push notifications, the agent install file, and the setup checklist - now sit in a single collapsible "Setup & install" section at the bottom of Home, so the daily view (devices, alerts, internet) is up top. Once setup looks done, the section collapses itself with a green tick; while there's still something to configure, it stays open to guide a fresh install.

---

## Network Doctor 8.75

#### agent version 2.9.19   ·   mobile 1.87.0

### Phone app: "Still connecting to the PC..." no longer sticks

The first connection to the PC now fails fast (a 7-second budget per address instead of up to 20) and **auto-retries up to 4 times** with a short backoff, so a PC agent that is still starting, a Wi-Fi that just reconnected, or a changed LAN IP clears on its own without the daily stuck spinner. If it still can't connect after the retries, it shows the real reason instead of spinning forever. After the first successful connect, data polls keep the full budget so a large data load is never mistaken for a disconnect.

### Phone app: Pro activation hidden for now

The in-app Pro activation card is hidden while the free app goes to the stores first; it can be switched back on later.

---

## Network Doctor 8.74

#### agent version 2.9.19   ·   mobile 1.86.0

### Phone app: Activate Pro with a licence key

The mobile app now has an **Activate Pro** screen (About → Network Doctor Pro). A customer downloads the free app from the store, and you send them a licence key made on your phone. They paste it in; the app verifies it offline against your public key and unlocks Pro — no server, no account. The key stays valid, so they can re-activate any time, and expiry is honoured.

### Fixed issues stop re-appearing right after a fix

When an issue was fixed, the agent sometimes re-reported the same condition a minute or two later — before the fix actually took effect — and it flipped back to "open". Fixed alerts now get a short settling window: an echo within 30 minutes is counted but kept fixed; only a repeat after that re-opens it (fix didn't hold).

### Torrent alert says the file type honestly

Torrent / peer-to-peer traffic is encrypted, so the app cannot tell whether the download is a movie, a video, or a large office file. The alert now says this plainly instead of leaving it blank.

---

## Network Doctor 8.73

#### agent version 2.9.19   ·   mobile 1.85.0

### Pro activation uses the owner's real key

The app now trusts licences signed by the owner's own key, so a licence made with the phone licence maker unlocks Pro. (The old placeholder key is replaced.)

---

## Network Doctor 8.72

#### agent version 2.9.19   ·   mobile 1.85.0

### Simple menu for a basic user

Setup > App menu has a **"Simple menu"** switch. On, it hides the advanced IT tabs most downloaders never need - **Advanced Network, This PC & Wi-Fi, and Firewall** - so the app is compact and easy to understand; the pages still exist, they're just off the top menu. Off (the default for IT), everything shows. One codebase, two faces - good for the store copy. Takes effect on the next start.

---

## Network Doctor 8.71

#### agent version 2.9.19   ·   mobile 1.85.0

### Free trial + a way to sell Pro

Pro now has a **14-day free trial** - the full app works for two weeks from first run, then reverts to free until a licence is activated, so a buyer can evaluate everything before paying. A new owner tool, `tools/make_license.py`, issues a signed licence to each paying customer (you run it with your private key; the customer pastes the key into Activate Pro). The licence format is verified against the app's own check, so every issued key works.

---

## Network Doctor 8.70

#### agent version 2.9.19   ·   mobile 1.85.0

### Phone: "Copy for Claude" and a cleaner PCs tab

The phone now carries the same diagnosis bundle the desktop "Send to Claude" produces. In the phone app, Problems & root cause shows a **"Copy for Claude"** button - one tap copies every recurring problem the app couldn't fix itself, ready to paste to Claude from your phone. The "Office PC" tab is renamed **"PCs"** (it already lists every paired PC, not just one).

---

## Network Doctor 8.69

#### agent version 2.9.19   ·   mobile 1.84.3

### One-click fix for stale / old-agent PCs

The PCs stuck on an old agent can't update themselves, and the admin-share push doesn't reach standalone PCs - so each one needs a person to run one thing. Computers tab > More > **"Fix stale / old-agent PCs (one-click command)..."** now gives you a single copy-paste command (with this IT PC's address already filled in). Run it once on each stuck PC in an Administrator Command Prompt: it pulls the current agent straight from this IT PC over the office network - no internet, no USB, no browsing to a share. After it runs once, that PC self-updates from then on, and its disk health, screenshots and browsing history start arriving.

---

## Network Doctor 8.68

#### agent version 2.9.19   ·   mobile 1.84.3

### Root cause: "no browsing history" now tells you what to do

When Root cause has no office browsing history yet, it no longer dead-ends with "No browsing history recorded yet". It explains that history is collected by each PC's agent and arrives with its usage data, that exact site names need the website firewall turned on (Setup > Website names & filtering), and it still shows the live heaviest users below - so the page is always useful.

---

## Network Doctor 8.67

#### agent version 2.9.19   ·   mobile 1.84.3

### PCs no longer read "Critical" for a false alarm

Nearly every PC was showing Critical or Warning with nothing real behind it. The cause: a "breach" finding for a **signed business program** (OfficeClickToRun, OneDrive, WPS) was flagging the PC red in the Computers list without being checked against the app's own false-match judgement. Now a finding the app judges a false match (a signed app calling out, a cloud address, a bare phone-home) **no longer flags the PC** - so the list shows red/amber only for a PC with a genuine problem (a real virus, a failing disk). A real malware family or a high-score threat still flags, as it should.

---

## Network Doctor 8.66

#### agent version 2.9.19   ·   mobile 1.84.3

### Loops and IP conflicts fix themselves - instantly, over the LAN, no internet

A network loop now applies **permanent** protection the moment it's detected: the router turns on loop-protect on every port **and** switches the bridge to RSTP, so a looping port is shut down on sight and stays contained even across managed switches. An IP conflict binds the right device's address on the router so the clash can't come back.

All of this is done **by talking to the router directly over the local network** - it never uses the internet, so the fixer still works even when the internet is down. The one thing it needs is the **router login saved** (Setup > Router login). When it isn't saved, the alert now says so plainly, instead of the problem quietly returning each day.

### Why an "IP conflict" shows even though the IP is reserved

A reservation only controls devices set to get their address **automatically**. A device with a **hand-typed static IP** ignores the reservation and sits on that address anyway - that's the conflict. The permanent fix (above) binds the correct device on the router and moves the other; the alert explains which device to switch back to automatic.

---

## Network Doctor 8.65

#### agent version 2.9.19   ·   mobile 1.84.3

### Is this app slowing the internet? - answered on the Home screen

A new Home-checklist line answers it plainly. The app only sits in the internet's path when the **website firewall (DNS filtering) is turned on** - which is off by default. When it's off, the line says so: the app only watches the network passively (router data), so it **cannot slow browsing for anyone**. When it's on, the line shows the real median DNS answer time and how much is served instantly from cache, so "slow" is a number you can see, not a worry.

### Lightness / hang - where it stands

The window's 2-second refresh was the hang, and it's now trimmed to the minimum: the graph, talkers and bandwidth column are drawn only while their page is open, the health checklist is built on a background thread, Home rebuilds every ~6 s, status labels every ~5 s, and the usage database is flushed every ~20 s instead of every tick. The event list is capped per tick so an event storm can't freeze it. Heavy work (scans, router/DNS reads, screenshots) runs off the UI thread at lowest priority. A PC that still hangs is one that's genuinely overloaded (100% CPU) - the agent now catches that and raises it so you can see which PC and why.

---

## Network Doctor 8.64

#### agent version 2.9.19   ·   mobile 1.84.3

### Fixed the blank pop-up (the real cause) and a crash in the screenshot list

The blank alert pop-up was a bug in the app: the window referred to a value that doesn't exist where it was used, which stopped the window building right after its buttons - leaving the three buttons with an empty body. Fixed. A second crash in the screenshot list (it used a name that was never defined there) is fixed too - this also helped the screenshot list fail silently.

### Root cause opens filled, with sites and usage

Root cause was blank until you pressed the button, and it only showed network patterns. Now it **runs automatically when you open the tab**, never leaves a blank page even if one part fails, and includes a **"Top sites across the office" and "Busiest PCs by browsing"** section from the usage history - so one page shows what's wrong and what people are doing.

### Disk health says why it's blank

A PC on an older agent doesn't report disk health, so the column showed a bare "-". It now shows **"update agent"** for those PCs, so a blank reads as "this PC needs the newer agent", not a fault.

---

## Network Doctor 8.63

#### agent version 2.9.19   ·   mobile 1.84.3

### Office / OneDrive / WPS "breach" alerts clear themselves

Alerts like "OfficeClickToRun.exe (score 7) is calling out", "OneDrive.exe (score 6)" and "wpp.exe (score 6)" kept coming back no matter how many times you pressed Security clean - because there was nothing to remove. These are **signed Microsoft / WPS business programs** that talk to the internet by design (updates, sync, licence checks), so the clean (correctly) left them alone, and the alert never cleared.

Now the app recognises a **known business program calling out on a low score, with nothing hidden behind it, as a false match** - it's cleared automatically and won't be raised again. A real threat still stays: a high score (8+), an unsigned or hidden/downloaded program, or a named malware family is held for you as before.

"Delete / clean" is also smarter: it clears these false matches instead of queuing a clean that can't remove them, and tells you to use **Whitelist** if you don't want them flagged again. (A real hardware fault like the HR disk's unreadable sectors still stays - that needs the disk replaced, not a clean.)

---

## Network Doctor 8.62

#### agent version 2.9.19   ·   mobile 1.84.3

### No more blank alert pop-up

The alert pop-up could come up blank if one alert in the batch couldn't be read. Each line is now handled on its own, so one odd alert can never blank the whole window - and if nothing can be shown, the window says so and points to the Alerts list instead of sitting empty.

### Diagnose all agents - one view

A new **"Diagnose all agents"** button (Computers tab) shows every PC's agent in one list, problems first: agent version, whether it's reporting, its worst finding, last scan result, and whether screenshots are arriving - each with a plain "what's wrong" line. Fix or deep-scan a PC straight from the list.

### Progress bar for scans

Running "Deep scan + clean" on all PCs now shows a **progress bar with an approximate time** ("4 of 24 finished · about 3 min left"), so you can see it working instead of wondering. You can send it to the background any time.

---

## Network Doctor 8.61

#### agent version 2.9.19   ·   mobile 1.84.3

### "Send to Claude" no longer lists the phone-home beacons

The recurring-issue banner (and the "Top daily issues" list) kept showing the "Steady phone-home" beacons even after they were cleared elsewhere, because that list judged them with a different, older check. Now it uses the same fleet-aware judgement as the rest of the app:

- A destination that **many office PCs** call is a shared service (ERP/Tally cloud, an update/antivirus server), not malware - it drops off the list.
- A **bare "phone-home to an address"** with no program behind it has nothing to permanently fix, so it never belongs on the Send-to-Claude list - it stays in the normal Alerts with its verdict instead.
- A **real breach** - a named program calling out, a high score, hidden code - still reaches the list, as it should.

---

## Network Doctor 8.60

#### agent version 2.9.19   ·   mobile 1.84.3

### Deep scan + fix now checks every drive

"Deep scan + clean" now walks **every drive on the PC**, not just the folders malware usually hides in:

- **Confirmed malware is deleted** (a copy is kept in quarantine, so it can be undone).
- **Suspicious files are quarantined** - an unsigned program in a temp/AppData folder, a file disguised with a double extension (invoice.pdf.exe), or a **corrupted data file** (an empty or unreadable Office/PDF/image). Quarantined files are moved aside and fully recoverable; nothing suspicious is hard-deleted.
- You choose the depth per PC when you start it: **Smart deep scan** (programs, scripts + a corruption check - minutes) or **Every file, full contents**.

A new **"Deleted / quarantined"** button opens a **compact, PC-wise list** of exactly what was removed on each PC - deleted in red, quarantined in amber - with an "Undo last on this PC" button.

### Alerts: one line per PC, with one-click actions

A PC with several findings (e.g. RAHUL-ACCOUNTS had four) is now **one row** - the PC, how many problems, and a short summary - so the list is compact and easy to read (toggle "One line per PC" off to see them separately). Three buttons act on the selected PC's findings in one click, no drilling into Computers:

- **Delete / clean** - removes confirmed malware and quarantines the rest on that PC.
- **Quarantine PC** - cuts its internet at the router while you clean it.
- **Whitelist** - marks the named program safe so no PC flags it again.

---

## Network Doctor 8.59

#### agent version 2.9.18   ·   mobile 1.84.3

### Screenshots now show on the PC app

Screenshots were arriving on the IT PC but the Day-timeline window showed none. The window only listed a day (and its screenshots) when that PC also had an **activity** file - which needs someone actively at the keyboard and agent 2.8.0+. A PC that delivered screenshots but no activity file showed a blank day list and not one shot. Now the day list is built from screenshots as well as activity, and the screenshot panel fills from the shots on file even when there's no activity timeline yet. Each shot is still timed from its own file name and named by what was on screen (e.g. "Google Sheets").

---

## Network Doctor 8.58

#### agent version 2.9.18   ·   mobile 1.84.3

### Recurring "phone-home" alerts clear themselves

Beacon/phone-home alerts to the same outside address kept sitting open forever (e.g. the 72.154.7.x block flagged on 9 PCs, 2000+ times each). These were never malware - a real phone-home hits one PC, not the whole office. Now when the **same destination (or network block) is called by several office PCs with no suspicious program behind it**, the app recognises it as a shared service (the ERP/Tally cloud, an antivirus/Windows-update server, a business app's back-end) and clears it automatically - on the PC app and the phone. A real threat (a named virus, hidden/downloaded code, a high score, or one PC calling an obscure address) is still held for you.

### Stale PCs recover on their own

A PC that was ON and running the agent could still show **stale** if its reports couldn't reach the IT PC - usually because it couldn't resolve the IT PC's name (a workgroup with no DNS) or the IT PC's address had drifted. The agent now re-learns the IT PC's **address as well as the report key**, and if its known addresses don't answer it does a quick scan of the local network to find the IT PC and resume reporting - no reinstall needed.

### Big internet services on the Home screen

The Home checklist now shows a **"Big internet services"** line (WhatsApp, Gmail, and the rest the app already watches), so a WhatsApp/Instagram outage shows up as a real problem instead of "everything is fine".

---

## Network Doctor 8.57

#### agent version 2.9.17   ·   mobile 1.84.3

### App no longer freezes ("Not Responding")

The main window did too much work on its own thread every 2 seconds, which caused the hangs. That work is now spread out and moved off the display thread:

- **Home screen** rebuilds its threat / problem / usage cards every ~6 seconds instead of every 2.
- **Health checklist** is now built on a background thread (every ~30 seconds), not on the display thread.
- **Status labels** (share, DNS filter) refresh every ~5 seconds instead of every 2.
- **Usage saving** writes to its database every ~20 seconds instead of every tick (open/close still saves immediately, so nothing is lost).

Together these keep the window responsive even with the Usage tab open and a full fleet reporting.

---

## Network Doctor 8.56

#### agent version 2.9.17   ·   mobile 1.84.3

### Fixes for the problems reported on 14 Dec

- **Repeat alerts merge:** the same problem on the same PC is one row with a count, even when the date, units or
  "name vs IP" differ. Different PCs, disks, programs and accounts stay separate.
- **Troubleshoot works:** PC alerts get a real "<repair> on <PC>" button (on the PC app and the phone), the repair goes
  only to that PC, the pop-up opens its own alert, and errors show a message instead of a blank window.
- **Outage alerts:** WhatsApp, Gmail, YouTube, Microsoft 365, Cloudflare and Instagram/Facebook are checked every
  3 minutes from start-up. A confirmed outage raises one alert and a phone push; recovery sends "back up".
- **Fewer STALE PCs:** a PC that reports by any path (activity, share or HTTP) shows live; paused PCs say
  "paused by IT".
- **Usage tab no longer freezes:** it loads in the background, and old hourly detail is rolled up per day.
- **Faster DNS for everyone:** the app's DNS server caches answers, asks a second server after 0.25 s, never goes
  silent after an error, and the router no longer logs each DNS query many times.
- **Lighter:** the Computers page uses about a tenth of the CPU, hidden pages don't redraw, and the agent does less
  work each minute (fewer background processes, no WMI for load checks, lighter connection log).

## Network Doctor 8.55

#### agent version 2.9.16   ·   mobile 1.84.3

### A PC hanging at 100% now shows up and can be fixed

PCs that peg at 100% CPU / RAM / disk hang - and because they're hung, their full report times out, so they went
STALE and the overload never reached the list to be fixed. Two fixes:

- **The agent now checks load every ~60 seconds** (it used to analyse this only hourly) and raises an alert once the
  high load is *sustained* for a few minutes - a brief spike is ignored, a real hang is caught. It's sent as it
  happens, even while the PC is busy.
- **A 100% hang is now a proper, fixable alert** (it was being filed as a low-priority "other"): it appears in the
  list and in Fix, with the matching fix - "Free CPU/RAM" for CPU/RAM, "Free & check disk" for disk.

The permanent cause is also named in the alert (which program is eating it, or - for a disk stuck at 100% - that the
disk may be failing), so you can stop it recurring rather than just clearing it each time.

---

## Network Doctor 8.54

#### agent version 2.9.15   ·   mobile 1.84.3

### A stale PC now tells you why it's stale

When a PC isn't reporting, the "not reporting" line now says the reason for each one, worked out by pinging it:

- **"on the network but its agent isn't reporting (restart the agent / check its firewall)"** - the PC is up and
  reachable, so the agent is stopped or something is blocking it. That one needs the agent restarted (or a firewall
  rule), not a reinstall.
- **"off, asleep, or off the network"** - the PC can't be reached at all, so there's nothing to fix remotely until
  it's back on.

This separates a real agent problem from a PC that's simply switched off, so you're not chasing the wrong thing.

---

## Network Doctor 8.53

#### agent version 2.9.15   ·   mobile 1.84.3

### A running agent that's being refused now heals itself (fixes "ON but stale")

Some PCs showed STALE even though they were on and the agent was running - their reports were being refused by the IT
PC (an old or changed report key), so nothing arrived and the PC looked dead. There was no way for a running agent to
recover from that on its own.

- When an agent's reports keep failing for a few minutes, it now re-fetches the current address + key from the IT PC
  over the LAN and updates itself, then resumes reporting - no reinstall, no visit. If its key was already correct
  this does nothing.

This should bring the stale-but-on PCs (and their usage, scans and screenshots) back on their own once they reach
agent 2.9.15.

---

## Network Doctor 8.52

#### agent version 2.9.14   ·   mobile 1.84.3

### Scan results are now visible - see what a scan found and fixed

Quick scan and Deep scan ran, but their results were filed as low-priority notes and didn't show anywhere, so it
looked like nothing happened. Each PC's window now has a "Last scan" section:

- **When** the last Quick/Deep scan ran and its result line (e.g. "deep scan complete", "no hidden rogue found").
- **Cleaned (N):** what the scan removed automatically.
- **Found, needs you (N):** anything it flagged for you to decide.
- "Nothing harmful found" when the scan was clean.

If a PC has no scan on record (or its results haven't arrived because its agent isn't reporting), it says so plainly
instead of showing nothing.

---

## Network Doctor 8.51

#### agent version 2.9.14   ·   mobile 1.84.3

### Usage data now reaches the IT PC from every PC (not just this one)

This is the real cause behind "No usage data for GOVIND / HR / HITESH-STORE" even though those PCs report live: the
usage file (apps + browsing per PC) was only ever written to the PC's own disk and to the Windows share - and this
office's share doesn't work - so it never travelled to the IT PC over the app link the way the live status does. The
IT PC therefore only had its OWN usage.

- The usage file is now sent to the IT PC over the same link that already carries every PC's live status, so once a
  PC is on the current agent its usage (and productivity, sites, apps) shows up on the IT PC and the phone.

This takes effect on each PC as it updates to agent 2.9.14. Screenshots and the day timeline already travelled over
that link; only the usage file was missing from it.

*(Also in 8.50: screenshot time now matches the picture and each shot is named by what was on screen.)*

---

## Network Doctor 8.50

#### agent version 2.9.13   ·   mobile 1.84.3

### Screenshot time and name fixed

- The screenshot list showed a time that didn't match the picture (list said 11:41, the file was 06:23). The time is
  now read from the screenshot file itself (the PC's own clock at capture), so it always matches the picture. The
  underlying cause - the agent writing the time in UTC on some PowerShell builds - is also fixed going forward.
- Each screenshot is now named by what was on screen (the website, e.g. Google Sheets, or the app), then the window
  title, so you can find a shot later by its content. (When the PC is locked, the only thing on screen is the Windows
  lock screen, so that is what it shows.)

---

## Network Doctor 8.49

#### agent version 2.9.12   ·   mobile 1.84.3

### "New on the network" - see which camera/device just appeared

The Disconnected list showed what dropped off; now its companion shows what's **newly arrived**. When an important
device (camera, NVR, router, switch, printer) first appears this week, it's listed by name with when it was first
seen - so when the camera count goes up, you can see exactly **which** one is new instead of counting manually.

- On the PC: a "N new device(s) appeared: ..." line next to the Disconnected line.
- On the phone: a green "New on the network" box.
- Everyday phones/random devices aren't listed - only infrastructure that matters.

---

## Network Doctor 8.48

#### agent version 2.9.12   ·   mobile 1.84.2

### Disconnected list now says WHY - IP change vs genuinely down

For each device in the Disconnected list, Network Doctor now checks its MAC against the router/ARP table and tells you
the reason:

- **"changed IP → now at X"** - the same device is still on the network, it just got a new address (nothing to do;
  the app follows it).
- **"not found on the network (powered off, cable/PoE, or truly down)"** - its MAC isn't anywhere, so it's genuinely
  offline and needs a physical check.

This shows on both the PC banner and the phone, so when a camera drops you can tell at a glance whether to just note
the new IP or go check the camera.

---

## Network Doctor 8.47

#### agent version 2.9.12   ·   mobile 1.84.1

### The Disconnected list now catches cameras with randomized MACs

A camera that went offline (e.g. camerae1a1 - "OFFLINE 2+ days") wasn't showing in the Disconnected list, so you
couldn't tell which of the 43 cameras had dropped. The list was skipping any device with a randomized MAC - but many
real cameras here use randomized MACs ("Private / randomized MAC - safe to reserve"), so genuine cameras were being
hidden.

- The list now decides "important" by the device's **remembered kind** (it was a camera / NVR / router / switch /
  printer), reading it from the "was: ..." note on an offline device - not by its MAC type.
- Only an offline **phone** with a randomized MAC is still ignored (those drop off all the time).

So when a camera disconnects, it now appears by name in the Disconnected line on both the PC and the phone.

---

## Network Doctor 8.46

#### agent version 2.9.12   ·   mobile 1.84.1

### Remote-access VPN setup fixed (router no longer refuses it)

Setting up remote access over the router's own VPN failed with "the router refused the VPN setup: syntax error
(line 1 column 816)". One setting in the IPsec step (`send-initial-contact`) isn't valid on RouterOS 6.49, and that
single bad word made the router reject the whole script - so no VPN was created. Removed it; the VPN setup now
applies cleanly.

### Phone picks the right http/https for a direct remote address

When the remote address is a direct `IP:port` (a router port-forward to the app, which speaks plain HTTP), the phone
now uses `http://` instead of forcing `https://` - forcing https there failed the handshake and showed "not
reachable" even with the port open. A tunnel hostname (Cloudflare/Tailscale) still uses https, and any scheme you
type yourself is always kept.

---

## Network Doctor 8.45

#### agent version 2.9.12   ·   mobile 1.84.0

### The phone app now has the new security features too

The mobile app catches up with everything added on the PC this session:

- **Disconnected list** — the Office PC tab shows an amber line when important devices (cameras, NVR, router,
  switches, printers) go offline, or a PC stops reporting.
- **Risky-download decisions** — a flagged download shows **Keep (approve)** and **Remove** buttons on the phone, so
  you can decide with the user from anywhere.
- **Ransomware & spreading-threat alerts** flow to the phone like any other breach, with the right one-press fix /
  quarantine, and the inventory columns (Ethernet, disk health, alert counts) now show on mobile too.

Renamed PCs are retired on the phone as well, so the list stays clean.

---

## Network Doctor 8.44

#### agent version 2.9.12

### Groundwork for plain home / fiber routers (BSNL, Sharp, TP-Link)

First step toward supporting a simple Wi-Fi/fiber router that has no manageable API like the office MikroTik. This
release adds the read-only engine (no login, open standards only): it identifies the router's brand / model /
firmware from UPnP, asks the router for its own WAN IP, and works out whether the line is behind CGNAT (common on
home BSNL fiber) - which decides whether the home network can be reached from outside at all.

This is the foundation; the on-screen router view and any model-specific device-list read are added next, once the
exact router model is known. Nothing else changes.

---

## Network Doctor 8.43

#### agent version 2.9.12

### Fixer AI now catches ransomware in the act

The agent already spots hidden-code attacks, bad parent-child processes, beacons, new auto-starts and defense
tampering. It now also watches for the most time-critical breach - ransomware encrypting a PC:

- It checks each user's Desktop/Documents/Pictures for a **ransom note** (how-to-decrypt / _readme files) and a
  **burst of freshly-encrypted files** (.locked/.encrypted and the like appearing within half an hour).
- Either strong sign raises a **critical "ransomware" alert** that routes straight to quarantine: cut that PC's
  network now and restore from the backup the agent keeps on the IT PC. It's treated as a real breach, never
  auto-dismissed, and (with auto-quarantine armed) the PC is contained automatically.

---

## Network Doctor 8.42

#### agent version 2.9.11

### Usage tab rebuilt into clear sub-tabs with charts

The Usage view was four cramped panes on one screen. It's now organised like the Computers tab, with sub-tabs:

- **Overview** - headline tiles (traffic, productive, unproductive, productivity %, devices) and bar charts: top
  apps, top websites, busiest devices, and productive vs unproductive - everything at a glance.
- **Apps**, **Websites**, **By device** - the full tables, each on its own full-width tab so nothing is half-hidden,
  with the same Find / Category / Department filters and click-to-sort.
- **Patterns** - what the advisor learned (busiest hours, biggest non-work traffic, large downloads in office hours).

It keeps updating live on the usual refresh, and the "Open dashboard (charts)" and "Monthly report" buttons are
still there.

---

## Network Doctor 8.41

#### agent version 2.9.11

### Download guard - risky downloads are blocked like a firewall/antivirus

Each PC's agent now watches the Downloads folder for dangerous files - a known malware/unwanted-software name, a file
the office has confirmed bad before, an unsigned script (.scr/.js/.vbs/.bat and the like), or a fake double extension
such as invoice.pdf.exe. What happens next depends on who downloaded it:

- **A silent / automatic download (nobody at the PC)** - a drive-by or something that downloaded itself - is
  **quarantined on the spot** (moved aside, undoable).
- **A download the user chose** is **flagged, not deleted** - it shows as a "risky download" alert so you can check
  with the user and decide. In that PC's window, **Downloads > Approve** keeps it (and stops re-flagging), or
  **Remove** quarantines it.

A flagged download stays in the list until you decide - it's never auto-closed.

---

## Network Doctor 8.40

#### agent version 2.9.10

### A threat that spreads to several PCs is now cleaned everywhere and blocked network-wide

If the same confirmed threat turns up on 2 or more PCs, Network Doctor now treats it as a spreading breach:

- **It deep-cleans every affected PC automatically** (the agent's full rogue removal), not just the one you happened
  to open.
- **It blacklists the threat across the whole network** — every PC's agent pulls that blacklist and kills/blocks it
  on sight, so it can't quietly come back on another machine.
- **You get one clear alert** ("Spreading threat … found on N PCs — auto-cleaning all of them and blacklisting it")
  instead of the same thing listed per PC.

### A "Disconnected" list so nothing important stays down unnoticed

The Computers tab now shows, above the list, anything important that has dropped off the network:

- **Important devices offline** — cameras, NVR/DVR, the router, switches/APs, printers, biometric readers (everyday
  phones and random devices are ignored, since those go offline all the time).
- **PCs that were reporting and have stopped** — so you can tell a genuinely disconnected PC from one that was just
  renamed. The line is hidden when everything important is connected.

---

## Network Doctor 8.39

#### agent version 2.9.10

### The same problem on a PC is now one row, not five

A single issue — like HR's failing SSD — was showing as several separate alerts (counts 10, 35, 278...) because each
agent report worded the detail slightly differently (a changing error count, a timestamp, a wear %), and the app
treated each wording as a new alert.

- **Alerts are now merged by the problem, not the exact wording.** The same issue on the same PC collapses to one
  row that counts up, and shows the latest wording. So HR's disk trouble is one line, not five.
- **Different problems stay separate.** The program name is part of the identity, so two different programs
  "hiding" (e.g. BoltDownloader vs find.exe) remain two rows, and the same problem on a different PC stays its own
  row.
- Alerts already piled up from before this fix merge together the next time the list loads.

---

## Network Doctor 8.38

#### agent version 2.9.10

### The "program is hiding" alerts (WPS, Chrome, OneDrive) now clear themselves and stay cleared

Those alerts came back again and again with a climbing "Times" count (385) and never left the list. Two causes,
both fixed:

- **WPS, Chrome and OneDrive were wrongly treated as suspicious.** They install under AppData (WPS in \Kingsoft,
  Chrome in \Google\Chrome, OneDrive in \Microsoft), and the app treated *everything* in AppData as a hiding spot
  for malware — so these normal apps were judged "needs a look" instead of a false alarm, and counted as real.
  Now a **known business/OS program in its proper vendor folder** (even under AppData) is correctly a false alarm,
  while an **unknown** program in AppData/ProgramData/Temp is still treated as suspicious. Real malware like
  BoltDownloader (in a random ProgramData folder, calling out) stays flagged.
- **Closed alerts were reopening on the next scan.** A recurring finding was closed as "fixed", but the agents
  re-report it every couple of minutes, which reopened it within the hour — the endless loop. These are now
  **acknowledged** instead, which never reopens, so once the fixer clears one it's gone for good.

Together: the false "hiding" alerts auto-clear within ~5 minutes and don't come back, leaving only the few that
genuinely need you.

---

## Network Doctor 8.37

#### agent version 2.9.10

### The IT PC's own agent now updates like every other PC

Every office PC was updating to the latest agent, but the IT PC's own agent kept lagging a version behind (you saw
RAKESH-IT stuck on 2.9.8 while the rest were on 2.9.9). The cause: on the IT PC the agent checked the Windows share
(`\\RAKESH-IT\LeakLog\agent-dist`) first, found an old or stale version there, and stopped — it never fell back to
asking the app directly, the way every other PC does (their share is unreachable, so they go straight to the app).

- **The share can now only *add* an update, never *block* one.** If the share has nothing newer, the agent always
  asks the app's own link for the latest version — which is the authoritative one the running app just published.
- So the IT PC updates on the same ~2-minute cycle as everything else, and this specific "my own PC won't update"
  situation can't happen again.

---

## Network Doctor 8.36

#### agent version 2.9.9

### A renamed PC updates itself in the list — and a PC that's only off is left alone

When you reset and rename a PC, its old name used to sit in the list forever, and fixes/updates aimed at it went
nowhere. The problem was that the app identified a PC only by its Windows name, so a rename looked like a brand-new
machine while the old name lingered. Now each agent reports a **stable machine ID** (Windows MachineGuid, with BIOS
serial or MAC as a fallback) that survives a rename but changes on a reimage. With it:

- **A renamed PC is recognised as the same machine.** Within a few minutes of the renamed agent reporting, the app
  automatically clears the old name — its records *and* its old alerts — so the list shows one correct entry and
  fixes go to the right PC.
- **A PC that is only switched off is never removed.** Its machine ID is unique and no live PC claims it, so it
  stays in the list exactly as before, waiting to come back.
- This is how the app tells "this PC was renamed" apart from "this PC is just off" — the two no longer get confused.

Older agents that don't yet report a machine ID are simply never auto-retired (safe default); once they update to
2.9.9 the rename handling kicks in on its own.

---

## Network Doctor 8.35

#### agent version 2.9.8

### A renamed or reset PC no longer keeps showing its old alerts

When a PC is reset and renamed, its agent re-registers under the new name, but the old name's alert history used
to linger and keep re-counting — so a PC that had been cleaned still showed hundreds of old "open" alerts (the
359× BoltDownloader on RAHUL-ACCOUNTS). "Forget" removed the old report files but left the old alerts behind.

- **"Remove from list" / "Forget" now also clears that PC's old alert history**, not just its report files, so a
  renamed/reset PC starts clean.
- Matching is exact on the PC name, so forgetting "RAHUL-ACCOUNTS" never touches a different "RAHUL".
- The result message now says how many old alerts were cleared alongside the record files.

*Note:* this clears stale history for a PC you've reset/renamed. It does not touch a live PC's current findings —
if the agent still detects a real problem, it reports it again on its next scan.

---

## Network Doctor 8.34

#### agent version 2.9.8

### The Computers refresh button (↻) now always does something visible

Clicking ↻ re-reads every PC's latest report, but if the data hadn't changed since the last read there was no
sign anything happened — and if an earlier read had been interrupted, the button could get stuck and ignore every
later click. Now:

- **The status line shows "Refreshing..." on click, then the fresh counts with an "(updated HH:MM:SS)" time** — so
  every click visibly updates, even when the numbers are the same.
- **The one-refresh-at-a-time guard now self-heals** (clears itself after 20 seconds), so a ↻ click can never be
  silently ignored again.

---

## Network Doctor 8.33

#### agent version 2.9.8

### Screenshots are small and tidy themselves — full resolution on demand

With a screenshot every minute, keeping every one at full size would fill the IT PC. Now:

- **Routine per-minute shots are stored small** (about 40–70 KB each — a 960px-wide, lower-quality JPEG). Enough
  to see what's on screen, a fraction of the size.
- **The on-demand "live screenshot" button captures full resolution** (true screen size, high quality), named with
  a `[full]` tag in the list. That's the way to get a crisp, full-size image of a moment.
- **Shots auto-delete after 7 days** unless you keep them. In a PC's day view, select a shot and press
  **"Keep / unkeep"** — kept shots (marked ★) are never deleted; on-demand full shots are kept automatically.
- Everything stays exactly as private as before: screenshots live only on the IT PC, owner-locked and (if you set a
  screenshot password) encrypted.

*Note:* "full size" for a past routine shot means that stored small image — a moment that has passed can't be
re-photographed at higher resolution. Use the live screenshot button whenever you need true full resolution now.

---

## Network Doctor 8.32

#### agent version 2.9.7

### Live screenshots now refresh every minute while someone is working

The automatic screenshot was taken every ~10 minutes. Now:

- **A PC that's actively in use gets a fresh screenshot every ~60 seconds** — live enough to watch what's on screen.
- **An idle or switched-off PC falls back to a ~10-minute heartbeat**, so the same frozen screen isn't re-uploaded
  60 times an hour (26 PCs × ~0.5 MB a shot would be a lot of needless traffic for no new information).
- The on-demand "live screenshot" button still fires within ~60 seconds, unchanged.
- Screenshots are still taken only when someone is signed in, kept on the IT PC only, owner-locked and encrypted.

---

## Network Doctor 8.31

#### agent version 2.9.6

### Usage data appears in about a minute, not up to half an hour

The apps + browsing "usage" card for a PC was only written every ~30 minutes, counting from when that PC's agent
started. So a PC that had just updated or restarted showed "No usage data yet" for up to half an hour — which is
why GOVIND looked empty at 11am even though its agent was current.

- **The agent now writes its first usage report about a minute after it starts, then refreshes every ~10 minutes.**
  A freshly updated or rebooted PC fills its usage card within a minute.
- **"Quick scan" on a PC now pulls the usage report immediately**, so you never have to wait for the timer.
- The clear-proof browsing log inside it is unchanged (deduped by watermark), so the shorter cycle never
  double-logs anything.
- The "no usage data yet" message now explains the real reason (agent just started) instead of a stale version note.

The minute-by-minute idle/active + per-app timeline was already sampled every 60 seconds and is unchanged.

---

## Network Doctor 8.30

#### agent version 2.9.5

### Sleeping PCs are woken to update, and a running fix keeps the PC awake

A PC that went to sleep from inactivity isn't running its agent, so it couldn't update, get fixed or be scanned
until someone physically woke it. Now:

- **When you update the agents, any PC that's asleep or offline is sent a wake-up signal** (Wake-on-LAN) so it
  wakes on its own and then self-updates — no one has to walk to it. The update message says how many it woke.
  (This needs the PC's network card to allow wake-on-LAN, which most office desktops do.)
- **While a fix, scan or update is actually running, the agent keeps that PC awake**, so a job can't be cut off
  half-way by the PC falling asleep. Normal sleep resumes the moment the work is done.

---

## Network Doctor 8.29

### A PC with no admin password no longer shows a "wrong password" update error

A PC that is already on a modern agent updates itself over the LAN and needs no admin password at all. One such
PC (on an older-but-still-self-updating agent, offline at the time) was being sent down the admin-share push path
and failing with "wrong password" — even though it had no password. Two fixes:

- A PC already on a self-updating agent is now ALWAYS updated over the LAN, never pushed to over the Windows admin
  share — whether it is online or offline. It simply updates itself the next time it comes online. So it never
  needs a password and never shows that error.
- When the admin push genuinely is used and the login is refused, the message now explains it could be a wrong
  password OR a blank-password account (which Windows blocks over the network) — not just "wrong password".

---

## Network Doctor 8.28

### The agent-update result now names the PC that couldn't be reached

After "Update agents", if a PC couldn't be reached (for example a wrong admin password saved for it), the message
said how many PCs failed and why — but not *which* ones. It now names each PC next to its reason, so you know
exactly which machine to fix, and tells you how: open that PC and save the right admin login for it, or run the
one-file setup on it once.

---

## Network Doctor 8.27

#### agent version 2.9.4

### Fixes now actually apply — fast — and clear the alert

When you clicked a fix (Fix everything, Clean threats, Free & check disk, Free CPU/RAM), it could feel like
nothing happened, and the same alert would stay. Two causes, both fixed:

- **The agent only looked for requested jobs every ~5 minutes.** It now checks every ~60 seconds, so a fix you
  click starts within about a minute instead of feeling ignored.
- **After a single fix ran, the PC wasn't re-checked straight away**, so the problem it just fixed kept showing
  until the next report (up to 30 minutes later). Now, the moment a fix finishes, the agent re-checks the PC and
  sends a fresh report — so a fixed problem drops off the list on its own. If a problem is still shown after that,
  it genuinely couldn't be fully fixed (a disk still full, hardware wear) and needs a closer look.

This applies to both the PC app and the phone app (they use the same agent).

### A PC's window is now cards, charts and categorised fixes

When you open a PC, its details are now shown as clear stat tiles you read at a glance — CPU load, RAM free, Disk
free (with totals), Disk health, Alerts and Agent — each coloured green/amber/red by how it's doing, instead of a
wall of text.

**Today's usage is right there** as a card: working vs idle minutes, productivity %, and a small bar chart of the
top apps used today — plus a button straight to the full day timeline and screenshots, so you don't have to hunt
for them.

**The fix buttons are now grouped by purpose** — Performance, Disk, Security and Scan — so each fix is easy to
find and click, with the one big "Fix EVERYTHING on this PC" button on top.

---

## Network Doctor 8.25

### A full system-inventory view on the Computers tab

The Computers tab is now a full-screen inventory you can read at a glance. Each PC shows its live load (CPU %,
RAM free %, Disk free %), its total RAM and disk, its disk health (Good / Watch / Replace), its ethernet/link
status, agent version, how fresh its report is, and its alert count (with how many are critical) — all in one row.

The list is now full-height with smooth mouse-wheel scrolling, so nothing is half-hidden below it. **Click any PC**
to open its full window — details, every issue with its own fix, scans and usage — in its own window, instead of a
cramped panel under the list. Clicking a PC that's already open just brings its window to the front.

---

## Network Doctor 8.24

### A cleaner, more glanceable Computers toolbar

The Computers tab had nine equal buttons crowded in one row, which was hard to scan. It's now organised: one
clear primary button (**Fix everything + update agents**), the common actions grouped next to it (Quick scan, Deep
scan + clean, Disk health), and the less-frequent ones (Update agents only, Back up, Restore files,
Auto-quarantine) tucked into a tidy **More ▾** menu. The fleet status count now sits on the right in bold so it
reads at a glance, and a PC's own **Fix EVERYTHING** button stands out as the main action. (This builds on 8.22,
which removed the repeating sections in a PC's details.)

---

## Network Doctor 8.23

#### agent version 2.9.3

### NSSM (the GST tool's service manager) is no longer flagged as malware

nssm.exe — the Non-Sucking Service Manager, a legitimate tool used to run the GST tool as a Windows service —
was wrongly listed as a known malware name and flagged as a confirmed threat on every PC running it. It has been
removed from that list and is now recognised as a genuine service tool. A truly malicious use (an nssm that is
calling an unknown outside address, or confirmed bad) is still caught as before.

---

## Network Doctor 8.22

#### agent version 2.9.2

### Cleaner, less confusing PC view — and only real issues count

- **No more repeating sections.** On a PC's details, each finding was showing two or three times (once under
  "Issues", again under "Security", with its fix text repeated). Now every finding appears once: real problems to
  fix in one place, security findings in another, and routine background-traffic notes folded into a single quiet
  line instead of filling the list.
- **"Need attention" now counts only real problems.** A PC whose only findings are environmental phone-home notes
  (normal background traffic) no longer shows red in the Computers list — so the count reflects things that
  actually need you. A failing disk, a real breach or an unconfirmed lead still counts, as before.
- **The blank alert pop-up is fixed.** The small alert/Troubleshoot window sometimes opened empty; it now always
  shows its contents (or a clear "no new problems right now" when there are none).
- **Windows Update no longer looks like an attack.** DismHost.exe and the other Windows-Update servicing helpers,
  which run hidden from a temporary folder during an update, are no longer flagged as a hidden-code threat.

---

## Network Doctor 8.21

#### agent version 2.9.1

### The "Steady phone-home" alerts are fixed at the source — permanently

The repeating "Steady phone-home to <IP>" alerts are gone. The cause: a PC was flagged just for connecting
regularly to an outside address that has no reverse-DNS name — but countless normal Indian internet, CDN and
online-service addresses have no name, so ordinary background traffic (a browser, an updater, Windows itself, a
SaaS app) was raised as a "phone-home" on every PC, over and over.

Now a phone-home warning is raised only when the **program** making the connection is not a normal, validly-signed
program. A signed program (a browser, an updater, a system service) talking to any address — named or not — is
recorded as a quiet note, never a P2 alert. A real covert beacon — an **unsigned** program quietly calling an
obscure address — still raises the warning immediately. And when a fleet-wide phone-home storm is cleared, it is
now acknowledged rather than just closed, so the agents re-reporting it can't make it pop back up again and again.

---

## Network Doctor 8.20

#### agent version 2.9.0 · phone 1.82.1

### Lighter agents, screenshots that reach you, real firewall and antivirus checks, no more repeat login alerts

- **The agent no longer slows the PC.** It used to ask Windows' WMI for USB drives every 3 seconds, ask the IT PC
  for jobs about ten times a minute, and re-check every running program's signature every 5 minutes. Now: USB
  drives are read without WMI, all jobs come in one request a minute, signatures and address look-ups are
  remembered, and the deep start-up/persistence scan runs every 30 minutes instead of 5.
- **Screenshots now reach the IT PC and the phone.** They were taken in the background service, where Windows
  only gives a blank screen, and sent only to the shared folder that never worked here. The agent now takes the
  screenshot in the signed-in user's session and sends it over the app's network port, together with the day
  timeline and browsing log. All of them are kept only in the IT PC's owner-only private folder.
- **Firewall and antivirus are really checked, every hour.** Defender's real-time, behaviour and download
  protection, virus definition age, threats found but not cleaned, adware blocking, risky exclusions, every
  firewall profile, old SMBv1 sharing, UAC and the last Windows update. Each gap shows on the PC and the app
  repairs it once a day. **Security** now also updates definitions, turns on cloud and adware protection, sends
  uncleaned threats to Defender's quarantine (restorable) and keeps scans light on the CPU. The old settings are
  saved first: **Undo security** in the PC's window puts them back.
- **Cleared failed-login alerts stay cleared.** The cleared list was kept only in memory and only by two buttons,
  so a restart (the hourly update), a phone clear or Fix all brought the same old attempt back. A new attempt
  still alerts.
- **No more flickering pop-ups.** Alerts raised together show in one refresh, the same alert pops at most once in
  30 minutes, and no console window flashes when the app runs a Windows tool.
- **Two PC health checks that never ran now work** (driver problems and low disk space), and the phone's
  "last-known data" banner is readable.

---

## Network Doctor 8.19

#### agent version 2.8.9

### See every PC's disk health in one place, and stop the "disk wearing out" alert from nagging

- **Disk health for all PCs, in one list.** New "Disk health (all PCs)" button — in the Computers tab and in the
  mobile app — shows every PC's disk with a real health % (for an SSD, 100 minus the wear it has used), sorted
  worst-first, each marked **Good / Watch / Replace**. So you can see at a glance which disks are worn and replace
  them in one batch instead of chasing alerts one by one. (PCs appear here once they're on agent 2.8.9.)
- **The "disk wearing out" alert can be acknowledged.** A worn-out SSD is physical wear — chkdsk, DISM and disk
  repair fix the *file system*, they cannot cure worn flash cells, so that alert correctly keeps coming back until
  the disk is replaced. You can now mark such a disk **"replacing — acknowledge"**: it stops repeating and drops
  out of the "needs you" list, but stays on record. It is never auto-hidden, because a dying disk is a real risk.
- **"Fix all" on the phone** now matches the PC app: it clears everything without solid proof of a breach or virus
  and keeps only genuine threats and real hardware faults.

---

## Network Doctor 8.18 (PC agent 2.8.8)

- **Real PC problems now repair themselves.** When an office PC reports a disk or SSD error, or malware / a rogue
  program, Network Doctor now sends that PC's agent the repair on its own, at most once a day per PC, and writes
  the result back onto the alert (the phone shows it under the alert). A disk alert closes once the repair is
  done; a confirmed virus or breach stays open for you to decide on quarantine, with the clean-up result on it.
  Every automatic repair is listed in `pc-autofix-log.jsonl` in the app's data folder.
  - Disk/SSD error: an online repair now and Windows' own disk check at the next restart. It deletes nothing.
    If the disk itself is wearing out it only warns, so a dying disk is not stressed before its files are rescued.
  - Malware / rogue / breach: firewall and Defender real-time protection on, Windows Update allowed, and a
    Defender quick scan. Anything Defender removes stays in its own quarantine (Windows Security > Protection
    history), so it can be restored.
  - Blue-screen repair, "Fix slow" and "Free CPU/RAM" stay one-press buttons, because they can interrupt
    someone's work. Set `auto_pc_fix` to false in settings.json to turn automatic repairs off.
- **Fixed:** the disk repair started `chkdsk /f /r /x` straight away on a data drive (for example D:), which
  force-dismounted it and cut off files open on it. It now only marks the drive for Windows' check at the next
  restart (agent 2.8.8, also in "Fix my PC").

## Network Doctor 8.17

#### agent version 2.8.7

### Flickering fix that actually reaches the running agent + much faster updates

Two things were keeping the flickering alive even on PCs already updated to the latest agent:

- **The fix wasn't reaching the running agent.** The update made the agent start itself without a window, but a PC
  already running kept its old window-flashing copy alive until the next restart. Now, the moment the agent sees it
  was started the old way, it restarts itself the new hidden way immediately (once) — so the flickering stops right
  away, no reboot needed.
- **Updates were too slow.** The app only checked for a new version once a day (3 PM). It now checks every hour, so
  a fix reaches the IT PC within about an hour of release — and the office PCs' agents follow within a couple of
  minutes — instead of waiting until the next day. You can still press "Update" to check immediately.

### "Fix all" now really clears everything except a real breach/virus

Pressing "Fix all" was still leaving dozens of alerts and asking you to open each one — most of them were just
normal business programs (WPS Office, Chrome plug-ins and the like) flagged as "a program is hiding on this PC",
with no actual proof of anything wrong. Now "Fix all" clears every alert that has no solid proof of a breach or
virus, and keeps only the ones that genuinely need you: a program with real evidence (a known virus name, hidden
or downloaded code, calling an unknown outside address, or a high threat score) **or** a real hardware fault (a
failing disk, a corrupt file system, memory errors). The 5-minute automatic clean-up follows the same rule, so the
Alerts list stays showing only the things that truly matter — on its own, without you pressing anything.

---

## Network Doctor 8.15 (phone app 1.81.0)

### Phone: an alert brain that learns which alerts are real in YOUR office, plus a bug sweep

- **Alert brain (machine learning on the phone).** A small decision tree trained on the phone from your own
  answers. Open an alert and tap "Real problem" or "False alarm"; pressing a Fix, Approve, Reject or Mark fixed
  teaches it too. Each alert then shows "AI 87% real" with the reason, the "Needs you" list puts the most likely
  real ones first, and alerts it is sure are noise fold into a "Probably noise" section at the bottom. It never
  folds a "Fix now" alert and never stops a notification. Its answers stay on the phone; "Forget" clears them.
- **Live phone alerts reconnect.** The instant-alert connection used to die for good when the phone changed
  network, so alerts only came through the slow background check until the app was restarted. It now reconnects
  by itself and catches up on anything missed.
- **No double or lost notifications.** The same alert could ring twice (live connection and background check),
  and two alerts in the same second replaced each other. Both fixed.
- **No blank first screen.** On a new Android phone the app waited for the notification-permission answer before
  showing anything; it now opens first and asks after.
- **App update can't hang.** A download that stalled half-way used to spin forever; it now stops with a clear
  message after 30 seconds of silence.
- **Clearer pairing errors** when something other than Network Doctor answers at the PC's address, and one odd
  device entry can no longer blank the whole device list on the phone.
- **PC app:** the device watch could show a stale up/down from the previous round; the "Show Wi-Fi password"
  status said "saved" after only reading it.
## Network Doctor 8.15

#### agent version 2.8.6

### "Fix all" now really clears everything except a real breach/virus

Pressing "Fix all" was still leaving dozens of alerts and asking you to open each one — most of them were just
normal business programs (WPS Office, Chrome plug-ins and the like) flagged as "a program is hiding on this PC",
with no actual proof of anything wrong. Now "Fix all" clears every alert that has no solid proof of a breach or
virus, and keeps only the ones that genuinely need you: a program with real evidence (a known virus name, hidden
or downloaded code, calling an unknown outside address, or a high threat score) **or** a real hardware fault (a
failing disk, a corrupt file system, memory errors). The 5-minute automatic clean-up follows the same rule, so the
Alerts list stays showing only the things that truly matter — on its own, without you pressing anything.

---

## Network Doctor 8.14

#### agent version 2.8.6

### Fixed the flickering black pop-ups for good

The flashing black boxes on PCs are gone. The real cause: every time a background task started the agent (and the
safety watchdog that runs every 10 minutes), Windows briefly opened a command window before it could be hidden — so
a black box flashed on screen, over and over. The agent now starts itself through a hidden launcher that never opens
a window at all, and it upgrades the already-installed tasks on PCs to this hidden method automatically (no reinstall
needed). No more flickering on any PC. This was only the on-screen flash — your files and the monitoring were never
affected.

---

## Network Doctor 8.13

#### agent version 2.8.5

### Remove a renamed / reset / retired PC from the computer list

When you rename or reset a PC, its OLD name keeps showing in the computer list as a stale row (the agent only
re-registers under the new name after the PC restarts and the agent is reinstalled, and the old records don't delete
themselves). There is now a **Remove from list** button on any stale PC — in the PC app's All-computers view and in
the mobile app — that clears its old records so only the current PCs remain. It does not touch the PC; if that PC's
agent is still alive it simply re-appears on its next report. The name matching is exact, so removing RAHUL-ACCOUNTS
never affects a different RAHUL or a RAHUL-NEW.

Also: the per-PC **Stop / Resume monitoring** control from 8.11 is now in the PC app too, not just mobile.

---

## Network Doctor 8.12

#### agent version 2.8.5

### Stopped the repeating "failed logins" alert that fired with nothing happening

A "failed logins / someone is guessing a password" alert was popping up again and again — the same event, the same
time ("Last at 13:05:32"), even though nothing new had happened on the PC. Cause: the agent re-read the same recent
failed-login events on every check and reported them each time, so the count kept inflating and the alert kept
re-firing. Fixed: the agent now remembers which events it has already reported and only raises new ones. A genuine
new guessing attempt still alerts immediately; an old one no longer repeats.

---

## Network Doctor 8.11

#### agent version 2.8.4

### Stop (and resume) the agent from your phone — one PC or all

You can now pause Network Doctor's monitoring on any PC, or on every PC at once, straight from the mobile app —
useful when a machine is being worked on, reset, or you simply want recording off for a while. Open **All computers**:
each PC now has a **Stop** / **Resume** button, and the top of the page has **Stop all** / **Resume all**.

While a PC is paused it stops scanning, taking screenshots and reporting, and shows a "Monitoring PAUSED" badge — but
the agent stays installed and protected (a user still can't delete it), and it keeps listening so one tap resumes it,
or it updates itself as usual. Nothing is uninstalled and nothing is lost; resume and it picks up within about a minute.

---

## Network Doctor 8.10

#### agent version 2.8.3

### Fixed the flickering pop-ups on PCs

After the update, some PCs showed black command windows flickering on screen over and over. Cause: a small internal
check used the wrong name, so the agent kept re-compiling a tiny helper every minute — and compiling flashes a
console window each time. Fixed: the helper is now built at most once, and the piece that reads which app is in
front (for the day timeline) no longer compiles anything at all. No more flickering on any PC. This did not affect
your files or the monitoring — only the on-screen flashing.

---

## Network Doctor 8.09

#### agent version 2.8.2

### The "Steady phone-home" flood is gone — a steady connection to an ordinary service is not a breach

You saw 113 "Steady phone-home" alerts across the fleet, all marked REAL, all to different outside IPs. Almost
none were real — a steady connection to an ordinary service address (an app's back-end, telemetry, sync, an online
service, an update mirror) is normal background traffic, not a covert phone-home. A real one goes to an obscure,
nameless address AND has a suspicious program behind it. Fixed three ways:

- **The agent now checks the address before raising a beacon:** if the address has a real name (reverse-DNS) or is
  a known hosting/cloud provider, it is recorded as a quiet note, not a P2 "phone-home". Only a nameless, obscure
  address on a steady rhythm raises the warning.
- **These alerts no longer each count as a separate real issue:** the same "phone-home" pattern across many PCs is
  now recognised as one fleet-wide (environmental) signal and down-ranked, instead of 113 separate P2s.
- **A lone beacon to a hosting address is auto-closed as a false alarm**, while a real obscure address with a bad
  program behind it still shows as a genuine breach.

---

## Network Doctor 8.08

#### agent version 2.8.1

### Alerts fire only on confirmed problems (no more one-sample alarms)

Several checks raised an alert on a single sample. Each now has to see the problem again before it alerts:

- **"Breach" phone push** - buzzes your phone only when the app itself judges the finding genuine. Findings it
  marks likely-false or unconfirmed stay in the Alerts list with their verdict, but no longer send an urgent push.
- **Beacon / phone-home** - an outside address seen a few times, with no program tied to it, is now shown as
  "check" (a lead), not as a confirmed breach. A named program calling out, or a known-bad one, is still genuine.
- **ARP spoofing (someone claiming to be the router)** - needs 5 claims spread over 10+ seconds, not one packet.
- **Network loop from the router log** - raised only for the phrases routers log for a real loop, not for any log
  line that happens to contain the word "loop".
- **Intrusion watch (device contacting many PCs)** - the jump has to last a minute before it alerts or lets
  auto-defense act, and an NVR/DVR pulling video from the cameras is no longer counted as a scan.
- **Camera picture (frozen / covered)** - takes a second look 12 seconds later and alerts only if it agrees; night
  pictures have their own normal size, so a dark night view is not reported as "covered".

## Network Doctor 8.07

#### agent version 2.8.1

### Fix my PC: no more freezes, real disk recovery, SSD + Event Viewer maintenance, and it auto-closes

A big overhaul of "Fix my PC" after it froze PCs and broke things:

- **No more freeze.** The whole clean/repair now runs at background CPU + disk priority, and the heavy steps (DISM,
  SFC, Windows cleanup) run at low priority too - so Fix my PC can never pin the disk at 100% and freeze Chrome,
  Task Manager and the desktop the way it did.
- **Google Sheets "Loading issue" fixed.** Fix my PC was clearing the browser cache while Chrome/Edge were open,
  which corrupted the open tabs. It now clears a browser's cache ONLY when that browser is closed - cookies,
  logins, bookmarks and history are never touched.
- **Recycle Bin actually empties** for the logged-in user now (it was emptying only the background account's bin).
- **Real disk recovery + bad-partition repair** - repairs the file system now and schedules a full chkdsk /f /r for
  a corrupt/bad partition at the next restart; genuine physical wear is reported as "replace the disk".
- **SSD maintenance** - TRIM/optimise a healthy SSD (never a blind defrag), and keep Windows' own schedule on.
- **Event Viewer check + fix** - reads the last 3 days of errors and fixes the safe ones (restarts crashed Windows
  services and sets them to auto-recover), and lists the rest.
- **Disk at 100% with free space** - diagnosed and calmed: names the program saturating the disk and settles the
  usual culprits (SysMain/SuperFetch, and the first-boot Windows Search/Update/Defender work after a reset).
- **The window auto-closes** when done (or on any key) instead of sitting open forever.
- When a restart is needed to finish, it says so clearly - a restart is the real fix for the leftover hangs.

### Phone shows the real reason instead of "PC answered 500", and the error class is swept

Checked every action the phone can trigger on the PC for the same fault that broke "Download setup" (code touching a
window setting from the PC's background thread). That one was the only real case - it is fixed - and the rest are
already safe. As a safety net, the phone now shows the PC's actual error message instead of a bare "PC answered
500", so any future hiccup is readable.

---

## Network Doctor 8.05

#### agent version 2.8.0

### Fixed "Download setup (.cmd)" from the phone (PC answered 500)

Tapping "Download setup" on the phone's Home tab failed with "PC answered 500". The code that builds the setup file
was, on the phone's request, reading a window setting from the wrong thread, which crashed the request. Fixed - the
setup file downloads from the phone again.

---

## Network Doctor 8.04

#### agent version 2.8.0

### Day timeline, screenshots and the screenshot password - all on the phone now

Everything the productivity view does on the PC is now on the phone too (Computers tab -> a PC -> "Day timeline &
screenshots"):

- The full-day timeline: working vs idle vs off time, a work / personal / neutral productivity bar, and every
  app/site with its active/idle minutes and "used regularly / opened once then idle" verdict. Pick any day on file.
- The screenshots: tap one to open it full-screen (pinch to zoom). They are served from the IT PC only - never
  stored on the phone.
- Set or change the screenshot password from the phone (lock icon, top right). When a screenshot is password-
  locked, the phone asks for the password once and the PC decrypts it just to show you - it is never sent or stored
  in the clear.

Screenshots and the password are owner-only: they need the admin (owner) sign-in on the phone.

---

## Network Doctor 8.03

#### agent version 2.8.0

### Phone: "Fix now" actually fixes, and you stay signed in

- **The phone's Troubleshoot screen now has a real fix button.** Before, a disk / slow / crash / breach alert only
  offered "Open Root cause" - a dead end. Now it shows "<repair> on <PC>" (e.g. "Free & check disk on HR") that
  sends the matching repair straight to that PC's agent, the same one-press fix the Windows app has. "Open Root
  cause" is still there as a secondary button.
- **You stay signed in on the phone.** The sign-in used to end after 12 hours, so you had to re-type the password
  every day. A paired phone is now signed in for 30 days and the session slides on every use, so an actively-used
  phone never gets signed out - it only ends after 30 days of no use, a password change, or an explicit sign-out.

Note on the alert count: the "N need your attention" number on the phone follows the PC. Once your office PCs
update to 7.96+ (which auto-closes the known false alarms), that number drops to the few real issues on its own.

---

## Network Doctor 8.02

#### agent version 2.8.0

### Fixed remote access without Tailscale (the firewall was blocking it), plus a clear CGNAT check

Two fixes for "remote access without Tailscale didn't work":

- **The real bug for a fixed public IP: the Windows Firewall rule.** The phone-link rule only allowed the office
  subnet, so a connection coming in from the internet through the router port-forward was silently dropped - the
  phone worked on office Wi-Fi but not from outside. Now, when direct remote access is on, the rule accepts the
  connection from the internet too (your phone's saved key is still required on every call, so the open port is not
  an open door); it narrows back to LAN-only when you turn direct access off. If your office has a fixed, reachable
  static IP, this is what was stopping it.
- **A CGNAT check for offices that don't have a public IP.** On ISPs that share one public address across customers
  (common on Jio/Airtel), a port-forward can never be reached. The app now detects this before setting up a dead
  forward and offers Tailscale instead (which works through CGNAT). Offices with a real static IP are correctly
  detected as reachable and set up normally.

(Coming next: seeing the full-day timeline and the screenshots on the phone too.)

---

## Network Doctor 8.01

#### agent version 2.8.0

### Password-lock the screenshots

You can now put a password on the productivity screenshots. In Setup -> "Screenshot password", set a password: every
screenshot is then encrypted on this PC with it, so nobody can open one without the password - not even on this PC.
You type it once per session to view the shots in the Day timeline.

- The password is NEVER saved in the app or sent anywhere - only a salted check is kept, so the app can confirm it.
- If you forget the password, the screenshots locked with it cannot be opened again.
- Encryption is on top of the owner-only folder lock from 8.00, so the screenshots are protected two ways.

How to open a screenshot: Computers -> the PC -> History & usage -> Day timeline -> pick the day -> double-click a
row in the Screenshots list; enter the password once and it opens.

---

## Network Doctor 8.00

#### agent version 2.8.0

### Screenshots and monitoring records are locked to your Windows account

The screenshots, the day-timeline log, the browsing log and the screen-name log now live in a `private` folder
inside your reports folder that is locked to YOUR Windows account only (plus SYSTEM / Administrators). An ordinary
employee - even one who can reach the shared reports folder over the network - cannot open or delete anything in
it. The app sweeps these records into the locked folder every few minutes; normal reports (health, usage summary)
stay browsable as before.

How to open a screenshot:
- In the app: Computers -> the PC -> History & usage -> Day timeline -> pick the day -> double-click a row in the
  Screenshots list.
- On this IT PC: open `...\Downloads\NetworkDoctor\private\` (or `<your reports folder>\private\`) and double-click
  `shot-<PC>-<date>-<time>.jpg`.

---

## Network Doctor 7.99

#### agent version 2.8.0

### Screenshots and monitoring records stay on the IT PC only - never on the user's machine

The productivity screenshots, the per-minute day-timeline log, and the clear-proof browsing log are now written
ONLY to the IT PC. The screenshot is encoded in memory and the bytes go straight to the IT PC's share - no image
file is ever created on the user's own PC, so the user cannot see or delete them. If the IT PC is unreachable the
screenshot is simply skipped (nothing is kept locally); the browsing log holds its place and re-sends next time so
nothing is lost. In the Day timeline view the screenshots are now a double-click-to-open list, labelled as stored
on the IT PC only.

(Also fixes the 7.98 release build, which failed on a timezone-sensitive test so 7.98 never published - 7.99
carries all of 7.98's changes plus this.)

---

## Network Doctor 7.98

#### agent version 2.8.0

### Real site/app names in usage, a full-day productivity timeline, and a smarter pattern engine

**Usage now shows the REAL site, not a CDN/IP guess.** When the network only sees a CDN or cloud address (so the
site would show as "CDN (various)", an IP, or a shared Google/Meta address), Network Doctor now reads the PC's own
browser history around that moment and names the real site behind it (e.g. Flipkart behind an Akamai address). If
history still can't place it, the agent captures the active tab's name from the screen and reports the real site -
so the usage list stops saying "unknown" and shows what the person was actually on.

**New: a full-day productivity timeline per PC.** Open Computers → a PC → History & usage → "Day timeline": pick a
day and see how long the PC was working vs idle vs off, a work / personal / neutral productivity split, and every
app/site with its active minutes, idle minutes and how many times it was opened - with a plain verdict like "used
regularly", "opened once, then left idle" or "left open in background". The agent records one lightweight sample a
minute while someone is at the PC, and takes a screenshot about every 10 minutes (and on demand) so you can see
what was on screen. Employees have been informed that monitoring is on; nothing leaves the office network.

**Smarter Fixer AI pattern engine.** Each signal in Root cause now shows WHEN it tends to fire (office hours vs
after hours / night), whether it is getting worse (rising / steady / fading), and a confidence score for the
verdict. A security signal that fires only at night, when staff are gone, is flagged for a closer look; a health
signal that clusters across many PCs in office hours is confidently marked a false alarm.

---

## Network Doctor 7.97

#### agent version 2.7.9

### Smarter breach detection (any malware, not just BoltDownloader) and real disk repair

**Breach detection is now much harder to fool and much harder to slip past:**

- **Catches living-off-the-land attacks.** A real breach today often uses a *signed* Windows tool (PowerShell,
  mshta, rundll32, regsvr32, certutil, bitsadmin) with attack arguments - encoded commands, "download and run",
  remote scriptlets. The scanner now reads those command lines and scores them, so an attack that never drops its
  own .exe is still caught.
- **A signed program is no longer waved through if it is calling an unknown address.** Before, any valid signature
  skipped the check. Now a signed program phoning an obscure, nameless address - a stolen-certificate or abused-tool
  attack - is still scored. A self-signed/untrusted certificate no longer counts as a real publisher.
- **Knows many malware families, not just BoltDownloader** - miners (XMRig, PhoenixMiner), stealers (RedLine,
  Vidar, AgentTesla), RATs (AsyncRAT, Quasar, Remcos), Cobalt Strike, Mimikatz, LockBit and more are recognised and
  removed fleet-wide the moment one appears, and the removal (with full backup/undo) now works even when the malware
  sits in a plainly-named folder, not only a random one.
- **Still no false alarms:** normal business/Windows apps in their normal folders stay quiet; only a real sign
  (unknown call, attack command line, known-bad family) raises an alert. A guard-rail stops cleanup from ever
  touching a shared Windows/ProgramData folder.

**SSD / disk errors are now repaired, not just reported.** "Free & check disk" repairs the file system online
straight away, and if a partition is corrupt or "bad" it schedules a full chkdsk /f /r for the next restart - the
real fix for a corrupt/bad partition, which also recovers readable data from and marks off bad sectors. A file-
system fault is now labelled "repairable" (and fixed here); only genuine physical wear / unreadable sectors still
say "back up and replace the disk".

---

## Network Doctor 7.96

### The fixer now clears false alarms by itself, and Root cause has a Fix button

Four things you reported, fixed together:

- **"100+ issues" that were really normal apps are gone.** Alerts like "a program is hiding - OneDrive / WPS /
  Tally / Office / Chrome" are now recognised as everyday business/Windows programs and marked false - unless the
  program is actually calling an unknown outside address or is a known-bad one. So the big pile shrinks to the few
  REAL issues, and the "N REAL issues need you" count now matches what the list shows.
- **The app auto-closes false alarms every 5 minutes** - you no longer have to press "Fix all" to clear them. The
  Alerts list holds only real issues at all times; the false ones move to "Fixed" on their own.
- **Root cause now has a "Fix everything now" button** - one click auto-fixes every safe alert, closes the false
  ones, and leaves only the ones that need you. Breach / slow-PC / score alerts now open the right PC with its own
  fix, instead of a dead-end "Open Root cause".
- **The "Fix this PC" buttons under the computer list are no longer cut off.** They sit in one strip that scrolls
  sideways, and the findings text above it scrolls on its own - everything stays reachable.

---

## Network Doctor 7.95

### Fixed the release build (was stuck on 7.88)

Releases stopped publishing after 7.88 because one test (test_offline_mode) still expected the old 'Fixer' section
name after it was merged into the single 'Fixer AI' menu - the Windows build failed on it and never produced a
release, so 7.89-7.94 never reached the app. Fixed the test. All the fixes from 7.89-7.94 now release together.

---

## Network Doctor 7.94

#### agent version 2.7.8

### Only REAL issues now show in the alert list (false alarms are hidden)

With hundreds of false alarms it was impossible to find the 2-3 real problems. Fixed:
- The Alerts list now DEFAULTS to "Real issues only" - likely-false alarms (a warm SSD, a signed business app, a
  cloud/DNS "beacon", power-cut restarts, a browser opening a command window) are hidden. The header shows
  "N REAL issues need you | M likely false alarms hidden", and you can switch to "Likely false alarms" or "All
  alerts" any time. The phone app does the same.
- Chrome/Edge are no longer flagged as a virus. A browser starting cmd.exe is normal (updates, file handlers) - it
  only alarms now if that shell runs hidden/encoded/downloaded code.
- More normal cloud ranges whitelisted (Meta 57.144.x, Microsoft 150.171.x, OVHcloud 148.113.x).

---

## Network Doctor 7.93

#### agent version 2.7.7

### Full scan now cleans leftover malware traces even after you delete the file

You deleted the BoltDownloader file by hand - but a loader like this also drops a registry Run key, a scheduled
task or a service that still points at it and can re-download it. Deleting the .exe alone doesn't stop that. The
deep/full scan now hunts those leftover auto-start entries by the known malware name (BoltDownloader, VirtuContainer,
and anything the brain has confirmed bad) EVEN WHEN the file is already gone, and removes the orphaned Run keys,
scheduled tasks and services - so it can't come back. Run Full scan on the PC to clear them.

---

## Network Doctor 7.92

#### agent version 2.7.6

### BoltDownloader (the real malware) is now auto-removed

The BoltDownloader/find.exe loader on RAHUL-ACCOUNTS was never auto-deleted because the auto-cleaner deliberately
skips any program that is calling the internet (in case it is legitimate). For a CONFIRMED threat that logic was
backwards - its internet call is the reason to kill it. Now a confirmed-bad program (one the brain has seen bad
before, or the known BoltDownloader family by name+path) is removed even while it is beaconing: stopped, then its
folder plus every registry Run key, Startup shortcut, scheduled task and service that points into it is backed up
to the quarantine vault and removed (undoable). The deep on-disk scan also removes it even when it is not running.
Normal signed software and unconfirmed programs are untouched.

---

## Network Doctor 7.91

#### agent version 2.7.5

### The office's cloud "beacons" are now recognised as normal (no more repeat alerts)

The 18 recurring "phone-home" alerts across every PC were checked against WHOIS: all of them are **AWS Mumbai**
(amazonaws.com - where the office's cloud apps and the Tally server run), **Microsoft/Azure**, **Acronis backup**
(via Cloudflare) and **Akamai CDN** - normal, expected traffic, not breaches. The cloud whitelist now covers these
Indian AWS/Azure/Acronis/Akamai ranges, so they no longer show up as beacons again and again, on the PC and in the
agent. The one genuine item - the **BoltDownloader / find.exe** malware on RAHUL-ACCOUNTS - still flags as REAL and
should be quarantined.

---

## Network Doctor 7.90

### Full re-check: fixed a crash in the new auto-reserve

A thorough pass over every fixer (old and new) found one real bug: the automatic fixed-IP reservation ended with a
stray line referencing an undefined value, which would have crashed it on every run. Removed. Everything else -
the genuine-vs-false verdicts, the alert "fix" routing, the Guest list, the standby brain, the recurring-issue
filter, "Fix all", and the merged Fixer AI menu - verified working, with all 1630 tests passing.

---

## Network Doctor 7.89

### One "Fixer AI" menu + a "Fix all" button

- **One menu for fixing.** Alerts, Root cause, Problems, Commands, PC Care, Health checks and History are now all
  under a single **Fixer AI** menu, so you don't hop between tabs to find a fix. Alerts (with Fix all) is first.
- **"Fix all" button** (on Alerts, and on the phone app). One tap: it auto-fixes every safe alert, closes the ones
  it can see are false alarms (warm-but-healthy disk, a signed business app, a cloud/DNS "beacon", power-cut
  restarts), and leaves only the few that genuinely need you to decide - a possible breach or a failing disk - so
  you focus on those. Nothing destructive runs by itself; router fixes use the saved login.

---

## Network Doctor 7.88

### Stale agents: clearer dates, and reviving a stuck agent

- The Computers list showed a PC's last report as just "14:38" even when that was yesterday - so a PC that hadn't
  reported in 26 hours looked like it reported today. The time now carries the date when the report isn't from
  today ("09 Dec 14:38").
- "Update agents only" / "Fix everything" now also re-pushes to a **stale** PC whose agent is self-updating but has
  stopped reporting (and whose Windows share is reachable) - the LAN "update now" nudge can't reach a dead agent,
  so this reinstalls and revives it. A PC whose share is a workgroup dead-end still can't be reached over the
  network and needs the one-file installer once (very old 2.3.0 agents always do).

---

## Network Doctor 7.87

### False alarms are now filtered the moment they're raised (no more flooding back after Clear)

Clearing the alerts only emptied the list - the same false SSD, "program hiding" and crash alerts came straight
back on the next check. Now the app checks its own genuine-vs-false verdict as each PC-health alert arrives and
simply does NOT raise a likely-false one (a warm-but-clean SSD, a signed business app like OneDrive/Tally/WPS, a
cloud/DNS "beacon", restarts with no blue screen). The finding still appears in Computers with its verdict, so
nothing real is hidden - only the noise is kept out. This works right away, without waiting for the PC agents to
update. Also: restarts with zero blue screens are now treated as power cuts (the office power drops and nothing is
on a UPS), not PC crashes.

---

## Network Doctor 7.86

### Alert "Fix" buttons now go where the fix actually is

Many PC alerts said "Open Root cause for the fix" but the Root cause tab had nothing for them - a dead end. Fixed:
- "A program is hiding", "This PC is crashing", a disk/beacon alert now open **Computers > that PC**, where the
  finding shows its verdict (REAL vs likely FALSE) and its own "Fix this now" button, instead of the empty Root
  cause tab.
- Several PC-health alerts pointed at an old "PC health" tab that no longer exists (it was merged into Computers),
  so their button did nothing - they now open Computers correctly.

---

## Network Doctor 7.85

#### agent version 2.7.4

### Fixed the flood of false "a program is hiding" / "beacon" alerts (was 3000+)

Normal business software and normal cloud traffic were being flagged as breaches on every PC:
- **Any validly-signed program is now trusted** (not just Microsoft-signed). OneDrive, Tally (tally9.exe), WPS
  Office (wpscloudsvr/et.exe/photolaunch) and the like are signed and talk to the internet - that was generating
  thousands of "a program is hiding on this PC" alerts. A real maker's signature can't be forged; unsigned adware
  (the BoltDownloader find.exe) is still caught.
- **Major cloud / DNS / CDN addresses are no longer treated as "phone-home" beacons.** Google (incl. 8.8.8.8 /
  8.8.4.4), Microsoft/Office 365, AWS, Cloudflare, Akamai, Fastly, Apple and Meta ranges are recognised as normal
  traffic. A real C2 beacon is an obscure, random address - those still fire.
- "No reverse-DNS name behind an address" is now a weak hint (not enough on its own to raise an alert), since many
  legitimate cloud IPs have none.

The app's own genuine-vs-false check learned the same cloud list, so the existing alerts are re-judged "likely
false" too, and they stop recurring once every PC updates to agent 2.7.4.

---

## Network Doctor 7.84

### New: automatic Guest list (Scan & Devices > Guests)

A self-filling list of every phone, tablet and smart device that connected to the office Wi-Fi but is NOT an
office PC, camera or recorder and that you haven't named. No tagging needed - it builds itself on every scan. You
just glance through it; if a device shouldn't be there, select it and press Block (one click - it loses internet
until you Unblock it, and can still reconnect later, so it's right for people who come and go). Naming a device
(Tag...) removes it from the list for good. Shows each guest's maker, type, when it first appeared, and whether
it's online or blocked right now.

---

## Network Doctor 7.83

### Top bandwidth users shows only who's actually active now (no stale/nameless leftovers)

The bandwidth list was showing devices that had already left the network (the router keeps an IP's flow row for a
while after its device goes), including rows with no name. Now a device appears only if it is online or actually
moving data in the last 10 minutes - a phone that went offline (e.g. someone who left the company) drops off once
it stops using data. A device that IS sending traffic but wasn't seen in the last scan is labelled "unknown device
<ip> (not in last scan)" and flagged, instead of a blank "-", so an unfamiliar device on the network stands out.
The same fix applies to the phone app's usage list.

---

## Network Doctor 7.82

### Permanent devices now auto-pinned to fixed IPs (no more daily IP conflicts)

Cameras, NVR/DVR, switches and printers were still on "Likely DHCP", so they could change IP and clash. Network
Doctor now **automatically reserves every permanent device at the IP it already has** as a static DHCP lease on
the router (new Setup card: "Keep cameras, NVR/DVR, switches & printers on fixed IPs", on by default, with a "Pin
all now" button). Nothing's address is moved, so no camera needs re-adding in the NVR; they simply keep the same
IP after every power cut — no IP conflicts and no loops. Phones and PCs stay on DHCP. Reserved devices now read
"Reserved (fixed)" in the device list instead of "Likely DHCP". Runs every 30 minutes, skips rotating-MAC phones
and the .70 reservation, and never changes an address — so it can't disrupt the office.

---

## Network Doctor 7.81

### Fixed permanently: the "21 PCs could not be updated / request not supported" wall

Updating agents kept throwing a scary dialog ("ERROR: The request is not supported (16 PCs)", "System error 67",
"network name cannot be found"). Those are workgroup PCs that simply cannot take the Windows admin-share (C$)
push — which is **normal**: since agent 2.3.2 every PC self-updates over the LAN and never needs that push.

The Update button now:
- sends any PC whose version it can't currently see (offline/stale) over the **LAN self-update**, instead of
  force-pushing the admin share (that was the whole source of the "16 PCs: request not supported" wall);
- **remembers** every PC whose share refuses the push and never retries it over C$ again — it only queues the LAN
  update for it from then on, so the error cannot come back;
- reframes the result honestly: "X PCs are updating themselves over the LAN (normal for workgroup PCs)", and only
  flags a PC as a real problem if it couldn't be reached at all (off right now) — with the one-file-setup hint
  kept for any PC that truly never updates.

---

## Network Doctor 7.80

### Fixed: false "needs a permanent fix" banner (restart + disk false alarms)

The orange "2 problems keep coming back" banner kept showing "An office PC keeps restarting or blue-screening"
and "A disk is wearing out or has unreadable sectors" even after the app had judged both to be false alarms
(clean power cuts counted as crashes; a warm-but-healthy NVMe SSD). The recurring-issue list now runs each item
through the app's own genuine-vs-false check and **drops the false alarms**, so the banner and the Send-to-Claude
list only carry real faults. Genuine failures — real blue screens, unreadable sectors, an SSD near end of life,
or a disk Windows itself reports unhealthy — still show. Also fixed the disk check so a healthy SSD with a little
write-life used (e.g. 2%) is correctly treated as clean, not "wearing out".

---

## Network Doctor 7.79

### Fixed: phone showing "office PC not reachable" while the PC was fine

The phone data screen was flapping to "Last-known data … the office PC is not reachable now" even on the office
Wi-Fi with the PC running. Cause: the PC rebuilt the entire phone snapshot (every PC's health history, the device
inventory, the network map, the fixer summary) from disk on **every** phone poll - several seconds each time -
so polls timed out. Now the snapshot is cached for 4 seconds (the fixer summary for 30s, and the standby election
is reused instead of re-scanned), so each poll is answered instantly. Pair this with the phone update that gives
the data fetch a longer timeout.

---

## Network Doctor 7.78

#### agent version 2.7.3

### Standby brain — your phone keeps working even if your office PC is off

So you are not dependent on your main office PC, one other agent PC now acts as a **standby brain**. The PC app
publishes a small pack to the shared folder every minute (the phone's data, a heartbeat, and the elected standby
PC's address, with only salted hashes of your phone's token — never the raw token). If your main PC goes offline,
your phone automatically fails over to that standby PC and shows a **"Standby mode"** banner. In standby you can
still see everything and run **scans and quarantine/release**; router changes and deep fixes wait until the main
PC is back (the standby never touches the router, so it can't disrupt the office network). Exactly one PC is
elected (lowest IP), so there is never a conflict, and the standby stays silent whenever the main app is running.

---

## Network Doctor 7.77

### Root cause now on the phone (and richer than the PC)

The phone app now has a full **Root cause** screen - open it straight from any alert's "Open Root cause" button
(it used to point nowhere). It shows the whole fixer picture: likely-false vs genuine signals, each signal's
appearance pattern across all PCs (how many PCs, how often, same-minute bursts, first/last seen), the auto-fixer's
learned confidence per problem type, and recent auto-fixes. The per-PC findings list now also marks each item
"likely false" or "real" so a mass false alarm reads calmly instead of as a red breach. (PC app sends the new
`fixer_summary` to the phone.)

---

## Network Doctor 7.76

#### agent version 2.7.2

### No more mass false "Hidden-code attack" alerts

The threat scanner was flagging Network Doctor's **own** agent as a fileless PowerShell attack - it runs PowerShell
hidden + bypass from its ProgramData folder, which tripped two rules and fired a P1 "Hidden-code attack: powershell.exe"
on every PC at once (160+ false alerts). The scanner now (a) skips its own agent and helper scripts, and (b) only
alarms when a **strong** signal is present (downloads/encodes/builds code at run time) - a merely hidden or bypass
window no longer counts on its own. Real tells like the `find.exe` beacon on RAHUL-ACCOUNTS still fire.

### Same signal on many PCs = flagged as a false alarm, automatically

A real breach does not land on many standalone PCs in the same minute. When the identical signal appears on 5+ PCs
(and 40%+ of the fleet), the app now marks those findings "Likely FALSE alarm - environmental", calms the PCs back
down from red, and keeps them out of the P1 pile - so you only see the genuine ones.

### Root cause now shows what the fixer did, and the patterns

New **Fixer summary & patterns** button (and **Full screen**): one page listing every signal with its appearance
pattern across all PCs (how many PCs, how often, same-minute bursts, first/last seen), what the auto-fixer has solved
vs what still needs you, likely-false vs genuine, the fixer's learned track record per kind, and the most recent
auto-fixes. This is the data the fixer brain uses to learn better logic.

---

## Network Doctor 7.75

### The app now tells you itself whether an alert is genuine or a false alarm

Every PC-health issue now carries the app's own verdict - "GENUINE problem", "Likely FALSE alarm", or "Worth
checking" - with the real reason in plain words, shown right under the issue in the PC window. You no longer have to
guess (or ask) whether something is real: the app applies the engineering knowledge itself. For example a warm NVMe
SSD (around 69 C) is labelled a likely false alarm because that temperature is normal, while unreadable sectors or
high SSD wear are marked genuine; clean power-cut restarts are a false alarm, real crashes with blue screens are
genuine; and a program calling out to the internet is a genuine breach. The alert is never hidden - it's just
labelled so you know how seriously to take it at a glance.

## Network Doctor 7.74

### Fixed two false alarms, and "Fix" now shows the result for a solved issue

Two detections were crying wolf and are now corrected:
- "A disk is wearing out" was firing on healthy NVMe SSDs just because they were warm (68-69 C is normal under
  load). Temperature alone no longer raises a disk alarm - only real wear or unreadable sectors do, and a hot
  reading is mentioned only above 80 C alongside a real fault. The misleading "powered on 0 days" is gone too.
- "This PC keeps restarting" was counting ordinary power cuts as crashes - which is why every PC lit up at once
  (one outage restarts them all). Power-loss restarts are now told apart from real crashes (by the crash code) and
  shown as a gentle "power cuts, not a PC fault - a UPS would help" note instead of a hardware alarm.

Also: when you click Fix (Troubleshoot) on an issue the fixer already solved, it now opens a "Fix result" window
showing what was done and when - instead of starting a fresh troubleshoot flow that looked like another alert.

## Network Doctor 7.73

### Whole-codebase audit: fixed real bugs found across all the code

Ran static analysis over the entire app (not just recent changes) and fixed three genuine bugs:
- The phone's "download this PC's full report" never worked - that code was accidentally nested inside another
  branch and could never run. It's now reachable, so you can pull a PC's report from the phone again.
- The "Open folder" button on the Restore window pointed at a variable that no longer existed and would have
  crashed - it now opens the backups folder.
- The agent-update error message would have crashed instead of showing the error (a closed-over exception variable).
No other undefined-name or common-defect patterns were found anywhere in the ~51,000-line codebase. Full test suite
stays 100% green.

## Network Doctor 7.72

### Full app health-check: all tests green, code audited clean

A full review of the app: fixed a timezone bug in the passkey-time test (it assumed one fixed timezone and failed
elsewhere) and made the GUI test skip cleanly when run without a display, so the whole test suite now passes 100%
(1598 tests, 0 failures) for the first time. Audited the whole codebase - no leftover TODOs, no error-hiding bare
catches, every module compiles, the PC agent bundle is verified in sync with its source, and the phone app files
check out. No feature behaviour changed; this is a correctness and reliability pass so future changes build on a
clean, fully-tested base.

## Network Doctor 7.71

### Breach alerts now show exactly when the breach happened

Alerts and the phone notification now include the breach time (e.g. "RAHUL: find.exe calling out at 10 Dec 12:39",
and the phone title reads "Breach at 12:39"), so you always know WHEN it happened - not just when the notification
reached your phone, which can lag a little. The breach notification is also matched by the exact finding type now,
so none of the detection kinds (rogue, fileless, bad-parent, beacon) can slip through without buzzing you.

## Network Doctor 7.70

### A breach now alerts your phone at once, and can quarantine the PC by itself

Two changes so a breach is caught and contained in time, not half an hour later:
- Immediate phone alert: the moment a PC reports a possible breach, your phone gets an urgent notification (sound +
  vibrate) - even when the app and phone are closed. The app now also checks the PCs every ~2 minutes instead of
  every 30, so a breach is noticed within a couple of minutes.
- One-switch auto-quarantine: a new "Auto-quarantine breaches" button arms every PC at once (and any PC that joins
  later). When on, a PC cuts its OWN internet automatically the moment it confirms a real breach - a hidden program
  scoring high AND calling out, never a single weak signal - stopping it in seconds even at night. The office LAN is
  kept so you can still reach the PC to clean it, and you get a phone alert with a one-tap Undo. It stays OFF by
  default, because an automatic network cut is a deliberate choice; turn it on when you want the extra protection.

## Network Doctor 7.69

### The fixer brain now understands security threats and knows the response to each

The app's learning brain previously knew network problems (IP conflicts, DHCP, cameras...). It now also understands
the security threats the agent detects - rogue/adware programs, fileless/script attacks, suspicious program
launches, phone-home beacons, new auto-start persistence, containment and failing disks - and knows the right
response for each: clean, quarantine, rescue data, remove the auto-start, and so on. As before, it learns from what
actually works and flags anything that keeps coming back, so its advice sharpens over time. Breach responses stay
reviewed (one click, never automatic), so a false alarm can never cut the office on its own.

Note on mobile: making the phone work fully when the office PC is off or breached needs a cloud relay (the phone
can't read office data with no path to it). You chose to keep that for later; the phone continues to work through
the office PC's remote access for now.

## Network Doctor 7.68

### Much stronger breach detection - catches the tricks that bypass a normal virus scan (agent 2.7.0)

The agent now watches for the ways real attacks slip past an exe-only scanner, not just hidden .exe files:
- Fileless / script attacks: a trusted Windows tool (PowerShell, mshta, rundll32, wscript, certutil...) being used
  to run hidden or downloaded code - the single most common bypass.
- Suspicious program launches: a document or web page starting a command shell (the classic macro attack), or a
  Windows system name started by the wrong program (a sign of something hiding inside it).
- Phone-home rhythm: a PC that keeps calling the same outside address on a steady beat - how remote-controlled
  malware behaves - and a heads-up on the first-ever connection to a new address.
- New auto-start watch: alerts when something new adds itself to services, scheduled tasks or WMI startup since
  the last scan - how malware survives a reboot.

These show up as issues on the PC with a Security-clean button, and in the Security section of the PC window. They
alert so you can decide; the automatic removal still only touches clear unsigned adware that isn't calling out, so
nothing legitimate is killed by surprise. No tool catches everything, but far less can now slip through unnoticed.

## Network Doctor 7.67

### Weekly backup now runs in the daytime, gently - because PCs are off at night

The automatic weekly backup now runs during work hours (PCs are switched off at night, so a night backup never
happened), and it is careful not to slow anyone down: it only starts when the PC isn't busy at that moment, runs at
background CPU and disk priority so it's invisible, and yields instantly if the user gets busy - picking up where it
left off on the next try. It still only runs once a week per PC. "Back up all PCs now" is unchanged for when you
want it immediately.

## Network Doctor 7.66

### Every PC now backs up automatically every week (agent 2.6.6)

So nothing is lost if an SSD dies suddenly or a breach hits, every PC now backs its files up to the IT PC once a
week, at night while nobody is working - not only when a disk is already failing. It copies each user's Desktop,
Documents, Pictures, Downloads, Videos, Music and Outlook mail, plus other drives (D:, E:...). The first backup
copies everything; after that only changed files copy, so it's light on the network.

It's ransomware-safe: besides the live copy it keeps the last 3 weekly zip snapshots, so if a breach encrypts or
corrupts files this week, last week's clean copy is still there. Backups live in the shared folder under
backup\<PC name>. A "Back up all PCs now" button starts it immediately for every PC, and "Restore files" brings any
PC's files back - from a weekly backup or a disk-failure rescue - to a new PC, a USB disk, anywhere.

## Network Doctor 7.65

### Data rescue now copies more, zips it, and has a Restore button (agent 2.6.5)

When a disk reports trouble, the rescue (to the IT PC's shared folder, under rescue\<PC name>) now copies far more:
every user's Desktop, Documents, Pictures, Downloads, Videos and Music, their Outlook mail (.pst/.ost), AND the
data on other drives (D:, E:...) where Tally/accounts files often live - not just the three folders it used to.
Files are copied off first (fast, and the dying disk is only ever read, never written), then packed into one .zip
on the IT PC so the whole rescue is a single smaller file. The plain folders stay too, so nothing depends on the
zip.

New "Restore rescued files" button on the All computers view: pick the rescued PC, choose where to put the files
(a new PC's user folder, a USB disk, anywhere), and it copies them back. So after you swap a hard disk, you restore
in a couple of clicks instead of hunting through the share.

## Network Doctor 7.64

### Clean removes a rogue from everywhere - and can be undone

When the deep scan removes a rogue it now takes out every trace, not just the file: its registry autostart values
(Run, RunOnce, Winlogon), its Startup-folder shortcuts, its scheduled tasks, and any Windows service that runs it.

And nothing is hard-deleted - it is quarantined. Before removing anything, the agent backs it all up (the folder,
a .reg export of each registry value, the startup shortcuts, the task XML and the service config) into a
quarantine vault on that PC, with a manifest. So there is a new "Undo last clean on this PC" button in the
Security section: if a clean ever stops something a user needs, one click puts the files and all the registry and
startup entries back exactly as they were. The removal still only auto-runs on a safe rogue (unsigned, random
folder, not calling the internet); a live outside-calling file still waits for you.

## Network Doctor 7.63

### Deep scan finds hidden rogue files, cleans them on every PC, and stops them coming back (agent 2.6.3)

Full scan now does a deep on-disk hunt for adware/rogue files even when they are not running at that moment - the
kind that runs in a burst and exits, or deletes its own file (like the BoltDownloader find.exe). It walks the
folders malware hides in (ProgramData, AppData, Temp, Public, PerfLogs), finds unsigned files in random-named
folders that use a Windows program's name, lists each on the PC health page, and:
- removes the safe ones automatically (unsigned, in a random folder, NOT calling the internet) AND clears their
  auto-start - Run keys, Startup shortcuts and scheduled tasks - so they do not come back;
- leaves a file that is actively calling the internet as a possible breach for you to quarantine (never auto-kills
  a live outside connection, so the office is never cut on a false alarm).

The "Deep scan + clean ALL PCs" button on the All computers view runs this across every online PC at once and
lists every finding together. Signed programs and anything in Windows or Program Files are never touched.

## Network Doctor 7.62

### PC window: full screen, disk/SSD actions, a button on every issue, and real breach evidence

More fixes to the double-click PC window:
- Full screen: the window opens large and has a "Full screen (F11)" button (Esc to restore), so nothing is cut off.
- Disk/SSD errors now have real actions: "Repair disk at next restart" and "Rescue data off it now" (a failing
  disk can't be fixed in software, but its files can be saved and the disk checked). Memory errors get "Test
  memory at next restart".
- Every issue now has a button - anything without a specific fix at least gets "Fix everything on this PC", so no
  issue is a dead end.
- "See what it's calling" shows the PC's outbound connections (which program is calling which outside address) -
  the breach evidence - read from the connection records the agent sends every ~60 seconds, so it works
  immediately instead of saying "no usage data yet" while waiting for the 30-minute history.

## Network Doctor 7.61

### PC window: a Fix button on every issue (breaches included), a Security section, and no more flicker

Three fixes to the double-click PC window:
- Every issue now has its own "Fix this now" button - including breaches and rogue programs, which previously
  showed no button because the finding wasn't carrying what it needed. Each button runs the right fix for that
  issue.
- A new Security section shows any breach on the PC and gives one-click actions: check the breach (connections and
  history), clean security threats now, quarantine the PC (cut its internet at the router), and arm auto-protect
  so it blocks a confirmed breach by itself. If the PC is already contained, the Undo / Limited / Turn-off buttons
  are there instead.
- The window no longer flickers: it now refreshes only when the PC's data actually changes, instead of rebuilding
  every few seconds, so it stays still and keeps your scroll position.

## Network Doctor 7.60

### Double-click a PC for a full window with every detail, issue and fix

In the All computers list, double-click any PC to open a dedicated window for just that PC. It shows the full
details (model, CPU, total and used RAM, total and free disk, Windows, serial, system type, uptime, live CPU
load), then every issue on that PC - each with a clear "Fix this now" button that runs exactly the right fix for
that issue - plus "Fix EVERYTHING on this PC", Quick/Full scan, and History & usage. The window refreshes itself
every few seconds, so you can watch a fix take effect. Everything for one PC, in one place, all clickable.

## Network Doctor 7.59

### One "Computers" menu for everything about each PC

The three computer sub-menus (Live PCs, PCs & laptops, PC health) are merged into a single "All computers" view.
Pick any PC from the list and the detail pane shows everything at once: its full details (model, CPU, total and
used RAM, total and free disk, Windows version, serial, uptime), its live status, and every issue on that PC with
the exact fix for each one - plus the fix buttons (Free CPU/RAM, disk, slow/hang, security, blue-screen,
Fix everything) and its history & usage. No more switching between three tabs to understand one PC.

## Network Doctor 7.58

### Live PCs no longer shows a reporting PC as STALE

A PC that was clearly reporting could still show "STALE" because the app judged freshness only from the details
file (pc-*.json), which the agent rewrites just every ~30 minutes. It now judges freshness from the newest of all
the PC's files (connections, health and usage arrive every ~60 seconds), so a PC that is actually reporting shows
"live" instead of STALE. (The merged single Computers view with full specs and per-issue fixes is coming next.)

## Network Doctor 7.57

### "Update all agents" now updates every PC immediately

Clicking "Update all agents" now actually updates every online PC straight away, instead of skipping some and
asking you to wait. PCs that can't take the admin-share push on a workgroup (the usual "request not supported")
are now told to update over the LAN channel they already use, and they apply it within about a minute - no waiting
for the background timer, no visiting the PC. Very old agents that can't update themselves are still pushed over
the admin share as before. The message now tells you plainly how many were told to update now and how many were
pushed, and if a PC genuinely can't be updated it's reported as a real error, not hidden.

## Network Doctor 7.56

### "Update all agents" no longer scares you about PCs that are already fine

Pressing "Fix everything + update agents" tried to push the agent to every PC over the Windows admin share - even
PCs already running a current, self-updating agent. On a workgroup network that share is normally closed, so those
PCs came back as "could not update / request not supported", and the message wrongly blamed "old agent 2.3.0" even
though they were already up to date. It now only pushes to PCs that genuinely cannot update themselves (very old
agents); every PC on a self-updating agent is left alone because it moves to the latest on its own within a couple
of minutes. The result message now says plainly how many self-update themselves vs how many old PCs were pushed,
instead of counting healthy PCs as failures.

## Network Doctor 7.55

### Now tells you WHY a PC is slow - and whether it's the same as a security problem (agent 2.6.1)

Before, a slow-but-otherwise-healthy PC showed nothing on the PC health tab, and "Fix my PC" only flushed DNS and
restarted the desktop - so you couldn't see the cause. The agent now diagnoses the real reason a PC is slow and
reports it: the program using the most CPU right now, memory almost full, the disk overloaded, or too many startup
programs. "Fix my PC" runs this check too, so after you press it the reason is listed instead of nothing.

Crucially, when the program eating the CPU is a rogue/adware one (unsigned, in a random ProgramData/AppData/Temp
folder - the same shape we flag as a breach), the slowness is marked CRITICAL and labelled "SAME as the security
problem on this PC", so you immediately know the slowness and the breach are one and the same and the fix is to
remove it - not a normal slowdown. A normal busy program (Tally, Excel, Chrome) is labelled as not the security
issue, so the two are never confused.

## Network Doctor 7.54

### Direct remote access now works on routers without a "WAN" list

"Turn on direct remote access" failed on some routers with "input does not match any value of interface-list"
because it assumed a WAN interface-list that your router didn't have. It now finds your actual internet interface
(PPPoE or the default-route interface) and scopes the port-forward to it, and if that can't be matched it safely
retries forwarding just the one app port with no interface constraint. One click sets it up as before.

## Network Doctor 7.53

### Remote access without Tailscale - nothing to install on the phone

A new one-click option on "This PC & Wi-Fi": "Remote access without Tailscale". It forwards a single port on your
router straight to this PC, so the phone reaches the office from anywhere - no Tailscale, no VPN, and nothing to
install or switch on. The phone picks up the public address by itself the next time it connects on office Wi-Fi,
then works from outside too. It stays safe because the app always requires your phone's saved key, so the open
port cannot be used without it, and the router admin, WinBox and API stay closed. Needs the router login saved in
Setup and a fixed public IP. One button turns it off and removes the port-forward.

## Network Doctor 7.52

### Everything the PC app shows is now on the phone (phone app 1.58)

The phone app now mirrors the full PC view. Live PCs on the phone shows each PC's complete specs and usage - total
RAM with how much is used, total disk with used/free, CPU model, Windows version, model and serial - not just the
free percentages, exactly like the PC app's detail pane. The security brain's status (how many threat patterns it
has learned across the office) appears on the Overview, and the PC-health list on the phone uses the same
crash-proof reader as the PC app so it never goes blank. All the existing phone tabs (Alerts, Auto-fixes,
Problems & root cause, PC health, Live PCs, Usage, Pro security, router tools) continue to work the same.

## Network Doctor 7.51

### Smarter security brain: learns what's normal, scans files for viruses, gets better across all PCs (agent 2.6.0)

The agent now has a self-learning security brain so you only deal with real breaches and criticals:

- Learns what is normal on each PC (programs, signers, outside destinations) over a short warm-up, then anything
  never-seen-before running from an odd place counts as more suspicious.
- Scans program and script files for virus/breach signs - hidden/obfuscated code, downloading code from the
  internet, making itself auto-start, ransomware behaviour. Privacy: it inspects only program/script/macro files
  and reports a verdict + hash, never the contents of anyone's documents, and nothing is sent or stored as text.
- Gets better across the whole office: every time one PC confirms and auto-cleans a real threat, that signature
  is shared through the IT PC's central brain, so every other PC recognises it the moment it appears. Threats you
  mark as false alarms are remembered too, so they are never flagged again.
- Still safe: auto-removal remains limited to unsigned adware that is NOT calling the internet. Anything with a
  live outside connection is treated as a possible breach and waits for your decision - never auto-killed.

## Network Doctor 7.50

### Nuisance adware is now cleaned automatically, and no more false Windows/Office alerts (agent 2.5.4)

The Fixer now auto-removes clear adware by itself so you only have to look at real breaches and critical security
events. When the agent finds an unsigned "rogue" program running from a random-named folder under
ProgramData/AppData/Temp (the classic adware shape, like the BoltDownloader find.exe) AND it is NOT calling out to
the internet, the agent stops it and deletes its folder on its own, then logs "Adware cleaned automatically". It
never auto-removes anything signed, anything in Windows or Program Files, or anything with a live outside
connection - a program that IS calling out is treated as a possible breach and still waits for your decision
(quarantine / arm), exactly as before. So routine adware clears itself; only breaches and criticals need you.

### No more false "rogue program" alerts for Windows and Office

The agent was flagging genuine Microsoft components as CRITICAL rogues on many PCs: DismHost.exe (Windows Update's
own helper, which runs from Windows\TEMP and deletes its folder while running - the exact shape malware has) and
OfficeClickToRun.exe (Office's updater reaching Microsoft servers). These flooded the PC health list and hid the
one real threat. Now any file validly signed by Microsoft is trusted wherever it runs, and the DismHost case is
skipped by name+location, so those false alerts stop. Unsigned adware (like the BoltDownloader find.exe on
RAHUL-ACCOUNTS) is still detected exactly as before.

Why the agent doesn't auto-kill these: by design, auto-protect is OFF unless you ARM a PC. The agent reports a
breach and waits for you to decide (quarantine / limited / arm), so a false positive can never take a PC or the
office offline on its own. Removing the false positives above makes the real detections easy to see and act on.

## Network Doctor 7.49

### PC health tab never goes blank, and matches Live PCs

The PC health tab could show "could not read the agents' reports: too many values to unpack" and a blank table
if a single agent record was in an unexpected shape - which also made it look like there were "no problems" while
Live PCs correctly showed Criticals (the two then disagreed). The tab now never blanks: if anything can't be
summarised, it falls back to listing the raw problems, so the same Critical/Warning items you see in Live PCs
always show here too. One bad record can no longer hide every PC's health.

Note: after installing an update, fully close and reopen Network Doctor once so the new code loads - until then
the running app keeps using the old version's logic even though the title shows the new number.

## Network Doctor 7.48

### Live PCs state now matches the PC health tab

If the "PC health" tab shows no problem for a PC, Live PCs no longer shows that PC as Critical or Low. Both views
now read the same health data the same way (newest problem per type, ignoring stale ones older than 3 days), so a
PC that is healthy in one view is healthy in the other. Real breaches and containment still always surface in
Live PCs with their reason, as before.

## Network Doctor 7.47

### Full system info per PC (total RAM/disk + usage, not just free %) and always-on collection

Click a PC in Live PCs and you now see its full specs and usage: total RAM with how much is used (e.g. "62% used,
9.9 of 16 GB"), total disk with used/free GB, CPU model and load, Windows version, model and serial - not just
the free percentages. The agent now collects health and the apps/browser-history report on a regular schedule
regardless of whether the PC is busy or free (every ~30 min for usage, hourly for health), so the data keeps
coming in during work hours instead of only when a PC is idle.

Note: the "PC health" tab lists only PROBLEMS (low disk, bad driver, pending restart) - a healthy PC shows
nothing there, which is correct. The full specs are in Live PCs, per PC.

## Network Doctor 7.46

### Fixed: phone couldn't connect to the PC on the office Wi-Fi

The phone was falling back to "last-known data" even on the office network because Windows Firewall was blocking
the phone-link port (which could happen after the firewall was turned back on, e.g. by the security fix). The PC
app now re-opens the firewall for the phone (TCP 8787, local subnet only) every time the phone link starts, and
heals it if the rule was removed - so the phone connects live again.

## Network Doctor 7.45

### Fixed: a phone was raising a false "Office NVR not answering" alert

A roaming phone that grabbed an IP once used by your NVR was being watched as a critical device and raising
"Critical device not answering" alerts for an NVR that is actually fine. A real router, NVR, DVR or camera has a
fixed hardware address - it is never a randomized (phone) MAC - so the app no longer watches a randomized-MAC
device as a critical device, and these false alerts stop. Your real NVRs/DVRs (on their reserved IPs) are still
watched exactly as before.

## Network Doctor 7.44

### Fixed: PC health table went blank ("could not read the agents' reports")

One corrupt or half-written agent report file could make the whole PC-health view go empty - no RAM/disk/Windows
details, no fixes, no pending issues - with a "too many values to unpack" error. Now a single bad file is
skipped and every other PC's health, fixes and pending issues still show. The Live PCs list and usage reader
are hardened the same way.

## Network Doctor 7.43

### Full browser history + app usage per PC (for root-cause and productivity)

Each PC's agent (2.5.1) now reports what ran - top apps with CPU, RAM and how long they were running - and the
full browser history (every URL + time) from Chrome, Edge and Brave. Open a PC in Live PCs and press "History &
usage" to see three views: Apps (to find what's causing a hang or high CPU/RAM), Websites (top sites with a
work vs non-work split for productivity), and the full URL timeline. History is kept 30 days on the IT PC.

**It survives the user clearing their browser history.** The agent keeps an append-only record on the IT PC, so
anything already collected stays even if the user wipes their browser - clearing only loses the few minutes
since the last collection. (Employees have been informed of monitoring, as required.)

## Network Doctor 7.42

### No more pile-up of "Unknown" phone ghosts

Roaming phones kept filling the device list with dead "Unknown" rows. Modern phones make a NEW random MAC every
time they join Wi-Fi, so the same phone looked like a new unknown device on each reconnect. Now: a phone that
has been offline more than 4 hours drops off the list automatically (a labelled phone you named is kept), and an
offline device with an obvious phone name (POCO, vivo, realme, Redmi, Nothing Phone...) is grouped under Phones,
not Unknown. The list stays to the devices that are actually around.

## Network Doctor 7.41

### Phone alerts now only buzz you for the serious ones

Background push to the phone (via the free ntfy app) now notifies you only for the alerts that matter - a
security breach or a critical issue, and the internet or router going down - instead of every warning. This
keeps real alerts from getting lost in noise. (Warnings still appear in the app's Alerts list.) To receive them,
set it up once in the phone app: Menu > Background alerts (push) > Turn on > Subscribe in the ntfy app. Without
that one-time subscribe, the phone can't receive push - which is why notifications looked like they weren't
working.

## Network Doctor 7.40

### Phone VPN - reach the office from anywhere without the PC or Tailscale

New in Setup: **"Set up phone VPN"**. It configures a secure L2TP/IPsec VPN on the router so your phone connects
straight to the office over your fixed public internet IP - no Tailscale and no PC needed. It's done the
hacker-safe way: only the encrypted VPN is reachable from the internet (never the router's admin page or the raw
API), and connecting needs both a secret key and a VPN password. The app generates strong credentials and shows
you the connection details once to enter on your phone. After connecting, the phone can scan, fix and quarantine
over the router exactly as on office Wi-Fi - even with your PC switched off. "Turn off VPN" removes it cleanly.

## Network Doctor 7.39

### No more false "Router configuration changed" alerts for the app's own changes

The config-change watcher was flagging the router edits the app ITSELF made (the .70 reservation, DNS changes,
auto-fixes) as mystery changes, so the same "Router configuration changed" alert kept coming back. Now, right
after the app makes any router change of its own, it re-records the config as the new normal - so only changes
made OUTSIDE the app (by hand in WinBox, or by an intruder) raise the alert, which is the whole point of the
feature. Real outside changes are still caught.

## Network Doctor 7.38

### The app can never knock this PC off the internet again

A network change could leave the host PC with "No internet" if its DNS was pointed at itself while its own
name-service wasn't running. Two safeguards now prevent this: (1) whenever the app points office DNS at this PC,
it sets THIS PC's own adapter straight to 8.8.8.8 / 8.8.4.4 - the host never depends on its own service, while
all other PCs still get this PC first. (2) After any DNS/network change, the app checks within a few seconds
that this PC can still resolve names; if it can't, it automatically switches the adapter to 8.8.8.8 and logs it,
so the PC is never left offline.

## Network Doctor 7.37

### Keep my PC on .70 and clean up office DNS

New button in Setup: **"Pin my PC to .70 + fix DNS"**. The IT PC had drifted to a random address (.118) because
nothing on the router reserved it, and its DNS list had become a mess (dead .20 and .70 before 8.8.8.8), which
is what caused the lookup timeouts. One click now reserves 192.168.0.70 for this PC on the router by its network
card (so it always gets .70), and sets every PC's DNS to **this PC first, then 8.8.8.8** - so website names stay
accurate while the PC is on, and the whole office instantly falls back to 8.8.8.8 the moment it is off. No PC
ever waits on a dead DNS server again.

## Network Doctor 7.36

### Fixed: "DNS request timed out" / websites not resolving by name

When the app learned website names, it pointed every PC's DNS at this PC - but in one case it then forwarded
each lookup back to itself in a loop, so names stopped resolving (ping and tracert by IP still worked, but
nslookup and websites by name timed out with "Server 192.168.0.20"). Two fixes: the app now never uses its own
address as an upstream DNS (so no loop), and when the website filter is turned off it points the router's DNS
back at the router, so the whole network keeps resolving names instead of pointing at a stopped service.

## Network Doctor 7.35

### Use the phone app from anywhere - not just the office Wi-Fi

New in Setup: **"Turn on remote access"**. One click installs Tailscale (a free, encrypted private network) and
opens its sign-in - you sign in yourself, Network Doctor never sees your password. Install Tailscale on your
phone with the same account and the phone finds the office PC automatically, from anywhere. The PC gets a fixed
address that never changes, so you set it up once. Keep the office PC switched on.

Once connected remotely, everything works the same as on the office Wi-Fi - see network health, fix network
issues through the router, and fix individual PCs - because it all flows through your always-on PC.

### Last-known data when nothing is reachable

If the office PC is off or you have no connection, the phone now shows the **last data it saw** (clearly marked
"last-known data from X ago") instead of a blank error, so you can still read the office network state. A banner
tells you it is cached, with a "Try now" button to reconnect.

## Network Doctor 7.34

### One-tap fixes for any PC (from the app or your phone)

Every PC that runs the agent can now be fixed in one tap, on the PC or in the phone app. Pick a PC in Live PCs
and you get: **Free CPU/RAM** (closes the app hogging memory), **Free & check disk** (clears temp files, checks
SMART health), **Fix slow/hang** (flushes DNS, restarts a frozen desktop and stuck services), **Security**
(firewall + Defender on, Windows Update on, quick virus scan), and **Blue-screen repair** (reads the crash dump,
runs Windows' own SFC + DISM file repair). **Fix everything** runs them all in order. Every fix is safe and
reversible and touches nothing of the user's files. You can also run any fix on **all PCs at once** from the
"Fix everything + update agents" button.

### One Computers menu instead of three

The old separate **Inventory**, **Computers** and **Live PCs** menus overlapped. **Live PCs is now the first
page inside Computers**, alongside the PC list and PC health - so everything about your office PCs is in one
place. Inventory stays as the full hardware catalog of every device.

### No more freezing, and a Quick vs Full scan

The app and the PC agents were slowing down and hanging because the background scans ran too heavily and all at
once. Fixed: the agent now runs at the lowest CPU **and disk** priority so it never slows your work, the heavy
scans only run when a PC is idle, and after a fleet update each PC starts a few seconds apart instead of all
together. The app itself no longer freezes while refreshing the Live PCs list.

New: **Quick scan** (fast - event log, health and usage, a few seconds) and **Full scan** (deep - every file
and hidden process, a few minutes, at lowest priority). Run either from the PC (Live PCs tab) or the phone
(Scan this PC). The deep scan now runs **only when you ask for it** - it never runs on its own, which is what
was slowing the PCs.

### Recurring issues the app can't fix are now honest about it

Loops, broadcast/multicast storms and the router dropping can't be fixed in software on an unmanaged office
network - they need someone to unplug a cable or call the ISP. The app used to keep promising a "permanent fix"
for these and re-raising them dozens of times. Now it states each one **once**, clearly, with the single
physical action to take, and stops pretending it can end them itself. Real, fixable issues (IP clashes, stale
saved passwords, ARP spoofing) are unchanged and still acted on.

### Login alerts you can trust - based on evidence, not just counts
Password-guessing alerts now judge WHY each login failed (from the Windows event detail), so every alert that
fires is a real attack and the noise is gone:
- A user mistyping their own password stays silent (bad password, their own account, at the keyboard).
- An attack fires even at a low count when there's hard evidence: someone trying a username that does not
  exist, an account getting locked out, or one source trying several different accounts (password spraying).
The alert now tells you the evidence ("trying usernames that do not exist", "N accounts tried from this
source"), so you can trust why it fired. Remote (Remote Desktop / internet) brute-force still alerts, and the
app still ignores its own deploy attempts. Agent 2.3.13.

## Network Doctor 7.31

### No more false "password guessing" alerts from your own staff
A user mistyping their own lock-screen password a couple of times a day was being added up over days and
flagged as a brute-force attack ("someone is guessing a PC's password... at this PC's keyboard"). Now a
keyboard (console) login alert only fires on a real burst - many wrong tries in one sitting, which is what an
actual walk-up guesser does - not a slow trickle of one or two from the genuine user. Remote (Remote Desktop /
network) brute-force detection is unchanged, and the app already ignores its own deploy attempts.

## Network Doctor 7.30

### Disk Rescue is now only on the IT PC
The "Disk Rescue" shortcut was appearing on every PC's desktop. A disk-repair tool in ordinary users' hands
can corrupt a drive, so it now installs ONLY on the Network Doctor (IT) PC, and the agent removes it from
every other PC automatically on its next self-heal. "Fix my PC" (the safe self-service button) stays on all
PCs as before. Agent 2.3.12.

## Network Doctor 7.29

### Accurate site/usage names - the app sets the router DNS itself
If you've given Network Doctor the router login and "Always learn website names" is on, the app now points the
router's DHCP DNS server at itself automatically - so every PC asks it for DNS and the real site names (not
guesses from raw IPs) show up for the whole network. No more editing DNS by hand. It's safe and idempotent:
it only sets the DHCP DNS field, keeps any existing DNS as a fallback, and skips networks already pointing at
the app. If the router refuses, it logs the one manual step instead.

## Network Doctor 7.28

### Live PCs refreshes itself
The Live PCs list only updated when you clicked Refresh, so PCs that had already updated still looked stuck on
the old version. It now refreshes on its own every 30 seconds while the tab is open, so new agent versions and
"last report" times appear as they happen.

## Network Doctor 7.27

### "Fix everything" now tells you the truth
On PCs still running the old 2.3.0 agent, the Fix button could do nothing - that agent can't receive the fix
or update itself, and the admin-share push fails on standalone PCs. The button now says exactly that: how many
PCs will be fixed now, how many are on the old agent and need the one-time installer (UPDATE-Network-Doctor.cmd)
run once, instead of silently doing nothing.

## Network Doctor 7.26

### The app no longer flags its own deploy attempts as an attack
A recurring "someone is guessing a PC's password" alert was firing for failed Administrator logins coming
FROM the Network Doctor PC itself - those were the app's own hourly agent-install attempts over the Windows
admin share, which fail on standalone PCs. The app was reporting itself as an attacker. Now: failed
Administrator logins from the app's own PC are recognised as its own deploy traffic and never alerted, AND
auto-deploy remembers PCs whose admin share can't be reached and stops retrying them hourly - so the failed
logins (and the false alarms) stop at the source. Those PCs just need the one-time installer once.

## Network Doctor 7.25

### Agent updates now reach every PC by themselves (no visiting, ever)
The installed agents already pull updates from the IT PC's shared folder on their own - the folder just has to
exist and stay current. The app now writes new agent versions to the LOCAL folder behind that share (instead
of its own network path, which Windows makes unreliable), so once the share is set up every PC self-updates
within ~2 minutes with zero action on any PC. Agent 2.3.11.

## Network Doctor 7.24

### Standalone PCs can install the agent themselves over the LAN (no domain / no share)
For PCs that are just on the same network - no domain, no workgroup - the Windows admin-share push fails
("request not supported"), so those PCs could never be updated from the app. Now a fresh PC can pull the
agent setup straight from the app over the LAN and install itself with one double-click - no shared folder,
no admin login, no domain. Use the "Install-NetworkDoctor-on-this-PC.cmd" helper, or run the one-liner the
app shows. After that, the PC self-updates automatically forever.

## Network Doctor 7.23

### Fixed the whole blank-shared-folder cluster (not just the popup)
- Removed three hidden fallbacks that wrote the dead \RAKESH-IT\LeakLog share into agents when no folder was
  set - that share never worked, so it just made agents retry forever.
- Recorders and agent-removal no longer demand "set the shared folder first"; they use the normal reports
  folder and the LAN channel.
- Agent removal now travels over the LAN (works with no shared folder at all). Agent 2.3.11.

## Network Doctor 7.22

### Removed the obsolete "No shared folder is set" nag
Deploying the agent no longer pops up "No shared folder is set (endpoint_dir)... Continue anyway?". A blank
shared folder is the normal, correct setup now - reports go to Downloads\NetworkDoctor and agents report over
the LAN - so that warning was about a non-problem and only slowed you down every time. Gone.

## Network Doctor 7.21

### Safer by default + a self-test that catches bugs before you do
- **Auto-protect is now OFF by default.** Agents only *report* a breach and notify you; they never block or
  quarantine a PC on their own until you explicitly **arm** auto-protect for it. This removes the biggest risk
  - the tool taking the office offline unattended - while you can still turn full auto-protect on when you want
  it. Even unarmed, a real breach still raises a clear alert.
- **Stronger self-test before every release.** The build now feeds known agent reports and checks the actual
  results - real CPU/RAM/disk numbers, Live PCs finding the PC, password-guessing alerts opening the right
  fix, cleared alerts staying cleared. If any of these break, the build fails and never ships. This is what
  was missing when earlier bugs reached you.
- A one-page **HANDOVER** guide (run / recover / safely stop) now ships with the app so it isn't dependent on
  one person. Agent 2.3.10.

## Network Doctor 7.20

### One "Fix everything + update agents" button in Live PCs
Live PCs now has a single **Fix everything + update agents** button. One click: every PC runs its safe
self-fixes (turns System Protection back on and makes a restore point, re-enables Windows Update, repairs the
agent) AND the latest agent is pushed to every PC - which also clears the old agent's false-alarm warnings
(the "suspicious explorer.exe" and "restore points off" nags). The fixes travel over the same LAN channel the
agents already use to report, so they reach even PCs the Windows admin share can't. ("Update agents only"
remains as a separate button.) Agent 2.3.9.

## Network Doctor 7.19

### Cleared password-guessing alerts stay cleared
A failed-login alert kept coming back with the same attempt count even after you cleared it, because the app
re-read the same login record (kept for ~24h) on every scan and raised it again. Now, when you clear or mark
a failed-login alert fixed, the app remembers the count you cleared and only raises it again if a NEW attempt
pushes the count higher. No new attempts = no repeat alert.

## Network Doctor 7.18

### "Update all agents" now tells you the result (and why some fail)
Pressing "Update all agents now" could finish with no popup at all - a result-screen error was swallowing the
whole message. Fixed: you now always get a clear result ("Agent updated on X of Y"), and when PCs fail it
groups them by reason (admin share blocked, PC offline, needs File & Printer Sharing, etc.) so you can see
exactly what to enable. When most PCs run the old 2.3.0 agent that cannot update itself and the admin-share
push is refused, the result now points you to the one-file setup as the sure fix. Also hardened the app so a
single background result can never stop the screen from updating.

## Network Doctor 7.17

### Password-guessing alerts now say HOW, WHO and WHICH APP
Failed-login alerts (Event 4625) now spell out whether the attempt is **physically at the PC's keyboard**,
**remote over Remote Desktop**, or **from another device on your LAN** - each with the matching fix (a physical
attempt no longer tells you to "close Remote Desktop"). For a remote attempt the alert also shows the **source
IP and port**, **who the IP resolves to** (a confirmed known server like Tally is named, otherwise "unknown
host on the internet"), and **which program on the PC handled it** - so you can confirm whether it is a real
breach or just one of your own apps or a known server. (Agent 2.3.8.)

## Network Doctor 7.16

### Troubleshoot now opens the right fix for password-guessing alerts
A "failed logins / password guessing" alert (Windows Event 4625) used to open a *different* issue when you
pressed Troubleshoot - a port-forward / UPnP exposure fix that was not even in the alert list. The reason: the
alert text says "from the internet", which the app was reading as a port-exposure problem. Now these alerts
open their own fix - stop Remote Desktop being reachable from the internet and lock/change that account's
password - with an optional one-press "block this PC from outside" on the router. Genuine port-forward
exposure alerts are unchanged.

## Network Doctor 7.15

### Phone app gets the same Live PCs view + "Update all agents"
The phone app now has a **Live PCs** screen (Office PC → Devices → Live PCs) that mirrors the desktop: every
reporting PC with its real CPU / RAM free / disk free, a **Live / Xm ago / STALE** status so you can trust the
data is current, an **(old)** flag on agents that can't self-update, the quarantine Undo / Limited / Turn-off
buttons, and an **"Update all agents now"** button that pushes the latest agent to every PC at once - all from
your phone, no PC needed. (The button needs one admin login saved on the PC.)

## Network Doctor 7.14

### "Update all agents now" - one button, every PC
The Live PCs menu has a new **Update all agents now** button. One click pushes the latest agent to every
online PC over the saved admin login - no visiting any PC - so the old 2.2.0 / 2.3.0 agents that could not
update themselves jump onto the self-updating build in a single pass. After this, every PC self-updates by
itself (~2 minutes) whenever you publish a new version. Needs one admin login saved under Setup.

## Network Doctor 7.13

### Live PCs: real CPU/RAM/disk, trustworthy "Live" status, and old agents fixed by the app
- **CPU / RAM free / Disk free now show real numbers** - they were blank because the view read the wrong
  keys from the agent report. No agent update needed; existing agents' data fills in immediately.
- **No more "everything is Warning".** Routine Windows housekeeping (a pending restart, Windows Update
  switched off, no restore point yet) no longer paints a PC amber. The agent now *fixes* what it safely can
  by itself - it re-enables Windows Update and turns System Protection back on automatically - and a PC only
  shows Warning/Critical for something that truly needs a person (a breach/containment, a failing disk,
  memory errors).
- **New "Live" column** - "live", "Xm ago", or "STALE" - so you can trust the data is current and not stale.
- **Old agents update themselves now.** PCs still on an agent older than the self-updating line (2.3.2) are
  marked "(old)" and the app re-pushes to them once over the admin share - no visiting each PC again. From
  then on every PC self-updates in ~2 minutes with no manual install. (Needs auto-deploy turned on + a saved
  admin login.)
- Agent bumped to 2.3.7; self-update now also pulls the incident-check script.

## Network Doctor 7.12

### Live PCs menu now shows your reporting PCs
The Live PCs menu was reading the wrong folder and showed "0 PCs" even though 20+ agents were reporting.
It now reads the real reports folder (Downloads\NetworkDoctor), so every reporting PC and any contained
PC shows up with its latest IP, usage and status.

## Network Doctor 7.11

### Build reliability
A flaky test-server shutdown on the build machine (not a bug in the app) had been failing the release
build. Hardened so a build no longer fails over it. Everything from 7.8 and 7.9 is included.

## Network Doctor 7.9

### Device groups fixed - recorders and cameras no longer mixed
Every device list and count now groups by what a device actually is: DVR/NVR recorders in one group,
CCTV cameras in another, switches & access points in their own, and so on - the same grouping everywhere,
instead of cameras and recorders sharing one bucket.

## Network Doctor 7.8

### New "Live PCs" menu - every system's live data in one place
A dedicated menu showing one row per PC that runs the agent: its IP, agent version, CPU / RAM / disk,
when it last reported, and its state - colour-coded, worst first. Click a PC to see its recent findings,
and if it is auto-contained the Undo / Limited / Turn-off buttons are right there. Works offline too,
since it reads what the agents already sent.

## Network Doctor 7.7

### Auto-protect is on by default, and tells you with buttons to choose
Auto-containment now protects every PC without being switched on. When a PC is quarantined you get a phone
notification with three choices you can tap: Undo (full internet back), Limited (the PC goes back online
and only the one bad address stays blocked), or Turn off auto-protect for that PC. You decide; the PC acts
within a minute.

## Network Doctor 7.6

### Auto-containment: a breached PC can cut itself off
If a PC shows the exact shape of the RAHUL-ACCOUNTS infection - a program scoring high AND calling out to
an unknown outside address - the agent can now block that PC's internet by itself within a minute, keeping
the office LAN so you can still reach it, and push the alert to your phone with an Undo. It is OFF by
default and needs two signals together, so a healthy PC is never isolated; nothing is deleted, and IT
restores the PC from Network Doctor. Turn it on per PC (or for all) in the app.

## Network Doctor 7.5

### No more false "ARP spoofing" alarm from your own switch
A managed switch (like the TP-Link ES216G) answers ARP for the router IP - that is normal - but it was
being flagged as "ARP spoofing / a hacking tool" on every scan. Devices the app knows are network
equipment are now trusted, so only a genuine impostor raises that alert.

## Network Doctor 7.4

### Phone notifications now actually reach your phone
Background push had never worked: the ntfy topic it needs was only created when the phone sent a
setup action that never fired, so every push silently did nothing and alerts showed only when you
opened the app. The PC now creates the topic automatically, and serious alerts (a rogue process, a
wrong-password login on the router, a camera that stopped answering) push to the phone too - not only
router approvals.


### Agent updates no longer need the Windows share
The shared folder has never worked on this network - even the IT PC could not reach its own
`\\RAKESH-IT\LeakLog`. That was the real reason no PC had ever self-updated: every agent sat on the
version it was installed with. Updates now travel over the same LAN port the reports already use, so
a PC updates itself with no share, no visit and nothing to copy.

### One folder for every report
Reports land in `Downloads\NetworkDoctor` instead of a hidden AppData folder, and anything already
sitting in the old folders is moved in once at startup. One place to look, one set of files to send.

### One growing file per PC
Each PC now keeps `NetworkDoctor-<PC>.txt` itself - the full read-only inspection, appended every time,
so old and new scans live together in one file. It runs on every "Fix my PC" click and once a day when
the PC is idle, and uploads itself.

### "Fix my PC" button repairs itself
PCs set up by the older one-file setup never got the Desktop button, and a self-update does not re-run
setup. The agent now restores the button, the Fix task and the permission an ordinary user needs to
start it - checked, not rewritten, so a healthy PC pays nothing.

### Two false alarms fixed
* The genuine Windows Explorer was raised as a warning on every PC, every hour: the rule only accepted
  System32, but Explorer lives in `C:\Windows`.
* Addresses IT has confirmed (the hosted Tally server on 103.155.204.191) no longer count towards a
  rogue score. It excuses the address, not the program - a planted binary talking to it still scores.

### Live progress in the one-file setup
The setup window shows `[1/7] ... [7/7]` as it works instead of a list that looks frozen.
