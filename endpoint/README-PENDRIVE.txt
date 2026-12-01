NETWORK DOCTOR - PEN DRIVE TOOLKIT
==================================
Copy this whole folder to a pen drive. Every tool asks for administrator by itself.

ORDER FOR A PC THAT LOOKS BREACHED
----------------------------------
 0. UNPLUG THE NETWORK CABLE FIRST. Leave the PC switched on.

 1. nd-incident-check.cmd      LOOKS ONLY - changes nothing.
                               Finds: programs running from ProgramData/AppData/Temp, a running program
                               whose file has been deleted, scheduled tasks, services, WMI subscriptions,
                               Run keys, Startup folders, live connections, anti-virus exclusions and
                               recently created programs.
                               Writes incident-<PC>-<date>.txt next to itself. SEND THAT FILE.

 2. nd-breach-fix.cmd /plan    Shows exactly what it WOULD do. Still changes nothing.

 3. nd-breach-fix.cmd          Asks you to type YES, then: blocks the addresses it talks to, stops it,
                               removes the tasks/services/run keys that restart it, and MOVES its files
                               to C:\ProgramData\NetworkDoctor\quarantine\<date>\.
                               Nothing is deleted. undo-<PC>-<date>.txt says how to put it all back.
                               It never touches C:\Windows or C:\Program Files.

 4. Change every password typed on that PC. Keep it off the network until a full scan is clean.

WHAT THESE TOOLS CANNOT DO
--------------------------
They cannot prove a PC is clean. Something that deleted its own file may have left more behind than any
script can find. For a PC holding accounts data the only certain answer is: copy the data off, rebuild
Windows from clean media. These tools make the PC safe to work on today and give you the evidence to
decide.

THE OTHER TOOLS HERE
--------------------
 install-agent.cmd       Install / upgrade the Network Doctor agent on a PC (also drops the Desktop
                         buttons). Run once per PC.
 update-agent-now.cmd    Update the agent on THIS PC right now, from the pen drive or the IT share,
                         and print the version so you can see it took.
 disk-rescue.cmd         A disk that died mid-format, shows as RAW, or has vanished: look (read-only),
                         image it, recover photos and documents from the image, and only then make it
                         usable again.
 fix-launch.cmd          The "Fix my PC" button's launcher (installed by install-agent.cmd).
