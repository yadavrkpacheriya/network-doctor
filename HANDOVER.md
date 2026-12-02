# Network Doctor — Run / Recover / Stop (Handover)

A one-page guide so anyone can run, recover, or safely stop Network Doctor without the original author.
Company: Sun Home Appliances Pvt. Ltd. (Ghiloth). Repo: github.com/yadavrkpacheriya/network-doctor

## What it is
A Windows desktop app that watches the office network and PCs. One PC runs the **app** (the server + screen).
Each office PC runs a small **agent** that reports its health to the app. There is also a **phone app** that
reads the same data.

## Where things are
- **The app**: runs on the IT PC (RAKESH-IT, 192.168.0.70). It is the server; if it is off, nothing updates.
- **Agent on each PC**: installed at `C:\ProgramData\NetworkDoctor\`. Runs as two Scheduled Tasks
  (a logon task + a fix task). It reports to the app over the LAN.
- **Reports/data**: `C:\Users\IT\Downloads\NetworkDoctor\` on the IT PC — one set of files per PC
  (`pc-*.json`, `health-*.csv`, `conn-*.csv`, etc.).
- **Report route**: each agent reads `C:\ProgramData\NetworkDoctor\report.txt` (line 1 = app address like
  `http://192.168.0.70:8787`, line 2 = a key). No report.txt = that PC will not appear in the app.

## How to run the app
1. On the IT PC, open **Network Doctor** (desktop shortcut).
2. It scans and shows devices. The **Live PCs** menu lists every PC whose agent is reporting.
3. New versions: the app checks for updates itself; click **Update** in the top bar when it offers one.

## How to add / fix an agent on a PC
1. In the app: **Setup → Deploy the PC agent → Make 1-file setup**. Save the file.
2. Run that file **once** on the target PC (double-click, or push it). It installs the agent and writes the
   correct `report.txt`. The PC appears in Live PCs within ~2 minutes.
3. For many PCs at once, use the Group Policy wrapper `Deploy-NetworkDoctor-AllPCs.cmd` (runs it once per PC).

## Safety — IMPORTANT
- **Auto-protect is OFF by default.** Agents only REPORT a breach; they do NOT block or quarantine unless you
  ARM them (Live PCs → a PC → Arm auto-protect). This is deliberate so the tool can never take the office
  offline on its own.
- When armed, a PC auto-blocks only its *outbound internet* on a confirmed breach (high score + outside
  beacon), keeping the LAN so you can still reach it. You can **Undo**, go **Limited** (block only the bad
  address), or **Turn off** from the app or phone.

## How to STOP / remove everything (kill switch)
- **Stop the app**: close the Network Doctor window on the IT PC. Monitoring and updates stop.
- **Disable auto-protect everywhere**: Live PCs → each PC → **Turn off auto-protect** (or just don't arm it).
- **Remove an agent from a PC**: run `schtasks /delete /tn "NetworkDoctor*" /f` as admin on that PC, then
  delete `C:\ProgramData\NetworkDoctor\`. The app's **Setup → Pro/Activate → allow uninstall** can mark a PC
  (or ALL) for the agent to remove itself cleanly on its next check.
- **The agent never deletes your files.** It only manages its own folder + firewall rules it created.

## If something looks wrong
- **A PC is missing from Live PCs**: check `C:\ProgramData\NetworkDoctor\report.txt` on that PC has the app's
  address + key. If blank/missing, re-run the 1-file setup on it.
- **"0 PCs" or blank numbers**: make sure the app is the latest version (top-bar Update), then restart it.
- **A false alarm** (e.g. a known app flagged): old agents (2.3.0) raised these; updating that PC's agent
  clears them.

## The one risk to plan for
Only the IT PC runs the server, and historically one person maintained the code. If that PC dies or that
person is unavailable: the app and its data live in the repo + the Downloads\NetworkDoctor folder. Keep a
backup of that folder, and keep this document with it.
