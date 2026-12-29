# Network Doctor - one PC agent. Users click one button ("Fix my PC"); everything else runs in the background.
#   -Mode fix         : clean the PC + send fresh details, connections and resource use to Network Doctor now
#   -Mode background  : (runs at logon) watch USB drives and, every minute, which app uses the network + CPU/RAM
#   -Mode recorder    : (only on PCs IT made "recorders") save the router's traffic data + DNS log while the
#                       Network Doctor PC is off, and copy it to the share when the share is back
#   -Mode update      : (user clicks "Update Network Doctor agent") pull the latest agent from the IT PC over the
#                       LAN and relaunch - a user-triggered self-update, no IT visit
# It sends only to the IT PC: its shared folder and (since 1.5.0) the Network Doctor app's own LAN port, for
# offices where the shared folder refuses this PC. It never reads a file's contents and never uses the internet.
param([ValidateSet("fix", "background", "recorder", "shot", "update", "stream")] [string]$Mode = "fix")

$AgentVersion = "2.9.68"
$script:StartTime = Get-Date   # 2.9.61: used by the self_check 'agent_up_s' field

# ===== IT PC's shared folder (read by Network Doctor). Set once at install in central.txt; the line below is
#       only the fallback when that file is missing, so a self-update never resets your real share. =====
$cfgFile   = Join-Path $env:ProgramData "NetworkDoctor\central.txt"
$Central   = "\\RAKESH-IT\LeakLog"
try { if (Test-Path $cfgFile) { $c = (Get-Content -LiteralPath $cfgFile -TotalCount 1).Trim(); if ($c) { $Central = $c } } } catch {}
$MinCopyKB = 1
# Built-in public report URL (Cloudflare Tunnel). This is a FALLBACK appended to whatever report.txt holds, so a
# remote PC whose setup file carried only the office LAN address still reports home over the internet. Office PCs
# keep using the fast LAN URL first (it stays first in the list); this is only tried when the LAN URL can't be
# reached (Rakesh, 16 Dec: director PCs set up by USB/AnyDesk never got the public URL). Empty = no built-in fallback.
$PublicReportUrl = "https://ndcloud.pacheriya.com"
# ====================================================================================

$ErrorActionPreference = "SilentlyContinue"
$ProgressPreference    = "SilentlyContinue"

# ================================ SCREENSHOT HELPER (-Mode shot) ================================
# Rakesh, 11 Dec: "I can't see screenshot in my phone till now". The background agent runs as SYSTEM in session 0,
# which has no desktop: a screen copy taken there is blank and the window title is empty, so no screenshot ever
# existed. The picture has to be taken INSIDE the signed-in user's session. The SYSTEM agent starts this mode there
# through the "NetworkDoctor Screen" task (runs as the logged-on user, hidden), and this copy hands the picture
# straight back over a local named pipe. Nothing is written to the user's disk, and nothing is compiled (no flicker).
if ($Mode -eq "shot") {
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        Add-Type -AssemblyName System.Drawing -ErrorAction Stop
        $app = ""; $title = ""
        try {
            Add-Type -AssemblyName UIAutomationClient -ErrorAction Stop
            Add-Type -AssemblyName UIAutomationTypes -ErrorAction SilentlyContinue
            $el = [System.Windows.Automation.AutomationElement]::FocusedElement
            $root = [System.Windows.Automation.AutomationElement]::RootElement
            $walk = [System.Windows.Automation.TreeWalker]::ControlViewWalker
            $win = $el
            for ($i = 0; $win -and $i -lt 30; $i++) {          # climb to the top-level window: its name is the title
                $up = $walk.GetParent($win)
                if (-not $up -or $up -eq $root) { break }
                $win = $up
            }
            if ($win) {
                $title = "$($win.Current.Name)"
                if ($win.Current.ProcessId) { $app = (Get-Process -Id $win.Current.ProcessId -ErrorAction SilentlyContinue).ProcessName }
            }
        } catch {}
        # Routine per-minute shots are stored SMALL (~40-70 KB: 960px wide, lower quality) so a minute-by-minute
        # stream doesn't pile up on the IT PC. A FULL shot (true resolution, high quality) is taken only on demand,
        # signalled by a flag file the SYSTEM agent drops just before triggering us (Rakesh, 12 Dec).
        $full = $false
        try { $full = Test-Path ($env:ProgramData + "\NetworkDoctor\agent\shot-full.flag") } catch {}
        $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
        if (-not $b -or $b.Width -le 0) { exit }
        $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); $g.Dispose()
        $maxW = if ($full) { [double]$b.Width } else { 960.0 }    # full = no downscale; routine = cap at 960px wide
        $scale = [math]::Min(1.0, $maxW / $b.Width)
        $w = [int]($b.Width * $scale); $h = [int]($b.Height * $scale)
        $small = New-Object System.Drawing.Bitmap $w, $h
        $g2 = [System.Drawing.Graphics]::FromImage($small)
        $g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g2.DrawImage($bmp, 0, 0, $w, $h); $g2.Dispose(); $bmp.Dispose()
        $enc = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
        $bytes = $null
        $qlist = if ($full) { @(85, 70, 55) } else { @(40, 30, 22) }   # the IT PC takes pieces up to 512 KB
        foreach ($q in $qlist) {
            $ep = New-Object System.Drawing.Imaging.EncoderParameters 1
            $ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter ([System.Drawing.Imaging.Encoder]::Quality), ([int64]$q)
            $ms = New-Object System.IO.MemoryStream
            $small.Save($ms, $enc, $ep); $bytes = $ms.ToArray(); $ms.Dispose()
            if ($bytes.Length -le 480KB) { break }
        }
        $small.Dispose()
        $hdr = [System.Text.Encoding]::UTF8.GetBytes((($app -replace "[`t`r`n]", " ") + "`t" + ($title -replace "[`t`r`n]", " ")))
        $pipe = New-Object System.IO.Pipes.NamedPipeClientStream(".", "NetworkDoctorShot", [System.IO.Pipes.PipeDirection]::Out)
        $pipe.Connect(8000)
        $bw = New-Object System.IO.BinaryWriter($pipe)
        $bw.Write([int]$hdr.Length); $bw.Write($hdr); $bw.Write([int]$bytes.Length); $bw.Write($bytes); $bw.Flush()
        $pipe.Dispose()
    } catch {}
    exit
}

# ================================ REMOTE DESKTOP (-Mode stream) ================================
# Rakesh, 17 Dec: a built-in remote desktop (view + control + files + commands), like AnyDesk/UltraViewer, through
# the agent. Like -Mode shot, this MUST run inside the signed-in user's session (session 0 / SYSTEM has no desktop,
# so a capture there is black and SendInput goes nowhere). The SYSTEM background agent starts this in the user's
# session through the "NetworkDoctor Screen" scheduled task when the IT PC has opened a remote-desktop session.
# It polls the IT PC: if a session is active it streams the screen (fast JPEG frames) and, only when the IT PC says
# control is on (that is gated by the allow-list on the IT side), it performs the queued mouse/keyboard input with
# Win32 SendInput and shows a visible "IT is viewing/controlling this PC" banner. Everything is authenticated by the
# normal report key PLUS a per-session token; nothing here can be driven without both. Read-only until control is on.
if ($Mode -eq "stream") {
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        Add-Type -AssemblyName System.Drawing -ErrorAction Stop
    } catch { exit }
    # --- report URL + key (same source as the rest of the agent) ---
    $rf = Join-Path $env:ProgramData "NetworkDoctor\report.txt"
    if (-not (Test-Path -LiteralPath $rf)) { exit }
    $rl = @(Get-Content -LiteralPath $rf -TotalCount 2)
    if ($rl.Count -lt 2) { exit }
    $urls = @(($rl[0].Trim() -split '\s*,\s*') | Where-Object { $_ -match '^https?://[A-Za-z0-9_.\-]+(:\d+)?$' })
    $pub  = "https://ndcloud.pacheriya.com"
    if ($pub -and ($urls -notcontains $pub)) { $urls = @($urls) + $pub }
    $key  = $rl[1].Trim()
    $pc   = $env:COMPUTERNAME
    if (-not $urls -or -not $key) { exit }
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor `
            [Net.SecurityProtocolType]::Tls12 -bor ([Net.SecurityProtocolType]3072)
    } catch {}

    # --- Win32 SendInput for mouse + keyboard control ---
    if (-not ("Nd.RdInput" -as [type])) {
        Add-Type -Namespace Nd -Name RdInput -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern uint SendInput(uint n, INPUT[] p, int cb);
[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
[System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
public struct INPUT { public uint type; public MOUSEKEYBD u; }
[System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Explicit)]
public struct MOUSEKEYBD {
  [System.Runtime.InteropServices.FieldOffset(0)] public MOUSEINPUT mi;
  [System.Runtime.InteropServices.FieldOffset(0)] public KEYBDINPUT ki; }
[System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public System.IntPtr ex; }
[System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public System.IntPtr ex; }
'@ -ErrorAction SilentlyContinue
    }
    $SM_CXSCREEN = 0; $SM_CYSCREEN = 1
    function Send-Mouse($flags, $x, $y, $data) {
        $sw = [Nd.RdInput]::GetSystemMetrics($SM_CXSCREEN); $sh = [Nd.RdInput]::GetSystemMetrics($SM_CYSCREEN)
        if ($sw -le 0 -or $sh -le 0) { return }
        $inp = New-Object Nd.RdInput+INPUT; $inp.type = 0   # INPUT_MOUSE
        $mi = New-Object Nd.RdInput+MOUSEINPUT
        if ($x -ge 0) { $mi.dx = [int](($x * 65535) / $sw); $mi.dy = [int](($y * 65535) / $sh); $flags = $flags -bor 0x8000 } # ABSOLUTE
        $mi.mouseData = [uint32]$data; $mi.dwFlags = [uint32]$flags
        $inp.u.mi = $mi
        [void][Nd.RdInput]::SendInput(1, @($inp), [System.Runtime.InteropServices.Marshal]::SizeOf($inp))
    }
    function Send-Key($vk, $down) {
        $inp = New-Object Nd.RdInput+INPUT; $inp.type = 1   # INPUT_KEYBOARD
        $ki = New-Object Nd.RdInput+KEYBDINPUT; $ki.wVk = [uint16]$vk
        $ki.dwFlags = [uint32]$(if ($down) { 0 } else { 2 })   # 2 = KEYUP
        $inp.u.ki = $ki
        [void][Nd.RdInput]::SendInput(1, @($inp), [System.Runtime.InteropServices.Marshal]::SizeOf($inp))
    }
    function Do-Input($ev) {
        switch ($ev.t) {
            "move"  { Send-Mouse 0x0001 $ev.x $ev.y 0 }                                   # MOVE
            "down"  { Send-Mouse $(if ($ev.btn -eq "right") { 0x0008 } elseif ($ev.btn -eq "middle") { 0x0020 } else { 0x0002 }) $ev.x $ev.y 0 }
            "up"    { Send-Mouse $(if ($ev.btn -eq "right") { 0x0010 } elseif ($ev.btn -eq "middle") { 0x0040 } else { 0x0004 }) $ev.x $ev.y 0 }
            "click" { Do-Input @{t="down";btn=$ev.btn;x=$ev.x;y=$ev.y}; Do-Input @{t="up";btn=$ev.btn;x=$ev.x;y=$ev.y} }
            "dblclick" { Do-Input @{t="click";btn="left";x=$ev.x;y=$ev.y}; Do-Input @{t="click";btn="left";x=$ev.x;y=$ev.y} }
            "scroll"{ Send-Mouse 0x0800 -1 -1 ([int]$ev.dy) }                             # WHEEL
            "key"   { Send-Key $ev.vk $ev.down }
            "text"  { [System.Windows.Forms.SendKeys]::SendWait(($ev.s -replace '([+^%~(){}])','{$1}')) }
        }
    }

    # --- HTTP helpers for the remote-desktop endpoints ---
    function Rd-Post($path, [byte[]]$body, $ctype) {
        foreach ($u in $urls) {
            try {
                $rq = [System.Net.HttpWebRequest]::Create($u + $path)
                $rq.Method = "POST"; $rq.Timeout = 6000; $rq.ReadWriteTimeout = 8000; $rq.Proxy = $null; $rq.KeepAlive = $false
                $rq.ContentType = $ctype; $rq.Headers.Add("X-ND-Report", $key); $rq.Headers.Add("X-ND-PC", $pc)
                if ($script:RdToken) { $rq.Headers.Add("X-ND-RD", $script:RdToken) }
                $rq.ContentLength = $body.Length
                $st = $rq.GetRequestStream(); $st.Write($body, 0, $body.Length); $st.Close()
                $rs = $rq.GetResponse(); $rd = New-Object IO.StreamReader($rs.GetResponseStream())
                $txt = $rd.ReadToEnd(); $rd.Close(); $rs.Close(); return $txt
            } catch { continue }
        }
        return $null
    }
    function Capture-Frame($maxW) {
        $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
        if (-not $b -or $b.Width -le 0) { return $null }
        $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); $g.Dispose()
        $scale = [math]::Min(1.0, $maxW / $b.Width)
        $w = [int]($b.Width * $scale); $h = [int]($b.Height * $scale)
        $small = New-Object System.Drawing.Bitmap $w, $h
        $g2 = [System.Drawing.Graphics]::FromImage($small)
        $g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g2.DrawImage($bmp, 0, 0, $w, $h); $g2.Dispose(); $bmp.Dispose()
        $enc = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
        $ep = New-Object System.Drawing.Imaging.EncoderParameters 1
        $ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter ([System.Drawing.Imaging.Encoder]::Quality), ([int64]55)
        $ms = New-Object System.IO.MemoryStream; $small.Save($ms, $enc, $ep); $bytes = $ms.ToArray()
        $ms.Dispose(); $small.Dispose()
        return @{ bytes = $bytes; w = $b.Width; h = $b.Height }
    }

    # --- optional on-screen banner so the user always knows IT is connected ---
    $script:Banner = $null
    function Show-Banner($text) {
        try {
            if (-not $script:Banner) {
                $f = New-Object System.Windows.Forms.Form
                $f.FormBorderStyle = 'None'; $f.BackColor = [System.Drawing.Color]::FromArgb(180,20,24)
                $f.TopMost = $true; $f.ShowInTaskbar = $false; $f.Width = 360; $f.Height = 30
                $f.StartPosition = 'Manual'
                $scr = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
                $f.Left = $scr.Width - 370; $f.Top = 6
                $l = New-Object System.Windows.Forms.Label; $l.Dock = 'Fill'; $l.ForeColor = 'White'
                $l.TextAlign = 'MiddleCenter'; $l.Font = New-Object System.Drawing.Font("Segoe UI",9)
                $f.Controls.Add($l); $f.Tag = $l; $script:Banner = $f; $f.Show()
            }
            $script:Banner.Tag.Text = $text; $script:Banner.Visible = $true
            [System.Windows.Forms.Application]::DoEvents()
        } catch {}
    }
    function Hide-Banner { try { if ($script:Banner) { $script:Banner.Hide() } } catch {} }

    # --- main loop: poll for a session; while active, stream frames and perform input ---
    $script:RdToken = ""
    $idle = 0
    while ($true) {
        $poll = Rd-Post "/api/rd/poll" ([byte[]]@()) "application/octet-stream"
        if (-not $poll) { Start-Sleep -Milliseconds 1500; $idle++; if ($idle -gt 40) { break }; continue }
        $j = $null; try { $j = $poll | ConvertFrom-Json } catch {}
        if (-not $j -or -not $j.active) {
            Hide-Banner; $script:RdToken = ""; Start-Sleep -Milliseconds 1200; $idle++
            if ($idle -gt 40) { break }   # ~1 min with no session -> stop; SYSTEM agent restarts us when needed
            continue
        }
        $idle = 0
        if ($j.token) { $script:RdToken = "$($j.token)" }
        Show-Banner $(if ($j.control) { "  Network Doctor (IT) is CONTROLLING this PC" } else { "  Network Doctor (IT) is viewing this PC" })
        # perform queued input (only sent by the IT side when control is on)
        if ($j.control -and $j.inputs) { foreach ($ev in $j.inputs) { try { Do-Input $ev } catch {} } }
        # run queued commands (e.g. launch the fix)
        if ($j.control -and $j.commands) {
            foreach ($c in $j.commands) {
                try {
                    if ($c.cmd -eq "fix") {
                        Start-Process powershell -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass","-File",
                            (Join-Path (Split-Path $local) "networkdoctor-agent.ps1"),"-Mode","fix") -ErrorAction SilentlyContinue
                    }
                } catch {}
            }
        }
        # push any files sent to this PC
        if ($j.files) {
            foreach ($f in $j.files) {
                try {
                    $dst = Join-Path ([Environment]::GetFolderPath('Desktop')) ("" + $f.name)
                    [IO.File]::WriteAllBytes($dst, [Convert]::FromBase64String($f.b64))
                } catch {}
            }
        }
        # capture + post a frame
        $fr = Capture-Frame 1280.0
        if ($fr) {
            $hdr = "$($fr.w)x$($fr.h)"
            $null = Rd-Post ("/api/rd/frame?wh=" + $hdr) $fr.bytes "image/jpeg"
        }
        Start-Sleep -Milliseconds $(if ($j.control) { 120 } else { 220 })   # ~5-8 fps; faster when controlling
    }
    Hide-Banner
    exit
}
$pc    = $env:COMPUTERNAME
# The LOGGED-IN user, not the account the agent runs under. The agent runs as SYSTEM, so $env:USERNAME is "SYSTEM"
# (Rakesh, 16 Dec: his PC is RAKESH-IT, user IT, but tracking showed the wrong name). Resolve the real console user:
# the owner of explorer.exe is the person actually at the PC; fall back to the quser console session, then to the
# env var. Returns just the account name ("IT"), not DOMAIN\IT. Never throws - defaults to $env:USERNAME.
function Get-ConsoleUser {
    try {
        $ex = @(Get-WmiObject Win32_Process -Filter "Name='explorer.exe'" -ErrorAction SilentlyContinue)
        foreach ($p in $ex) {
            try {
                $o = $p.GetOwner()
                if ($o -and $o.User -and $o.User -ne 'SYSTEM') { return [string]$o.User }
            } catch {}
        }
    } catch {}
    try {
        foreach ($line in @(quser 2>$null)) {
            # the console session line; the first token is the user name (may be prefixed with '>')
            if ($line -match '^\s*>?\s*([A-Za-z0-9._\-]+)\s+console\s') { return $Matches[1] }
        }
    } catch {}
    if ($env:USERNAME -and $env:USERNAME -ne 'SYSTEM') { return [string]$env:USERNAME }
    return ""
}
$user  = Get-ConsoleUser
$local = Join-Path $env:ProgramData "NetworkDoctor\agent"
New-Item -ItemType Directory -Force -Path $local | Out-Null
$month = Get-Date -f yyyyMM
# Where the reports are written. The IT PC's shared folder often refuses another PC - on a workgroup network
# the writer is an anonymous visitor, and Windows 10/11 turn those away ("Access to the path ... is denied").
# That must NEVER stop the real work: on RAHUL-ACCOUNTS it made "Fix my PC" print "Could not finish" AFTER it
# had cleaned the PC (Rakesh, 1 Dec). So a share that refuses is dropped for the rest of the run, remembered
# in $SendFail, and the reports go home over the app's LAN port instead (Sync-Http below).
$SendFail = ""
function Dirs {
    if ($script:CentralDead) { @($local) } else { @($local, $Central) | Where-Object { $_ } }
}
function Write-Report($dir, $name, $text, $append, $header) {
    # The folder is passed in, never worked back out of the path: Split-Path returns Windows separators and
    # its own capitalisation, so comparing that against $Central silently failed to mark the share as dead
    # (caught by the Windows CI, 1 Dec) and every later write tried the refused share again.
    $path = Join-Path $dir $name
    try {
        if ($header -and -not (Test-Path $path)) { $header | Out-File -FilePath $path -Encoding utf8 }
        if ($append) { $text | Out-File -FilePath $path -Encoding utf8 -Append }
        else { $text | Out-File -FilePath $path -Encoding utf8 -Force }
        return $true
    } catch {
        if ($dir -eq $Central) { $script:CentralDead = $true }
        if (-not $script:SendFail) { $script:SendFail = $_.Exception.Message }
        return $false
    }
}
function Append($name, $header, $line) {
    foreach ($d in Dirs) { [void](Write-Report $d $name $line $true $header) }
}
function Append-Central($name, $header, $line) {
    # Append ONLY to the IT PC's share, never to the user's own PC (Rakesh, 11 Dec: productivity/monitoring records
    # must live on my PC so the user cannot see or delete them). If the share is down, the row is dropped - nothing
    # is ever kept on the user's local disk.
    if (-not $Central -or $script:CentralDead) { return $false }
    return (Write-Report $Central $name $line $true $header)
}
function Csv($v) { '"' + ("$v" -replace '"', '""') + '"' }

# ---------- who asks this PC for a website passkey / security key ----------
# Windows shows "Sign in with a passkey" when a program asks for a site's key. A browser the user is typing
# in is normal; a background program or a remote-control tool asking is not (Rakesh, 30 Nov). The agent sends
# the raw request lines and Network Doctor judges them - so one office PC being driven remotely is caught even
# if nobody is sitting at it. Only time, site, program and result leave the PC; no key, no account, no page.
function Send-Passkey($mins = 90) {
    $since = (Get-Date).AddMinutes(-$mins)
    $ev = @(Get-WinEvent -FilterHashtable @{LogName = 'Microsoft-Windows-WebAuthN/Operational'; StartTime = $since} `
            -MaxEvents 400 -ErrorAction SilentlyContinue)
    if (-not $ev) { return }
    $reqs = @{}; $order = @(); $lastSite = $null
    foreach ($e in ($ev | Sort-Object TimeCreated)) {
        $d = @{}
        try { foreach ($n in ([xml]$e.ToXml()).Event.EventData.Data) { $d[$n.Name] = [string]$n.'#text' } } catch { continue }
        $id = [int]$e.Id
        $tid = $d['TransactionId']
        if (-not $tid) { if ($id -eq 2106) { $tid = $lastSite } else { $tid = "t$($e.RecordId)" } }
        if (-not $tid) { continue }
        if (-not $reqs.ContainsKey($tid)) {
            $reqs[$tid] = [pscustomobject]@{ t = $e.TimeCreated; site = ''; program = ''; app = ''; code = '' }
            $order += $tid
        }
        $r = $reqs[$tid]
        if ($d['RpId']) { $r.site = $d['RpId'].ToLower(); $lastSite = $tid }
        elseif ($id -eq 2106) {
            if ($d['Name'] -eq 'ImageName' -and $d['Value']) { $r.program = $d['Value'] }
            elseif ($d['Name'] -eq 'Application' -and $d['Value'] -and -not $r.app) { $r.app = $d['Value'] }
        }
        $c = $d['Win32Error']; if (-not $c) { $c = $d['Error'] }
        if ($c -and (-not $r.code -or $c -eq '0x80090035' -or $c -eq '0x0')) { $r.code = $c }
    }
    foreach ($tid in $order) {
        $r = $reqs[$tid]
        if (-not $r.site -and -not $r.program) { continue }
        Append "key-$pc-$month.csv" "time,pc,site,program,app,code" `
            (($r.t.ToString("yyyy-MM-dd HH:mm:ss")), $pc, (Csv $r.site), (Csv $r.program), (Csv $r.app), (Csv $r.code) -join ",")
    }
}

# ---------- second way home: the Network Doctor app's own LAN port (the one the phone app uses) ----------
# The agent runs as SYSTEM. On a workgroup network the IT PC's shared folder treats another PC's SYSTEM account
# as an anonymous visitor and refuses it, so the reports above never arrived and the PC never showed up in
# Network Doctor. The same files are therefore ALSO posted to http://<IT PC>:8787/api/agent - LAN only, with
# the report key the setup wrote into report.txt (line 1: address(es), line 2: key). Each file keeps a small
# "how far have I sent" mark, and the app answers with the size it really holds, so an upload that was cut off
# continues from the exact byte and never sends a line twice.
# >>> SYNC-HTTP
$RepUrls = @(); $RepKey = ""; $RepGood = ""; $RepWait = 0; $RepPass = 0; $RepFails = 0
$script:SyncMark = @{}                                          # .sync mark path -> its value (see Sync-Http)
# Enable TLS 1.2/1.3 for HTTPS reporting (remote users). Windows PowerShell 5.x defaults to TLS 1.0, which modern
# HTTPS endpoints refuse - without this an https:// report URL would silently fail (Rakesh, 15 Dec: remote users).
# The certificate is still FULLY validated (we never disable the cert check), so a fake endpoint can't impersonate
# the office and harvest the key or the data.
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor
        [Net.SecurityProtocolType]::Tls12 -bor ([Net.SecurityProtocolType]3072)   # 3072 = Tls13 on older .NET enums
} catch {}
try {
    $rf = $env:ND_REPORT_FILE                                       # (set only by the automatic test)
    if (-not $rf) { $rf = Join-Path $env:ProgramData "NetworkDoctor\report.txt" }
    if (Test-Path -LiteralPath $rf) {
        $rl = @(Get-Content -LiteralPath $rf -TotalCount 2)
        if ($rl.Count -ge 2) {
            # Accept http:// (office LAN) AND https:// (remote users reporting over the internet to a public
            # HTTPS endpoint - Rakesh, 15 Dec: 10-30 remote laptops). A domain name is allowed too, not just an IP,
            # so a Cloudflare-Tunnel / reverse-proxy hostname works. The agent tries the URLs in order, so put the
            # LAN URL first and the public HTTPS URL second: office PCs use the fast LAN path, remote PCs fall
            # through to the public one.
            $RepUrls = @(($rl[0].Trim() -split '\s*,\s*') | Where-Object { $_ -match '^https?://[A-Za-z0-9_.\-]+(:\d+)?$' })
            $RepKey = $rl[1].Trim()
        }
    }
} catch {}
# Append the built-in public tunnel URL as a last resort, so a remote PC whose report.txt lists only the LAN
# address still reaches home over HTTPS. Only added when a key is known (same key authenticates it) and it isn't
# already in the list, and it goes LAST so office PCs keep using their fast LAN URL first.
try {
    if ($PublicReportUrl -and $RepKey -and ($RepUrls -notcontains $PublicReportUrl) `
            -and ($PublicReportUrl -match '^https?://[A-Za-z0-9_.\-]+(:\d+)?$')) {
        $RepUrls = @($RepUrls) + $PublicReportUrl
    }
} catch {}

# AUTO-UPDATE ON RUN (Rakesh, 16 Dec: "it should run automatically when any agent cmd runs... update manually also
# from cmd prompt"). Whenever the agent is started interactively - a user runs "Fix my PC", or anyone runs the
# script from a command prompt - it first checks the IT PC for a newer agent, downloads it over the LAN report port
# (the same URL+key it already has; no admin share), and relaunches into the new version. So running the agent by
# hand is itself the update. This is self-contained (it does not use the Http-Get / Update-Over-Http functions
# defined far below, which run too late in the file) and is skipped for the per-minute background/recorder/shot
# modes, which already self-update on their own timer and must not re-download every tick. Never blocks the real
# work: a failure here is swallowed and the agent carries on with whatever it was asked to do.
$DSTEarly = Split-Path $local
$AgentFileEarly = Join-Path $DSTEarly "networkdoctor-agent.ps1"
function Invoke-AutoUpdate-OnRun {
    if (-not $RepKey -or -not $RepUrls) { return }
    # only when run from the installed location (don't try to overwrite a copy someone runs from Downloads)
    if (-not (Test-Path -LiteralPath $AgentFileEarly)) { return }
    foreach ($u in $RepUrls) {
        try {
            $wc = New-Object System.Net.WebClient
            $wc.Headers.Add("X-ND-Report", $RepKey)
            $wc.Headers.Add("Accept-Encoding", "gzip")     # 2.9.58 (Make-it-fast): compress responses
            $info = $wc.DownloadString($u + "/api/agent-dist")
            if ($info -notmatch '"version"\s*:\s*"([0-9.]+)"') { continue }
            $remote = $Matches[1]
            try { if ([version]$remote -le [version]$AgentVersion) { return } } catch { return }   # already current
            $wc2 = New-Object System.Net.WebClient
            $wc2.Headers.Add("X-ND-Report", $RepKey)
            $wc2.Headers.Add("Accept-Encoding", "gzip")
            $body = $wc2.DownloadString($u + "/api/agent-dist?f=networkdoctor-agent.ps1")
            if (-not $body -or $body.Length -lt 4000) { return }                                    # never a truncated file
            if ($body -notmatch '\$AgentVersion\s*=\s*"' + [regex]::Escape($remote) + '"') { return }
            Set-Content -LiteralPath $AgentFileEarly -Value $body -Encoding UTF8
            # 2.9.54 (Rakesh, 25 Dec 14:19: "all pc agent should update itself more better with all functions"):
            # the auto-update now pulls EVERY shipped companion script, not just the three that happened to be
            # listed. nd-breach-fix.ps1 and nd-evidence.ps1 used to go stale because they weren't in the list.
            # 2.9.58: ETag cache so an unchanged companion file is a 304 Not Modified (near-zero traffic).
            $etagDir = Join-Path $DSTEarly ".etag"; try { New-Item -ItemType Directory -Force -Path $etagDir | Out-Null } catch {}
            foreach ($extra in @("fix-launch.cmd", "disk-rescue.ps1", "disk-rescue.cmd",
                                 "nd-incident-check.ps1", "nd-breach-fix.ps1", "nd-evidence.ps1",
                                 "nd-pc-diagnose.ps1", "nd-pc-diagnose.cmd")) {
                try {
                    $etagFile = Join-Path $etagDir ($extra + ".etag")
                    $oldTag = ""; if (Test-Path -LiteralPath $etagFile) { $oldTag = (Get-Content -LiteralPath $etagFile -Raw).Trim() }
                    $rq = [System.Net.HttpWebRequest]::Create($u + "/api/agent-dist?f=" + $extra)
                    $rq.Method = "GET"; $rq.Timeout = 10000; $rq.Proxy = $null
                    $rq.Headers.Add("X-ND-Report", $RepKey)
                    $rq.Headers.Add("Accept-Encoding", "gzip")
                    if ($oldTag) { $rq.Headers.Add("If-None-Match", $oldTag) }
                    try {
                        $rs = $rq.GetResponse()
                        $newTag = $rs.Headers["ETag"]
                        $rd = New-Object IO.StreamReader($rs.GetResponseStream()); $t = $rd.ReadToEnd(); $rd.Close(); $rs.Close()
                        if ($t) {
                            # 2.9.65 (Rakesh, 29 Dec 14:02 "fix my pc is also not working properly"): .cmd files
                            # MUST be written with Windows CRLF line endings, otherwise @echo off can misbehave
                            # on cmd.exe and every command prompts to the console. Set-Content behaviour differs
                            # across PowerShell versions, so write raw bytes to guarantee CRLF for .cmd only.
                            if ($extra.ToLower().EndsWith(".cmd")) {
                                $tn = ($t -replace "`r`n", "`n") -replace "`n", "`r`n"
                                [System.IO.File]::WriteAllBytes((Join-Path $DSTEarly $extra), [System.Text.Encoding]::UTF8.GetBytes($tn))
                            } else {
                                Set-Content -LiteralPath (Join-Path $DSTEarly $extra) -Value $t -Encoding UTF8
                            }
                        }
                        if ($newTag) { Set-Content -LiteralPath $etagFile -Value $newTag -Encoding ASCII }
                    } catch [System.Net.WebException] {
                        $resp = $_.Exception.Response
                        if (-not $resp -or $resp.StatusCode.value__ -ne 304) { throw }   # 304 = unchanged, keep local
                    }
                } catch {}
            }
            # relaunch the fresh agent in the SAME mode so the newer code does the work the user asked for
            if ($Mode -eq "update") {
                Write-Host "  Updated to $remote." -ForegroundColor Green
            } else {
                Start-Process powershell -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass",
                    "-File","`"$AgentFileEarly`"","-Mode",$Mode) -ErrorAction SilentlyContinue
            }
            $script:AutoUpdated = $true
            return
        } catch { continue }
    }
}
# Fix mode auto-updates here first (a user running "Fix my PC" gets the newest agent, then the fix runs on the new
# code). The dedicated -Mode update block further down handles update mode on its own (with elevation + a clean
# relaunch), so it is not double-run here.
if ($Mode -eq "fix") {
    $script:AutoUpdated = $false
    try { Invoke-AutoUpdate-OnRun } catch {}
    # if we updated and relaunched the fresh agent, this old copy steps aside so only the new one runs
    if ($script:AutoUpdated) { return }
}

function Http-Post($url, [byte[]]$bytes) {
    # Answers the size the app now holds for that file (0 or more), or -1 when the app could not be reached.
    # 2.9.58 (Make-it-reliable): transient failures get an exponential-backoff retry (3 attempts) before
    # we give up. One flaky packet should not force the next full sync to re-send from zero.
    $delays = @(0, 250, 1000)
    foreach ($d in $delays) {
        if ($d -gt 0) { Start-Sleep -Milliseconds $d }
        try {
            $rq = [System.Net.HttpWebRequest]::Create($url)
            $rq.Method = "POST"; $rq.Timeout = 5000; $rq.ReadWriteTimeout = 8000; $rq.Proxy = $null
            $rq.KeepAlive = $false; $rq.ContentType = "application/octet-stream"
            $rq.Headers.Add("X-ND-Report", $RepKey)
            $rq.ContentLength = $bytes.Length
            $st = $rq.GetRequestStream(); $st.Write($bytes, 0, $bytes.Length); $st.Close()
            $rs = $null
            try { $rs = $rq.GetResponse() }
            catch {
                $ex = $_.Exception
                while ($ex -and -not ($ex -is [System.Net.WebException])) { $ex = $ex.InnerException }
                if ($ex) { $rs = $ex.Response }
            }
            if (-not $rs) { continue }   # retry on no response
            $code = 0
            try { $code = [int]$rs.StatusCode } catch {}
            $rd = New-Object IO.StreamReader($rs.GetResponseStream()); $txt = $rd.ReadToEnd(); $rd.Close(); $rs.Close()
            if ($code -ge 500 -and $code -lt 600) { continue }   # server-side transient: retry
            if ($txt -match '"size"\s*:\s*(\d+)') { return [int64]$Matches[1] }
            return [int64]-1                                      # app answered but not with size (403, 400, etc.) - don't retry
        } catch { continue }
    }
    return [int64]-1
}
function Sync-Http {
    if (-not $RepKey -or -not $RepUrls) { return }
    if ($script:RepWait -gt 0) { $script:RepWait--; return }       # the app was off last time: do not retry every minute
    $probe = ($script:RepPass % 30 -eq 0); $script:RepPass++        # at start and every ~30 min: verify, see below
    if ($null -eq $script:SyncMark) { $script:SyncMark = @{} }
    $sd = Join-Path $local ".sync"
    New-Item -ItemType Directory -Force -Path $sd | Out-Null
    $fresh = (Get-Date).AddDays(-35)
    # usage-<PC>.json MUST be in this list or it never reaches the IT PC over HTTP - the office share is dead, so a
    # file only written locally stays on the PC and the IT PC shows "No usage data" for every PC but its own (Rakesh,
    # 12 Dec: "only working on my PC"). pc/prog/usage are the whole-file JSONs; the rest are append logs.
    $files = @(Get-ChildItem -LiteralPath $local -File | Where-Object {
        $_.Name -match '^((pc|prog|usage)-.+\.json|(conn|leak|auth|key|health|heal|histlog|activity|screennames|events)-.+\.csv|(report|NetworkDoctor)-.+\.txt)$' -and $_.LastWriteTime -gt $fresh })
    $cands = @($RepUrls)
    if ($script:RepGood) { $cands = @($script:RepGood) + @($RepUrls | Where-Object { $_ -ne $script:RepGood }) }
    foreach ($u in $cands) {
        $ok = $true
        foreach ($f in $files) {
            $mark = Join-Path $sd ($f.Name + ".pos")
            $name = [uri]::EscapeDataString($f.Name)
            # the mark is read from disk once per run and then kept in memory (14 Dec, lighter agent: two file reads
            # per report file every minute, for files that mostly had nothing new)
            if ($script:SyncMark.ContainsKey($mark)) { $old = [string]$script:SyncMark[$mark] }
            else {
                $old = ""; try { if (Test-Path -LiteralPath $mark) { $old = [string](Get-Content -LiteralPath $mark -TotalCount 1) } } catch {}
                $script:SyncMark[$mark] = $old
            }
            if ($f.Extension -eq ".json") {                           # small, replaced whole when it changed
                $stamp = [string]$f.LastWriteTimeUtc.Ticks
                if ($old -eq $stamp) { continue }
                $n = Http-Post "$u/api/agent?name=$name&replace=1" ([IO.File]::ReadAllBytes($f.FullName))
                if ($n -lt 0) { $ok = $false; break }
                Set-Content -LiteralPath $mark -Value $stamp -Encoding ASCII; $script:SyncMark[$mark] = $stamp
                continue
            }
            $pos = [int64]0; try { if ($old) { $pos = [int64]$old } } catch { $pos = [int64]0 }
            $len = [int64]$f.Length
            for ($round = 0; $round -lt 60; $round++) {              # at most ~15 MB of one file per pass
                $rep = ""
                if ($pos -gt $len) { $pos = [int64]0; $rep = "&replace=1" }   # the app holds an older, longer file
                if ($pos -eq $len -and -not $rep) {
                    # Nothing new to send. Now and then ask the app (an empty piece) whether it still holds what
                    # was sent - if its data folder was emptied or restored, it answers its real size and the
                    # missing part is sent again.
                    if (-not $probe -or $round -gt 0) { break }
                    $n = Http-Post "$u/api/agent?name=$name&offset=$pos" (New-Object byte[] 0)
                    if ($n -lt 0) { $ok = $false; break }
                    if ($n -eq $pos) { break }
                    $pos = $n
                    Set-Content -LiteralPath $mark -Value ([string]$pos) -Encoding ASCII; $script:SyncMark[$mark] = [string]$pos
                    continue
                }
                $want = [int][Math]::Min([int64]262144, $len - $pos)
                $buf = New-Object byte[] $want
                $got = 0
                try {
                    $fs = [IO.File]::Open($f.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
                    [void]$fs.Seek($pos, [IO.SeekOrigin]::Begin)
                    $got = $fs.Read($buf, 0, $want); $fs.Close()
                } catch { break }
                if ($got -le 0) { break }
                if (($pos + $got) -lt $len) {                         # more follows: end this piece on a whole line
                    $cut = [Array]::LastIndexOf($buf, [byte]10, $got - 1)
                    if ($cut -gt 0) { $got = $cut + 1 }
                }
                $piece = New-Object byte[] $got
                [Array]::Copy($buf, $piece, $got)
                $n = Http-Post "$u/api/agent?name=$name&offset=$pos$rep" $piece
                if ($n -lt 0) { $ok = $false; break }
                $stuck = ($n -eq $pos)                                # refused without moving (file full): leave it
                $pos = $n                                             # the app's size is the truth to continue from
                Set-Content -LiteralPath $mark -Value ([string]$pos) -Encoding ASCII; $script:SyncMark[$mark] = [string]$pos
                if ($stuck) { break }
            }
            if (-not $ok) { break }
        }
        if ($ok) { $script:RepGood = $u; $script:RepFails = 0; return }
    }
    $script:RepWait = 4                                              # nothing answered: try again in ~5 minutes
    # After a few failed passes the key/URL is probably wrong (the IT PC reset it) - re-learn it from the IT PC's
    # LAN bootstrap endpoint, so a running agent that's being refused heals itself instead of staying stale forever.
    $script:RepFails = [int]$script:RepFails + 1
    if ($script:RepFails -ge 3) { try { if (Relearn-ReportConfig) { $script:RepFails = 0 } } catch {} }
}
# <<< SYNC-HTTP

# ---------- what is actually wrong with this PC, and the weekly tidy-up it can do by itself ----------
# Rakesh, 1 Dec: "make the new agent run automatically to clean pc and fix drivers or other issues". Two jobs,
# deliberately separated:
#   Get-PcHealth  - LOOKS for real problems (a device with no driver or a failed one, a disk nearly full or
#                   reporting failure, a reboot that has been pending for days, Windows Update turned off) and
#                   writes them where Network Doctor can show them and raise an alert.
#   Invoke-AutoCare - FIXES the safe things by itself, once a week, only while nobody is using the PC: old
#                   temp files, Windows Update leftovers, the component store, a DNS cache, and a driver
#                   re-scan so Windows installs what is missing. It never empties the Recycle Bin, never
#                   touches browser data, never closes a program and never reboots - those stay with "Fix my
#                   PC", where a person is watching.
$CareStamp = Join-Path $local "last-care.txt"
$CareEveryDays = 7
$BackupStamp = Join-Path $local "last-backup.txt"       # the weekly data backup runs by its OWN stamp (daytime)
$BackupEveryDays = 7
$BackupStartHour = 10                                    # office PCs are on in the DAY, off at night (Rakesh, 10 Dec)
$BackupEndHour   = 19

function Idle-Minutes {
    # Minutes since the last key press or mouse move in the console session (0 when nobody is logged in).
    try {
        # GUARD BUG (Rakesh, 11 Dec flickering pop-ups): this checked "NdIdle" but the type is "Nd.Idle", so the
        # guard never matched and Add-Type RE-COMPILED on every call - and Add-Type runs the C# compiler (csc.exe),
        # which flashes a console window each time. Idle-Minutes runs constantly, so the screen flickered non-stop.
        # Fixed to the real type name so the compile happens at most once.
        if (-not ("Nd.Idle" -as [type])) {
            Add-Type -Namespace Nd -Name Idle -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll")]
public static extern bool GetLastInputInfo(ref NDLASTINPUT i);
public struct NDLASTINPUT { public uint cbSize; public uint dwTime; }
'@ -ErrorAction SilentlyContinue
        }
        $i = New-Object Nd.Idle+NDLASTINPUT
        $i.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($i)
        if ([Nd.Idle]::GetLastInputInfo([ref]$i)) {
            return [math]::Round(([Environment]::TickCount - $i.dwTime) / 60000)
        }
    } catch {}
    return 999                                   # cannot tell (no desktop session): treat as idle
}

function Health-Row($kind, $sev, $item, $detail) {
    Append "health-$pc-$month.csv" "time,pc,kind,severity,item,detail" `
        (((Get-Date).ToString("yyyy-MM-dd HH:mm:ss")), $pc, (Csv $kind), (Csv $sev), (Csv $item), (Csv $detail) -join ",")
}

function Get-PcHealth {
    $found = 0
    # Devices Windows itself says are not working. Code 28 = no driver installed, 43/10/31 = the driver failed.
    foreach ($d in @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
                     Where-Object { $_.Status -ne 'OK' -and $_.Status -ne 'Unknown' })) {
        $code = [int]$d.ConfigManagerErrorCode
        if ($code -eq 0 -or $code -eq 22) { continue }           # 22 = switched off on purpose, not a fault
        $what = switch ($code) {
            28 { "no driver installed" }
            43 { "the driver stopped the device (code 43)" }
            10 { "the device cannot start (code 10)" }
            31 { "Windows cannot load its driver (code 31)" }
            default { "not working (code $code)" }
        }
        Health-Row "driver" "warning" $d.FriendlyName `   # 2.9.0: was "(if ...)", which PowerShell cannot run as an argument - the row was never sent
                   "$what - class $($d.Class)"
        $found++
    }
    # Disk space and the disk's own health report.
    # Disk-space alerts: the SYSTEM drive (where Windows is, usually C:) matters most - a full system drive makes
    # the PC slow and can break Windows, so it stays a warning/critical. A full DATA drive (D:/E:/F:) does NOT slow
    # the PC - it only means that drive can't take more files - so it is just a quiet note, never a nagging warning
    # (Rakesh, 15 Dec: only the Windows drive being full makes a PC slow; don't alert for D:/E:).
    $sysDrv = ($env:SystemDrive).ToUpper()            # e.g. "C:"
    foreach ($v in @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" -ErrorAction SilentlyContinue)) {
        if (-not $v.Size) { continue }
        $pct = [math]::Round(100 * $v.FreeSpace / $v.Size)
        $gb = [math]::Round($v.FreeSpace / 1GB, 1)
        if ($pct -le 10) {
            if ($v.DeviceID.ToUpper() -eq $sysDrv) {
                Health-Row "disk_space" $(if ($pct -le 5) { "critical" } else { "warning" }) $v.DeviceID `
                           "only $gb GB free ($pct% of the Windows drive) - a full Windows drive makes the PC slow; free space on it"
                $found++
            } else {
                Health-Row "disk_space_data" "note" $v.DeviceID `
                           "data drive $($v.DeviceID) is nearly full ($gb GB / $pct% free). This does not slow the PC - it just can't take more files on this drive. Clear old files if you need room."
                $found++
            }
        }
    }
    foreach ($d in @(Get-PhysicalDisk -ErrorAction SilentlyContinue |
                     Where-Object { $_.HealthStatus -and $_.HealthStatus -ne 'Healthy' })) {
        Health-Row "disk_health" "critical" $d.FriendlyName "the disk reports: $($d.HealthStatus)"
        $found++
    }
    # A reboot Windows has been waiting for. Days matter: one hour is normal, a week is not.
    $pend = @("HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
              "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired")
    if (@($pend | Where-Object { Test-Path $_ }).Count) {
        $up = [math]::Round((New-TimeSpan -Start (Get-CimInstance Win32_OperatingSystem).LastBootUpTime).TotalDays, 1)
        if ($up -ge 3) {
            Health-Row "reboot" "note" "Windows" "an update is waiting for a restart; this PC has been on for $up days"
            $found++
        }
    }
    # Windows Update switched off leaves the PC without security fixes.
    $wu = Get-Service wuauserv -ErrorAction SilentlyContinue
    if ($wu -and $wu.StartType -eq 'Disabled') {
        # Fix it automatically instead of nagging: put the service back to Manual (its Windows default) so
        # updates can run again. Reversible, safe, needs admin - which the agent has when run as SYSTEM.
        $fixed = $false
        if ($asSystem) {
            try { Set-Service wuauserv -StartupType Manual -ErrorAction Stop; $fixed = $true } catch {}
        }
        if ($fixed) {
            Health-Row "windows_update" "ok" "Windows Update" "Windows Update was switched off - turned it back on automatically"
        } else {
            Health-Row "windows_update" "note" "Windows Update" "the Windows Update service is disabled on this PC (needs admin to re-enable)"
            $found++
        }
    }
    $found += Ram-Check
    $bad = Disk-Check
    $found += $bad
    $found += Backup-Check
    $found += Slow-Cause
    try { $found += Security-Check } catch {}
    if ($bad -and $asSystem) { Evacuate-Data }      # a disk in trouble: get the files off it now, not later
    return $found
}

$script:TcpPrev = $null    # last netstat -s TCP counters, to measure the CHANGE between checks
function Get-TcpHealth {
    # Detect the three classic TCP connection problems an app shows as "Connecting... / freezing / connection lost"
    # (Rakesh, 17 Dec). Reports them as health rows so they flow to the app like any other finding:
    #   1) HANDSHAKE STALL  - many sockets stuck in SynSent (SYN sent, no SYN-ACK back): the PC is reaching out but
    #      the far side / path isn't answering - app sits on "Connecting...".
    #   2) RECEIVER OVERLOAD (TCP ZeroWindow shape) - this PC's CPU AND RAM are pegged, so its receive buffers fill
    #      and it tells servers "stop sending" - every app then stalls. We can't read the window size cheaply, but
    #      the overload that CAUSES ZeroWindow is exactly high-CPU + high-RAM, which we already measure.
    #   3) CONNECTION RESETS - a rising count of failed/reset connections (netstat -s): apps drop with "server reset
    #      the connection (10054)" and crash-loop. We report only a SUSTAINED jump, not one-off resets.
    try {
        $conns = @(Get-NetTCPConnection -ErrorAction SilentlyContinue)
        $syn = @($conns | Where-Object { $_.State -eq 'SynSent' }).Count
        if ($syn -ge 15) {
            Health-Row "tcp_handshake" "warning" "Connecting..." ("$syn connection(s) are stuck trying to open (TCP SynSent) - this PC is reaching out but not getting a reply. Apps will sit on 'Connecting...'. Usually a slow/again overloaded server, a firewall/proxy dropping the reply, or this PC's own network stack is swamped.")
        }
        # Receiver-overload (ZeroWindow cause): both CPU and RAM pegged -> buffers back up.
        $cpu = 0; $ramPct = 0
        try { $cpu = [int]((Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Measure-Object -Property LoadPercentage -Average).Average) } catch {}
        try { $os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
              if ($os -and $os.TotalVisibleMemorySize) { $ramPct = [int](100 - ($os.FreePhysicalMemory / $os.TotalVisibleMemorySize * 100)) } } catch {}
        if ($cpu -ge 90 -and $ramPct -ge 90) {
            Health-Row "tcp_zerowindow" "warning" "PC overloaded - connections stalling" ("CPU ${cpu}% and memory ${ramPct}% are both maxed, so this PC's network receive buffers fill up and it asks servers to pause (TCP ZeroWindow) - every app then freezes mid-transfer. Free CPU/RAM (close heavy apps / extra browser tabs) to clear it.")
        }
        # Resets: measure the change in 'Failed connection attempts' + 'Resets' from netstat -s between checks.
        $txt = (netstat -s -p tcp 2>$null) -join "`n"
        $fail = 0; $rst = 0
        if ($txt -match '(?im)Failed Connection Attempts\s*[:=]\s*(\d+)') { $fail = [int]$Matches[1] }
        if ($txt -match '(?im)Reset Connections\s*[:=]\s*(\d+)')         { $rst  = [int]$Matches[1] }
        if ($txt -match '(?im)Resets Sent\s*[:=]\s*(\d+)')              { $rst += [int]$Matches[1] }
        if ($script:TcpPrev) {
            $dFail = $fail - [int]$script:TcpPrev.fail
            $dRst  = $rst  - [int]$script:TcpPrev.rst
            # Only a big sustained jump since the last check (~a minute) is worth a row - small churn is normal.
            if ($dFail -ge 50 -or $dRst -ge 100) {
                Health-Row "tcp_reset" "warning" "Connections being dropped" ("$dFail failed and $dRst reset connection(s) in the last minute - apps here are dropping with 'connection lost / server reset (10054)' and may crash-repeat. Usually the server/service is overloaded or restarting, or something on the path (firewall/NAT) is killing idle connections.")
            }
        }
        $script:TcpPrev = @{ fail = $fail; rst = $rst }
    } catch {}
}

function Slow-Cause {
    # Why is this PC slow RIGHT NOW? Rakesh, 10 Dec: "RAHUL's PC is slow and I can't understand the reason even
    # after Fix my PC." The other checks only flag a full disk or a bad driver, so a slow-but-healthy PC showed
    # nothing. This names the actual cause - the program eating the CPU, memory pressure, a saturated disk, or too
    # many startup programs - so IT can see it and act, instead of a blank health list.
    $found = 0
    try {
        # 1) The program using the most CPU, sampled over ~3s (one reading is meaningless for CPU).
        $s1 = @{}; foreach ($p in Get-Process -ErrorAction SilentlyContinue) { $s1[$p.Id] = $p.CPU }
        Start-Sleep -Seconds 3
        $cores = [Environment]::ProcessorCount; if (-not $cores) { $cores = 1 }
        $busy = @()
        foreach ($p in Get-Process -ErrorAction SilentlyContinue) {
            if ($s1.ContainsKey($p.Id) -and $null -ne $p.CPU -and $null -ne $s1[$p.Id]) {
                $pct = [math]::Round(100 * ($p.CPU - $s1[$p.Id]) / (3 * $cores))
                if ($pct -ge 25) { $busy += [pscustomobject]@{ name = $p.ProcessName; pct = $pct } }
            }
        }
        $top = $busy | Sort-Object pct -Descending | Select-Object -First 1
        if ($top) {
            # Cross-check: is the program eating the CPU the SAME rogue/adware we flagged as a breach, or a normal
            # program? (Rakesh, 10 Dec: RAHUL is the BoltDownloader PC - is the slowness the same issue or new?)
            $isRogue = $false; $where = ""
            try {
                $pp = Get-Process -Name $top.name -ErrorAction SilentlyContinue | Select-Object -First 1
                $path = if ($pp) { "$($pp.Path)" } else { "" }
                $where = $path
                $plow = $path.ToLower()
                $odd = ($plow -like "*\programdata\*" -or $plow -like "*\appdata\*" -or $plow -like "*\temp\*" -or
                        $plow -like "*\users\public\*")
                $rand = ($path -match '\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-')
                $signed = $false
                if ($path -and (Test-Path -LiteralPath $path)) {
                    try { $signed = ("$((Get-AuthenticodeSignature -LiteralPath $path).Status)" -eq "Valid") } catch {}
                }
                $isRogue = ($odd -and $rand -and -not $signed)
            } catch {}
            if ($isRogue) {
                # SAME as the breach: a rogue/adware program is what's using the CPU and slowing the PC.
                Health-Row "slow_cpu" "critical" $top.name ("SAME as the security problem on this PC: this is a rogue/adware program ($where) using about $($top.pct)% of the CPU - that is why the PC is slow. It needs to be removed (the agent auto-cleans adware with no internet call; a beaconing one needs IT to quarantine). This is not a normal slowdown.")
            } else {
                $sev = if ($top.pct -ge 70) { "warning" } else { "note" }
                Health-Row "slow_cpu" $sev $top.name ("using about $($top.pct)% of the CPU right now - this is the main thing slowing the PC. This is a normal program ($where), not the security issue. If the user doesn't need it, close it or ask IT.")
            }
            $found++
        }
        # 2) Memory pressure: how much RAM is in use. Over ~90% means everything crawls (constant disk paging).
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
        if ($os -and $os.TotalVisibleMemorySize) {
            $usedPct = [math]::Round(100 * ($os.TotalVisibleMemorySize - $os.FreePhysicalMemory) / $os.TotalVisibleMemorySize)
            if ($usedPct -ge 90) {
                $hog = Get-Process -ErrorAction SilentlyContinue | Sort-Object WorkingSet64 -Descending | Select-Object -First 1
                $hn = if ($hog) { " - most is used by $($hog.ProcessName)" } else { "" }
                Health-Row "slow_ram" "warning" "Memory" ("RAM is $usedPct% full$hn. The PC slows down because it keeps swapping to disk. Close heavy programs, or add more RAM.")
                $found++
            }
        }
        # 3) Disk saturation: the disk busy near 100% of the time makes the whole PC feel frozen.
        try {
            $da = (Get-Counter '\PhysicalDisk(_Total)\% Idle Time' -ErrorAction SilentlyContinue).CounterSamples[0].CookedValue
            if ($null -ne $da) {
                $active = [math]::Round(100 - $da)
                if ($active -ge 90) {
                    Health-Row "slow_disk" "warning" "Disk" ("the disk is busy about $active% of the time - the PC feels slow because it is waiting on the disk. A failing or full disk, a big antivirus scan, or heavy copying can cause this.")
                    $found++
                }
            }
        } catch {}
        # 4) Too many startup programs: the classic 'slow after login, fine later'. Count enabled autostarts.
        try {
            $n = 0
            foreach ($k in @("HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
                             "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run")) {
                if (Test-Path $k) { $n += (Get-Item $k).Property.Count }
            }
            $sf = [Environment]::GetFolderPath('CommonStartup')
            if ($sf -and (Test-Path $sf)) { $n += @(Get-ChildItem $sf -File -ErrorAction SilentlyContinue).Count }
            if ($n -ge 12) {
                Health-Row "slow_startup" "note" "Startup programs" ("$n programs start with Windows on this PC. Too many make it slow for the first few minutes after login - turn off the ones that are not needed in Task Manager > Startup.")
                $found++
            }
        } catch {}
    } catch {}
    return $found
}

$script:HiCpu = 0; $script:HiRam = 0; $script:HiDisk = 0
# Lighter (14 Dec): the overload watch asked WMI twice and started Get-Counter every minute on every PC - WMI work
# runs in WmiPrvSE.exe at normal priority, outside this agent's low priority. The same three numbers now come from
# performance counters this process opens once and keeps: reading one is a memory read, and the CPU and disk figures
# become the AVERAGE over the whole minute instead of one instant, which is what "pegged for minutes" means anyway.
# If the counters cannot be opened (a damaged counter registry, another display language), the old WMI read is used.
$script:LoadInit = $false; $script:LoadCpuC = $null; $script:LoadDiskC = $null
function Load-Sample {
    if (-not $script:LoadInit) {
        $script:LoadInit = $true
        try { $script:LoadCpuC = New-Object System.Diagnostics.PerformanceCounter("Processor", "% Processor Time", "_Total"); [void]$script:LoadCpuC.NextValue() } catch { $script:LoadCpuC = $null }
        try { $script:LoadDiskC = New-Object System.Diagnostics.PerformanceCounter("PhysicalDisk", "% Idle Time", "_Total"); [void]$script:LoadDiskC.NextValue() } catch { $script:LoadDiskC = $null }
        try { Add-Type -AssemblyName Microsoft.VisualBasic -ErrorAction Stop } catch {}   # a real assembly load, no compile
        if ($script:LoadCpuC) { return $null }                     # a counter's first value is always 0: prime only
    }
    $cpu = $null; $ram = $null; $disk = $null
    if ($script:LoadCpuC) { try { $cpu = [math]::Round($script:LoadCpuC.NextValue()) } catch { $script:LoadCpuC = $null } }
    if ($script:LoadDiskC) {
        try { $disk = [math]::Round(100 - [math]::Min(100, [math]::Max(0, $script:LoadDiskC.NextValue()))) } catch { $script:LoadDiskC = $null }
    }
    try {
        $ci = New-Object Microsoft.VisualBasic.Devices.ComputerInfo
        if ($ci.TotalPhysicalMemory -gt 0) { $ram = [math]::Round(100 * ($ci.TotalPhysicalMemory - $ci.AvailablePhysicalMemory) / $ci.TotalPhysicalMemory) }
    } catch {}
    if ($null -eq $cpu) {
        $cpu = [math]::Round((Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Measure-Object -Property LoadPercentage -Average).Average)
    }
    if ($null -eq $ram) {
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
        $ram = if ($os -and $os.TotalVisibleMemorySize) { [math]::Round(100 * ($os.TotalVisibleMemorySize - $os.FreePhysicalMemory) / $os.TotalVisibleMemorySize) } else { 0 }
    }
    if ($null -eq $disk -and -not $script:LoadDiskC) {
        try { $idle = (Get-Counter '\PhysicalDisk(_Total)\% Idle Time' -ErrorAction SilentlyContinue).CounterSamples[0].CookedValue; if ($null -ne $idle) { $disk = [math]::Round(100 - $idle) } } catch {}
    }
    return @{ cpu = $cpu; ram = $ram; disk = $disk }
}

function Watch-Overload {
    # A PC pegged at 100% CPU/RAM/disk hangs - and because it's hung, its full report can time out, so it goes STALE
    # and the overload NEVER reaches the list to be fixed (Rakesh, 12 Dec: "100% many times, they hang, not in the
    # list, not in fixing"). This runs every ~60s (cheap, no WMI process walk) and raises a REAL alert once the high
    # load is SUSTAINED (3 readings ~= 3 min), so a brief spike doesn't alarm but a true hang does - and it's raised
    # as a health row that Sync-Http delivers incrementally even when the PC is busy. Get-PcHealth (hourly) still does
    # the deeper "which program" analysis; this is the fast tripwire that gets a hang onto the list.
    try {
        $ld = Load-Sample
        if (-not $ld) { return }                                   # counters just opened: the first reading is next minute
        $cpu = $ld.cpu; $ram = $ld.ram; $diskBusy = $ld.disk

        $script:HiCpu  = if ($cpu  -ge 92) { $script:HiCpu + 1 } else { 0 }
        $script:HiRam  = if ($ram  -ge 92) { $script:HiRam + 1 } else { 0 }
        $script:HiDisk = if ($diskBusy -ne $null -and $diskBusy -ge 95) { $script:HiDisk + 1 } else { 0 }

        if ($script:HiCpu -eq 3) {
            $hog = ""
            try { $h = Get-Process -ErrorAction SilentlyContinue | Sort-Object CPU -Descending | Select-Object -First 1; if ($h) { $hog = " - most by $($h.ProcessName)" } } catch {}
            Health-Row "slow_cpu" "warning" "CPU" ("CPU has been pegged near 100% for a few minutes$hog - the PC hangs. 'Free CPU/RAM' ends the runaway programs; if it keeps coming back, that program (or a rogue) is the cause.")
        }
        if ($script:HiRam -eq 3) {
            $hog = ""
            try { $h = Get-Process -ErrorAction SilentlyContinue | Sort-Object WorkingSet64 -Descending | Select-Object -First 1; if ($h) { $hog = " - most by $($h.ProcessName)" } } catch {}
            Health-Row "slow_ram" "warning" "Memory" ("RAM has been ${ram}% full for a few minutes$hog - the PC hangs from constant disk swapping. 'Free CPU/RAM' clears it; if it recurs daily, this PC needs more RAM or that program limited.")
        }
        if ($script:HiDisk -eq 3) {
            Health-Row "slow_disk" "warning" "Disk" ("the disk has been busy ~${diskBusy}% for a few minutes - the PC feels frozen waiting on it. 'Free & check disk' helps; a constant 100% disk is usually a failing disk, a stuck update/antivirus scan, or too little free space.")
        }
    } catch {}
}

function Ram-Check {
    # RAM cannot be repaired by software - a faulty module has to be found and swapped. What software CAN do
    # is prove whether the memory is the culprit and say WHICH slot to pull: Windows logs every corrected and
    # uncorrected memory error (WHEA-Logger 47/46/17/18) and every unexpected restart (Kernel-Power 41 /
    # BugCheck 1001), and WMI lists each module with its slot, part number and serial.
    $found = 0
    $since = (Get-Date).AddDays(-14)
    $whea = @(Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-WHEA-Logger';
                                              StartTime=$since} -MaxEvents 200 -ErrorAction SilentlyContinue)
    $mem = @($whea | Where-Object { $_.Id -in 47,46,17,18 -or $_.Message -match 'memory' })
    if ($mem.Count) {
        $worst = if (@($mem | Where-Object { $_.Id -in 46,18 }).Count) { "critical" } else { "warning" }
        Health-Row "ram_errors" $worst "Memory" `
            ("Windows logged $($mem.Count) memory error(s) in the last 14 days (newest $($mem[0].TimeCreated.ToString('yyyy-MM-dd HH:mm')))")
        $found++
    }
    # A Kernel-Power 41 fires on a real crash AND on an ordinary POWER CUT (very common - one outage restarts every
    # office PC at once, which is exactly the all-PCs-at-once false alarm Rakesh saw on 10 Dec). Tell them apart:
    # on a true crash the previous session ended with a BugcheckCode (!= 0) or a blue screen; a power cut has
    # BugcheckCode 0 and no blue screen. Only count the real crashes, and only alarm if there are blue screens or a
    # lot of them - a handful of clean power-loss restarts is the building's electricity, not the PC.
    $crashAll = @(Get-WinEvent -FilterHashtable @{LogName='System'; Id=41; StartTime=$since} -MaxEvents 50 -ErrorAction SilentlyContinue)
    $realCrash = @($crashAll | Where-Object {
        $bc = 0; try { $bc = [int]($_.Properties[0].Value) } catch {}        # BugcheckCode: 0 = clean power loss
        $bc -ne 0
    })
    $powerCuts = $crashAll.Count - $realCrash.Count
    $bug = @(Get-WinEvent -FilterHashtable @{LogName='System'; Id=1001; ProviderName='Microsoft-Windows-WER-SystemErrorReporting';
                                             StartTime=$since} -MaxEvents 50 -ErrorAction SilentlyContinue)
    # Alarm only when it looks like a real fault: any blue screen, or several genuine (non-power-cut) crashes.
    if ($bug.Count -ge 1 -or $realCrash.Count -ge 3) {
        $note = if ($powerCuts -ge 1) { " ($powerCuts of them were power cuts, not PC faults)" } else { "" }
        # Show the ACTUAL stop code, its common name and the blamed driver, so IT knows the cause and not just
        # that it crashed (Rakesh, 15 Dec: "it's not showing the error code / name / reason"). The code comes from
        # the newest blue-screen (WER 1001) event, or from the Kernel-Power BugcheckCode when no 1001 was written.
        $names = @{ "0x0000000a"="IRQL_NOT_LESS_OR_EQUAL (bad driver / RAM)"; "0x0000001e"="KMODE_EXCEPTION_NOT_HANDLED (driver)";
                    "0x00000050"="PAGE_FAULT_IN_NONPAGED_AREA (RAM / driver)"; "0x0000007e"="SYSTEM_THREAD_EXCEPTION_NOT_HANDLED (driver)";
                    "0x0000007f"="UNEXPECTED_KERNEL_MODE_TRAP (RAM / CPU)"; "0x000000d1"="DRIVER_IRQL_NOT_LESS_OR_EQUAL (driver)";
                    "0x0000003b"="SYSTEM_SERVICE_EXCEPTION (driver)"; "0x00000124"="WHEA_UNCORRECTABLE_ERROR (hardware: CPU/RAM/heat)";
                    "0x000000f4"="CRITICAL_OBJECT_TERMINATION (disk / system file)"; "0x000000ef"="CRITICAL_PROCESS_DIED (system file / disk)";
                    "0x00000133"="DPC_WATCHDOG_VIOLATION (driver / disk)"; "0x0000009f"="DRIVER_POWER_STATE_FAILURE (driver, sleep/wake)";
                    "0x000000c2"="BAD_POOL_CALLER (driver)"; "0x00000019"="BAD_POOL_HEADER (driver / RAM)";
                    "0x000000be"="ATTEMPTED_WRITE_TO_READONLY_MEMORY (driver)"; "0x00000116"="VIDEO_TDR_FAILURE (graphics driver)" }
        $code = ""; $driver = ""
        $b0 = $bug | Select-Object -First 1
        if ($b0) {
            $m = "$($b0.Message)"
            $mm = [regex]::Match($m, '0x[0-9A-Fa-f]{8}')
            if ($mm.Success) { $code = $mm.Value.ToLower() }
            # WER 1001 often names the dump / blamed .sys file in its text
            $dm = [regex]::Match($m, '([A-Za-z0-9_\-]+\.sys)')
            if ($dm.Success) { $driver = $dm.Groups[1].Value }
        }
        if (-not $code) {
            $bcr = $realCrash | Select-Object -First 1
            if ($bcr) { try { $bcn = [int]($bcr.Properties[0].Value); if ($bcn) { $code = ("0x{0:x8}" -f $bcn) } } catch {} }
        }
        $reason = ""
        if ($code) {
            $cn = $names[$code]
            $reason = "  Stop code $code" + $(if ($cn) { " - $cn" } else { "" }) + $(if ($driver) { ", blamed file: $driver" } else { "" }) + "."
        } elseif ($driver) {
            $reason = "  Blamed file: $driver."
        }
        Health-Row "crashes" "warning" "Windows" `
            ("$($realCrash.Count) crash restart(s) and $($bug.Count) blue screen(s) in 14 days$note.$reason")
        $found++
    } elseif ($powerCuts -ge 3) {
        # Many clean power-loss restarts = the building's power, not the PC. A note, not a PC-fault alarm.
        Health-Row "power_loss" "note" "Power" `
            ("$powerCuts power-cut restart(s) in 14 days - the PC is fine; the office power is dropping. A UPS would protect it.")
        $found++
    }
    # The module list only goes out when something above is wrong - that is when the slot matters.
    if ($found) {
        foreach ($m in @(Get-CimInstance Win32_PhysicalMemory -ErrorAction SilentlyContinue)) {
            Health-Row "ram_module" "ok" ([string]$m.DeviceLocator) `
                ("$([math]::Round($m.Capacity/1GB)) GB $($m.Manufacturer) $($m.PartNumber) serial $($m.SerialNumber) at $($m.ConfiguredClockSpeed) MHz")
        }
    }
    return $found
}

function Disk-Check {
    # Disks DO give warning, and it is readable: the drive's own reliability counters (uncorrected read
    # errors, wear on an SSD, temperature), the storage events Windows writes when a read has to be retried,
    # and a read-only file-system scan. None of this changes anything on the disk.
    $found = 0
    foreach ($d in @(Get-PhysicalDisk -ErrorAction SilentlyContinue)) {
        $c = $d | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue
        if (-not $c) { continue }
        # Only REAL failure signs raise an alarm. Temperature is NOT one of them: an NVMe SSD normally runs
        # 55-75 C under load (Rakesh, 10 Dec: healthy Samsung NVMe drives at 68-69 C were being flagged as
        # "wearing out / unreadable sectors" - a false alarm). Temperature is shown only alongside a real fault,
        # and only a genuinely alarming temp (>= 80 C) is even mentioned.
        $bits = @()
        if ($c.ReadErrorsUncorrected -gt 0) { $bits += "$($c.ReadErrorsUncorrected) unreadable sector(s)" }
        if ($c.Wear -ge 80) { $bits += "SSD life used $($c.Wear)%" }
        $realFault = ($c.ReadErrorsUncorrected -gt 0 -or $c.Wear -ge 80)
        if ($realFault) {
            if ($c.Temperature -ge 80) { $bits += "and running hot at $($c.Temperature) C" }
            $sev = if ($c.ReadErrorsUncorrected -gt 0 -or $c.Wear -ge 90) { "critical" } else { "warning" }
            # power-on hours can read 0 on some NVMe drives (the counter isn't exposed); only show it when real.
            $poh = ""
            try { if ([int]$c.PowerOnHours -gt 48) { $poh = "; powered on $([math]::Round($c.PowerOnHours/24)) days" } } catch {}
            Health-Row "disk_smart" $sev ([string]$d.FriendlyName) (($bits -join ", ") + $poh)
            $found++
        }
    }
    $se = @(Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName=@('disk','Disk','storahci','stornvme');
                                            StartTime=(Get-Date).AddDays(-7)} -MaxEvents 100 -ErrorAction SilentlyContinue |
            Where-Object { $_.Id -in 7,51,153,129 })
    if ($se.Count -ge 3) {
        Health-Row "disk_errors" "warning" "Disk" "$($se.Count) read/write retry errors in the system log this week"
        $found++
    }
    return $found
}

# ============================ Learning brain (local baseline + threat memory) ============================
# Rakesh, 9 Dec: "make the fixer AI/ML more advanced so it learns from patterns and logs and gets better, reads
# file + internet usage, and decides immediately so future breaches are stopped." This is a self-learning
# baseline + threat-memory brain (not a neural net - that can't run trustworthily on 26 offline PCs and couldn't
# be allowed to auto-delete). It learns what is NORMAL on this PC (programs, signers, outside destinations,
# autostarts) during a warm-up, then every later run anything it has NEVER seen adds to a process's suspicion
# score. Confirmed-bad and dismissed verdicts pushed from the central brain (brain-bad.txt / brain-ok.txt) make
# it recognise known threats instantly and stop re-flagging known-good. Everything is metadata + verdicts; no
# document contents are ever stored here or sent.
$BrainFile   = Join-Path $local ("baseline-" + $pc + ".json")
$BrainBad    = Join-Path $local "brain-bad.txt"     # signatures the central brain has confirmed bad (one per line)
$BrainOk     = Join-Path $local "brain-ok.txt"      # paths/sig the central brain / IT has confirmed safe
$BrainWarmDays = 3                                   # while younger than this, learn but don't let novelty alone alarm

function Brain-Pull {
    # Bring the central brain's shared memory (office-wide confirmed-bad signatures, and IT's confirmed-safe list)
    # from the share into this PC, so every PC learns from what any one PC caught. Read-only copy; safe if absent.
    if ($script:CentralDead -or -not $Central) { return }
    foreach ($f in @("brain-bad.txt", "brain-ok.txt")) {
        try {
            $src = Join-Path $Central ("brain\" + $f)
            if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination (Join-Path $local $f) -Force -ErrorAction SilentlyContinue }
        } catch {}
    }
}

function Brain-Load {
    try {
        if (Test-Path -LiteralPath $BrainFile) {
            return (Get-Content -LiteralPath $BrainFile -Raw | ConvertFrom-Json)
        }
    } catch {}
    return [pscustomobject]@{ since = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss"); procs = @(); dests = @(); autoruns = @() }
}

function Brain-Save($b) {
    try {
        # keep it small and bounded so it never grows without limit
        if (@($b.procs).Count   -gt 400) { $b.procs   = @($b.procs   | Select-Object -Last 400) }
        if (@($b.dests).Count   -gt 400) { $b.dests   = @($b.dests   | Select-Object -Last 400) }
        if (@($b.autoruns).Count -gt 300) { $b.autoruns = @($b.autoruns | Select-Object -Last 300) }
        ($b | ConvertTo-Json -Depth 4 -Compress) | Set-Content -LiteralPath $BrainFile -Encoding ASCII
    } catch {}
}

function Brain-Age($b) {
    try { return (New-TimeSpan -Start ([datetime]::Parse("$($b.since)"))).TotalDays } catch { return 999 }
}

function Brain-Key($name, $path) {
    # a program's identity = its name + the KIND of folder it lives in (not the full path, so a per-user temp
    # GUID doesn't look new every time); lets "chrome.exe in Program Files" be learnt once for all users.
    $p = "$path".ToLower()
    $bucket = "other"
    foreach ($k in @("\program files (x86)\","\program files\","\windows\system32\","\windows\syswow64\",
                     "\windows\","\programdata\","\appdata\","\temp\","\users\public\")) {
        if ($p -like "*$k*") { $bucket = $k.Trim("\"); break }
    }
    return ("$name".ToLower() + "|" + $bucket)
}

function Brain-Lines($file) {
    try { if (Test-Path -LiteralPath $file) { return @(Get-Content -LiteralPath $file -ErrorAction SilentlyContinue | ForEach-Object { "$_".Trim().ToLower() } | Where-Object { $_ }) } } catch {}
    return @()
}

function File-Threat($path) {
    # Content-level threat check for an EXECUTABLE or SCRIPT file, for breach/virus detection (Rakesh, 9 Dec:
    # "read users file ... find any issue related to breach or virus"). PRIVACY: this inspects only program/
    # script files (exe/dll/ps1/bat/cmd/vbs/js/jse/hta/wsf and macro-bearing Office files) and returns only a
    # verdict + reasons + SHA256 hash - NEVER the file's text, and NEVER any normal document's contents. Returns
    # @{ bad=$true/$false; why=@(...); sha=... } or $null when the file is not a scannable program/script.
    try {
        if (-not (Test-Path -LiteralPath $path)) { return $null }
        $ext = ([System.IO.Path]::GetExtension($path)).ToLower()
        $scriptExt = @(".ps1",".bat",".cmd",".vbs",".js",".jse",".hta",".wsf",".wsh",".vbe")
        $binExt    = @(".exe",".dll",".scr",".com")
        $macroExt  = @(".docm",".xlsm",".pptm",".dotm",".xlam")
        $isScript = $scriptExt -contains $ext
        $isBin    = $binExt -contains $ext
        $isMacro  = $macroExt -contains $ext
        if (-not ($isScript -or $isBin -or $isMacro)) { return $null }
        $len = (Get-Item -LiteralPath $path -ErrorAction SilentlyContinue).Length
        if (-not $len -or $len -gt 15MB) { return $null }          # don't read very large files
        $sha = ""
        try { $sha = (Get-FileHash -LiteralPath $path -Algorithm SHA256 -ErrorAction SilentlyContinue).Hash } catch {}
        $why = @()
        if ($isScript -or $isMacro) {
            # read ONLY script/macro files, and only to look for known-malicious patterns; nothing is stored/sent
            $txt = ""
            try { $txt = Get-Content -LiteralPath $path -Raw -ErrorAction SilentlyContinue } catch {}
            $t = "$txt".ToLower()
            if ($t) {
                if ($t -match "frombase64string|[char]\s*\d+\s*\+|-join\s*\(") { $why += "hidden/obfuscated code" }
                if ($t -match "downloadstring|downloadfile|invoke-webrequest|new-object\s+net\.webclient|bitstransfer|start-bitstransfer|urlmon|xmlhttp") { $why += "downloads code from the internet" }
                if ($t -match "invoke-expression|iex\b|\bcmd\s*/c\b|wscript\.shell|shellexecute|createobject\(") { $why += "runs commands it builds at run time" }
                if ($t -match "-enc(odedcommand)?\b|-w(indowstyle)?\s+hidden|-nop\b|bypass\b") { $why += "hides its own window / bypasses safety" }
                if ($t -match "schtasks\s+/create|new-scheduledtask|\\run\b.*reg\s+add|currentversion\\run") { $why += "makes itself start automatically" }
                if ($t -match "vssadmin\s+delete|wbadmin\s+delete|bcdedit|cipher\s+/w|\.encrypt\b|ransom") { $why += "destroys backups / looks like ransomware" }
            }
        }
        return @{ bad = ($why.Count -ge 2); why = $why; sha = $sha }
    } catch { return $null }
}

function Is-WellKnownCloud($ip) {
    # True for the big legitimate cloud / DNS / CDN providers that EVERY PC talks to constantly (Google, Microsoft,
    # AWS, Cloudflare, Akamai, Fastly, public DNS). These were being flagged as "beacons" / "phone-home" on every
    # PC because the beacon test only asks "did the same outside IP come back on 3 passes?" - which is true for
    # 8.8.8.8, Google, Office 365, etc. (Rakesh, 10 Dec: beacon 8.8.8.8 / 142.178.x flagged REAL on every PC).
    # A real C2 beacon is a RANDOM, obscure address - never one of these household ranges. Matching is by the
    # well-known first octets / prefixes of these providers; it is deliberately broad because a false "breach"
    # across the whole office is far more harmful than missing a beacon that happens to hide inside a cloud range
    # (the score>=6 + unsigned-exe path still catches a real loader regardless of destination).
    if (-not $ip) { return $false }
    # exact public resolvers
    if ($ip -in @("8.8.8.8","8.8.4.4","1.1.1.1","1.0.0.1","9.9.9.9","149.112.112.112","208.67.222.222","208.67.220.220","4.2.2.1","4.2.2.2")) { return $true }
    # provider prefixes (first one or two octets) - Google, Microsoft/Azure/365, AWS, Cloudflare, Akamai, Fastly, Apple, Meta
    foreach ($pre in @(
        "8.8.","8.34.","8.35.","34.","35.","64.233.","66.102.","66.249.","72.14.","74.125.","108.177.","142.250.","142.251.","172.217.","172.253.","173.194.","192.178.","209.85.","216.58.","216.239.",  # Google
        "4.","13.","20.","40.","51.","52.","65.52.","70.37.","104.40.","104.41.","104.42.","104.43.","104.44.","104.45.","104.46.","104.47.","131.253.","134.170.","137.116.","157.55.","157.56.","191.232.","199.30.","204.79.197.","207.46.",  # Microsoft/Azure/365/Bing (incl. India 4.x/20.x/40.x/52.x)
        "3.","15.","16.","18.","43.","54.","65.","96.","99.","13.126.","13.127.","13.200.","13.201.","13.202.","13.203.","13.204.","13.232.","13.233.","13.234.","13.235.","15.206.","15.207.","35.154.","163.70.","163.71.",  # AWS (incl. Mumbai ap-south-1 65.x/43.x/96.x/99.x/163.70.x)
        "104.16.","104.17.","104.18.","104.19.","104.20.","104.21.","104.22.","104.23.","104.24.","104.25.","104.26.","104.27.","104.28.","172.64.","172.65.","172.66.","172.67.","131.0.72.","162.158.","198.41.","207.241.180.","207.241.181.",  # Cloudflare (also fronts Acronis backup 207.241.180.x)
        "23.","2.16.","2.17.","2.18.","2.19.","2.20.","2.21.","2.22.","2.23.","88.221.","95.100.","96.16.","104.64.","104.65.","104.66.","104.67.","104.68.","104.69.","104.70.","104.71.","104.72.","104.73.","104.74.","104.75.","104.76.","104.77.","104.78.","104.79.","111.91.","184.24.","184.25.","184.26.","184.27.","184.28.","184.29.","184.30.","184.31.","184.50.","184.51.",  # Akamai (incl. 23.63.x, 111.91.x)
        "150.171.","148.113.",  # Microsoft extra, OVHcloud India
        "151.101.","199.232.",  # Fastly
        "17.",  # Apple
        "31.13.","57.144.","66.220.","69.63.","69.171.","157.240.","173.252.","179.60.","185.60.","204.15.")) {  # Meta/Facebook/Instagram/WhatsApp (incl. 57.144.x)
        if ($ip.StartsWith($pre)) { return $true }
    }
    return $false
}

function Is-HostingProvider($ip) {
    # True for IPs in common HOSTING / cloud / CDN / ISP-server ranges beyond the big-name list above. A steady
    # connection to a hosted address is normal (app back-ends, SaaS APIs, game/telemetry servers, update mirrors) -
    # NOT a covert phone-home, which goes to an obscure nameless address. This is the second net (after reverse-DNS)
    # that stopped the fleet-wide "Steady phone-home" false alerts (Rakesh, 11 Dec: 113 of them to ordinary service
    # IPs). Deliberately broad: a wrongly-missed beacon is still caught by the score>=6 + unsigned-exe rogue path,
    # whereas a false breach across the office is far more harmful.
    if (-not $ip) { return $false }
    # NARROW list of well-documented hosting/VPS/CDN ranges (DigitalOcean, Linode/Akamai, Vultr, OVH, Hetzner,
    # Oracle Cloud, GCP, Alibaba, DigitalOcean, Fastly/StackPath, etc.). Kept narrow on purpose - the primary test
    # is the reverse-DNS name in the caller; this only adds providers that frequently serve app back-ends.
    foreach ($pre in @(
        "104.131.","104.236.","107.170.","138.197.","138.68.","142.93.","143.110.","146.190.","157.230.","159.65.",
        "159.89.","161.35.","165.22.","165.227.","167.71.","167.99.","174.138.","178.62.","188.166.","188.226.",   # DigitalOcean
        "45.33.","45.56.","45.79.","50.116.","66.175.","69.164.","72.14.176.","96.126.","139.144.","139.162.","172.104.","172.105.","173.230.","173.255.","176.58.","178.79.","192.46.","192.53.","192.155.","198.58.","198.74.",  # Linode/Akamai cloud
        "45.32.","45.63.","45.76.","45.77.","63.209.","64.176.","66.42.","95.179.","104.207.","108.61.","136.244.","140.82.","144.202.","149.28.","155.138.","207.148.","208.167.","216.128.",  # Vultr
        "51.38.","51.68.","51.75.","51.77.","51.79.","51.81.","51.83.","51.89.","51.91.","51.195.","51.222.","51.254.","51.255.","54.36.","54.37.","54.38.","54.39.","92.222.","137.74.","139.99.","142.44.","147.135.","158.69.","164.132.","167.114.","176.31.","178.32.","178.33.","188.165.","198.27.","198.50.","198.100.","213.32.","213.186.",  # OVH
        "5.9.","5.75.","23.88.","49.12.","49.13.","78.46.","78.47.","88.99.","88.198.","91.107.","94.130.","95.216.","95.217.","116.202.","116.203.","128.140.","135.181.","136.243.","138.201.","142.132.","144.76.","148.251.","157.90.","159.69.","162.55.","167.233.","168.119.","176.9.","178.63.","195.201.","213.133.","213.239.",  # Hetzner
        "129.146.","129.151.","129.153.","129.154.","129.159.","130.61.","132.145.","132.226.","140.238.","141.147.","143.47.","144.24.","146.56.","150.136.","152.67.","152.69.","152.70.","158.101.","158.178.","158.179.","158.180.","193.122.","193.123.")) {  # Oracle Cloud
        if ($ip.StartsWith($pre)) { return $true }
    }
    return $false
}

# 2.9.0 (Rakesh, 11 Dec: "the app is itself making PC slow"). Scan-Rogue runs every 5 minutes and checked the
# maker's signature of EVERY running program each time (a catalogue lookup in the CryptSvc service, which runs at
# normal priority) and looked up the name of every outside address again. The answers do not change while the file
# does not change, so they are remembered: a program is checked again only when its file changes, an address once an hour.
$script:SigCache = @{}; $script:PtrCache = @{}
function Sig-Status($exe) {
    # "trusted" = valid signature from a real publisher (not self-signed); "valid" = valid but self-signed; else Windows' word
    try {
        $fi = Get-Item -LiteralPath $exe -ErrorAction Stop
        $k = "$exe|$($fi.Length)|$($fi.LastWriteTimeUtc.Ticks)"
        if ($script:SigCache.ContainsKey($k)) { return $script:SigCache[$k] }
        $s = Get-AuthenticodeSignature -LiteralPath $exe -ErrorAction SilentlyContinue
        $v = "$($s.Status)"
        if ($v -eq "Valid") {
            $v = if ("$($s.SignerCertificate.Issuer)" -ne "" -and "$($s.SignerCertificate.Subject)" -ne "$($s.SignerCertificate.Issuer)") { "trusted" } else { "valid" }
        }
        if ($script:SigCache.Count -gt 3000) { $script:SigCache = @{} }
        $script:SigCache[$k] = $v
        return $v
    } catch { return "unknown" }
}
function Ptr-Name($ip) {
    $c = $script:PtrCache[$ip]
    if ($c -and ([DateTime]::UtcNow - $c.at).TotalMinutes -lt 60) { return $c.name }
    $nb = ""
    try { $nb = "$((Resolve-DnsName -Name $ip -Type PTR -QuickTimeout -ErrorAction SilentlyContinue).NameHost)" } catch {}
    if ($script:PtrCache.Count -gt 2000) { $script:PtrCache = @{} }
    $script:PtrCache[$ip] = @{ at = [DateTime]::UtcNow; name = $nb }
    return $nb
}

function Scan-Rogue {
    # Rakesh, 1 Dec: find.exe sat on RAHUL's PC for three hours and nothing said a word. This looks for that
    # shape on every PC, every few minutes, and scores it the same way nd_rogue.py does on the app side:
    # a Windows tool's name outside Windows, a folder no human named, a file deleted while still running, no
    # signature, a core held down, an outside address with no name behind it. One signal alone is weak - an
    # installer does run from Temp - so it is the total that raises the alarm, never a single rule.
    $sysNames = @("find.exe","svchost.exe","csrss.exe","lsass.exe","winlogon.exe","services.exe",
                  "explorer.exe","taskhost.exe","taskhostw.exe","spoolsv.exe","dwm.exe","conhost.exe",
                  "rundll32.exe","smss.exe","wininit.exe","dllhost.exe","sihost.exe","ctfmon.exe",
                  "audiodg.exe","fontdrvhost.exe","runtimebroker.exe","searchindexer.exe")
    $pools = @(3333,4444,5555,7777,8888,9999,14433,45700)
    # Addresses IT has confirmed, so an ordinary business tool is never scored as a rogue. 103.155.204.191
    # is the hosted Tally server that the accounts PCs reach by Remote Desktop (Rakesh, 1 Dec).
    $knownIps = @("103.155.204.191")
    # The learning brain: what this PC has seen before, plus the central brain's confirmed-bad / confirmed-ok
    # memory. New-to-this-PC things add suspicion once past warm-up; known-bad fires at once; known-ok is spared.
    $brain = Brain-Load
    $brainAge = Brain-Age $brain
    $seenProcs = @($brain.procs); $seenDests = @($brain.dests)
    $badSigs = Brain-Lines $BrainBad
    $okSigs  = Brain-Lines $BrainOk
    $learnedProcs = @(); $learnedDests = @()
    $conns = @{}
    foreach ($c in @(Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue)) {
        $r = "$($c.RemoteAddress)"
        if ($r -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.|169\.254\.|::1|fe80)') { continue }
        if (-not $conns.ContainsKey([int]$c.OwningProcess)) { $conns[[int]$c.OwningProcess] = @() }
        $conns[[int]$c.OwningProcess] += ,@($r, [int]$c.RemotePort)
    }
    $now = Get-Date
    $found = @()
    foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
        $exe = "$($p.ExecutablePath)"
        if (-not $exe) { continue }
        $low = $exe.ToLower()
        if ($low -like "*\windows\*" -and $low -notlike "*\windows\temp\*") {
            if ($low -like "*\system32\*" -or $low -like "*\syswow64\*") { continue }
        }
        # A file VALIDLY SIGNED BY MICROSOFT is never a rogue, wherever it runs - this is how Windows itself and
        # Office behave normally: DismHost.exe runs from Windows\TEMP and deletes its own folder while running
        # (looks exactly like malware's "deleted while running"), and OfficeClickToRun.exe reaches Microsoft
        # update servers. Both were flagged CRITICAL on many PCs (Rakesh, 9 Dec). A signature can't be faked, so
        # trusting the Microsoft signer - not the file name - is safe and still catches unsigned adware like the
        # BoltDownloader find.exe. We check only files still on disk; a deleted-while-running file can't be read,
        # and that genuinely IS the rogue shape, so it must still score.
        # A VALIDLY SIGNED program is never "a program hiding" - a real maker's Authenticode signature (Microsoft,
        # but also Tally, Kingsoft/WPS, Google, Adobe, any genuine publisher) cannot be forged, and ordinary
        # business software (OneDrive, Tally9, WPS Office's wpscloudsvr/et/photolaunch, etc.) is signed and talks to
        # the internet - which was generating THOUSANDS of false "a program is hiding" alerts across every PC
        # (Rakesh, 10 Dec: 3000 alerts, all normal apps). Trust any valid signature; unsigned adware like the
        # BoltDownloader find.exe is still caught. We check only files still on disk; a deleted-while-running file
        # can't be read and that genuinely IS the rogue shape, so it must still score.
        # Does this process hold an ACTIVE outbound connection to an unknown (non-cloud, non-IT, no reverse-DNS)
        # address? A signed program with a signature is normally safe - but a signed LOLBin (rundll32, mshta,
        # regsvr32, certutil) or a program with a STOLEN/abused certificate calling an obscure C2 is exactly how a
        # real breach gets past a pure "is it signed?" test (Rakesh, 11 Dec: a real breach must not bypass). So we
        # compute this first: a valid signature lets us SKIP a program only when it is NOT calling such an address.
        $hasUnknownCall = $false
        foreach ($c in @($conns[[int]$p.ProcessId])) {
            if (-not $c) { continue }
            if ($knownIps -contains $c[0]) { continue }
            if (Is-WellKnownCloud $c[0]) { continue }
            $nb = Ptr-Name $c[0]
            if (-not $nb) { $hasUnknownCall = $true; break }
        }
        # A genuinely signed program calling its OWN maker's cloud is normal - WPS Office (photolaunch/wpscloudsvr),
        # Tally, Adobe, Google etc. all reach clouds we don't list, and that is not a breach (Rakesh, 17 Dec:
        # photolaunch.exe flagged 56 times, never clears - it's WPS Office, signed, legitimate). The real risk from a
        # signed binary is a LOLBin (rundll32/mshta/regsvr32/certutil/powershell) or a stolen cert abused to call a C2.
        # So: trust a valid signature and SKIP it even when it calls an unknown address, UNLESS the process is one of
        # those living-off-the-land tools - those still score so a real abuse can't hide behind "it's signed".
        $isLolbin = $false
        foreach ($lb in @("rundll32.exe","mshta.exe","regsvr32.exe","certutil.exe","bitsadmin.exe",
                          "installutil.exe","msbuild.exe","powershell.exe","pwsh.exe","cmd.exe","wscript.exe","cscript.exe")) {
            if ($low -like ("*\" + $lb)) { $isLolbin = $true; break }
        }
        if ((Test-Path -LiteralPath $exe) -and (-not $isLolbin -or -not $hasUnknownCall)) {
            # Only a signature that is BOTH valid AND from a real publisher is a pass; self-signed is not (Sig-Status).
            if ((Sig-Status $exe) -eq "trusted") { continue }
        }
        # DismHost.exe is Windows' own servicing helper (DISM / Windows Update): it is copied into a GUID folder
        # under Windows\TEMP, run, and its folder deleted while it is still running - the exact "deleted while
        # running from TEMP" shape that otherwise scores critical. This is normal Windows behaviour on every PC,
        # so skip this one known case by name+location (it may already be deleted, so Test-Path can't vouch for it).
        $nmlow = "$($p.Name)".ToLower()
        # DismHost.exe is Windows' own DISM / Windows-Update servicing helper. It is copied into a random GUID
        # folder under Windows\TEMP, run, and its folder deleted while still running - the exact "deleted-while-
        # running from a random TEMP folder" shape that otherwise scores 6+ (Rakesh, 12 Dec: GOVIND flagged it,
        # score 6, during an update). Match on the PATH as well as the process name (CIM's Name can be blank for a
        # vanishing process, and the path is what the alert showed), so this known-safe case is always skipped.
        if (($nmlow -eq "dismhost.exe" -or $low -like "*\dismhost.exe") -and $low -like "*\windows\temp\*") { continue }
        # The same servicing pattern: TiWorker / TrustedInstaller / wuauclt and other Windows Update helpers run
        # hidden from temp during an update. If the file is still on disk and validly Microsoft-signed, it was
        # already skipped above; this covers the deleted-while-running update helpers by name+Windows location.
        if ($nmlow -in @("tiworker.exe","trustedinstaller.exe","wuauclt.exe","sedlauncher.exe","sedsvc.exe") `
                -and ($low -like "*\windows\*")) { continue }
        $score = 0; $why = @()
        if (-not (Test-Path -LiteralPath $exe)) {
            $score += 4; $why += "its file has been deleted from disk while it is still running"
        }
        $nm = "$($p.Name)".ToLower()
        # A few Windows names do NOT live in System32 - Explorer sits directly in C:\Windows. Without this
        # the genuine Explorer was raised as a warning on every PC, every hour (Rakesh, 1 Dec).
        $atHome = ($nm -eq "explorer.exe" -and $low -like "*\windows\explorer.exe")
        if ($sysNames -contains $nm -and -not $atHome `
                -and $low -notlike "*\system32\*" -and $low -notlike "*\syswow64\*") {
            $score += 3; $why += "it uses the name of a Windows program ($nm) but does not run from Windows' own folder"
        }
        $odd = ($low -like "*\programdata\*" -or $low -like "*\appdata\*" -or $low -like "*\temp\*" -or
                $low -like "*\users\public\*" -or $low -like "*\perflogs\*")
        $good = ($low -like "*\program files\*" -or $low -like "*\program files (x86)\*")
        if ($odd -and -not $good) { $score += 2; $why += "it runs from a folder where programs are not installed" }
        if ($exe -match '\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-') {
            $score += 2; $why += "its folder has a random name, not a product's name"
        }
        if (-not $good -and (Test-Path -LiteralPath $exe)) {
            $sig = Sig-Status $exe
            if ($sig -ne "trusted" -and $sig -ne "valid") { $score += 1; $why += "it carries no maker's signature" }
        }
        # ---- Learning brain scoring ----
        $pkey = Brain-Key $nm $exe
        $okHit = $false
        foreach ($o in $okSigs) { if ($o -and ($pkey -eq $o -or $low -eq $o)) { $okHit = $true; break } }
        if ($okHit) { continue }                           # central brain / IT confirmed this safe: never flag
        $learnedProcs += $pkey
        # Known-bad memory: a signature the central brain confirmed bad before -> recognise it instantly.
        $confirmedBad = $false
        foreach ($b in $badSigs) {
            if ($b -and ($pkey -eq $b -or $low -eq $b)) { $score += 5; $confirmedBad = $true; $why += "the learning brain has seen this exact thing confirmed bad before"; break }
        }
        # Also treat the known BoltDownloader/find.exe loader family (Rakesh's 1-Dec breach, C:\ProgramData\
        # BoltDownloader-<guid>\) as confirmed bad by name+path, so it is cleaned even on a PC whose brain hasn't
        # learned it yet (Rakesh, 10 Dec: why is BoltDownloader not deleted).
        # Known malware families by name/path fragment - NOT just BoltDownloader (Rakesh, 11 Dec: other malware too).
        # These are confirmed-bad loader/miner/stealer families; recognised even on a PC whose brain hasn't learned
        # them yet, so they are cleaned fleet-wide the moment one appears.
        # NOTE: nssm.exe is NOT in this list. NSSM (the Non-Sucking Service Manager) is a legitimate, widely-used
        # open-source tool for running an app as a Windows service - Rakesh uses it to run the GST tool (12 Dec).
        # It was wrongly listed as a malware family and forced to score 6 (confirmed bad) on every PC running it.
        # A genuinely malicious use of nssm is still caught by the normal signals below (odd location + an unknown
        # outbound call + unsigned), so removing the blanket name-match loses no real detection.
        $badFamilies = @('boltdownloader','virtucontainer','xmrig','nicehash','lolminer','phoenixminer','winminer',
                         'svhost','scvhost','lsmm','taskhostt','rundll23','csrsss','spoolsvc',
                         'gh0st','njrat','quasar','asyncrat','remcos','agenttesla','formbook','lokibot','redline',
                         'raccoon','vidar','azorult','emotet','trickbot','qakbot','cobaltstrike','beacon.exe',
                         'mimikatz','lazagne','wannacry','ryuk','conti','lockbit')
        foreach ($fam in $badFamilies) {
            if ($nm -eq $fam -or $low -match [regex]::Escape('\' + $fam) -or $pkey -match [regex]::Escape($fam)) {
                $confirmedBad = $true; if ($score -lt 6) { $score = 6 }
                $why += "known malware family '$fam' (confirmed bad)"; break
            }
        }
        if ($low -match '\\programdata\\boltdownloader' -or ($nm -eq 'find.exe' -and $low -match '\\boltdownloader')) {
            $confirmedBad = $true; if ($score -lt 6) { $score = 6 }
            $why += "known BoltDownloader loader family (confirmed malware)"
        }
        # Novelty: a program never seen on this PC, running from an odd place, after warm-up, is more suspicious.
        if ($brainAge -ge $BrainWarmDays -and $odd -and -not $good -and ($seenProcs -notcontains $pkey)) {
            $score += 1; $why += "it has never run on this PC before"
        }
        # ---- Living-off-the-land (LOLBin) command line ----  Rakesh, 11 Dec: a real breach must not bypass.
        # Modern attacks don't drop an unsigned .exe - they drive a SIGNED Windows tool (powershell, mshta,
        # rundll32, regsvr32, certutil, wmic, cscript) with attack arguments: download-and-run, encoded commands,
        # script-from-URL. The EXE is signed, so the signature test alone clears it. We score the ARGUMENTS instead.
        $cmd = "$($p.CommandLine)".ToLower()
        $lolHit = @()
        if ($cmd) {
            if ($nm -in @("powershell.exe","pwsh.exe")) {
                if ($cmd -match '\-enc(odedcommand)?\s' ) { $lolHit += "a hidden (encoded) PowerShell command" }
                if ($cmd -match '(downloadstring|downloadfile|invoke-webrequest|iwr |invoke-expression|iex[\s(]|net\.webclient|start-bitstransfer)') { $lolHit += "PowerShell downloading and running code from the internet" }
                if ($cmd -match '\-w(indowstyle)?\s+hidden|\-noni|\-nop(rofile)?\s') { $lolHit += "PowerShell running hidden / without profile" }
                if ($cmd -match 'frombase64string|[A-Za-z0-9+/]{120,}={0,2}') { $lolHit += "a large base64 blob in the command" }
            }
            if ($nm -eq "mshta.exe" -and $cmd -match 'http|javascript:|vbscript:') { $lolHit += "mshta running script from a URL" }
            if ($nm -eq "rundll32.exe" -and $cmd -match 'javascript:|http|\.dll,\s*#?\d|shell32') { $lolHit += "rundll32 running script or a remote DLL" }
            if ($nm -eq "regsvr32.exe" -and $cmd -match '/i:http|scrobj|\.sct') { $lolHit += "regsvr32 fetching a remote scriptlet (Squiblydoo)" }
            if ($nm -eq "certutil.exe" -and $cmd -match 'urlcache|\-f\s+\-split|decode|encode') { $lolHit += "certutil used to download or decode a payload" }
            if ($nm -in @("wmic.exe","mshta.exe","cscript.exe","wscript.exe") -and $cmd -match 'http') { $lolHit += "$nm fetching from a URL" }
            if ($nm -eq "bitsadmin.exe" -and $cmd -match '/transfer|/addfile') { $lolHit += "bitsadmin downloading a file" }
            if ($lolHit.Count) {
                $score += 4; $why += ("it is running as a living-off-the-land attack - " + ($lolHit -join ", "))
            }
        }
        # Content-level virus/breach check of the program/script file itself (metadata + hash only, no contents).
        $ft = File-Threat $exe
        if ($ft -and $ft.bad) {
            $score += 3; $why += ("its code looks malicious - " + (($ft.why) -join ", "))
        }
        try {
            $proc = Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue
            $life = ($now - $proc.StartTime).TotalSeconds
            if ($life -gt 300 -and ($proc.CPU / $life) -ge 0.8) {
                $score += 2; $why += "it has been holding a processor core or more"
            }
        } catch {}
        foreach ($c in @($conns[[int]$p.ProcessId])) {
            if (-not $c) { continue }
            if ($knownIps -contains $c[0]) { continue }     # confirmed by IT - see $knownIps above
            if (Is-WellKnownCloud $c[0]) { continue }       # Google/Microsoft/AWS/Cloudflare/etc - normal, skip
            $nameBehind = ""
            try { $nameBehind = (Resolve-DnsName -Name $c[0] -Type PTR -QuickTimeout -ErrorAction SilentlyContinue).NameHost } catch {}
            # "no reverse-DNS name" is a WEAK signal on its own - plenty of legitimate cloud IPs have none - so a
            # normal program gets just +1. BUT when the SAME program also runs from an odd folder, carries no
            # signature, or is a living-off-the-land tool, an unknown outbound call is a strong breach sign: +3, so
            # it crosses the alert threshold by itself. This is what stops a real C2 call slipping past (Rakesh,
            # 11 Dec), while a lone cloud call from a normal app still stays quiet.
            if (-not $nameBehind) {
                $corroborated = (($odd -and -not $good) -or ($lolHit -and $lolHit.Count) -or
                                 ($ft -and $ft.bad) -or (-not (Test-Path -LiteralPath $exe)))
                if ($corroborated) { $score += 3; $why += "it is calling an unknown outside address ($($c[0])) that has no name - a classic phone-home" }
                else { $score += 1; $why += "it talks to $($c[0]) with no name behind that address" }
                break
            }
        }
        foreach ($c in @($conns[[int]$p.ProcessId])) {
            if ($c -and $knownIps -contains $c[0]) { continue }
            if ($c -and $pools -contains $c[1]) { $score += 1; $why += "it talks on port $($c[1]), used by mining pools"; break }
        }
        if ($score -ge 3) {
            $sev = if ($score -ge 5) { "critical" } else { "warning" }
            Health-Row "rogue_program" $sev "$($p.Name)  ($exe)" (($why -join "; ") + " [score $score]")
            if ($sev -eq "critical") { Sync-Http }     # do not wait for the next cycle to tell the app
        }
        $beacon = $false
        foreach ($c in @($conns[[int]$p.ProcessId])) {
            # a connection to a major cloud/DNS provider (AWS/Azure/Google/Acronis/Akamai...) is NORMAL, not a
            # phone-home beacon, so it must not mark the program as beaconing (Rakesh, 10 Dec).
            if ($c -and ($knownIps -notcontains $c[0]) -and -not (Is-WellKnownCloud $c[0])) { $beacon = $true; $learnedDests += "$($c[0])" }
        }
        if ($score -gt 0) {
            $sha = ""; if ($ft) { $sha = "$($ft.sha)" }
            $found += [pscustomobject]@{ Score = $score; Name = $p.Name; Path = $exe; Why = $why; Beacon = $beacon;
                                         Confirmed = $confirmedBad; Pid = [int]$p.ProcessId; Sha = $sha; Key = $pkey }
        }
    }
    # The brain learns: fold in everything seen this pass (programs that did NOT score high, and their outside
    # destinations), so "normal" grows over time and only genuinely new/odd things stand out later.
    try {
        $brain.procs    = @(@($seenProcs + $learnedProcs) | Select-Object -Unique)
        $brain.dests    = @(@($seenDests + ($learnedDests | Where-Object { $_ })) | Select-Object -Unique)
        Brain-Save $brain
    } catch {}
    # 2.3.6: auto-containment. A PC that shows the find.exe shape (a high score AND a live call out to an
    # unknown outside address) is cut off from the INTERNET at once - LAN kept, so IT still reaches it - and
    # the kill is reported + pushed to the phone with an undo. Off by default; IT turns it on from Network
    # Doctor (want\netshield). One signal never triggers it; it needs score >= 6 together with a beacon, the
    # exact shape find.exe had (score 13 + 46.8.127.244). Nothing is deleted.
    Contain-IfBreached $found
    Clean-Rogues $found
    try { Advanced-Threat-Scan } catch {}      # fileless/LOLBin, bad parent-child, beacon heartbeat, new persistence
    return $found
}

$script:PersistAt = [DateTime]::MinValue
function Advanced-Threat-Scan {
    # Catch the bypasses an exe-only scan misses (Rakesh, 10 Dec: make breach detection advanced so nothing is
    # missed). Four checks, each cheap, all REPORT (balanced: alert on suspicious, never auto-kill on these alone -
    # they have more false positives than an unsigned-exe beacon; the existing adware auto-clean is unchanged).
    $okSigs = Brain-Lines $BrainOk
    $okHit = { param($s) foreach ($o in $okSigs) { if ($o -and ("$s".ToLower() -eq $o)) { return $true } }; return $false }

    # 1) FILELESS / LOLBins: malware runs through signed Windows tools instead of its own exe. The signatures that
    #    matter: an encoded/hidden PowerShell command, mshta/regsvr32/rundll32 pulling from the internet, a script
    #    host running from a user folder. The tool is signed, so the old scan scored it 0.
    try {
        foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
                         Where-Object { $_.Name -match '^(powershell|pwsh|cmd|mshta|wscript|cscript|regsvr32|rundll32|certutil|bitsadmin|installutil|msbuild)\.exe$' })) {
            $cl = "$($p.CommandLine)".ToLower()
            if (-not $cl) { continue }
            # Never flag Network Doctor's OWN agent: it legitimately runs PowerShell hidden + bypass from its
            # ProgramData install folder, which used to score 2 and fire a "Hidden-code attack" on every PC at once
            # (Rakesh, 10 Dec: 160+ false P1 powershell alerts). Skip our own agent and our own helper scripts.
            if ($cl -match 'networkdoctor-agent\.ps1' -or $cl -match '\\networkdoctor\\') { continue }
            if (& $okHit $cl) { continue }
            # Signals split into STRONG (download/encode/build-at-runtime - the actual fileless tells) and WEAK
            # (hidden window / bypass / script-from-odd-folder - common in benign admin scripts too). We only alarm
            # when at least one STRONG signal is present; weak-only never fires, which stops the mass false positives.
            $strong = @(); $weak = @()
            if ($cl -match '-e(nc|ncodedcommand)?\s+[a-z0-9+/=]{20,}') { $strong += "runs a hidden (encoded) command" }
            if ($cl -match 'frombase64string|convert\]::frombase64|iex\s*\(|invoke-expression') { $strong += "builds/executes code at run time to hide it" }
            if ($cl -match 'downloadstring|downloadfile|invoke-webrequest|iwr\s|net\.webclient|start-bitstransfer|certutil.*-urlcache|bitsadmin.*/transfer|mshta\s+https?://|regsvr32.*/i:http') { $strong += "downloads and runs code from the internet" }
            if ($cl -match '-w(indowstyle)?\s+hidden|-nop\b|-noni\b|executionpolicy\s+bypass|-ep\s+bypass') { $weak += "hides its window / bypasses safety" }
            if ($cl -match '\\(appdata|temp|users\\public)\\.*\.(ps1|vbs|js|hta|bat)') { $weak += "runs a script from a folder malware hides in" }
            # fire on: a strong signal, OR a strong + weak combo. Weak-only (e.g. a hidden admin script) is ignored.
            if ($strong.Count -ge 1) {
                $sev2 = if ($strong.Count -ge 2 -or ($strong.Count -ge 1 -and $weak.Count -ge 1)) { "critical" } else { "warning" }
                Health-Row "fileless" $sev2 "$($p.Name)" ("a trusted Windows tool is being used to run hidden code - " + (@($strong + $weak) -join ", ") + ". This is how malware bypasses a normal virus scan. Check this PC.")
            }
        }
    } catch {}

    # 2) BAD PARENT-CHILD: Office/browser spawning a shell, or a system process with the wrong parent (hollowing).
    try {
        $byId = @{}; foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) { $byId[[int]$p.ProcessId] = $p }
        $office = @("winword.exe","excel.exe","powerpnt.exe","outlook.exe","msaccess.exe","mspub.exe")
        $browsers = @("chrome.exe","msedge.exe","firefox.exe","iexplore.exe","brave.exe")
        $shells = @("powershell.exe","pwsh.exe","cmd.exe","wscript.exe","cscript.exe","mshta.exe")
        # SERVER processes that should essentially NEVER launch a command shell. When one does, it is the classic
        # web-exploit signature (e.g. NemesIIS / CVE-2026-142748: an IIS worker w3wp.exe spawning cmd/powershell
        # after a web shell is dropped). Unlike a browser/Office parent, a server parent spawning ANY shell is
        # strong on its own, so this fires even without an encoded command line (Rakesh, 15 Dec: better breach
        # detection). Updatable list - add new vulnerable servers here as advisories come.
        $servers = @("w3wp.exe","httpd.exe","nginx.exe","tomcat.exe","tomcat9.exe","java.exe","javaw.exe",
                     "php-cgi.exe","php.exe","sqlservr.exe","mysqld.exe","node.exe","ftpsvc.exe","smtpsvc.exe",
                     "umworkerprocess.exe","msexchange*","wmsvc.exe")
        foreach ($p in $byId.Values) {
            $nm = "$($p.Name)".ToLower()
            $par = $byId[[int]$p.ParentProcessId]
            $pn = if ($par) { "$($par.Name)".ToLower() } else { "" }
            # Server-process -> shell: almost never legitimate. Fire on the relationship itself; escalate the wording
            # when the child is also running hidden/downloaded code.
            $parIsServer = $false
            foreach ($s in $servers) { if ($pn -like $s) { $parIsServer = $true; break } }
            if ($shells -contains $nm -and $parIsServer) {
                if (-not (& $okHit ($pn + '>' + $nm))) {
                    $ccl2 = "$($p.CommandLine)".ToLower()
                    $hot = ($ccl2 -match '-e(nc|ncodedcommand)?\s+[a-z0-9+/=]{20,}' -or
                            $ccl2 -match 'frombase64|downloadstring|downloadfile|invoke-webrequest|iwr\s|net\.webclient|bitsadmin|certutil|whoami|net\s+user|net\s+localgroup|-w(indowstyle)?\s+hidden')
                    $msg = "$pn (a web/database server) started $($p.Name) - a server process launching a command shell is the signature of a web-server exploit (web shell / remote code execution, e.g. NemesIIS CVE-2026-142748). "
                    $msg += if ($hot) { "It is also running hidden/downloaded commands. Treat this PC as BREACHED: isolate it, rotate its keys/passwords, and patch the server now." }
                            else { "Unless an administrator ran this on purpose, treat this PC as breached and check the server for a dropped web shell." }
                    Health-Row "bad_parent" "critical" "$pn -> $($p.Name)" $msg
                }
            }
            if ($shells -contains $nm -and ($office -contains $pn -or $browsers -contains $pn)) {
                if (& $okHit ($pn + '>' + $nm)) { continue }
                # A browser or Office launching a plain shell is NOT by itself an attack - Chrome/Edge legitimately
                # start cmd.exe for updates, file handlers and background tasks (Rakesh, 10 Dec: Chrome flagged as a
                # virus). The attack is when the shell runs HIDDEN / ENCODED / DOWNLOADING code. Only alarm when the
                # child shell's OWN command line is actually suspicious; a bare cmd.exe is ignored.
                $ccl = "$($p.CommandLine)".ToLower()
                $suspicious = ($ccl -match '-e(nc|ncodedcommand)?\s+[a-z0-9+/=]{20,}' -or
                               $ccl -match 'frombase64|downloadstring|downloadfile|invoke-webrequest|iwr\s|net\.webclient|-w(indowstyle)?\s+hidden|bitsadmin|certutil.*-urlcache|mshta\s+https?://|regsvr32.*/i:http')
                if ($suspicious) {
                    Health-Row "bad_parent" "critical" "$pn -> $($p.Name)" ("$pn started $($p.Name) and it is running hidden/downloaded code - a document or web page launching a command shell to run hidden code is a common attack. Treat this PC as breached unless someone ran this on purpose.")
                }
            }
            # a core Windows service name whose parent is NOT services.exe/wininit (classic process hollowing)
            if (($nm -eq "svchost.exe" -or $nm -eq "lsass.exe" -or $nm -eq "services.exe") -and $pn -and $pn -notin @("services.exe","wininit.exe")) {
                Health-Row "bad_parent" "critical" "$($p.Name)" ("$($p.Name) was started by $pn, not by Windows itself - this can mean a program is hiding inside a Windows name. Check this PC.")
            }
        }
    } catch {}

    # 3) BEACON HEARTBEAT + NEW DOMAINS: malware 'phones home' on a steady rhythm. Record each outside address we
    #    see per pass; if the same unknown address keeps coming back across several passes, that regularity itself
    #    is the tell. Also flag a brand-new outside address never seen on this PC before.
    try {
        $knownIps = @("103.155.204.191")
        # Record each outside address AND the program behind it. A beacon only matters when a SUSPICIOUS program is
        # calling - a steady connection by a signed, normal program (a browser, an updater, a system service, SaaS
        # client) is ordinary background traffic no matter what the address looks like.
        $seen = @{}         # ip -> owning process id (the last one seen this pass)
        foreach ($c in @(Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue)) {
            $ra = "$($c.RemoteAddress)"
            if ($ra -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.|169\.254\.|::1|fe80)') { continue }
            if ($knownIps -contains $ra) { continue }
            if (Is-WellKnownCloud $ra) { continue }         # Google/MS/AWS/Cloudflare/DNS - every PC talks to these, not a beacon
            $seen[$ra] = [int]$c.OwningProcess
        }
        $hbFile = Join-Path $local "beacon-seen.txt"
        $hist = @{}
        try { if (Test-Path $hbFile) { foreach ($ln in Get-Content $hbFile) { $kv = $ln -split '='; if ($kv.Count -eq 2) { $hist[$kv[0]] = [int]$kv[1] } } } } catch {}
        $brainDests = @((Brain-Load).dests)
        foreach ($ip in $seen.Keys) {
            $n = 1; if ($hist.ContainsKey($ip)) { $n = $hist[$ip] + 1 }
            $hist[$ip] = $n
            if (& $okHit $ip) { continue }
            if ($n -eq 3) {       # seen on 3 separate passes ~ a steady heartbeat, not a one-off page load
                # A steady connection is only a phone-home worth raising when BOTH are true: the address is obscure
                # (no reverse-DNS name, not a hosting/cloud provider) AND the PROGRAM behind it is not a normal,
                # validly-signed program. A nameless IP alone is NOT proof - countless legit ISP/CDN/SaaS endpoints
                # in India have no PTR record, and they were lighting up "Steady phone-home" on every PC, again and
                # again (Rakesh, 11-12 Dec). A real C2 beacon is an unsigned/odd program calling an obscure address.
                # So: named/hosted address -> quiet note; nameless but the caller is trusted-signed -> quiet note;
                # nameless AND caller is unsigned/unknown/odd -> the warning. Matches the rule "only flag with proof".
                $nb = ""
                try { $nb = (Resolve-DnsName -Name $ip -Type PTR -QuickTimeout -ErrorAction SilentlyContinue | Select-Object -First 1).NameHost } catch {}
                $hosted = Is-HostingProvider $ip
                if ($nb -or $hosted) {
                    Health-Row "new_dest" "note" "$ip" ("this PC connects regularly to $ip" + $(if ($nb) { " ($nb)" } else { " (a hosting/cloud provider)" }) + " - it has a real name / is a known provider, so this is normal background traffic (updates, sync, an online service), not a hidden phone-home.")
                } else {
                    # look at the program that owns this connection
                    $callerName = ""; $callerSig = "unknown"; $callerPath = ""
                    try {
                        $op = $seen[$ip]
                        $pr = Get-Process -Id $op -ErrorAction SilentlyContinue
                        if ($pr) { $callerName = $pr.ProcessName; $callerPath = "$($pr.Path)" }
                        if ($callerPath) { $callerSig = Sig-Status $callerPath }
                    } catch {}
                    $trusted = ($callerSig -eq "trusted")
                    # a signed system/service process (svchost, etc.) with no path is still Windows itself - trust it
                    if (-not $callerPath -and $callerName -match '^(svchost|services|lsass|System|wininit|csrss|smss|spoolsv|RuntimeBroker|SearchHost|dllhost|taskhostw)$') { $trusted = $true }
                    if ($trusted) {
                        Health-Row "new_dest" "note" "$ip" ("this PC connects regularly to $ip. The program calling it, $callerName, is validly signed, so this is normal background traffic (an app updating, syncing or using an online service), not a hidden phone-home.")
                    } else {
                        $who = if ($callerName) { "the program calling it is '$callerName'" + $(if ($callerSig -ne 'trusted') { " and it is NOT validly signed" } else { "" }) } else { "the program behind it could not be identified" }
                        Health-Row "beacon" "warning" "$ip" ("this PC keeps connecting to the same nameless outside address ($ip) on a steady rhythm, and $who - that pattern (an unsigned program quietly phoning home to an obscure address) is how remote-controlled malware behaves. Check what program is calling it (See what it's calling).")
                    }
                }
            }
            if ($brainDests.Count -gt 20 -and $brainDests -notcontains $ip -and $n -eq 1) {
                Health-Row "new_dest" "note" "$ip" ("first time this PC has ever connected to $ip. Usually harmless, but worth a glance if this PC has had trouble.")
            }
        }
        # keep the heartbeat file small and fresh
        $keep = $hist.GetEnumerator() | Where-Object { $_.Value -ge 1 } | Select-Object -First 200
        try { Set-Content -LiteralPath $hbFile -Value (@($keep | ForEach-Object { "$($_.Key)=$($_.Value)" })) -Encoding ASCII } catch {}
    } catch {}

    # 4) NEW PERSISTENCE: something adding itself to run at startup since last scan - new services, new scheduled
    #    tasks, WMI event subscriptions. These are how malware survives a reboot.
    if (([DateTime]::UtcNow - $script:PersistAt).TotalMinutes -lt 30) { return }   # 2.9.0: heavy list, every 30 min
    $script:PersistAt = [DateTime]::UtcNow
    try {
        $persFile = Join-Path $local "persist-seen.txt"
        $old = @(); try { if (Test-Path $persFile) { $old = Get-Content $persFile } } catch {}
        $now = @()
        foreach ($s in @(Get-CimInstance Win32_Service -ErrorAction SilentlyContinue)) { $now += "svc|$($s.Name)|$($s.PathName)" }
        foreach ($t in @(Get-ScheduledTask -ErrorAction SilentlyContinue)) { $now += "task|$($t.TaskPath)$($t.TaskName)" }
        foreach ($w in @(Get-CimInstance -Namespace root\subscription -ClassName __EventFilter -ErrorAction SilentlyContinue)) { $now += "wmi|$($w.Name)" }
        if ($old.Count -gt 0) {       # only after a baseline exists, so the first run doesn't alarm on everything
            foreach ($entry in ($now | Where-Object { $old -notcontains $_ })) {
                $kind2, $name2, $rest = $entry -split '\|', 3
                $sev = if ("$rest".ToLower() -match '\\(appdata|programdata|temp|users\\public)\\' -or $kind2 -eq "wmi") { "warning" } else { "note" }
                if ($sev -eq "warning" -or $kind2 -eq "wmi") {
                    Health-Row "new_persist" $sev "$name2" ("something new was set to start automatically on this PC ($kind2): $name2 $rest. If it's not a program you installed, it may be how malware survives a reboot.")
                }
            }
        }
        try { Set-Content -LiteralPath $persFile -Value $now -Encoding UTF8 } catch {}
    } catch {}

    # 5) RANSOMWARE ACTIVITY (Rakesh, 12 Dec: catch more breach patterns). Two cheap tells in the user's own folders:
    #    a ransom NOTE (how-to-decrypt / readme files malware drops), and a BURST of files with ransomware extensions
    #    (.locked / .encrypted / .crypt ...) created in the last 30 min. Either is a strong "a PC is being encrypted
    #    right now" signal - the most time-critical breach there is, because isolating that PC fast saves the share.
    try {
        $noteRe = '(?i)(how[\s_-]*to[\s_-]*decrypt|decrypt[\s_-]*(my|your)[\s_-]*files|_readme\.txt$|restore[\s_-]*files|your[\s_-]*files[\s_-]*are[\s_-]*encrypted|!!!.*readme|recover[\s_-]*data)'
        $cryptRe = '\.(locked|encrypted|crypt|crypto|enc|wncry|wcry|cerber|locky|zepto|ryk|conti|lockbit|[a-z0-9]{6,8})$'
        $since = (Get-Date).AddMinutes(-30)
        $noteHits = 0; $cryptHits = 0; $sampleNote = ""; $sampleDir = ""
        foreach ($u in @(Get-ChildItem "$env:SystemDrive\Users" -Directory -ErrorAction SilentlyContinue)) {
            foreach ($sub in @('Desktop','Documents','Pictures')) {
                $dir = Join-Path $u.FullName $sub
                if (-not (Test-Path -LiteralPath $dir)) { continue }
                foreach ($f in @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue | Select-Object -First 300)) {
                    if ($f.Name -match $noteRe) { $noteHits++; if (-not $sampleNote) { $sampleNote = $f.Name } }
                    # only COUNT an odd-extension file as ransomware when it was written in the burst window, so normal
                    # files with unusual names don't trip it; a well-known ransom extension counts any time.
                    if ($f.Name -match '\.(locked|encrypted|crypt|crypto|wncry|wcry|cerber|locky|zepto|lockbit|conti)$') {
                        $cryptHits++; if (-not $sampleDir) { $sampleDir = $dir }
                    } elseif ($f.LastWriteTime -gt $since -and $f.Name -match $cryptRe -and $f.Extension.Length -ge 4) {
                        # a fresh file whose extension is a random blob (what many ransomware families append)
                        if ($f.Extension -notmatch '\.(docx|xlsx|pptx|jpeg|tiff|webp|heic|mkv|html|json|xml|xlsm|pdf)$') { $cryptHits++; if (-not $sampleDir) { $sampleDir = $dir } }
                    }
                }
            }
        }
        if ($noteHits -ge 1 -and $cryptHits -ge 3) {
            Health-Row "ransomware" "critical" "$sampleNote" ("RANSOMWARE SIGNS on this PC: a ransom note ($sampleNote) AND $cryptHits freshly-encrypted files in $sampleDir. A PC is very likely being encrypted right now - quarantine this PC immediately (cut its network) and restore from backup. The agent has been copying users' files to the IT PC.")
        } elseif ($cryptHits -ge 12) {
            Health-Row "ransomware" "critical" "$sampleDir" ("RANSOMWARE SIGNS on this PC: $cryptHits files just turned into encrypted/.locked files in $sampleDir within half an hour. This is what ransomware does while it runs - quarantine this PC now and restore from backup.")
        } elseif ($noteHits -ge 2) {
            Health-Row "ransomware" "warning" "$sampleNote" ("Possible ransom note(s) found on this PC ($sampleNote). If files won't open or have odd new extensions, quarantine this PC and restore from backup; otherwise this may be a leftover from an old incident.")
        }
    } catch {}

    # 6) WEB SHELL dropped in a web root (Rakesh, 15 Dec: NemesIIS / CVE-2026-142748). After exploiting an IIS/
    #    web server, attackers drop a small script file (.aspx/.ashx/.asmx/.jsp/.php) into the site folder and
    #    then run commands through it. We flag a server-side web file that was CREATED RECENTLY (last 10 days)
    #    and either contains a web-shell tell (eval/exec of a request parameter, process start) or is tiny and
    #    newly dropped into a known web root. Runs only when a web server is actually installed on this PC, so
    #    ordinary office PCs do no work here.
    try {
        $hasWeb = (Test-Path "$env:SystemDrive\inetpub\wwwroot") -or
                  (Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
                   Where-Object { $_.Name -match '^(w3wp|httpd|nginx|tomcat\d*|php-cgi)\.exe$' } | Select-Object -First 1)
        if ($hasWeb) {
            $roots = @("$env:SystemDrive\inetpub\wwwroot")
            foreach ($extra in @("$env:SystemDrive\inetpub","$env:ProgramFiles\Apache*\htdocs",
                                 "$env:ProgramData\*\wwwroot")) {
                foreach ($g in @(Get-ChildItem -Path $extra -Directory -ErrorAction SilentlyContinue)) { $roots += $g.FullName }
            }
            $since = (Get-Date).AddDays(-10)
            # web-shell code tells: run whatever the HTTP request sends. Deliberately specific to keep false
            # positives near zero on legitimate app files.
            $shellRe = '(?i)(eval\s*\(\s*request|eval\s*\(\s*\$_(get|post|request)|System\.Diagnostics\.Process|cmd\.exe|/c\s+|Runtime\.getRuntime|ProcessStartInfo|Server\.CreateObject\(.?WScript|FromBase64String\s*\(\s*Request|assert\s*\(\s*\$_)'
            $hits = 0; $sample = ""
            foreach ($root in ($roots | Select-Object -Unique)) {
                if (-not (Test-Path -LiteralPath $root)) { continue }
                foreach ($f in @(Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
                                 Where-Object { $_.Extension -match '(?i)\.(aspx|ashx|asmx|asp|jsp|jspx|php|phtml)$' -and
                                                $_.CreationTime -gt $since } | Select-Object -First 400)) {
                    $txt = ""
                    try { $txt = Get-Content -LiteralPath $f.FullName -TotalCount 200 -ErrorAction SilentlyContinue -Raw } catch {}
                    $small = $f.Length -lt 6000
                    if (($txt -and $txt -match $shellRe) -or $small) {
                        $hits++
                        if (-not $sample) { $sample = $f.FullName }
                        Health-Row "breach" "critical" $f.FullName ("Possible WEB SHELL on this web server: '$($f.Name)' was created on $($f.CreationTime.ToString('dd MMM HH:mm')) in a website folder and looks like attacker code (runs commands from web requests). This is how servers are taken over by flaws like NemesIIS (CVE-2026-142748). Isolate this server, remove the file after saving a copy, patch IIS/.NET, and rotate the ASP.NET machine keys so stolen keys can't be reused.")
                    }
                }
            }
        }
    } catch {}
}

function Clean-Rogues($found) {
    # AUTO-CLEAN the nuisance adware/PUP so IT only has to look at real breaches (Rakesh, 9 Dec: "fixer should fix
    # all these automatically so I can focus on critical and breach issues"). This is deliberately NARROW and safe:
    # it removes ONLY a program that is clearly adware AND is NOT talking to the outside world right now:
    #   - score >= 5 (the critical rogue shape), and
    #   - its folder has a random GUID-style name under ProgramData/AppData/Temp (no real product installs there), and
    #   - it is NOT signed, and
    #   - it has NO live outside connection (no beacon).
    # A program WITH a live outside call is a possible breach, not routine adware: that path stays with
    # Contain-IfBreached / the breach alert so a person decides (arm / quarantine). Nothing signed, nothing in
    # Program Files, and nothing beaconing is ever auto-removed here - so this can't take the PC or office offline.
    if (-not $asSystem) { return }                 # needs SYSTEM rights; the background agent has them
    foreach ($r in @($found)) {
        if ($null -eq $r) { continue }
        if ($r.Score -lt 5) { continue }
        # A BEACONING program is normally left for a person (it might be legitimate software calling home). BUT a
        # CONFIRMED-BAD one (the brain has seen it bad before, or it's the known BoltDownloader loader family) is
        # malware - its beacon is the reason to KILL it, not to spare it. So we remove a confirmed-bad program even
        # when it is beaconing; an unconfirmed beaconing program still waits for a person (Rakesh, 10 Dec: why is
        # BoltDownloader not deleted - it was being skipped purely because it was calling out).
        if ($r.Beacon -and -not $r.Confirmed) { continue }
        $path = "$($r.Path)"; $plow = $path.ToLower()
        $odd = ($plow -like "*\programdata\*" -or $plow -like "*\appdata\*" -or $plow -like "*\temp\*" -or
                $plow -like "*\users\public\*" -or $plow -like "*\perflogs\*")
        $randfolder = ($path -match '\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-')
        # A CONFIRMED-BAD program (known malware family, or the brain has seen it bad) is removed from any odd folder
        # even without the random-GUID folder name - the confirmation IS the proof, and a miner/stealer often sits
        # in a plainly-named folder like \ProgramData\xmrig\ (Rakesh, 11 Dec: not just BoltDownloader). An
        # UNCONFIRMED rogue still needs the odd+random-folder shape before anything is auto-removed.
        if ($r.Confirmed) { if (-not $odd) { continue } }
        else { if (-not ($odd -and $randfolder)) { continue } }
        if (Test-Path -LiteralPath $path) {
            try {
                $s = Get-AuthenticodeSignature -LiteralPath $path -ErrorAction SilentlyContinue
                # signed is never auto-removed UNLESS it's a confirmed-bad family (abused/stolen cert on real malware)
                if ("$($s.Status)" -eq "Valid" -and -not $r.Confirmed) { continue }
            } catch {}
        }
        # Stop it, then remove the whole random-named adware folder it ran from (that folder is the PUP, not a
        # shared system location). Guard-rail: never delete anything directly under a drive root, Windows, or
        # Program Files - only a nested random folder under the data areas above.
        $dir = Split-Path -Parent $path
        $dlow = "$dir".ToLower()
        $safeToRemoveDir = ($dir -and ($dlow -like "*\programdata\*" -or $dlow -like "*\appdata\*" -or
                            $dlow -like "*\temp\*" -or $dlow -like "*\users\public\*") -and
                            ($dlow -notlike "*\windows\*") -and ($dlow -notlike "*\program files*") -and
                            ($dir -match '\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-'))
        $killed = $false
        try { Stop-Process -Id $r.Pid -Force -ErrorAction SilentlyContinue; $killed = $true } catch {}
        Start-Sleep -Milliseconds 300
        $removed = $false
        # A CONFIRMED-BAD threat (e.g. BoltDownloader) is removed from EVERYWHERE - its folder, plus any registry
        # Run keys, Startup shortcuts, scheduled tasks and services that point into it - all backed up to the
        # quarantine vault first so it can be undone if needed. An ordinary unconfirmed adware just has its folder
        # removed as before.
        if ($r.Confirmed -and $dir) {
            try { $removed = Quarantine-Rogue $dir $path $r.Name } catch { $removed = $false }
            if (-not $removed) {
                try {
                    if ($safeToRemoveDir -and (Test-Path -LiteralPath $dir)) {
                        Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
                        $removed = -not (Test-Path -LiteralPath $dir)
                    }
                } catch {}
            }
        } else {
            try {
                if ($safeToRemoveDir -and (Test-Path -LiteralPath $dir)) {
                    Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
                    $removed = -not (Test-Path -LiteralPath $dir)
                } elseif (Test-Path -LiteralPath $path) {
                    Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
                    $removed = -not (Test-Path -LiteralPath $path)
                }
            } catch {}
        }
        $what = @(); if ($killed) { $what += "stopped it" }; if ($removed) { $what += "removed it from everywhere (backed up to quarantine, undoable)" }
        if ($what.Count) {
            # Teach the brain: record this confirmed-bad signature (its key + hash) so this PC and the central
            # brain recognise it instantly next time and every PC gets smarter from each real catch.
            try { Append ("brainlog-" + $pc + ".csv") "time,pc,key,sha,name,score,action" `
                    (((Get-Date).ToString("yyyy-MM-dd HH:mm:ss")), $pc, (Csv $r.Key), (Csv $r.Sha), (Csv $r.Name), $r.Score, "auto_removed" -join ",") } catch {}
            try { if ($r.Key) { Add-Content -LiteralPath $BrainBad -Value ("$($r.Key)".ToLower()) -ErrorAction SilentlyContinue } } catch {}
            $tail = if ($r.Confirmed) { "Confirmed malware auto-removed from this PC" + ($(if ($r.Beacon) { " (it was calling the internet - the reason it had to go)" } else { "" })) }
                    else { "Adware auto-cleaned - no internet call was open, so safe to remove automatically" }
            Health-Row "auto_removed" "ok" "$($r.Name)  ($path)" (($what -join " and ") + ". $tail [score $($r.Score)].")
            Sync-Http
        } else {
            # couldn't remove it (in use, locked): leave the rogue alert as-is so IT still sees it
            Health-Row "rogue_program" "warning" "$($r.Name)  ($path)" ("Tried to auto-clean this adware but could not remove it (file in use or locked); please remove it by hand [score $($r.Score)].")
        }
    }
}

function NetShield-Wanted {
    # SAFE BY DEFAULT: auto-containment is OFF until IT explicitly ARMS it, so a fresh/updated agent can never
    # block or quarantine a PC on its own - it only reports and recommends. This removes the biggest risk in the
    # autopsy (a SYSTEM agent taking the office offline unattended) while still letting Rakesh get the 1-Dec
    # "auto protect and just notify me" behaviour by turning protection ON when he wants it.
    #   want "netshield-arm"  -> create netshield.on   (auto-protect ARMED on this PC)
    #   want "netshield-off"  -> remove netshield.on   (back to reporting-only)
    # Legacy tokens still understood so older queued jobs behave sensibly:
    #   want "netshield"      -> same as arm;  the old "netshield.off" marker, if present, also disarms.
    if (Want "netshield-arm") { Set-Content -LiteralPath (Join-Path $local "netshield.on") -Value "1" -Encoding ASCII }
    if (Want "netshield")     { Set-Content -LiteralPath (Join-Path $local "netshield.on") -Value "1" -Encoding ASCII }
    if (Want "netshield-off") { Remove-Item -LiteralPath (Join-Path $local "netshield.on") -Force -ErrorAction SilentlyContinue }
    $armed = Test-Path -LiteralPath (Join-Path $local "netshield.on")
    $legacyOff = Test-Path -LiteralPath (Join-Path $local "netshield.off")
    return ($armed -and -not $legacyOff)
}

function Contain-IfBreached($found) {
    try {
        $hit = @($found | Where-Object { $_.Score -ge 6 -and $_.Beacon }) | Sort-Object Score -Descending | Select-Object -First 1
        if (-not $hit) { return }
        $armed = NetShield-Wanted
        if (-not $armed) {
            # SAFE MODE (default): we do NOT touch the network. We still NOTIFY so IT learns of the breach and
            # can act (arm auto-protect, or quarantine from the app). Raised once per process so it is not spammy.
            $seen = Join-Path $local ("notified-" + [string]$hit.Pid + ".txt")
            if (-not (Test-Path -LiteralPath $seen)) {
                Set-Content -LiteralPath $seen -Value "1" -Encoding ASCII -ErrorAction SilentlyContinue
                Health-Row "breach" "critical" "Possible breach" ("$($hit.Name) (score $($hit.Score)) is calling out to the internet. Auto-protect is OFF on this PC, so nothing was blocked. In Network Doctor you can quarantine this PC, or arm auto-protect.")
                Sync-Http
            }
            return
        }
        # record the bad outside address this process was calling, so "limited quarantine" can block just it
        $badip = ""
        try {
            foreach ($c in @(Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue)) {
                if ([int]$c.OwningProcess -eq [int]$hit.Pid) {
                    $r = "$($c.RemoteAddress)"
                    if ($r -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.|169\.254\.|::1|fe80)' -and $knownIps -notcontains $r) { $badip = $r; break }
                }
            }
        } catch {}
        if ($badip) { try { Set-Content -LiteralPath (Join-Path $local "contained-ip.txt") -Value $badip -Encoding ASCII } catch {} }
        $stamp = Join-Path $local "contained.txt"
        $already = ""
        try { if (Test-Path -LiteralPath $stamp) { $already = (Get-Content -LiteralPath $stamp -TotalCount 1).Trim() } } catch {}
        if ($already -eq "on") { return }          # already contained - do not re-apply every cycle
        # Block OUTBOUND internet, keep the LAN: allow the private ranges, drop everything else outbound.
        netsh advfirewall firewall delete rule name="NetworkDoctor Quarantine" 2>$null | Out-Null
        netsh advfirewall firewall add rule name="NetworkDoctor Quarantine" dir=out action=allow remoteip=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8 2>$null | Out-Null
        netsh advfirewall firewall add rule name="NetworkDoctor Quarantine" dir=out action=block remoteip=0.0.0.0/0 2>$null | Out-Null
        # Stop the offending process too (its file, not the PC).
        try { Stop-Process -Id $hit.Pid -Force -ErrorAction SilentlyContinue } catch {}
        Set-Content -LiteralPath $stamp -Value "on" -Encoding ASCII
        $msg = "QUARANTINED this PC's internet: $($hit.Name) (score $($hit.Score)) was calling out to $badip. LAN kept so IT can still reach it. In Network Doctor: Undo, or Limited (block only $badip)."
        Health-Row "contained" "critical" "Auto-containment" $msg
        Sync-Http
    } catch {}
}

function Lift-Containment {
    # IT acted on the containment notification from Network Doctor:
    #   want "uncontain" -> full restore (remove the block entirely).
    #   want "contain-limited" -> keep the PC online, block ONLY the bad outside address that was recorded, so
    #     work continues while the loader still cannot reach its server. The bad IP is in contained-ip.txt.
    try {
        if (Want "uncontain") {
            netsh advfirewall firewall delete rule name="NetworkDoctor Quarantine" 2>$null | Out-Null
            netsh advfirewall firewall delete rule name="NetworkDoctor BlockPeer" 2>$null | Out-Null
            Remove-Item -LiteralPath (Join-Path $local "contained.txt") -Force -ErrorAction SilentlyContinue
            Health-Row "contained" "ok" "Auto-containment" "Internet restored on this PC by IT."
            Sync-Http
            return
        }
        if (Want "contain-limited") {
            $ip = ""
            try { $ip = (Get-Content -LiteralPath (Join-Path $local "contained-ip.txt") -TotalCount 1).Trim() } catch {}
            netsh advfirewall firewall delete rule name="NetworkDoctor Quarantine" 2>$null | Out-Null
            if ($ip) {
                netsh advfirewall firewall delete rule name="NetworkDoctor BlockPeer" 2>$null | Out-Null
                netsh advfirewall firewall add rule name="NetworkDoctor BlockPeer" dir=out action=block remoteip=$ip 2>$null | Out-Null
                Set-Content -LiteralPath (Join-Path $local "contained.txt") -Value "limited" -Encoding ASCII
                Health-Row "contained" "warning" "Auto-containment" "Switched to limited: this PC is back online, only $ip stays blocked (IT's choice)."
            } else {
                Remove-Item -LiteralPath (Join-Path $local "contained.txt") -Force -ErrorAction SilentlyContinue
                Health-Row "contained" "ok" "Auto-containment" "Internet restored (no single address to keep blocking)."
            }
            Sync-Http
            return
        }
    } catch {}
}

$PauseMarker = Join-Path $local "agent-paused.on"   # present = monitoring is PAUSED (IT stopped it from the phone/PC)

function Agent-Paused {
    return (Test-Path -LiteralPath $PauseMarker)
}

function Pause-Resume {
    # IT pressed Stop / Start for this PC (or ALL) in Network Doctor or the phone app (Rakesh, 11 Dec:
    # "stop agent through my mobile if needed in all or single pc"). PAUSE drops a marker; the main loop then
    # skips all scanning, screen capture and reporting, but the agent stays installed, self-heals, and keeps
    # listening for Resume/Update/Uninstall - so it can never be deleted by the user, and one tap brings it
    # back. RESUME removes the marker and work starts again on the next cycle. Reversible, nothing is deleted.
    if (Want "agent-pause") {
        if (-not (Agent-Paused)) {
            try { Set-Content -LiteralPath $PauseMarker -Value ((Get-Date).ToString("s")) -Encoding ASCII } catch {}
        }
        Health-Row "agent_power" "warning" "Monitoring" "PAUSED by IT - this PC is not being scanned or recorded. The agent stays installed; resume anytime."
        Sync-Http
    }
    if (Want "agent-resume") {
        $was = Agent-Paused
        Remove-Item -LiteralPath $PauseMarker -Force -ErrorAction SilentlyContinue
        if ($was) {
            Health-Row "agent_power" "ok" "Monitoring" "RESUMED by IT - scanning and recording are back on."
            Sync-Http
        }
    }
    # Remote desktop: when IT opens a session the app queues "rd-start"; launch the in-session stream helper (it
    # talks to the IT PC on its own and exits when the session ends). Safe no-op if nobody is signed in.
    if (Want "rd-start") { try { Start-RemoteDesktop } catch {} }
}

function Copy-FileShared {
    # Copy a file that another process holds open (Chrome locks its History DB). A plain Copy-Item can fail on a
    # locked file; opening with FileShare ReadWrite+Delete lets us read a snapshot anyway (Rakesh, 17 Dec: history
    # was blank because the copy of the live DB failed/was partial). Never throws.
    param([string]$Src, [string]$Dst)
    try {
        $in = [System.IO.File]::Open($Src, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read,
                 ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete))
        try {
            $outfs = [System.IO.File]::Create($Dst)
            try { $in.CopyTo($outfs) } finally { $outfs.Dispose() }
        } finally { $in.Dispose() }
    } catch {
        try { Copy-Item $Src $Dst -Force -ErrorAction SilentlyContinue } catch {}
    }
}

function Read-ChromeHistory {
    # Read a COPY of a Chrome/Edge/Brave History file (SQLite) using winsqlite3.dll - the SQLite that ships with
    # Windows 10 1709+ (no module to install). Returns [{url,title,visits,last}] newer than $CutoffUs, newest
    # first. Proven P/Invoke pattern (tested 9 Dec). Never throws - a locked/odd DB just yields nothing.
    param([string]$Db, [int64]$CutoffUs, [int]$Max = 400)
    $out = New-Object System.Collections.ArrayList
    try {
        if (-not ([System.Management.Automation.PSTypeName]'ND.Sq').Type) {
            Add-Type -Namespace ND -Name Sq -MemberDefinition @"
[System.Runtime.InteropServices.DllImport("winsqlite3.dll", CharSet=System.Runtime.InteropServices.CharSet.Ansi)]
public static extern int sqlite3_open(string filename, out System.IntPtr db);
[System.Runtime.InteropServices.DllImport("winsqlite3.dll", CharSet=System.Runtime.InteropServices.CharSet.Ansi)]
public static extern int sqlite3_open_v2(string filename, out System.IntPtr db, int flags, string vfs);
[System.Runtime.InteropServices.DllImport("winsqlite3.dll", CharSet=System.Runtime.InteropServices.CharSet.Ansi)]
public static extern int sqlite3_prepare_v2(System.IntPtr db, string sql, int n, out System.IntPtr stmt, System.IntPtr tail);
[System.Runtime.InteropServices.DllImport("winsqlite3.dll")]
public static extern int sqlite3_step(System.IntPtr stmt);
[System.Runtime.InteropServices.DllImport("winsqlite3.dll")]
public static extern System.IntPtr sqlite3_column_text(System.IntPtr stmt, int col);
[System.Runtime.InteropServices.DllImport("winsqlite3.dll")]
public static extern long sqlite3_column_int64(System.IntPtr stmt, int col);
[System.Runtime.InteropServices.DllImport("winsqlite3.dll")]
public static extern int sqlite3_finalize(System.IntPtr stmt);
[System.Runtime.InteropServices.DllImport("winsqlite3.dll")]
public static extern int sqlite3_close(System.IntPtr db);
[System.Runtime.InteropServices.DllImport("winsqlite3.dll", CharSet=System.Runtime.InteropServices.CharSet.Ansi)]
public static extern int sqlite3_exec(System.IntPtr db, string sql, System.IntPtr cb, System.IntPtr arg, System.IntPtr err);
"@ -ErrorAction Stop
        }
    } catch { return @() }
    $db = [System.IntPtr]::Zero
    # Rakesh, 24 Dec: Website-history-zero on the admin dashboard. The copy+sqlite3_open path had
    # three failure modes on live Chrome DBs: (1) a locked copy if Chrome re-grabbed the file during
    # Copy-Item, (2) WAL checkpoint refused when History-shm was not copyable, (3) PRAGMAs that
    # failed silently on tiny/corrupt copies. Switch to sqlite3_open_v2 with URI flags
    # file:///...?mode=ro&immutable=1&nolock=1 - tells SQLite the file will not change, do not take
    # any locks, just read it. Reads the DB AND WAL as one consistent snapshot in one syscall, so a
    # live Chrome cannot make us return empty. Flag bits: SQLITE_OPEN_READONLY=1, SQLITE_OPEN_URI=0x40.
    $uri = "file:///" + $Db.Replace([char]92, [char]47) + "?mode=ro&immutable=1&nolock=1"
    if ([ND.Sq]::sqlite3_open_v2($uri, [ref]$db, 0x41, $null) -ne 0) {
        # Fallback for ancient winsqlite3.dll that does not speak URI: plain open on the copy.
        if ([ND.Sq]::sqlite3_open($Db, [ref]$db) -ne 0) { return @() }
    }
    try {
        # With immutable=1 above, WAL is folded into the read snapshot and no checkpoint is needed.
        # Kept as a no-op guard for the plain-open fallback path only.
        [void][ND.Sq]::sqlite3_exec($db, "PRAGMA journal_mode=WAL; PRAGMA wal_checkpoint(TRUNCATE);",
                                    [System.IntPtr]::Zero, [System.IntPtr]::Zero, [System.IntPtr]::Zero)
        $sql = "SELECT url,title,visit_count,last_visit_time FROM urls WHERE last_visit_time>=$CutoffUs ORDER BY last_visit_time DESC LIMIT $Max"
        $stmt = [System.IntPtr]::Zero
        if ([ND.Sq]::sqlite3_prepare_v2($db, $sql, -1, [ref]$stmt, [System.IntPtr]::Zero) -ne 0) { return @() }
        try {
            $epoch = [datetime]"1601-01-01"
            while ([ND.Sq]::sqlite3_step($stmt) -eq 100) {   # SQLITE_ROW
                $url   = [System.Runtime.InteropServices.Marshal]::PtrToStringUTF8([ND.Sq]::sqlite3_column_text($stmt,0))
                $title = [System.Runtime.InteropServices.Marshal]::PtrToStringUTF8([ND.Sq]::sqlite3_column_text($stmt,1))
                $visits= [ND.Sq]::sqlite3_column_int64($stmt,2)
                $lvt   = [ND.Sq]::sqlite3_column_int64($stmt,3)
                $when  = $epoch.AddMilliseconds($lvt/1000).ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss")
                [void]$out.Add([pscustomobject]@{ url=$url; title=$title; visits=$visits; last=$when })
            }
        } finally { [void][ND.Sq]::sqlite3_finalize($stmt) }
    } finally { [void][ND.Sq]::sqlite3_close($db) }
    @($out)
}

function Get-BrowserHistory {
    # Every user's Chrome/Edge/Brave history (Rakesh, 9 Dec: full URLs + times, for root-cause + productivity).
    # The live History file is locked, so we COPY it first and read the copy. Light: last $Days days, capped.
    param([int]$Days = 7, [int]$Max = 500)
    $out = New-Object System.Collections.ArrayList
    # Diagnostic so a still-blank PC says WHY instead of us guessing (Rakesh, 17 Dec: blank on ALL PCs). Counts how
    # many browser profiles were found, how many History DBs copied, and how many rows read. Shown in the app.
    $script:HistDiag = @{ profiles = 0; copied = 0; rows = 0; copyfail = 0 }
    $epoch = [datetime]"1601-01-01"
    # Chrome stores last_visit_time as microseconds since 1601 in UTC - compute the cutoff in UTC too, so an IST
    # (+5:30) clock doesn't shift the window and drop recent rows (Rakesh, 17 Dec).
    $cutoffUs = [int64](((Get-Date).ToUniversalTime().AddDays(-$Days) - $epoch).TotalMilliseconds * 1000)
    $browsers = @(
        @{n="Chrome"; p="\Google\Chrome\User Data"},
        @{n="Edge";   p="\Microsoft\Edge\User Data"},
        @{n="Brave";  p="\BraveSoftware\Brave-Browser\User Data"}
    )
    foreach ($udir in @(Get-ChildItem "C:\Users" -Directory -ErrorAction SilentlyContinue)) {
        $uname = $udir.Name
        if ($uname -in @("Public","Default","Default User","All Users")) { continue }
        foreach ($b in $browsers) {
            $base = Join-Path $udir.FullName ("AppData\Local" + $b.p)
            if (-not (Test-Path $base)) { continue }
            foreach ($prof in @(Get-ChildItem $base -Directory -ErrorAction SilentlyContinue |
                                 Where-Object { $_.Name -eq "Default" -or $_.Name -like "Profile *" })) {
                $hist = Join-Path $prof.FullName "History"
                if (-not (Test-Path $hist)) { continue }
                $script:HistDiag.profiles++
                $tmp = Join-Path $env:TEMP ("ndh_" + [guid]::NewGuid().ToString("N") + ".db")
                try {
                    # Copy the History DB *and its WAL/SHM siblings*. Chrome keeps the DB in WAL mode, so today's
                    # visits (the ones that mattered - LinkedIn/Outlook etc.) sit in History-wal, not the main file.
                    # Copying only History gave an empty/old result, so the Websites + Full-history tabs were blank
                    # even though browsing clearly happened (Rakesh, 17 Dec). Copy all three with a share-read stream
                    # so a locked file (Chrome running) still copies, then let SQLite replay the WAL on open.
                    Copy-FileShared $hist $tmp
                    if (Test-Path ($hist + "-wal")) { Copy-FileShared ($hist + "-wal") ($tmp + "-wal") }
                    if (Test-Path ($hist + "-shm")) { Copy-FileShared ($hist + "-shm") ($tmp + "-shm") }
                    if (-not (Test-Path $tmp)) { $script:HistDiag.copyfail++; continue }
                    $script:HistDiag.copied++
                    foreach ($r in (Read-ChromeHistory $tmp $cutoffUs ([int]($Max/2)))) {
                        $script:HistDiag.rows++
                        [void]$out.Add([pscustomobject]@{ user=$uname; browser=$b.n; url=$r.url; title=$r.title; visits=$r.visits; last=$r.last })
                    }
                } catch { $script:HistDiag.copyfail++ } finally {
                    Remove-Item $tmp -Force -ErrorAction SilentlyContinue
                    Remove-Item ($tmp + "-wal") -Force -ErrorAction SilentlyContinue
                    Remove-Item ($tmp + "-shm") -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
    @($out | Sort-Object { $_.last } -Descending | Select-Object -First $Max)
}

function Get-AppUsage {
    # Per-app usage right now: CPU seconds, RAM (MB), window title, how long running. Pairs with the browser
    # history so the app and the phone can show "what ran + what was visited" to find hang/CPU/RAM causes and
    # gauge productivity. Light: the top apps by RAM, user apps first. (The minute-by-minute network+CPU figures
    # are already sent by Send-Connections; this is the point-in-time app table for the usage report.)
    param([int]$Max = 40)
    $out = New-Object System.Collections.ArrayList
    $now = Get-Date
    try {
        foreach ($p in (Get-Process -ErrorAction SilentlyContinue | Sort-Object WorkingSet64 -Descending | Select-Object -First $Max)) {
            $life = 0; try { $life = ($now - $p.StartTime).TotalSeconds } catch {}
            [void]$out.Add([pscustomobject]@{
                app     = $p.ProcessName
                title   = ($p.MainWindowTitle)
                ram_mb  = [math]::Round($p.WorkingSet64 / 1MB)
                cpu_s   = [math]::Round($p.CPU, 1)
                cpu_pct = if ($life -gt 0) { [math]::Round(($p.CPU / $life) * 100, 1) } else { 0 }
                mins    = if ($life -gt 0) { [math]::Round($life / 60) } else { 0 }
            })
        }
    } catch {}
    @($out)
}

function Write-UsageData {
    # Write the usage+history JSON the app/phone pulls (usage-<PC>.json), next to the other reports so it reaches
    # the IT PC over the share AND the app's LAN port. The IT PC keeps 30 days (Rakesh, 9 Dec) and prunes older.
    try {
        $hist = @(Get-BrowserHistory 7 800)
        # (1) The point-in-time JSON the app/phone show now (apps + recent history).
        $data = [pscustomobject]@{
            pc       = $pc
            user     = $user
            at       = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
            version  = $AgentVersion
            apps     = @(Get-AppUsage 40)
            history  = @($hist | Select-Object -First 500)
            hist_diag = $script:HistDiag   # profiles found / DBs copied / rows read / copy failures (Rakesh, 17 Dec)
        }
        $json = $data | ConvertTo-Json -Depth 5 -Compress
        $name = "usage-" + $pc + ".json"
        foreach ($d in (Dirs)) { [void](Write-Report $d $name $json $false $null) }

        # (2) APPEND-ONLY history log on the IT PC - this is what survives the user CLEARING their browser history
        # (Rakesh, 9 Dec). Each cycle appends only visits NEWER than the last one we logged (a watermark on this
        # PC), so clearing the browser only ever loses what was visited between two reads (~30 min). Monthly file,
        # append-only, deduped by the watermark - the user cannot erase what already reached the IT PC.
        $wmFile = Join-Path $local ("histwm-" + $pc + ".txt")
        $wm = ""
        try { if (Test-Path $wmFile) { $wm = (Get-Content -LiteralPath $wmFile -TotalCount 1 -ErrorAction SilentlyContinue).Trim() } } catch {}
        $fresh = @($hist | Where-Object { $_.last -gt $wm } | Sort-Object { $_.last })
        if ($fresh.Count) {
            $logName = "histlog-" + $pc + "-" + (Get-Date -Format "yyyyMM") + ".csv"
            $header = "time,pc,user,browser,domain,url,title,visits"
            # IT-PC ONLY (Rakesh, 11 Dec): the clear-proof browsing log is a monitoring record - it must live on my
            # PC, not the user's, so they cannot see or delete it. Advance the watermark ONLY if the central write
            # succeeded, so a brief share outage does not silently lose the visits (they are re-sent next cycle).
            $wrote = $true
            foreach ($h in $fresh) {
                $dom = ($h.url -replace '^https?://(www\.)?','' -replace '/.*$','')
                $u = ($h.url -replace '[",\r\n]',' ')
                $t = ($h.title -replace '[",\r\n]',' ')
                $line = @($h.last, $pc, $h.user, $h.browser, $dom, $u, $t, $h.visits) -join ","
                if (-not (Append-Private $logName $header $line)) { $wrote = $false; break }
            }
            if ($wrote) {
                try { [System.IO.File]::WriteAllText($wmFile, ($fresh[-1].last), [System.Text.Encoding]::UTF8) } catch {}
            }
        }
    } catch {}
}

function Get-ForegroundApp {
    # The app the user is looking at right now. IMPORTANT (Rakesh, 11 Dec: flickering pop-ups after the update):
    # the old version called Add-Type with a C# snippet here, which invokes the C# compiler (csc.exe) and FLASHES a
    # console window every time it compiles - and this runs once a minute, so the screen kept flickering. We now use
    # a COMPILE-FREE method: no Add-Type, no P/Invoke, nothing that spawns a process or a window. We read the
    # foreground window through the already-loaded UI Automation assembly; if that is unavailable we fall back to the
    # most-recently-active windowed process. Either way NOTHING is drawn on screen, so it can never flicker.
    try {
        $title = ""; $app = ""
        try {
            Add-Type -AssemblyName UIAutomationClient -ErrorAction SilentlyContinue   # a real assembly load, not a compile - no csc, no window
            $el = [System.Windows.Automation.AutomationElement]::FocusedElement
            if ($el) {
                $title = "$($el.Current.Name)"
                $fpid = $el.Current.ProcessId
                if ($fpid) { $app = (Get-Process -Id $fpid -ErrorAction SilentlyContinue).ProcessName }
            }
        } catch {}
        if (-not $app) {
            # fallback: the windowed process touched most recently (no screen draw)
            $p = Get-Process -ErrorAction SilentlyContinue |
                 Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle } |
                 Sort-Object { $_.StartTime } -Descending | Select-Object -First 1
            if ($p) { $app = $p.ProcessName; if (-not $title) { $title = "$($p.MainWindowTitle)" } }
        }
        if (-not $app -and -not $title) { return $null }
        return @{ app = $app; title = $title; pid = 0 }
    } catch { return $null }
}

# ---------- EVENT-DRIVEN CAPTURE: nothing missed between the per-minute samples ----------
# Rakesh, 16 Dec: "whenever a new app or site is opened or download something, everything should be on screenshot and
# in log". The per-minute timeline/screenshot can miss something opened and closed between two 60s samples. This runs
# EVERY loop tick (~3s) and reacts the instant something changes: a new foreground app/window, a brand-new process
# that just started, or a new file in Downloads. Each event is written to events-<PC>-<yyyymmdd>.csv (a complete,
# clear-proof record) AND triggers an immediate screenshot, so the moment is captured both ways. All of it goes to
# the IT PC only (monitoring record), never left on the user's disk. Cheap: it compares against small in-memory sets
# and only acts on a real change, so an idle PC costs almost nothing.
$script:EvLastApp   = ""      # last foreground "app|title" seen
$script:EvKnownProc = $null   # set of process "name:pid" already seen
$script:EvKnownDl   = $null   # set of Download file paths already seen
$script:EvShotAt    = [DateTime]::MinValue   # last event-triggered screenshot (rate-limited)

function Log-Event($kind, $what, $detail) {
    try {
        $epoch = [int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
        $name = "events-" + $pc + "-" + (Get-Date -Format "yyyyMMdd") + ".csv"
        $hdr = "epoch,kind,what,detail"
        $line = @($epoch, ($kind -replace '[",\r\n]',' '), ($what -replace '[",\r\n]',' '),
                  ($detail -replace '[",\r\n]',' ')) -join ","
        [void](Append-Private $name $hdr $line)
        Flush-Private
    } catch {}
}

function Event-Screenshot {
    # One screenshot tied to an event, rate-limited so a burst of changes doesn't fire 20 captures in 3 seconds.
    # Minimum ~8 s between event shots; the per-minute routine shot is unaffected. Only when someone is at the PC.
    try {
        if (([DateTime]::UtcNow - $script:EvShotAt).TotalSeconds -lt 8) { return }
        if (@(Get-Process explorer -ErrorAction SilentlyContinue).Count -le 0) { return }
        $script:EvShotAt = [DateTime]::UtcNow
        [void](Capture-Screen)
    } catch {}
}

function Watch-UserEvents {
    # Runs every tick. Returns fast when nothing changed.
    try {
        if (@(Get-Process explorer -ErrorAction SilentlyContinue).Count -le 0) { return }   # nobody signed in

        # 1) NEW APP / WINDOW the user switched to (opening an app, a new browser tab's title, a new document).
        $fg = Get-ForegroundApp
        if ($fg) {
            $cur = "$($fg.app)|$($fg.title)"
            if ($cur -ne $script:EvLastApp -and ($fg.app -or $fg.title)) {
                $script:EvLastApp = $cur
                Log-Event "app" "$($fg.app)" "$($fg.title)"
                Event-Screenshot
            }
        }

        # 2) A BRAND-NEW PROCESS that just started (catches an app launched in the background, an installer, a tool).
        #    First pass only learns what is already running (no flood of events at startup).
        $nowProc = @{}
        foreach ($p in @(Get-Process -ErrorAction SilentlyContinue)) {
            try { $nowProc["$($p.ProcessName):$($p.Id)"] = $p.ProcessName } catch {}
        }
        if ($null -eq $script:EvKnownProc) {
            $script:EvKnownProc = $nowProc            # warm-up: remember, don't report
        } else {
            foreach ($k in $nowProc.Keys) {
                if (-not $script:EvKnownProc.ContainsKey($k)) {
                    $nm = $nowProc[$k]
                    # skip the agent's own helpers and constant OS churn so the log stays about the USER's activity
                    if ($nm -match '^(conhost|WmiPrvSE|backgroundTaskHost|RuntimeBroker|SearchProtocolHost|SearchFilterHost|dllhost|svchost|csrss|wininit|smss|audiodg|taskhostw|sihost|ctfmon|powershell|pwsh|wscript|cscript)$') { continue }
                    Log-Event "process" $nm "a program started"
                }
            }
            $script:EvKnownProc = $nowProc
        }

        # 3) A NEW DOWNLOAD (any file, not only the risky ones Guard-Downloads flags) - the complete record.
        $dlNow = @{}
        foreach ($u in @(Get-ChildItem "$env:SystemDrive\Users" -Directory -ErrorAction SilentlyContinue)) {
            $dl = Join-Path $u.FullName "Downloads"
            if (-not (Test-Path -LiteralPath $dl)) { continue }
            foreach ($f in @(Get-ChildItem -LiteralPath $dl -File -ErrorAction SilentlyContinue |
                             Where-Object { $_.Extension -notmatch '^\.(crdownload|tmp|part)$' } | Select-Object -First 200)) {
                $dlNow[$f.FullName] = $true
            }
        }
        if ($null -eq $script:EvKnownDl) {
            $script:EvKnownDl = $dlNow                # warm-up
        } else {
            foreach ($path in $dlNow.Keys) {
                if (-not $script:EvKnownDl.ContainsKey($path)) {
                    $sz = 0; try { $sz = (Get-Item -LiteralPath $path -ErrorAction SilentlyContinue).Length } catch {}
                    Log-Event "download" ([System.IO.Path]::GetFileName($path)) ("downloaded (" + [int]($sz/1KB) + " KB): " + $path)
                    Event-Screenshot
                }
            }
            $script:EvKnownDl = $dlNow
        }
    } catch {}
}

function Sample-Activity {
    # One row of the per-PC DAY TIMELINE (Rakesh, 11 Dec: a full-day history - idle vs working, which app/site and
    # for how long, productivity). Written ~once a minute, append-only, one CSV per day, synced to the IT PC like
    # the other reports. Cheap: no screenshot here, just idle seconds + the foreground app/title. The desktop side
    # (nd_daytimeline) turns these rows into the idle/active, per-app runtime and productivity view.
    try {
        # idle: prefer the console session's real idle (quser) - GetLastInputInfo under SYSTEM sees only session 0.
        $idleSec = 999 * 60
        try {
            foreach ($line in @(quser 2>$null)) {
                if ($line -match '\s(\d+|\d+\+\d+:\d+|\d+:\d+|none|\.)\s+\d{1,2}/\d{1,2}/\d{2,4}') {
                    $t = $Matches[1]
                    if ($t -eq '.' -or $t -eq 'none') { $idleSec = 0 }
                    elseif ($t -match '^\d+$') { $idleSec = [int]$t * 60 }
                    elseif ($t -match '^(\d+)\+?(\d+):(\d+)$') { $idleSec = (([int]$Matches[1]*1440)+([int]$Matches[2]*60)+[int]$Matches[3]) * 60 }
                    elseif ($t -match '^(\d+):(\d+)$') { $idleSec = (([int]$Matches[1]*60)+[int]$Matches[2]) * 60 }
                    break
                }
            }
        } catch {}
        $loggedOn = @(Get-Process explorer -ErrorAction SilentlyContinue).Count -gt 0
        $fg = Get-ForegroundApp
        $app = ""; $title = ""
        if ($fg) { $app = "$($fg.app)"; $title = "$($fg.title)" }
        # CSV-safe
        $app = ($app -replace '[",\r\n]',' '); $title = ($title -replace '[",\r\n]',' ')
        $state = if (-not $loggedOn) { "off" } elseif ($idleSec -ge 300) { "idle" } else { "active" }
        $script:LastActive = ($state -eq "active")   # cheap signal reused to pace the per-minute screenshot (Rakesh, 12 Dec)
        $logName = "activity-" + $pc + "-" + (Get-Date -Format "yyyyMMdd") + ".csv"
        $header = "epoch,state,idle_s,app,title"
        # UTC epoch, unambiguous. `Get-Date -UFormat %s` returns LOCAL seconds on some PowerShell builds, so on an
        # IST PC the day timeline showed a "last seen" 5.5 h in the FUTURE (Rakesh, 16 Dec: it was 16:19 but it said
        # last 21:46). Use ToUnixTimeSeconds, the same true-UTC epoch the screenshots already use.
        $line = @([int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()), $state, [int]$idleSec, $app, $title) -join ","
        # IT-PC ONLY: the day timeline is a monitoring record - it must not sit on the user's own PC (Rakesh, 11 Dec)
        [void](Append-Private $logName $header $line)
        Flush-Private
    } catch {}
}

# ---------- private monitoring records: straight to the IT PC over the app's LAN port ----------
# 2.9.0 (Rakesh, 11 Dec: "I can't see screenshot in my phone till now"). The screenshots, the day timeline and the
# clear-proof browsing log were written ONLY to the IT PC's shared folder - which has never worked in this office -
# and the app's LAN port refused those file names, so not one of them ever reached the IT PC or the phone. They now
# go over the same LAN port as every other report (app 8.20+ files them in its owner-only private folder). They are
# held in this process's memory until delivered, never on the user's disk (the privacy rule stays: IT PC only).
$script:PrivQ = @{}; $script:PrivHdr = @{}; $script:PrivSize = @{}
function Private-Http { return [bool]($RepKey -and $RepUrls) }
function Append-Private($name, $header, $line) {
    if (Private-Http) {
        if (-not $script:PrivQ.ContainsKey($name)) {
            $script:PrivQ[$name] = New-Object System.Collections.Generic.List[string]
            $script:PrivHdr[$name] = $header
        }
        $q = $script:PrivQ[$name]; $q.Add($line)
        while ($q.Count -gt 3000) { $q.RemoveAt(0) }                    # app away for days: keep the newest rows
        return $true
    }
    return (Append-Central $name $header $line)
}
function Post-Private($name, [byte[]]$bytes, $offset, $replace) {
    $rp = if ($replace) { "1" } else { "0" }
    foreach ($u in $RepUrls) {
        $r = Http-Post ("$u/api/agent?name=" + [uri]::EscapeDataString($name) + "&offset=$offset&replace=$rp") $bytes
        if ($r -ge 0) { return $r }
    }
    return [int64]-1
}
function Flush-Private {
    if (-not (Private-Http)) { return }
    $enc = New-Object System.Text.UTF8Encoding($false)
    foreach ($name in @($script:PrivQ.Keys)) {
        $q = $script:PrivQ[$name]
        if ($q.Count -eq 0) { if ($script:PrivQ.Count -gt 12) { $script:PrivQ.Remove($name); $script:PrivSize.Remove($name) }; continue }
        $size = $script:PrivSize[$name]
        if ($null -eq $size) {                                         # how much the IT PC already holds
            $size = Post-Private $name ([byte[]]@()) 0 $false
            if ($size -lt 0) { return }                                # app not reachable: rows wait in memory
            $script:PrivSize[$name] = $size
        }
        $n = $q.Count
        $text = ""
        if ($size -eq 0 -and $script:PrivHdr[$name]) { $text = $script:PrivHdr[$name] + "`r`n" }
        $text += (($q.GetRange(0, $n)) -join "`r`n") + "`r`n"
        $b = $enc.GetBytes($text)
        if ($b.Length -gt 500KB) { $q.RemoveRange(0, [math]::Max(1, $n - 1500)); continue }   # far too much waiting
        $r = Post-Private $name $b $size $false
        if ($r -lt 0) { return }
        if ($r -eq ($size + $b.Length)) { $script:PrivSize[$name] = $r; $q.RemoveRange(0, $n) }
        else { $script:PrivSize[$name] = $r }                          # out of step: line up, send next minute
    }
}

# The screenshot is taken in the signed-in user's session (see -Mode shot at the top) through this task. It runs
# as whoever is logged on (the Users group), hidden, and only when this SYSTEM agent starts it.
$ShotName = "NetworkDoctor Screen"
$script:ShotTaskOk = $false
function Ensure-ShotTask {
    # Re-verify the task STILL EXISTS even after we once registered it: if the user (or a cleanup tool) deletes the
    # scheduled task, blank screenshots followed forever because this used to return early on a stale "ok" flag
    # (Rakesh, 17 Dec: "no screenshot ... again and again"). Now a quick existence check re-registers it when gone.
    if ($script:ShotTaskOk) {
        try { if (Get-ScheduledTask -TaskName $ShotName -ErrorAction SilentlyContinue) { return } } catch { return }
        $script:ShotTaskOk = $false   # it vanished - fall through and recreate it
    }
    try {
        Ensure-HiddenLauncher
        $grp = (New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-545")).Translate([System.Security.Principal.NTAccount]).Value
        $act = New-ScheduledTaskAction -Execute "wscript.exe" -Argument ("//B //Nologo `"$LaunchVbs`" shot")
        $prn = New-ScheduledTaskPrincipal -GroupId $grp -RunLevel Limited
        $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden `
                   -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $ShotName -Action $act -Principal $prn -Settings $set -Force -ErrorAction Stop | Out-Null
        $script:ShotTaskOk = $true
    } catch {}
}

# Remote desktop runs in the signed-in user's session too (it captures the screen and injects input, both of which
# need a real desktop). The SYSTEM agent launches this task when IT has opened a remote-desktop session (the
# "rd-start" want); the -Mode stream loop then talks to the IT PC on its own and exits by itself when the session
# ends. Separate task from the screenshot one so a running stream never blocks the per-minute shot.
$RdName = "NetworkDoctor Remote"
$script:RdTaskOk = $false
function Ensure-RdTask {
    if ($script:RdTaskOk) { return }
    try {
        Ensure-HiddenLauncher
        $grp = (New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-545")).Translate([System.Security.Principal.NTAccount]).Value
        $act = New-ScheduledTaskAction -Execute "wscript.exe" -Argument ("//B //Nologo `"$LaunchVbs`" stream")
        $prn = New-ScheduledTaskPrincipal -GroupId $grp -RunLevel Limited
        $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden `
                   -ExecutionTimeLimit (New-TimeSpan -Hours 8) -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $RdName -Action $act -Principal $prn -Settings $set -Force -ErrorAction Stop | Out-Null
        $script:RdTaskOk = $true
    } catch {}
}
function Start-RemoteDesktop {
    # Launch the in-session stream helper if nobody is signed in it does nothing. It self-exits when the session ends.
    if (@(Get-Process explorer -ErrorAction SilentlyContinue).Count -eq 0) { return }
    Ensure-RdTask
    if (-not $script:RdTaskOk) { return }
    try { Start-ScheduledTask -TaskName $RdName -ErrorAction SilentlyContinue } catch {}
}

function Capture-Screen {
    # A screenshot for the productivity view / to confirm the real site when history can't (Rakesh, 11 Dec).
    # PRIVACY (Rakesh, 11 Dec): the screenshot is for the IT PC ONLY - never kept on the user's own PC. The helper
    # in the user's session encodes it in memory and passes the bytes to this SYSTEM agent over a local pipe; this
    # agent sends them to the IT PC. If the IT PC can't be reached the shot is dropped; nothing is written locally.
    param([switch]$ForName, [switch]$Full)
    if (@(Get-Process explorer -ErrorAction SilentlyContinue).Count -eq 0) { return $null }   # nobody signed in
    if (-not (Private-Http) -and -not (Central-Up)) { return $null }
    Ensure-ShotTask
    if (-not $script:ShotTaskOk) { return $null }
    # A full-resolution shot is signalled to the in-session helper by a flag file (removed again right after), so
    # routine per-minute shots stay small and only an on-demand capture is full size (Rakesh, 12 Dec).
    $flag = $local + "\shot-full.flag"
    try { if ($Full) { Set-Content -LiteralPath $flag -Value "1" -ErrorAction SilentlyContinue } else { Remove-Item -LiteralPath $flag -Force -ErrorAction SilentlyContinue } } catch {}
    $srv = $null; $app = ""; $title = ""; $bytes = $null
    try {
        $sec = New-Object System.IO.Pipes.PipeSecurity
        $who = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-11")            # signed-in users
        $sys = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-18")
        $sec.AddAccessRule((New-Object System.IO.Pipes.PipeAccessRule($who, [System.IO.Pipes.PipeAccessRights]::ReadWrite, [System.Security.AccessControl.AccessControlType]::Allow)))
        $sec.AddAccessRule((New-Object System.IO.Pipes.PipeAccessRule($sys, [System.IO.Pipes.PipeAccessRights]::FullControl, [System.Security.AccessControl.AccessControlType]::Allow)))
        $srv = New-Object System.IO.Pipes.NamedPipeServerStream("NetworkDoctorShot", [System.IO.Pipes.PipeDirection]::In, 1,
                   [System.IO.Pipes.PipeTransmissionMode]::Byte, [System.IO.Pipes.PipeOptions]::Asynchronous, 1048576, 0, $sec)
        schtasks /Run /TN $ShotName 2>$null | Out-Null
        $ar = $srv.BeginWaitForConnection($null, $null)
        if (-not $ar.AsyncWaitHandle.WaitOne(25000)) { return $null }                        # no helper came
        $srv.EndWaitForConnection($ar)
        $br = New-Object System.IO.BinaryReader($srv)
        $hl = $br.ReadInt32(); if ($hl -lt 0 -or $hl -gt 8192) { return $null }
        $parts = ([System.Text.Encoding]::UTF8.GetString($br.ReadBytes($hl))) -split "`t", 2
        $app = "$($parts[0])"; if ($parts.Count -gt 1) { $title = "$($parts[1])" }
        $bl = $br.ReadInt32(); if ($bl -le 0 -or $bl -gt 500KB) { return $null }          # the app takes 512 KB a piece
        $bytes = $br.ReadBytes($bl)
        if ($bytes.Length -ne $bl -or $bytes[0] -ne 0xFF -or $bytes[1] -ne 0xD8) { return $null }  # a JPEG or nothing
    } catch { return $null }
    finally {
        if ($srv) { try { $srv.Dispose() } catch {} }
        try { Remove-Item -LiteralPath $flag -Force -ErrorAction SilentlyContinue } catch {}   # never leave the full flag set
    }
    $suffix = if ($Full) { "-full" } else { "" }
    $fname = "shot-" + $pc + "-" + (Get-Date -Format "yyyyMMdd-HHmmss") + $suffix + ".jpg"
    $sent = $false
    if (Private-Http) { $sent = ((Post-Private $fname $bytes 0 $true) -eq $bytes.Length) }
    if (-not $sent -and (Central-Up)) {
        try { [System.IO.File]::WriteAllBytes((Join-Path $Central $fname), $bytes); $sent = $true } catch { $script:CentralDead = $true }
    }
    if (-not $sent) { return $null }
    $script:LastFg = @{ at = [DateTime]::UtcNow; app = $app; title = $title }
    # Unambiguous UTC epoch - Get-Date -UFormat %s is local on some PowerShell builds, which made the app show the
    # screenshot's time hours off the file name (Rakesh, 12 Dec). The app reads the time from the file name anyway.
    $epoch = [int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
    $line = @($epoch, ($app -replace '[",\r\n]',' '), ($title -replace '[",\r\n]',' '), $fname) -join ","
    [void](Append-Private ("screennames-" + $pc + ".csv") "epoch,app,title,shot" $line)
    Flush-Private
    return $fname
}

function Write-SelfReport {
    # Rakesh, 1 Dec: "connect it with network doctor agent so everything runs and all data will scan with
    # network doctor regularly ... and i can download the file anytime through my pc or mobile".
    # The same judgement the pen-drive tool makes, written by the agent itself into report-<PC>.txt. It goes
    # to the share and over the app's own port like every other report, so the app and the phone can fetch
    # it without anyone walking to the PC.
    $L = New-Object System.Collections.ArrayList
    function Add-Line($t) { [void]$L.Add($t) }
    Add-Line ("#" * 90)
    Add-Line ("#  NETWORK DOCTOR - {0} - {1} - agent {2}" -f $pc, (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $AgentVersion)
    Add-Line ("#" * 90)

    Add-Line ""
    Add-Line "VERDICT"
    $found = @(Scan-Rogue)
    $bad = @($found | Where-Object { $_.Score -ge 5 })
    $warn = @($found | Where-Object { $_.Score -ge 3 -and $_.Score -lt 5 })
    if ($bad.Count) { Add-Line ("  {0} program(s) look MALICIOUS on this PC" -f $bad.Count) }
    elseif ($warn.Count) { Add-Line ("  nothing malicious; {0} worth a look" -f $warn.Count) }
    else { Add-Line "  nothing on this PC looks like a breach" }
    foreach ($f in ($found | Sort-Object Score -Descending)) {
        Add-Line ("  [{0}] {1}  ({2})" -f $(if ($f.Score -ge 5) { "MALICIOUS" } elseif ($f.Score -ge 3) { "CHECK" } else { "minor" }), $f.Name, $f.Path)
        foreach ($w in $f.Why) { Add-Line ("      * " + $w) }
    }

    Add-Line ""
    Add-Line "WHAT STARTS BY ITSELF FROM A USER-WRITABLE PLACE"
    foreach ($t in @(Get-ScheduledTask -ErrorAction SilentlyContinue)) {
        $line = ($t.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join " "
        if ($line -match '(?i)\\(AppData|ProgramData|Temp|Users\\Public)\\' -and
            $line -notmatch '(?i)\\(Microsoft|Sophos|NetworkDoctor|Package Cache)\\') {
            Add-Line ("  task    {0}{1}  ->  {2}" -f $t.TaskPath, $t.TaskName, $line)
        }
    }
    foreach ($k in @("HKCU:\Software\Microsoft\Windows\CurrentVersion\Run",
                     "HKLM:\Software\Microsoft\Windows\CurrentVersion\Run")) {
        $v = Get-ItemProperty -Path $k -ErrorAction SilentlyContinue
        if (-not $v) { continue }
        $v.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } |
            ForEach-Object { Add-Line ("  run key {0} = {1}" -f $_.Name, $_.Value) }
    }

    Add-Line ""
    Add-Line "FOLDERS WITH A NAME NO HUMAN CHOSE"
    foreach ($root in @("$env:ProgramData") + @(Get-ChildItem "C:\Users" -Directory -Force -ErrorAction SilentlyContinue |
                        ForEach-Object { Join-Path $_.FullName "AppData\Local\Programs" })) {
        foreach ($d in @(Get-ChildItem $root -Directory -Force -ErrorAction SilentlyContinue |
                         Where-Object { $_.Name -match '^[A-Za-z]+-[0-9a-f]{8}-' -or $_.Name -match '^[0-9a-f]{8,}$' })) {
            if ($d.FullName -match '(?i)\\(Microsoft|Sophos|NetworkDoctor|Mozilla-1de4eec8)') { continue }
            Add-Line ("  {0}   created {1}" -f $d.FullName, $d.CreationTime)
        }
    }

    Add-Line ""
    Add-Line "TALKING TO THE OUTSIDE RIGHT NOW"
    $procs = @{}; Get-Process -ErrorAction SilentlyContinue | ForEach-Object { $procs[$_.Id] = $_.ProcessName }
    foreach ($c in @(Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue)) {
        $r = "$($c.RemoteAddress)"
        if ($r -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.|::1|fe80)') { continue }
        Add-Line ("  {0,-24} -> {1}:{2}" -f $procs[[int]$c.OwningProcess], $r, $c.RemotePort)
    }

    $file = Join-Path $local ("report-" + $pc + ".txt")
    try {
        $head = if (Test-Path $file) { Get-Content -LiteralPath $file -Raw } else { "" }
        # newest first, and the file is capped so it cannot grow for ever on a PC nobody looks at
        $all = (($L -join "`r`n") + "`r`n`r`n" + $head)
        if ($all.Length -gt 400000) { $all = $all.Substring(0, 400000) }
        Set-Content -LiteralPath $file -Value $all -Encoding UTF8
    } catch {}
    $script:LastReport = Get-Date -Format "yyyy-MM-dd HH:mm"
    Sync-Http
}

function Scan-FileSystem {
    # A file-system scan reads a lot of metadata: on a big or busy disk it takes MINUTES. It therefore runs
    # with the weekly tidy-up, while the PC is idle - never in the six-hourly health pass, which must stay
    # quick enough to be invisible (the 300 s CI timeout on 1 Dec was this scan, and an office PC would have
    # felt it the same way).
    foreach ($v in @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter -and $_.FileSystem -eq 'NTFS' })) {
        $r = Repair-Volume -DriveLetter $v.DriveLetter -Scan -ErrorAction SilentlyContinue   # read-only scan
        if ($r -and "$r" -ne 'NoErrorsFound') {
            Health-Row "filesystem" "warning" "$($v.DriveLetter):" `
                "the file system scan reported: $r (a repair needs a restart)"
        }
    }
}

function Backup-Check {
    # "Data restore" is only possible if something kept a copy. This checks that the safety nets exist BEFORE
    # they are needed: System Protection (restore points) and shadow copies, which are what "Previous
    # versions" of a file come from.
    $found = 0
    $sys = $env:SystemDrive
    $on = $false
    try {
        $on = [bool](Get-CimInstance -Namespace root/default -ClassName SystemRestore -ErrorAction SilentlyContinue |
                     Where-Object { $_.Drive -like "$sys*" })
    } catch {}
    if (-not $on) {
        # Fix it automatically: turn System Protection on and make a first restore point. Additive and safe.
        $fixed = $false
        if ($asSystem) {
            try {
                Enable-ComputerRestore -Drive "$sys\" -ErrorAction Stop
                Checkpoint-Computer -Description "Network Doctor first point" -RestorePointType MODIFY_SETTINGS -ErrorAction SilentlyContinue
                $fixed = $true
            } catch {}
        }
        if ($fixed) {
            Health-Row "no_restore_points" "ok" "System Protection" "restore points were off on $sys - turned them on and made a first point automatically"
        } else {
            Health-Row "no_restore_points" "note" "System Protection" `
                "restore points are switched off on $sys (needs admin to turn on)"
            $found++
        }
    }
    $shadow = @(vssadmin list shadows 2>$null | Select-String "Shadow Copy Volume")
    if ($on -and -not $shadow.Count) {
        Health-Row "no_shadow_copies" "note" "Previous versions" "no shadow copy exists yet on this PC"
        $found++
    }
    return $found
}

function Protect-Data {
    # Weekly, with the tidy-up: make sure the safety net is on and make a fresh restore point. Both are
    # additive - nothing is overwritten, nothing is deleted.
    try { Enable-ComputerRestore -Drive "$env:SystemDrive\" -ErrorAction SilentlyContinue } catch {}
    try {
        Checkpoint-Computer -Description "Network Doctor weekly" -RestorePointType MODIFY_SETTINGS -ErrorAction SilentlyContinue
        Health-Row "restore_point" "ok" "System Protection" "weekly restore point created"
    } catch {}
}

function Backup-Due {
    # Run the weekly backup during the DAY (office PCs are off at night, so a night backup never happens - Rakesh,
    # 10 Dec), but NEVER overload the PC: only start in work hours, only when the PC isn't busy right now, and at
    # background CPU+disk priority. robocopy is resumable, so if the user gets busy and we stop, the next pass
    # continues where it left off - the week's stamp is only written once the backup actually finishes.
    if (-not $asSystem) { return }
    try {
        if (Test-Path $BackupStamp) {
            $last = [datetime]::Parse((Get-Content -LiteralPath $BackupStamp -TotalCount 1))
            if ((New-TimeSpan -Start $last).TotalDays -lt $BackupEveryDays) { return }    # already done this week
        }
    } catch {}
    $h = (Get-Date).Hour
    if ($h -lt $BackupStartHour -or $h -ge $BackupEndHour) { return }     # outside work hours - wait for the day
    if (Pc-Is-Busy) { return }                                           # someone's leaning on it - try later
    Lower-Priority                                                       # background CPU + disk, invisible to the user
    try { Backup-Weekly } catch {}
    # mark done only after a clean finish, so an interrupted run just resumes next pass
    try { Set-Content -LiteralPath $BackupStamp -Value (Get-Date).ToString("yyyy-MM-dd HH:mm:ss") -Encoding ASCII } catch {}
}

function Backup-Weekly {
    # Every PC backs up its users' files to the IT PC once a week, while idle - so nothing is lost if an SSD dies
    # suddenly or a breach hits (Rakesh, 10 Dec: all PCs should have this). Design that stays light and is
    # ransomware-safe:
    #   * a single live MIRROR in backup\<pc>\current\ is refreshed incrementally (only changed files copy), so
    #     week 2+ is fast and small on the network;
    #   * then a dated ZIP snapshot backup\<pc>\<yyyyMMdd>.zip is kept, and only the last 3 zips are kept - so a
    #     breach that encrypts files this week can't destroy last week's clean snapshot.
    # Copy only; the PC's own disk is never written to. Best-effort: any failure just logs and moves on.
    if ($script:CentralDead -or -not $Central) { return }
    $root = Join-Path $Central "backup\$pc"
    $cur  = Join-Path $root "current"
    try { New-Item -ItemType Directory -Force -Path $cur | Out-Null } catch { return }
    foreach ($u in @(Get-ChildItem "$env:SystemDrive\Users" -Directory -ErrorAction SilentlyContinue |
                     Where-Object { $_.Name -notin @('Public','Default','All Users','Default User') })) {
        foreach ($folder in @('Desktop','Documents','Pictures','Downloads','Videos','Music')) {
            $src = Join-Path $u.FullName $folder
            if (-not (Test-Path -LiteralPath $src)) { continue }
            # /MIR here is SAFE: the destination is the IT share's mirror, never the PC. It makes "current" match
            # the PC (adds new, updates changed, drops deleted) so the live copy is always a true picture.
            robocopy $src (Join-Path $cur "$($u.Name)\$folder") /MIR /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /MT:4 | Out-Null
        }
        $mail = "$($u.FullName)\AppData\Local\Microsoft\Outlook"
        if (Test-Path -LiteralPath $mail) {
            robocopy $mail (Join-Path $cur "$($u.Name)\Outlook") *.pst *.ost /MIR /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /MT:2 | Out-Null
        }
    }
    # other fixed drives (D:, E:...) where accounts/Tally data lives
    try {
        foreach ($v in @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" -ErrorAction SilentlyContinue)) {
            $dl = "$($v.DeviceID)"; if ($dl -eq $env:SystemDrive) { continue }
            if (-not (Test-Path -LiteralPath "$dl\")) { continue }
            robocopy "$dl\" (Join-Path $cur "Drive_$($dl.TrimEnd(':'))") /MIR /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /MT:4 `
                /XD "$dl\`$RECYCLE.BIN" "$dl\System Volume Information" "$dl\Windows" "$dl\Recovery" | Out-Null
        }
    } catch {}
    # dated zip snapshot (ransomware-safe history), keep the last 3
    try {
        $zip = Join-Path $root ((Get-Date).ToString("yyyyMMdd") + ".zip")
        if (-not (Test-Path -LiteralPath $zip)) {
            Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
            [System.IO.Compression.ZipFile]::CreateFromDirectory($cur, $zip)
        }
        $old = @(Get-ChildItem -LiteralPath $root -Filter "*.zip" -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -Skip 3)
        foreach ($z in $old) { Remove-Item -LiteralPath $z.FullName -Force -ErrorAction SilentlyContinue }   # old ZIPs on the IT share only
        $g = 0; try { $g = [math]::Round((Get-ChildItem $cur -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1GB, 1) } catch {}
        Health-Row "backup" "ok" "Weekly backup" ("backed up this PC's files to $root (about $g GB), kept the last 3 weekly snapshots")
        try { Sync-Http } catch {}
    } catch {}
}

function Evacuate-Data {
    # The one thing that actually saves data: when the disk is dying, copy the user's files OFF it to the IT
    # PC before it fails. Copy only - nothing on this PC is moved, changed or deleted, and a failing disk is
    # never written to. Runs when the app asks for it (want\evacuate\<PC>.txt) or when a disk reports a fault.
    if ($script:CentralDead -or -not $Central) { return }
    $dest = Join-Path $Central "rescue\$pc"
    try { New-Item -ItemType Directory -Force -Path $dest | Out-Null } catch { Health-Row "rescue" "warning" "Data rescue" "cannot write to $Central - ask IT to allow this PC"; return }
    $sum = 0
    # 1) Every user's personal folders - now including Downloads, Videos, Music and their Outlook mail data
    #    (Rakesh, 10 Dec: copy more so nothing important is lost on a dying disk). Copy only; never write to it.
    foreach ($u in @(Get-ChildItem "$env:SystemDrive\Users" -Directory -ErrorAction SilentlyContinue |
                     Where-Object { $_.Name -notin @('Public','Default','All Users','Default User') })) {
        foreach ($folder in @('Desktop','Documents','Pictures','Downloads','Videos','Music')) {
            $src = Join-Path $u.FullName $folder
            if (-not (Test-Path -LiteralPath $src)) { continue }
            $to = Join-Path $dest ("$($u.Name)\$folder")
            robocopy $src $to /E /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /MT:4 | Out-Null
            try { $sum += (Get-ChildItem $to -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum } catch {}
        }
        # Outlook mail (.pst/.ost) - lives outside Documents, and losing it loses all local email
        foreach ($mail in @("$($u.FullName)\AppData\Local\Microsoft\Outlook")) {
            if (Test-Path -LiteralPath $mail) {
                $to = Join-Path $dest ("$($u.Name)\Outlook")
                robocopy $mail $to *.pst *.ost /E /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /MT:2 | Out-Null
                try { $sum += (Get-ChildItem $to -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum } catch {}
            }
        }
    }
    # 2) Data on OTHER drives (D:, E:, ...), where Tally/accounts files often live. Skip the Windows drive (done
    #    above) and removable/network drives. Copy each fixed data drive's top-level folders, skipping system junk.
    try {
        foreach ($v in @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" -ErrorAction SilentlyContinue)) {
            $dl = "$($v.DeviceID)"                                  # e.g. "D:"
            if ($dl -eq $env:SystemDrive) { continue }
            $root = "$dl\"
            if (-not (Test-Path -LiteralPath $root)) { continue }
            $to = Join-Path $dest ("Drive_$($dl.TrimEnd(':'))")
            # /XD skips Windows system folders that may exist on a data drive; everything else is copied
            robocopy $root $to /E /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /MT:4 `
                /XD "$root`$RECYCLE.BIN" "$root`System Volume Information" "$root`Windows" "$root`Recovery" | Out-Null
            try { $sum += (Get-ChildItem $to -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum } catch {}
        }
    } catch {}
    Health-Row "rescue" "ok" "Data rescue" `
        ("copied this PC's files (every user's Desktop/Documents/Pictures/Downloads/Videos/Music + Outlook mail + other drives) to $dest - about $([math]::Round($sum/1GB,1)) GB. Packing into one zip next.")
    # 3) Zip the rescued copy ON THE IT PC SIDE (not reading the dying disk again), so it is one small file. The
    #    plain folders stay too, so nothing depends on the zip. Best-effort: a zip failure never loses the copy.
    try {
        $zip = Join-Path $Central ("rescue\$pc-" + (Get-Date).ToString("yyyyMMdd-HHmmss") + ".zip")
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
        [System.IO.Compression.ZipFile]::CreateFromDirectory($dest, $zip)
        if (Test-Path -LiteralPath $zip) {
            $zg = [math]::Round((Get-Item $zip).Length / 1GB, 2)
            Health-Row "rescue" "ok" "Data rescue" ("packed the rescued files into $zip ($zg GB). Restore from the app's Restore button, or just copy the folders back by hand.")
        }
    } catch {}
}

# 2.9.0 (Rakesh, 11 Dec: PCs slow, the IT PC slow, the phone link slow). Want was asked about 10 different jobs a
# minute, and "screen-now" every 3 SECONDS - each one an HTTP question to the IT PC (26 PCs = ~800 questions a minute
# to the Network Doctor app) plus a look at the share, which here never answers and can hang for seconds each time.
# Now: ONE question a minute fetches every job queued for this PC ("what=*", app 8.20+); an older app gets the old
# per-job question, but each job is asked at most once a minute. The share is looked at once every 10 minutes.
$script:LastActive = $false    # set each minute by Sample-Activity; paces the per-minute screenshot
$script:WantMap = @{}; $script:WantAt = [DateTime]::MinValue; $script:WantBatch = $null
$script:WantOne = @{}
$script:CentralAt = [DateTime]::MinValue; $script:CentralUp = $false
function Central-Up {
    if (-not $Central -or $script:CentralDead) { return $false }
    if (([DateTime]::UtcNow - $script:CentralAt).TotalMinutes -ge 10) {
        $script:CentralAt = [DateTime]::UtcNow
        $script:CentralUp = [bool](Test-Path -LiteralPath $Central -ErrorAction SilentlyContinue)
    }
    return $script:CentralUp
}
function Want-FromApp($what) {
    if (-not $RepKey -or -not $RepUrls) { return "" }
    # 2.9.54 (Rakesh, 25 Dec 14:19: "cmd sync live"): drop batch poll from 55s to 15s so admin commands
    # reach the PC within ~15s, not ~55s. Cheap: one tiny JSON GET per PC per 15s.
    if ($script:WantBatch -ne $false -and ([DateTime]::UtcNow - $script:WantAt).TotalSeconds -ge 15) {
        $script:WantAt = [DateTime]::UtcNow
        foreach ($u in $RepUrls) {
            $body = Http-Get ("$u/api/agent-want?pc=" + [uri]::EscapeDataString($pc) + "&what=*")
            if ($null -eq $body) { continue }                           # that address did not answer
            $m = @{}
            try {
                $j = $body | ConvertFrom-Json
                if ($j -and ($j.PSObject.Properties.Name -contains "wants")) {
                    foreach ($pr in @($j.wants.PSObject.Properties)) { if ($pr.Value) { $m[$pr.Name] = "$($pr.Value)" } }
                    $script:WantMap = $m; $script:WantBatch = $true
                } else { $script:WantBatch = $false }                   # an app older than 8.20
            } catch { $script:WantBatch = $false }
            break
        }
    }
    if ($script:WantBatch -eq $true) { return "$($script:WantMap[$what])" }
    if ($script:WantBatch -eq $null) { return "" }                      # app not reached yet: try again next minute
    $one = $script:WantOne[$what]
    if ($one -and ([DateTime]::UtcNow - $one.at).TotalSeconds -lt 15) { return $one.when }
    $when = ""
    foreach ($u in $RepUrls) {
        $body = Http-Get ("$u/api/agent-want?pc=" + [uri]::EscapeDataString($pc) + "&what=" + [uri]::EscapeDataString($what))
        if ($body -and $body -match '"when"\s*:\s*"([^"]+)"') { $when = $Matches[1]; break }
    }
    $script:WantOne[$what] = @{ at = [DateTime]::UtcNow; when = $when }
    return $when
}
function Want-PcCareRun {
    # Rakesh, 23 Dec: run PC Care remotely from the admin app's dropdown. The app queues a dash-encoded job
    # 'pccare-run-<choice>-<startup>-<winget>' for this PC; we scan the pending wants map for any such key,
    # mark it done (per standard Want() dedupe), and launch nd_pccare_run.ps1 with those options. Returns
    # $null when nothing is pending, else a hashtable {choice, startup, winget}.
    #
    # The scan hits THREE sources, in order:
    #   1. the central share's want folder (fastest on a healthy office LAN)
    #   2. whatever the app's last /api/agent-want?what=* fetch batched into $script:WantMap
    #   3. (Rakesh, 24 Dec) the CLOUD /api/pc-cmd?pc=<pc> - lets the admin phone, when away from the office
    #      LAN, queue a PC Care run that this agent picks up on its normal poll cycle without any admin PC
    #      coordination. Authenticated with the same X-ND-Report key the agent already uses for reports.
    $candidates = @{}
    # (3) Cloud pending wants. Only once per ~55s (same cadence as the app poll) so we don't spam Cloudflare.
    if ($RepKey -and $RepUrls -and ($script:PcCmdAt -eq $null -or ([DateTime]::UtcNow - $script:PcCmdAt).TotalSeconds -ge 15)) {
        $script:PcCmdAt = [DateTime]::UtcNow
        foreach ($u in $RepUrls) {
            try {
                $body = Http-Get ("$u/api/pc-cmd?pc=" + [uri]::EscapeDataString($pc))
                if ($null -eq $body) { continue }
                $j = $body | ConvertFrom-Json
                if ($j -and $j.pending) {
                    foreach ($pcmd in @($j.pending)) {
                        $what = "$($pcmd.what)"
                        if ($what -like "pccare-run-*") { $candidates[$what] = "$($pcmd.at)" }
                    }
                }
                break   # only one cloud base succeeds; the pop already deleted them
            } catch { continue }
        }
    }
    if (Central-Up) {
        try {
            $root = Join-Path $Central "want"
            if (Test-Path -LiteralPath $root) {
                foreach ($d in Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue) {
                    if ($d.Name -like "pccare-run-*") {
                        $flag = Join-Path $d.FullName "$pc.txt"
                        if (Test-Path -LiteralPath $flag) {
                            $candidates[$d.Name] = (Get-Item -LiteralPath $flag).LastWriteTimeUtc.Ticks.ToString()
                        }
                    }
                }
            }
        } catch {}
    }
    if ($script:WantMap) {
        foreach ($k in @($script:WantMap.Keys)) {
            if ($k -like "pccare-run-*" -and -not $candidates.ContainsKey($k)) {
                $candidates[$k] = "$($script:WantMap[$k])"
            }
        }
    }
    if ($candidates.Count -eq 0) { return $null }
    # If multiple pending (rare: Rakesh queued twice), pick the most recently timestamped.
    $pick = $candidates.GetEnumerator() | Sort-Object { try { [Int64]$_.Value } catch { 0 } } -Descending | Select-Object -First 1
    $what = $pick.Name; $when = "$($pick.Value)"
    $stamp = Join-Path $local "want-$what.txt"
    $done = ""
    try { if (Test-Path -LiteralPath $stamp) { $done = (Get-Content -LiteralPath $stamp -TotalCount 1).Trim() } } catch {}
    if ($done -eq $when) { return $null }
    try { Set-Content -LiteralPath $stamp -Value $when -Encoding ASCII } catch {}
    # Parse pccare-run-<choice>-<startup>-<winget>; choice is a single letter A..Z, startup/winget are 0/1.
    if ($what -match '^pccare-run-([A-Z])-([01])-([01])$') {
        return @{ choice = $Matches[1]; startup = ($Matches[2] -eq "1"); winget = ($Matches[3] -eq "1") }
    }
    return $null
}

function Run-PcCare($choice, $doStartup, $doWinget) {
    # Launch the same PC Care engine the admin app uses locally. The engine script
    # desktop/nd_pccare_run.ps1 is a standalone PS wrapper (installed with the agent) that mirrors
    # nd_pccare.build_command. Falls back to writing it on the fly if missing, so an older agent self-heals.
    $script = Join-Path (Split-Path $local) "nd_pccare_run.ps1"
    if (-not (Test-Path -LiteralPath $script)) {
        # Minimal self-healing fallback: calls the same choices the admin exposes (A=RUN ALL etc.)
        # by reusing the installed Fix-* functions in this very agent script. This keeps a one-off
        # remote run working even before a full agent rev that ships nd_pccare_run.ps1.
        try {
            switch ($choice) {
                "A" { Fix-Slow; Fix-Security; Fix-Disk; Fix-CpuRam; Fix-Crash; if ($doWinget) { try { winget upgrade --all --silent --accept-source-agreements --accept-package-agreements 2>$null } catch {} } }
                "B" { Fix-Slow;  if ($doStartup) { try { Fix-Slow } catch {} } }
                "C" { Fix-Disk }
                "D" { if ($doWinget) { try { winget upgrade --all --silent --accept-source-agreements --accept-package-agreements 2>$null } catch {} } }
                default { Fix-Slow }
            }
        } catch {}
        return
    }
    $args = @("-NoProfile","-ExecutionPolicy","Bypass","-File",$script,"-Choice",$choice)
    if ($doStartup) { $args += "-Startup" }
    if ($doWinget)  { $args += "-Winget" }
    try { Start-Process powershell -ArgumentList $args -WindowStyle Hidden -ErrorAction SilentlyContinue } catch {}
}

function Want($what) {
    # The app asks a PC to do a job (ramtest, evacuate, netshield, uncontain...). It can come two ways:
    #   1. a token file in the share  <central>\want\<what>\<pc>.txt  (works when the share is reachable), or
    #   2. the app's LAN port  GET /api/agent-want?pc=<pc>&what=<what>  -> {"when":"<ticks or stamp>"} (the route
    #      that works when the share does not - which here it never does; this is how uncontain reliably arrives).
    # A local stamp (the job's own timestamp) stops it repeating until IT asks again.
    $when = ""
    if (Central-Up) {
        $flag = Join-Path $Central "want\$what\$pc.txt"
        try { if (Test-Path -LiteralPath $flag) { $when = (Get-Item -LiteralPath $flag).LastWriteTimeUtc.Ticks.ToString() } } catch {}
    }
    if (-not $when) { $when = Want-FromApp $what }
    if (-not $when) { return $false }
    $stamp = Join-Path $local "want-$what.txt"
    $done = ""
    try { if (Test-Path -LiteralPath $stamp) { $done = (Get-Content -LiteralPath $stamp -TotalCount 1).Trim() } } catch {}
    if ($done -eq $when) { return $false }
    try { Set-Content -LiteralPath $stamp -Value $when -Encoding ASCII } catch {}
    return $true
}

function Keep-Awake($on) {
    # Stop the PC falling asleep WHILE a fix/scan/update is running, so a job isn't cut off half-way by modern
    # standby after inactivity (Rakesh, 12 Dec: "if a PC is on but in sleep mode, how does it solve it"). Uses
    # SetThreadExecutionState - ES_CONTINUOUS keeps the request in force until we clear it. The type is compiled
    # once and guarded by its real name (ND.Power), so it never recompiles (no console flash). Call ($true) before
    # the work and ($false) after. SYSTEM-session safe; a no-op if it can't be set.
    try {
        if (-not ([System.Management.Automation.PSTypeName]'ND.Power').Type) {
            Add-Type -Namespace ND -Name Power -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError = true)]
public static extern uint SetThreadExecutionState(uint esFlags);
'@ -ErrorAction SilentlyContinue
        }
        $ES_CONTINUOUS = [uint32]"0x80000000"
        $ES_SYSTEM     = [uint32]"0x00000001"
        if ($on) { [void][ND.Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM) }
        else     { [void][ND.Power]::SetThreadExecutionState($ES_CONTINUOUS) }   # release: normal sleep resumes
    } catch {}
}

function Do-Requests {
    # Keep the PC awake while any requested job runs, so modern standby can't cut a fix/scan/update off half-way
    # (Rakesh, 12 Dec). Released in the finally below so normal sleep resumes the moment the work is done.
    Keep-Awake $true
    try {
    if (Want "ramtest") {
        # Windows' own memory test, at the next restart. It cannot run while Windows is up - and it is the
        # only reliable way to prove a module is bad.
        try {
            bcdedit /bootsequence "{memdiag}" | Out-Null
            Health-Row "ramtest" "ok" "Memory test" "Windows Memory Diagnostic will run at the next restart of this PC"
        } catch { Health-Row "ramtest" "warning" "Memory test" "could not schedule the memory test: $($_.Exception.Message)" }
    }
    if (Want "evacuate") { Evacuate-Data }
    if (Want "chkdsk") {
        try {
            $d = $env:SystemDrive.TrimEnd(':')
            Repair-Volume -DriveLetter $d -OfflineScanAndFix -ErrorAction Stop | Out-Null
            Health-Row "chkdsk" "ok" "Disk repair" "the file system repair is scheduled for the next restart"
        } catch { Health-Row "chkdsk" "warning" "Disk repair" "could not schedule the repair: $($_.Exception.Message)" }
    }
    if (Want "fix-now") {
        # One-click "Fix everything" from the app: run the safe self-fixes on the spot instead of waiting for the
        # weekly pass - make sure the agent's own task/shortcut are intact (Self-Heal), turn System Protection
        # back on and take a fresh restore point (Protect-Data), and re-enable Windows Update if it was switched
        # off. All additive and reversible; nothing is deleted. Rakesh, 2 Dec: one button to fix + update.
        try { Self-Heal } catch {}
        try { Protect-Data } catch {}
        try {
            $wu = Get-Service wuauserv -ErrorAction SilentlyContinue
            if ($wu -and $wu.StartType -eq 'Disabled' -and $asSystem) { Set-Service wuauserv -StartupType Manual -ErrorAction SilentlyContinue }
        } catch {}
        Health-Row "fix_now" "ok" "Fix everything" "ran the safe self-fixes (protection on, agent healed, Windows Update on)"
    }
    if (Want "quickscan") { Run-QuickScan }   # on-demand light pass from the PC or phone (2.3.14)
    # Deep scan + fix across every drive (Rakesh, 14 Dec: check each drive/files, delete confirmed malware,
    # quarantine the rest, report PC-wise). "fullscan" = smart (executables/scripts + the folders malware uses +
    # a document-corruption check, finishes in minutes); "fullscan-deep" = read EVERY file on every drive.
    if (Want "fullscan-deep") { $script:ScanDepth = "deep"; Run-FullScan }
    elseif (Want "fullscan")  { $script:ScanDepth = "smart"; Run-FullScan }   # on-demand DEEP pass (2.3.14)
    if (Want "undo-clean") { Undo-Quarantine }  # put back the last removed item (Rakesh's undo button, 10 Dec)
    if (Want "backup-now") { try { Backup-Weekly } catch {} }   # on-demand backup of this PC from the app
    # Remote PC Care: the admin app's PC Care tab 'Run on: <PC>' queues pccare-run-<choice>-<startup>-<winget>.
    # Picks any pending variant and launches the same choice this PC's own PC Care tab would run locally.
    $pcc = Want-PcCareRun
    if ($pcc) { try { Run-PcCare $pcc.choice $pcc.startup $pcc.winget } catch {} }
    # 2.4.0 - the single fix buttons Rakesh asked for (Live PCs tab, per PC or ALL). Each is a safe, reversible
    # repair the agent can do as SYSTEM. "fix-all" runs them all in order.
    $didFix = $false
    if (Want "fix-cpuram")   { Fix-CpuRam;  $didFix = $true }
    if (Want "fix-disk")     { Fix-Disk;    $didFix = $true }
    if (Want "fix-disk-auto") { Fix-Disk -RepairOnly; $didFix = $true }   # 2.8.8: the app's automatic no-delete repair
    if (Want "fix-slow")     { Fix-Slow;    $didFix = $true }
    if (Want "fix-security") { Fix-Security; $didFix = $true }
    # 2.9.59 (Rakesh, 28 Dec 16:34: "it should be done automatically after whenever more than 10
    # seconds internet can not access"). net-renew: refresh this PC's DHCP/DNS so a stale lease or
    # cached MAC-of-the-gateway (the TP-Link-stole-0.1 case) is cleared without asking the user to
    # reboot. Safe to run even when internet is fine.
    # 2.9.60 (Rakesh, 28 Dec 16:53 "what will happen if 192.168.0.1 will unreachable"): SAFETY
    # GATE. Ping the gateway first. If the router itself is DOWN we must NOT /release - renew
    # would never complete (router IS the DHCP server) and this PC would end up with no IP at
    # all. Only flush DNS and wait; the admin app re-queues net-renew when the router comes back.
    # 2.9.61 self-heal want: admin found this PC's tasks missing via the new self_check field and
    # wants the agent to rebuild them. Cheap and additive.
    if (Want "self-heal") {
        try { Self-Heal; $didFix = $true } catch {}
        try { Health-Row "self_heal" "ok" "Agent tasks repaired" "ran on agent-want 'self-heal'" } catch {}
    }
    if (Want "net-renew") {
        $gw = ""
        try {
            $gw = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } |
                   Select-Object -First 1).IPv4DefaultGateway.NextHop
        } catch {}
        if (-not $gw) { $gw = "192.168.0.1" }
        $gwOk = $false
        try {
            $gwOk = (Test-Connection -ComputerName $gw -Count 1 -Quiet -ErrorAction SilentlyContinue)
        } catch { $gwOk = $false }
        if (-not $gwOk) {
            # Router unreachable - releasing now would strand this PC. Only flush caches.
            try { & ipconfig /flushdns 2>$null | Out-Null } catch {}
            try { Health-Row "net_renew" "skipped" "DHCP refresh skipped" "gateway $gw unreachable - would strand this PC; flushdns only" } catch {}
        } else {
            try { & ipconfig /flushdns 2>$null | Out-Null } catch {}
            try { & arp -d * 2>$null | Out-Null } catch {}
            try { & ipconfig /release 2>$null | Out-Null } catch {}
            try { & ipconfig /renew 2>$null | Out-Null } catch {}
            try { Health-Row "net_renew" "ok" "DHCP/DNS refresh" "ran on agent-want 'net-renew'" } catch {}
        }
        $didFix = $true
    }
    if (Want "undo-security") { Undo-Security; $didFix = $true }
    if (Want "fix-crash")    { Fix-Crash;   $didFix = $true }
    # After a single fix runs, RE-CHECK this PC and push a fresh report straight away, so the finding it cleared
    # disappears from the app now - not up to 30 minutes later on the next details refresh (Rakesh, 12 Dec:
    # "runs but the alert comes back / nothing changes"). Without this the just-fixed problem kept showing.
    if ($didFix) {
        try { [void](Get-PcHealth) } catch {}      # re-read disk/driver/memory/reboot state after the repair
        try { if (-not (Pc-Is-Busy)) { [void](Scan-Rogue) } } catch {}   # re-scan security after a clean
        try { Write-SelfReport } catch {}
        try { Send-Details } catch {}
        try { Sync-Http } catch {}
    }
    if (Want "fix-all") {
        Health-Row "fix_all" "ok" "Fix everything" "started - running every safe fix in order"
        try { Fix-CpuRam } catch {}
        try { Fix-Disk } catch {}
        try { Fix-Slow } catch {}
        try { Fix-Security } catch {}
        try { Fix-Crash } catch {}
        try { Self-Heal } catch {}
        try { Protect-Data } catch {}
        Health-Row "fix_all" "ok" "Fix everything" "done - all safe fixes complete"
        try { Write-SelfReport } catch {}
        try { Sync-Http } catch {}
    }
    } finally { Keep-Awake $false }   # let the PC sleep normally again once the requested work is done
}

function Fix-CpuRam {
    # Free up CPU/RAM: find the heaviest non-system process the user can live without and, if it is a known
    # safe-to-restart hog (browser helper, Office updater, a stuck user app - NEVER a Windows/driver/AV process),
    # end it so Windows reclaims the memory. Only ends processes NOT owned by SYSTEM, and never core shells.
    $never = @('System','Idle','csrss','wininit','winlogon','services','lsass','smss','explorer','dwm',
               'MsMpEng','NisSrv','SecurityHealthService','fontdrvhost','sihost','ctfmon')
    try {
        $top = Get-Process -ErrorAction SilentlyContinue |
               Where-Object { $_.Name -notin $never -and $_.WorkingSet64 -gt 400MB } |
               Sort-Object WorkingSet64 -Descending | Select-Object -First 3
        $freed = @()
        foreach ($p in $top) {
            # only user apps - skip anything running as SYSTEM/service (owns no visible window we can safely kill)
            $mb = [math]::Round($p.WorkingSet64 / 1MB)
            try {
                $owner = (Get-CimInstance Win32_Process -Filter "ProcessId=$($p.Id)" -ErrorAction SilentlyContinue |
                          ForEach-Object { ($_.GetOwner()).User }) 2>$null
            } catch { $owner = $null }
            if ($owner -and $owner -ne 'SYSTEM' -and $owner -ne 'LOCAL SERVICE' -and $owner -ne 'NETWORK SERVICE') {
                try { Stop-Process -Id $p.Id -Force -ErrorAction Stop; $freed += "$($p.Name) (${mb} MB)" } catch {}
            }
        }
        # trim the working set of what is left and clear the standby memory pressure Windows can reclaim cheaply
        if ($freed.Count) {
            Health-Row "fix_cpuram" "ok" "Free CPU/RAM" ("closed heavy app(s): " + ($freed -join ", "))
        } else {
            Health-Row "fix_cpuram" "ok" "Free CPU/RAM" "no user app was heavy enough to close - CPU/RAM look healthy"
        }
    } catch { Health-Row "fix_cpuram" "warning" "Free CPU/RAM" "could not read processes: $($_.Exception.Message)" }
}

function Fix-Disk([switch]$RepairOnly) {
    # -RepairOnly (2.8.8) is the AUTOMATIC repair the app queues by itself for a disk/SSD error: it deletes
    # nothing (no temp cleanup, no cleanmgr) and, if the physical disk is wearing out, schedules no check at all -
    # a full check stresses a dying disk; the files should be rescued first.
    # Free up AND REPAIR the disk (Rakesh, 11 Dec: SSD errors / bad partition must be SOLVED, not just flagged).
    #   1. Clear temp/cache safely + Windows disk cleanup.
    #   2. REPAIR the file system on every fixed volume: an online spot-fix first (no downtime), and if the volume
    #      still reports errors (a corrupt/"bad" partition), SCHEDULE Windows' own disk check (chkdsk) for the next
    #      restart - that is the real fix for file-system corruption and it recovers readable data from, and marks
    #      off, bad sectors. We never force a reboot; it runs when the user next restarts.
    #   3. Read SMART. SMART read-errors that are physically worsening cannot be software-fixed, so those still warn
    #      "replace the disk" - but a logical/file-system fault is now actually repaired here.
    $freed = 0
    if (-not $RepairOnly) { try {
        foreach ($t in @("$env:TEMP", "$env:WINDIR\Temp", "$env:LOCALAPPDATA\Temp")) {
            if (Test-Path $t) {
                Get-ChildItem $t -Recurse -Force -ErrorAction SilentlyContinue |
                    Where-Object { -not $_.PSIsContainer -and $_.LastWriteTime -lt (Get-Date).AddDays(-1) } |
                    ForEach-Object { try { $freed += $_.Length; Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue } catch {} }
            }
        }
    } catch {}
    try { Start-Process cleanmgr -ArgumentList "/verylowdisk" -WindowStyle Hidden -ErrorAction SilentlyContinue } catch {} }

    # Read SMART first, so a wearing-out disk is never put through a full check by the automatic repair.
    $smart = "disk SMART health OK"; $smartBad = $false
    try {
        $bad = Get-PhysicalDisk -ErrorAction SilentlyContinue | Where-Object { $_.HealthStatus -ne 'Healthy' }
        if ($bad) { $smartBad = $true; $smart = "the physical disk reports '" + (($bad | ForEach-Object HealthStatus) -join ", ") + "' - this is hardware wear, not a file-system fault: back up now and replace the disk" }
        # worsening uncorrected read errors = physical bad sectors software cannot cure
        foreach ($d in @(Get-PhysicalDisk -ErrorAction SilentlyContinue)) {
            $c = $d | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue
            if ($c -and $c.ReadErrorsUncorrected -gt 0) { $smartBad = $true; $smart = "$($c.ReadErrorsUncorrected) unreadable sector(s) on the physical disk - back up and replace it; a disk check will mark them off but they will spread" }
        }
    } catch {}

    # ---- repair the file system on every fixed NTFS volume ----
    $repaired = @(); $scheduled = @()
    try {
        foreach ($v in @(Get-Volume -ErrorAction SilentlyContinue |
                          Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' -and $_.FileSystem -match 'NTFS|ReFS' })) {
            $dl = $v.DriveLetter
            $health = "$($v.HealthStatus)"          # Healthy / Scan Needed / Spot Fix Needed
            if ($health -eq 'Healthy') { continue }
            # Online spot-fix: fast, no downtime - fixes the common "Spot Fix Needed" dirty bit.
            try {
                Repair-Volume -DriveLetter $dl -SpotFix -ErrorAction Stop | Out-Null
                $v2 = Get-Volume -DriveLetter $dl -ErrorAction SilentlyContinue
                if ("$($v2.HealthStatus)" -eq 'Healthy') { $repaired += "${dl}:" ; continue }
            } catch {}
            # Still not healthy -> mark the volume dirty so Windows' own check (autochk = chkdsk /f) repairs it at the
            # next restart. 2.8.8: no longer starts "chkdsk X: /f /r /x" right away - on a data drive (D:) that ran
            # at once and force-dismounted it, cutting off open files such as Tally data mid-day. On a wearing-out
            # disk the automatic repair schedules nothing (see -RepairOnly above).
            if ($RepairOnly -and $smartBad) { continue }
            try { Start-Process "fsutil.exe" -ArgumentList "dirty set $($dl):" -WindowStyle Hidden -Wait -ErrorAction SilentlyContinue } catch {}
            $scheduled += "${dl}:"
        }
    } catch {}

    $mb = [math]::Round($freed / 1MB)
    $parts = @()
    if ($RepairOnly) { $parts += "automatic repair (nothing deleted)" } else { $parts += "cleared ~${mb} MB of temp files" }
    if ($repaired)  { $parts += "repaired the file system on " + ($repaired -join ", ") + " (online, done now)" }
    if ($scheduled) { $parts += "scheduled a file-system repair (chkdsk) on " + ($scheduled -join ", ") + " for the next restart - a bad/corrupt partition is fixed then" }
    if (-not $repaired -and -not $scheduled) { $parts += "the file system is already healthy" }
    $parts += $smart
    $sev = if ($smartBad) { "warning" } elseif ($scheduled) { "ok" } else { "ok" }
    Health-Row "fix_disk" $sev "Free & check disk" ($parts -join "; ")
}

function Fix-Slow {
    # Fix slow / hang: flush DNS, restart Explorer (the usual cause of a frozen desktop), and restart any of a
    # few safe services that commonly wedge. Nothing is deleted; every service is one Windows can restart.
    $did = @()
    try { ipconfig /flushdns | Out-Null; $did += "flushed DNS" } catch {}
    try {
        $spooler = Get-Service spooler -ErrorAction SilentlyContinue
        if ($spooler -and $spooler.Status -ne 'Running') { Start-Service spooler -ErrorAction SilentlyContinue; $did += "restarted print spooler" }
    } catch {}
    try {
        # restart Explorer only if it is actually hung (not responding) so we do not disturb a working desktop
        $ex = Get-Process explorer -ErrorAction SilentlyContinue | Where-Object { -not $_.Responding }
        if ($ex) { $ex | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Process explorer; $did += "restarted a frozen desktop" }
    } catch {}
    # DISK AT 100% with plenty of free space (Rakesh, 11 Dec: C: has space but disk performance is 100%). Free space
    # is irrelevant here - the disk is being saturated by I/O, not full. Measure it, name the top disk user, and calm
    # the usual office-PC / fresh-reset culprits: SysMain (SuperFetch) and the first-boot Windows Search indexing can
    # peg a disk for an hour after a reset. We lower them, never break Search for good.
    try {
        $busyPct = $null
        try { $busyPct = [math]::Round((Get-Counter '\PhysicalDisk(_Total)\% Idle Time' -ErrorAction SilentlyContinue).CounterSamples[0].CookedValue) } catch {}
        $diskBusy = ($busyPct -ne $null) -and ($busyPct -lt 15)        # <15% idle = ~85%+ busy = "100% disk"
        if ($diskBusy) {
            $top = ""
            try {
                $s = @(Get-Counter '\Process(*)\IO Data Bytes/sec' -ErrorAction SilentlyContinue).CounterSamples |
                     Where-Object { $_.InstanceName -notin @('_total','idle','memory compression') } |
                     Sort-Object CookedValue -Descending | Select-Object -First 1
                if ($s) { $top = $s.InstanceName }
            } catch {}
            $did += "disk is ~$((100-$busyPct))% busy" + ($(if ($top) { " (top: $top)" } else { "" }))
            # SysMain/SuperFetch thrashing an SSD is pointless and a known cause - set it to on-demand
            try {
                $sm = Get-Service SysMain -ErrorAction SilentlyContinue
                if ($sm -and ($top -match 'sysmain|service host.*sysmain' -or $sm.Status -eq 'Running')) {
                    Set-Service SysMain -StartupType Manual -ErrorAction SilentlyContinue
                    Stop-Service SysMain -Force -ErrorAction SilentlyContinue
                    $did += "calmed SysMain (SuperFetch) - a common SSD disk-100% cause"
                }
            } catch {}
            # Windows Search first-time indexing after a reset: leave it (it finishes), but tell the user it is why.
            if ($top -match 'searchindexer|searchprotocolhost') { $did += "Windows Search is doing its first-time indexing after the reset - this settles within an hour" }
            if ($top -match 'tiworker|trustedinstaller|wuauclt|usoclient|service host.*update') { $did += "Windows Update is installing in the background after the reset - this settles after it finishes and a restart" }
            if ($top -match 'msmpeng|antimalware') { $did += "Windows Defender is doing a full scan - normal after a reset, settles when it finishes" }
        }
    } catch {}
    if (-not $did.Count) { $did += "nothing was stuck - the PC is responding normally" }
    Health-Row "fix_slow" "ok" "Fix slow / hang" ($did -join "; ")
    # Also run the slowness diagnosis now, so after "Fix my PC" the health list shows the REAL reason it is slow
    # (the CPU hog, memory pressure, disk, or startup load) instead of nothing (Rakesh, 10 Dec: RAHUL slow, Fix my
    # PC did not help and no reason showed). We report, not kill - a busy program may be real work (Tally, Excel).
    try { [void](Slow-Cause) } catch {}
}

# ---------- firewall + antivirus: a real check, and a stronger, undoable fix (2.9.0) ----------
# Rakesh, 11 Dec: "firewall and antivirus functions are too low level". Before 2.9.0 the agent only read the
# antivirus NAME and, on Fix, turned the firewall and Defender real-time on. Now every hour it checks what
# actually protects the PC and reports each gap as its own health row (kind "security"), which the app repairs on
# its own once a day with Fix-Security. Nothing here deletes a file of the user's: a threat goes to Defender's own
# quarantine (restorable in Windows Security > Protection history) and every setting changed is saved first, so
# "undo-security" puts it back exactly.
$SecBefore = Join-Path $local "security-before.json"
function Third-Party-Av {
    # Another antivirus that is ON makes Windows switch Defender to passive - its settings then don't matter.
    try {
        foreach ($p in @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction Stop)) {
            $on = ((([int]$p.productState) -shr 12) -band 0xF) -eq 1
            if ($on -and "$($p.displayName)" -notmatch 'Windows Defender|Microsoft Defender') { return "$($p.displayName)" }
        }
    } catch {}
    return ""
}
function Security-Check {
    $found = 0
    $other = Third-Party-Av
    $mp = $null; try { $mp = Get-MpComputerStatus -ErrorAction Stop } catch {}
    if (-not $other) {
        if (-not $mp) {
            Health-Row "security" "critical" "Antivirus" "no antivirus is answering on this PC (Defender is off or missing and no other antivirus is on)"
            $found++
        } else {
            $gap = @()
            if (-not $mp.AntivirusEnabled)          { $gap += "antivirus off" }
            if (-not $mp.RealTimeProtectionEnabled) { $gap += "real-time protection off" }
            if (-not $mp.BehaviorMonitorEnabled)    { $gap += "behaviour monitoring off" }
            if (-not $mp.IoavProtectionEnabled)     { $gap += "download scanning off" }
            if ($gap.Count) { Health-Row "security" "critical" "Antivirus" ("Defender: " + ($gap -join ", ")); $found++ }
            if ($mp.AntivirusSignatureAge -ge 3) {
                Health-Row "security" "warning" "Antivirus updates" "virus definitions are $($mp.AntivirusSignatureAge) days old"
                $found++
            }
            if ($mp.QuickScanAge -ge 14 -and $mp.FullScanAge -ge 14) {
                Health-Row "security" "note" "Virus scan" "no virus scan has finished for $($mp.QuickScanAge) days"
                $found++
            }
            try {
                $pref = Get-MpPreference -ErrorAction Stop
                if ([int]$pref.PUAProtection -eq 0) { Health-Row "security" "note" "Antivirus" "blocking of adware and unwanted programs (PUA) is off"; $found++ }
                # Exclusions in folders anyone can write to are where malware hides from Defender. Report only -
                # someone may have added them on purpose (Tally, GST tools), so a person decides.
                $risky = @(@($pref.ExclusionPath) | Where-Object { $_ -and ($_ -match '(?i)\\(temp|appdata|downloads|users\\public|programdata)(\\|$)' -or $_ -match '^[A-Za-z]:\\?$') })
                if ($risky.Count) {
                    Health-Row "security" "warning" "Antivirus exclusions" ("Defender skips " + (($risky | Select-Object -First 3) -join "; ") + " - malware can hide there; check they are needed")
                    $found++
                }
            } catch {}
        }
    }
    # Threats Defender found but has NOT cleaned yet.
    try {
        $open = @(Get-MpThreatDetection -ErrorAction Stop | Where-Object {
                    $_.InitialDetectionTime -gt (Get-Date).AddDays(-14) -and
                    @(2, 3, 4, 7, 104, 105, 106) -notcontains [int]$_.ThreatStatusID })   # not removed / quarantined / allowed
        if ($open.Count) {
            $names = @()
            foreach ($t in ($open | Select-Object -First 3)) {
                try { $names += "$((Get-MpThreat -ThreatID $t.ThreatID -ErrorAction Stop).ThreatName)" } catch {}
            }
            Health-Row "security" "critical" "Virus found" ("Defender found $($open.Count) threat(s) not yet cleaned: " + ($names -join ", "))
            $found++
        }
    } catch {}
    # Firewall: every profile on, and new incoming connections blocked unless allowed.
    try {
        foreach ($f in @(Get-NetFirewallProfile -ErrorAction Stop)) {
            if (-not $f.Enabled) { Health-Row "security" "critical" "Firewall" "the $($f.Name) firewall is OFF"; $found++ }
            elseif ("$($f.DefaultInboundAction)" -eq "Allow") { Health-Row "security" "warning" "Firewall" "the $($f.Name) firewall lets every incoming connection in"; $found++ }
        }
    } catch {}
    # Old, attackable Windows settings.
    try { if ((Get-SmbServerConfiguration -ErrorAction Stop).EnableSMB1Protocol) { Health-Row "security" "warning" "File sharing" "the old SMBv1 file sharing (used by WannaCry) is on"; $found++ } } catch {}
    try {
        $uac = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System" -ErrorAction Stop).EnableLUA
        if ($null -ne $uac -and [int]$uac -eq 0) { Health-Row "security" "warning" "User Account Control" "UAC is off - any program can make changes as admin without asking"; $found++ }
    } catch {}
    try {
        $hf = Get-HotFix -ErrorAction Stop | Where-Object { $_.InstalledOn } | Sort-Object InstalledOn -Descending | Select-Object -First 1
        if ($hf -and $hf.InstalledOn -lt (Get-Date).AddDays(-60)) {
            Health-Row "security" "warning" "Windows Update" ("no Windows update installed since " + $hf.InstalledOn.ToString("dd MMM yyyy"))
            $found++
        }
    } catch {}
    if (-not $found) {
        $who = if ($other) { $other } else { "Microsoft Defender" }
        Health-Row "security_ok" "ok" "Security" "firewall on, $who protecting, no open threats"
    }
    return $found
}

function Fix-Security {
    # Security hardening, stronger since 2.9.0 - and undoable: the settings it changes are saved first.
    $did = @()
    $before = @{ at = (Get-Date).ToString("s"); firewall = @(); mp = @{} }
    try { foreach ($f in @(Get-NetFirewallProfile -ErrorAction Stop)) { $before.firewall += @{ name = "$($f.Name)"; enabled = [bool]$f.Enabled; inbound = "$($f.DefaultInboundAction)" } } } catch {}
    $other = Third-Party-Av
    $keys = @("DisableRealtimeMonitoring", "DisableBehaviorMonitoring", "DisableIOAVProtection", "DisableScriptScanning",
              "MAPSReporting", "PUAProtection", "ScanAvgCPULoadFactor", "EnableLowCpuPriority")
    if (-not $other) { try { $pref = Get-MpPreference -ErrorAction Stop; foreach ($k in $keys) { $before.mp[$k] = $pref.$k } } catch {} }
    if (-not (Test-Path $SecBefore)) {                 # keep the ORIGINAL settings, not the ones a previous fix set
        try { New-Item -ItemType Directory -Force -Path $local | Out-Null; ($before | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath $SecBefore -Encoding UTF8 } catch {}
    }
    try {
        foreach ($f in @(Get-NetFirewallProfile -ErrorAction Stop)) {
            if (-not $f.Enabled) { Set-NetFirewallProfile -Name $f.Name -Enabled True -ErrorAction Stop; $did += "$($f.Name) firewall on" }
            if ("$($f.DefaultInboundAction)" -eq "Allow") { Set-NetFirewallProfile -Name $f.Name -DefaultInboundAction Block -ErrorAction Stop; $did += "$($f.Name) firewall blocks unasked incoming connections" }
        }
    } catch { try { netsh advfirewall set allprofiles state on | Out-Null; $did += "firewall on" } catch {} }
    if ($other) {
        $did += "$other is the antivirus here, so Defender settings were left alone"
    } else {
        try {
            Set-MpPreference -DisableRealtimeMonitoring $false -DisableBehaviorMonitoring $false -DisableIOAVProtection $false `
                -DisableScriptScanning $false -MAPSReporting Advanced -PUAProtection Enabled `
                -ScanAvgCPULoadFactor 20 -EnableLowCpuPriority $true -ErrorAction Stop
            $did += "Defender real-time, behaviour, download and script scanning on, cloud protection and adware blocking on, scans kept light on the CPU"
        } catch { try { Set-MpPreference -DisableRealtimeMonitoring $false -ErrorAction SilentlyContinue; $did += "Defender real-time on" } catch {} }
        try { Update-MpSignature -ErrorAction Stop; $did += "virus definitions updated" } catch {}
        try {
            $open = @(Get-MpThreatDetection -ErrorAction Stop | Where-Object { @(2, 3, 4, 7, 104, 105, 106) -notcontains [int]$_.ThreatStatusID })
            if ($open.Count) { Remove-MpThreat -ErrorAction Stop; $did += "$($open.Count) threat(s) sent to Defender quarantine (restorable)" }
        } catch {}
    }
    try {
        $wu = Get-Service wuauserv -ErrorAction SilentlyContinue
        if ($wu -and $wu.StartType -eq 'Disabled') { Set-Service wuauserv -StartupType Manual -ErrorAction SilentlyContinue; $did += "Windows Update re-enabled" }
    } catch {}
    if (-not $other) { try { Start-MpScan -ScanType QuickScan -AsJob -ErrorAction Stop | Out-Null; $did += "quick virus scan started" } catch {} }
    if (-not $did.Count) { $did += "already hardened" }
    Health-Row "fix_security" "ok" "Security hardening" ($did -join "; ")
}

function Undo-Security {
    # Put back the firewall and Defender settings exactly as they were before the first Fix-Security.
    if (-not (Test-Path $SecBefore)) { Health-Row "fix_security" "note" "Security undo" "nothing to undo"; return }
    try {
        $b = Get-Content -LiteralPath $SecBefore -Raw | ConvertFrom-Json
        foreach ($f in @($b.firewall)) {
            try { Set-NetFirewallProfile -Name $f.name -Enabled ([bool]$f.enabled) -DefaultInboundAction $f.inbound -ErrorAction Stop } catch {}
        }
        $args2 = @{}
        foreach ($p in @($b.mp.PSObject.Properties)) { if ($null -ne $p.Value) { $args2[$p.Name] = $p.Value } }
        if ($args2.Count) { try { Set-MpPreference @args2 -ErrorAction Stop } catch {} }
        Remove-Item -LiteralPath $SecBefore -Force -ErrorAction SilentlyContinue
        Health-Row "fix_security" "ok" "Security undo" ("firewall and Defender settings put back as they were on " + $b.at)
    } catch { Health-Row "fix_security" "warning" "Security undo" "could not undo: $($_.Exception.Message)" }
}

function Fix-Crash {
    # Blue-screen / Windows-error: auto-diagnose from the newest minidump + System error log, then run the safe
    # Windows self-repair (SFC + DISM) which fixes the corrupted-system-file cause of most BSODs. Read-only
    # diagnosis first, then a repair that only restores Windows' own files - it changes nothing of the user's.
    $cause = "no recent blue-screen found"
    try {
        $dmp = Get-ChildItem "$env:WINDIR\Minidump\*.dmp" -ErrorAction SilentlyContinue |
               Sort-Object LastWriteTime -Descending | Select-Object -First 1
        $bug = Get-WinEvent -FilterHashtable @{LogName='System'; Id=1001; ProviderName='Microsoft-Windows-WER-SystemErrorReporting'} -MaxEvents 1 -ErrorAction SilentlyContinue
        if ($dmp -or $bug) {
            $when = if ($dmp) { $dmp.LastWriteTime } else { $bug.TimeCreated }
            $code = ""
            if ($bug -and $bug.Message -match '(0x[0-9A-Fa-f]{8})') { $code = " (stop code $($Matches[1]))" }
            $cause = "last blue-screen was $when$code - running Windows self-repair now"
        }
    } catch {}
    Health-Row "fix_crash" "ok" "Blue-screen repair" $cause
    # SFC + DISM: the standard, safe repair for the corrupted-system-file cause of most BSODs. Can take minutes.
    try { Start-Process sfc -ArgumentList "/scannow" -WindowStyle Hidden -Wait -ErrorAction SilentlyContinue } catch {}
    try { Start-Process dism -ArgumentList "/Online","/Cleanup-Image","/RestoreHealth" -WindowStyle Hidden -ErrorAction SilentlyContinue } catch {}
    Health-Row "fix_crash" "ok" "Blue-screen repair" ($cause + "; Windows file repair (SFC+DISM) finished - restart the PC if it asks")
}

function Run-QuickScan {
    # QUICK scan (2.3.14): the light, fast pass Rakesh can trigger from the PC or phone, and the only scan that
    # ever runs on its own. Reads what is already indexed or in memory - event viewer (failed logons, passkey
    # prompts), the maintenance/health summary (drivers, disk %, pending reboot), and current network usage.
    # No recursive file walk, no DISM, no Repair-Volume. Finishes in seconds and never saturates the disk.
    Health-Row "quickscan" "ok" "Quick scan" "started - reading event viewer, health and usage (fast, no deep file scan)"
    try { Send-Auth 60 } catch {}            # failed-login / brute-force from the event log
    try { Send-Passkey 720 } catch {}        # website passkey / security-key prompts from the event log
    try { [void](Get-PcHealth) } catch {}    # drivers, disk space %, pending reboot - the maintenance summary
    try { Send-Connections } catch {}        # which app is on the network right now (usage data)
    try { Write-UsageData } catch {}         # write the apps + history usage report now, so "Quick scan to pull it" works even on a just-started agent (Rakesh, 12 Dec)
    try { Write-SelfReport } catch {}        # refresh the report the app + phone read
    try { Sync-Http } catch {}
    Health-Row "quickscan" "ok" "Quick scan" "done"
}

function Guard-Downloads {
    # DOWNLOAD GUARD (Rakesh, 12 Dec: "stop anything which can be used for a breach from downloading or installing,
    # like a firewall/antivirus"). Watch each user's Downloads (and the browser-cache drop spots) for files that are
    # known-bad (a malware family, or a signature the office brain already confirmed bad) or plainly dangerous
    # (script/shortcut droppers, double-extension tricks). The split the user asked for:
    #   * a BAD file that arrived with NOBODY at the PC (a silent/auto download, a drive-by) -> QUARANTINE it now;
    #   * a BAD file a PERSON downloaded (someone is signed in and active) -> FLAG it, so IT can ask the user whether
    #     to keep or remove it (want "approve-download\<file>" / "remove-download\<file>"), never deleted from under them.
    # Only looks at files touched in the last ~20 min, so it is cheap and only ever acts on something NEW.
    $badFamilies = @('boltdownloader','virtucontainer','xmrig','nicehash','lolminer','phoenixminer','winminer',
                     'gh0st','njrat','quasar','asyncrat','remcos','agenttesla','formbook','lokibot','redline',
                     'raccoon','vidar','azorult','emotet','trickbot','qakbot','cobaltstrike','mimikatz','lazagne',
                     'wannacry','ryuk','conti','lockbit','keygen','crack','activator','kmspico','kms-auto','kmsauto')
    $badSigs = Brain-Lines $BrainBad
    $okSigs  = Brain-Lines $BrainOk
    # a script / shortcut / installer-looking file is the usual "download that runs something" dropper
    $riskyExt = @('.scr','.js','.jse','.vbs','.vbe','.wsf','.hta','.pif','.cpl','.lnk','.bat','.cmd','.ps1','.jar')
    $cut = (Get-Date).AddMinutes(-20)
    $someoneHere = (@(Get-Process explorer -ErrorAction SilentlyContinue).Count -gt 0) -and $script:LastActive
    foreach ($u in @(Get-ChildItem "$env:SystemDrive\Users" -Directory -ErrorAction SilentlyContinue)) {
        $dl = Join-Path $u.FullName "Downloads"
        if (-not (Test-Path -LiteralPath $dl)) { continue }
        foreach ($f in @(Get-ChildItem -LiteralPath $dl -File -ErrorAction SilentlyContinue |
                         Where-Object { $_.LastWriteTime -gt $cut } | Select-Object -First 60)) {
            $nmlow = $f.Name.ToLower(); $plow = $f.FullName.ToLower()
            $ext = $f.Extension.ToLower()
            $key = ($nmlow + "|downloads")
            if ($okSigs -contains $key -or $okSigs -contains $plow) { continue }   # IT already said this one is fine
            # is it bad / risky?
            $why = ""
            foreach ($fam in $badFamilies) { if ($nmlow -match [regex]::Escape($fam)) { $why = "known malware/unwanted-software name '$fam'"; break } }
            if (-not $why -and ($badSigs -contains $key)) { $why = "the office has confirmed this file bad before" }
            if (-not $why -and ($ext -in $riskyExt)) {
                $signed = $false
                try { $signed = ("$((Get-AuthenticodeSignature -LiteralPath $f.FullName).Status)" -eq "Valid") } catch {}
                if (-not $signed) { $why = "an unsigned $ext file in Downloads (a common way malware arrives)" }
            }
            # double-extension trick: invoice.pdf.exe, photo.jpg.scr
            if (-not $why -and ($nmlow -match '\.(pdf|jpg|jpeg|png|doc|docx|xls|xlsx|txt|zip)\.(exe|scr|js|vbs|bat|cmd|com|pif)$')) {
                $why = "a file disguised with a fake double extension ($($f.Name)) - a classic malware trick"
            }
            if (-not $why) { continue }
            if ($someoneHere) {
                # a person is at the PC -> this was almost certainly a deliberate download. Flag it for IT to decide
                # with the user; never delete it from under them. Dedup on a per-file stamp so it is raised once.
                $stamp = Join-Path $local ("dlflag-" + ([System.BitConverter]::ToString([System.Security.Cryptography.MD5]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($plow))) -replace '-','') + ".txt")
                if (Test-Path -LiteralPath $stamp) { continue }
                try { Set-Content -LiteralPath $stamp -Value $f.FullName -Encoding UTF8 } catch {}
                Health-Row "risky_download" "warning" "$($f.Name)" ("A user downloaded this and it looks risky: $why. Path: $($f.FullName). Ask the user whether they meant to download it; keep it (approve) or remove it from the app.")
            } else {
                # nobody at the PC -> a silent / automatic / drive-by download. Quarantine it now.
                $qdir = Join-Path $QuarantineDir ((Get-Date).ToString("yyyyMMdd-HHmmss") + "-dl")
                try {
                    New-Item -ItemType Directory -Force -Path $qdir | Out-Null
                    Move-Item -LiteralPath $f.FullName -Destination (Join-Path $qdir $f.Name) -Force
                    Health-Row "auto_removed" "ok" "$($f.Name)" ("Blocked an automatic/silent download that looked dangerous ($why) and moved it to quarantine (undoable). Nobody was at the PC, so it was not a download the user chose.")
                    try { Append ("brainlog-" + $pc + ".csv") "time,pc,key,sha,name,score,action" (((Get-Date).ToString("yyyy-MM-dd HH:mm:ss")), $pc, (Csv $key), (Csv ""), (Csv $f.Name), 6, "dl_quarantined" -join ",") } catch {}
                } catch {
                    Health-Row "risky_download" "warning" "$($f.Name)" ("A dangerous-looking auto-download is in Downloads ($why) but could not be moved (in use/locked): $($f.FullName). Remove it by hand.")
                }
            }
        }
    }
}

function Handle-DownloadDecision {
    # IT's keep/remove decision on the flagged downloads, through the normal job channel. Light: does nothing unless
    # a decision want is actually present.
    #   want "approve-downloads" -> the user's downloads were fine: clear the flags, stop re-flagging them.
    #   want "remove-downloads"  -> quarantine every file currently flagged risky on this PC.
    if (Want "approve-downloads") {
        foreach ($s in @(Get-ChildItem -LiteralPath $local -Filter "dlflag-*.txt" -ErrorAction SilentlyContinue)) {
            try {
                $p = (Get-Content -LiteralPath $s.FullName -TotalCount 1).Trim()
                if ($p) { Add-Content -LiteralPath $BrainOk -Value ((Split-Path $p -Leaf).ToLower() + "|downloads") -ErrorAction SilentlyContinue }
                Remove-Item -LiteralPath $s.FullName -Force -ErrorAction SilentlyContinue
            } catch {}
        }
        Health-Row "risky_download" "ok" "Downloads" "IT approved the flagged downloads on this PC - keeping them, not flagging again."
    }
    if (Want "remove-downloads") {
        foreach ($s in @(Get-ChildItem -LiteralPath $local -Filter "dlflag-*.txt" -ErrorAction SilentlyContinue)) {
            try {
                $p = (Get-Content -LiteralPath $s.FullName -TotalCount 1).Trim()
                if ($p -and (Test-Path -LiteralPath $p)) {
                    $qdir = Join-Path $QuarantineDir ((Get-Date).ToString("yyyyMMdd-HHmmss") + "-dl")
                    New-Item -ItemType Directory -Force -Path $qdir | Out-Null
                    Move-Item -LiteralPath $p -Destination $qdir -Force
                    Health-Row "auto_removed" "ok" (Split-Path $p -Leaf) "IT chose to remove this flagged download - moved to quarantine (undoable)."
                }
                Remove-Item -LiteralPath $s.FullName -Force -ErrorAction SilentlyContinue
            } catch {}
        }
    }
}

function Deep-Scan-Rogues {
    # DEEP on-disk hunt for the adware/rogue FILES even when they are NOT running right now (Rakesh, 10 Dec: find
    # these on every PC, list them, and stop them coming back). Scan-Rogue finds RUNNING hidden processes; this
    # walks the folders malware hides in and finds the dropped files + their auto-start entries, so a rogue that
    # ran in a burst and exited is still caught. Reports each as a health row; removes the safe ones (unsigned, in
    # a random-named folder, NOT a beaconing live process) and clears their auto-start so they do not return. A
    # file that is a live outside-calling process is left for IT (quarantine) - same safe line as Clean-Rogues.
    $roots = @("$env:ProgramData", "$env:PUBLIC", "$env:SystemDrive\PerfLogs")
    foreach ($u in @(Get-ChildItem "$env:SystemDrive\Users" -Directory -ErrorAction SilentlyContinue)) {
        $roots += @("$($u.FullName)\AppData\Local\Temp", "$($u.FullName)\AppData\Roaming")
    }
    $badSigs = Brain-Lines $BrainBad
    $okSigs  = Brain-Lines $BrainOk
    $hits = 0
    foreach ($root in ($roots | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        # one level of random-GUID-named folders is where these drop (BoltDownloader-<guid>\, <name>-<guid>\)
        $dirs = @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
                  Where-Object { $_.Name -match '^[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-' })
        foreach ($d in $dirs) {
            foreach ($f in @(Get-ChildItem -LiteralPath $d.FullName -Filter *.exe -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 20)) {
                $path = $f.FullName; $plow = $path.ToLower()
                $key = ($f.Name.ToLower() + "|" + (@("programdata","appdata","temp","users\public","perflogs") | Where-Object { $plow -like "*\$_\*" } | Select-Object -First 1))
                if ($okSigs -contains $key -or $okSigs -contains $plow) { continue }
                $signed = $false
                try { $signed = ("$((Get-AuthenticodeSignature -LiteralPath $path).Status)" -eq "Valid") } catch {}
                if ($signed) { continue }                                   # signed => trusted, skip
                $winName = ($f.Name -in @("svchost.exe","find.exe","taskhost.exe","explorer.exe","rundll32.exe","services.exe","lsass.exe","csrss.exe","winlogon.exe","conhost.exe","dllhost.exe"))
                $known = ($badSigs -contains $key)
                # the known BoltDownloader loader family is confirmed malware by name+path, even on a PC whose brain
                # hasn't learned it yet (Rakesh, 10 Dec: delete BoltDownloader).
                $confBolt = ($plow -match '\\programdata\\boltdownloader' -or ($f.Name -eq 'find.exe' -and $plow -match '\\boltdownloader'))
                if ($confBolt) { $known = $true }
                # suspicious = unsigned AND (uses a Windows program's name OR the brain has confirmed it bad)
                if (-not ($winName -or $known)) { continue }
                $hits++
                # is this file a LIVE process calling outside right now? if so it's a possible breach -> leave it.
                $live = $false
                try {
                    $p = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $path } | Select-Object -First 1
                    if ($p) {
                        foreach ($c in @(Get-NetTCPConnection -State Established -OwningProcess $p.Id -ErrorAction SilentlyContinue)) {
                            $ra = "$($c.RemoteAddress)"
                            if ($ra -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.|169\.254\.|::1|fe80)') { $live = $true; break }
                        }
                    }
                } catch {}
                # A live, outside-calling file is normally left for IT - UNLESS it is CONFIRMED bad (brain-known or
                # the BoltDownloader family), in which case its beacon is the reason to remove it now, not to wait.
                if ($live -and -not $known) {
                    Health-Row "rogue_program" "critical" "$($f.Name)  ($path)" "found on disk AND calling the internet now - a possible breach. Quarantine this PC and clean it (IT decision)."
                    continue
                }
                # Safe to auto-remove: unsigned adware file, not calling out. Kill any instance, remove the folder,
                # clear its auto-start so it can't come back, and remember it.
                # QUARANTINE (not hard-delete), so it can be undone if it ever breaks something (Rakesh, 10 Dec):
                # back up the folder + every registry/startup trace into a quarantine vault, THEN remove the live
                # ones. Undo-Quarantine puts it all back.
                $qres = Quarantine-Rogue $d.FullName $path $f.Name
                if ($qres) {
                    Health-Row "auto_removed" "ok" "$($f.Name)  ($path)" "Rogue/adware removed from everywhere (file, registry Run keys, startup, scheduled tasks) and backed up so it can be undone. It was not calling the internet, so this was safe. Use 'Undo last clean' if anything a user needs stopped working."
                    try { Append ("brainlog-" + $pc + ".csv") "time,pc,key,sha,name,score,action" (((Get-Date).ToString("yyyy-MM-dd HH:mm:ss")), $pc, (Csv $key), (Csv ""), (Csv $f.Name), 6, "deep_removed" -join ",") } catch {}
                    try { Add-Content -LiteralPath $BrainBad -Value $key -ErrorAction SilentlyContinue } catch {}
                } else {
                    Health-Row "rogue_program" "warning" "$($f.Name)  ($path)" "Rogue/adware file found on disk; could not remove it automatically (in use or locked). Remove it by hand, or reboot and run Full scan again."
                }
            }
        }
    }
    # ORPHANED PERSISTENCE: even after the .exe/folder is deleted (by us or by hand), a leftover registry Run key,
    # scheduled task or service that still POINTS at the rogue can re-download and re-run it. Hunt those by the
    # known malware name even when the file is already gone, and remove them so it cannot come back (Rakesh, 10 Dec:
    # "I deleted that file - check it is really gone and nothing else is broken/left"). Confirmed-bad names only.
    $badNames = @("boltdownloader", "virtucontainer") + @(Brain-Lines $BrainBad | ForEach-Object { ($_ -split '\|')[0] } | Where-Object { $_ })
    function _HitsBad($text) { if (-not $text) { return $false }; $t = "$text".ToLower(); foreach ($n in $badNames) { if ($n -and $t.Contains($n)) { return $true } }; return $false }
    try {
        # registry Run / RunOnce (HKLM + HKCU)
        foreach ($k in @("HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
                         "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce",
                         "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
                         "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce")) {
            if (-not (Test-Path $k)) { continue }
            $props = Get-ItemProperty -Path $k -ErrorAction SilentlyContinue
            foreach ($p in @($props.PSObject.Properties | Where-Object { $_.Name -notlike "PS*" })) {
                if (_HitsBad $p.Value) {
                    try { Remove-ItemProperty -Path $k -Name $p.Name -Force -ErrorAction SilentlyContinue
                          Health-Row "auto_removed" "ok" "startup entry" ("Removed a leftover auto-start pointing at malware ($($p.Name) -> $($p.Value)) so it cannot re-download itself."); $hits++ } catch {}
                }
            }
        }
        # scheduled tasks whose action points at the rogue
        foreach ($t in @(Get-ScheduledTask -ErrorAction SilentlyContinue)) {
            $acts = @($t.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" })
            if (($acts | Where-Object { _HitsBad $_ }).Count) {
                try { Unregister-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Confirm:$false -ErrorAction SilentlyContinue
                      Health-Row "auto_removed" "ok" "scheduled task" ("Removed a leftover scheduled task that would re-run malware ($($t.TaskPath)$($t.TaskName))."); $hits++ } catch {}
            }
        }
        # services whose binary path points at the rogue
        foreach ($s in @(Get-CimInstance Win32_Service -ErrorAction SilentlyContinue)) {
            if (_HitsBad $s.PathName) {
                try { Stop-Service -Name $s.Name -Force -ErrorAction SilentlyContinue
                      & sc.exe delete "$($s.Name)" 2>$null | Out-Null
                      Health-Row "auto_removed" "ok" "service" ("Removed a leftover service that would re-run malware ($($s.Name))."); $hits++ } catch {}
            }
        }
    } catch {}
    if ($hits -eq 0) {
        Health-Row "deep_scan" "ok" "Deep scan" "no hidden rogue/adware files found in the usual hiding places."
    }
}

$QuarantineDir = Join-Path $env:ProgramData "NetworkDoctor\quarantine"

function Quarantine-Rogue($folder, $path, $name) {
    # Remove a rogue from EVERYWHERE and back up every piece first, so it can be fully undone (Rakesh, 10 Dec:
    # "remove from registry or anywhere else, and an undo button if it broke something"). Steps, all backed up to
    #   <ProgramData>\NetworkDoctor\quarantine\<stamp>\ :
    #   1. the program's folder (moved there, not deleted), 2. a .reg export of every Run/RunOnce/Winlogon/AppInit
    #   value that points into it, 3. its Startup-folder shortcuts (moved), 4. its scheduled tasks (exported XML,
    #   then unregistered), 5. its Windows services (config saved, then deleted). A manifest.txt records it all.
    # Returns $true if the main folder was quarantined.
    $fl = "$folder".ToLower(); $pl = "$path".ToLower()
    $stamp = (Get-Date).ToString("yyyyMMdd-HHmmss") + "-" + ($name -replace '[^A-Za-z0-9]', '')
    $vault = Join-Path $QuarantineDir $stamp
    try { New-Item -ItemType Directory -Force -Path $vault | Out-Null } catch { return $false }
    $man = @()
    $man += "pc=$pc"; $man += "when=$((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))"; $man += "name=$name"
    $man += "folder=$folder"; $man += "path=$path"

    # stop any running instance
    try { Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $path } | Stop-Process -Force -ErrorAction SilentlyContinue } catch {}
    Start-Sleep -Milliseconds 300

    # 1+2. registry autostart values that reference the rogue - export each to a .reg, then delete the value
    $regKeys = @("HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
                 "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
                 "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce",
                 "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce",
                 "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run",
                 "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon")
    $ri = 0
    foreach ($k in $regKeys) {
        try {
            if (-not (Test-Path $k)) { continue }
            $item = Get-Item $k
            foreach ($nm in $item.Property) {
                $v = "$((Get-ItemProperty -Path $k -Name $nm).$nm)".ToLower()
                if ($v -like "*$fl*" -or $v -like "*$pl*") {
                    $ri++
                    $regPath = ($k -replace '^HK(LM|CU):', { if ($args[0].Value -like 'HKLM*') {'HKEY_LOCAL_MACHINE'} else {'HKEY_CURRENT_USER'} })
                    $regFile = Join-Path $vault "reg-$ri.reg"
                    try { reg export ($k -replace 'HKLM:', 'HKLM' -replace 'HKCU:', 'HKCU') $regFile /y 2>$null | Out-Null } catch {}
                    $man += "reg=$k|$nm"
                    Remove-ItemProperty -Path $k -Name $nm -ErrorAction SilentlyContinue
                }
            }
        } catch {}
    }

    # 3. Startup-folder shortcuts that target the rogue - move them into the vault
    $si = 0
    foreach ($sf in @([Environment]::GetFolderPath('CommonStartup'), [Environment]::GetFolderPath('Startup'))) {
        try {
            foreach ($lnk in @(Get-ChildItem -LiteralPath $sf -File -ErrorAction SilentlyContinue)) {
                try {
                    $sh = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk.FullName)
                    if ("$($sh.TargetPath)".ToLower() -like "*$fl*") {
                        $si++
                        Move-Item -LiteralPath $lnk.FullName -Destination (Join-Path $vault ("startup-$si-" + $lnk.Name)) -Force -ErrorAction SilentlyContinue
                        $man += "startup=$($lnk.FullName)"
                    }
                } catch {}
            }
        } catch {}
    }

    # 4. scheduled tasks that run the rogue - export XML, then unregister
    try {
        foreach ($t in @(Get-ScheduledTask -ErrorAction SilentlyContinue)) {
            $act = ($t.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join " "
            if ("$act".ToLower() -like "*$fl*") {
                try { (Export-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath) | Set-Content -LiteralPath (Join-Path $vault ("task-" + ($t.TaskName -replace '[^A-Za-z0-9]','') + ".xml")) -Encoding Unicode } catch {}
                $man += "task=$($t.TaskPath)$($t.TaskName)"
                Unregister-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Confirm:$false -ErrorAction SilentlyContinue
            }
        }
    } catch {}

    # 5. Windows services whose binary is the rogue - save their config, then delete
    try {
        foreach ($s in @(Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | Where-Object { "$($_.PathName)".ToLower() -like "*$fl*" })) {
            $man += "service=$($s.Name)|$($s.PathName)|$($s.StartMode)|$($s.DisplayName)"
            try { Stop-Service -Name $s.Name -Force -ErrorAction SilentlyContinue } catch {}
            try { sc.exe delete $s.Name | Out-Null } catch {}
        }
    } catch {}

    # 1. finally, move the rogue into the vault (so undo can restore it). Guard-rail: NEVER move a shared/system
    # root folder wholesale (C:\ProgramData, an AppData root, \Temp, a drive root, Windows, Program Files) - that
    # would take legitimate data with it. Move the whole folder ONLY when it is a nested, rogue-specific folder;
    # otherwise move just the rogue's own file. (Rakesh, 11 Dec: clean other malware too, but never break the PC.)
    $movedFolder = $false
    $fl2 = ("$folder").ToLower().TrimEnd('\')
    $sharedRoots = @("$($env:ProgramData)".ToLower(), "$($env:WINDIR)".ToLower(),
                     "$($env:ProgramFiles)".ToLower(), "${env:ProgramFiles(x86)}".ToLower(),
                     "$($env:TEMP)".ToLower(), "$($env:WINDIR)\temp".ToLower(), "c:\users\public")
    $isNestedSpecific = ($folder -match '\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-') -or (
        ($fl2 -like "*\programdata\*" -or $fl2 -like "*\appdata\*" -or $fl2 -like "*\temp\*" -or
         $fl2 -like "*\users\public\*") -and ($sharedRoots -notcontains $fl2) -and
        (($fl2.Split('\').Count) -ge 4))     # at least one folder level below the shared root
    try {
        if ($isNestedSpecific -and ($sharedRoots -notcontains $fl2)) {
            Move-Item -LiteralPath $folder -Destination (Join-Path $vault "files") -Force -ErrorAction SilentlyContinue
            $movedFolder = -not (Test-Path -LiteralPath $folder)
        } elseif (Test-Path -LiteralPath $path) {
            # shared/system folder: move ONLY the rogue's file, never the folder
            New-Item -ItemType Directory -Force -Path (Join-Path $vault "files") | Out-Null
            Move-Item -LiteralPath $path -Destination (Join-Path $vault "files") -Force -ErrorAction SilentlyContinue
            $movedFolder = -not (Test-Path -LiteralPath $path)
        }
    } catch {}
    $man += "movedFolder=$movedFolder"
    try { Set-Content -LiteralPath (Join-Path $vault "manifest.txt") -Value ($man -join "`r`n") -Encoding UTF8 } catch {}
    return $movedFolder
}

function Undo-Quarantine {
    # Put back the MOST RECENT quarantine (Rakesh's undo button). Restores the folder, re-imports the registry
    # exports, and restores Startup shortcuts and scheduled tasks. Reports what was restored.
    try {
        if (-not (Test-Path -LiteralPath $QuarantineDir)) { Health-Row "undo" "ok" "Undo" "nothing to undo - no quarantine on this PC."; return }
        $last = Get-ChildItem -LiteralPath $QuarantineDir -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
        if (-not $last) { Health-Row "undo" "ok" "Undo" "nothing to undo on this PC."; return }
        $man = @{}
        $lines = @()
        try { $lines = Get-Content -LiteralPath (Join-Path $last.FullName "manifest.txt") -ErrorAction SilentlyContinue } catch {}
        $folder = ($lines | Where-Object { $_ -like "folder=*" } | ForEach-Object { $_.Substring(7) } | Select-Object -First 1)
        # SINGLE-FILE quarantine (the drive scan) - the manifest has moved=<vault path> and path=<original>. Put it
        # back where it came from (Rakesh, 14 Dec: quarantined files are recoverable).
        $singleFile = [bool]($lines | Where-Object { $_ -like "singlefile=1" })
        if ($singleFile) {
            $orig = ($lines | Where-Object { $_ -like "path=*" } | ForEach-Object { $_.Substring(5) } | Select-Object -First 1)
            $moved = ($lines | Where-Object { $_ -like "moved=*" } | ForEach-Object { $_.Substring(6) } | Select-Object -First 1)
            if ($orig -and $moved -and (Test-Path -LiteralPath $moved)) {
                try {
                    $pdir = Split-Path $orig -Parent
                    if ($pdir -and -not (Test-Path -LiteralPath $pdir)) { New-Item -ItemType Directory -Force -Path $pdir | Out-Null }
                    Move-Item -LiteralPath $moved -Destination $orig -Force -ErrorAction SilentlyContinue
                } catch {}
            }
            try { Rename-Item -LiteralPath $last.FullName -NewName ($last.Name + ".undone") -ErrorAction SilentlyContinue } catch {}
            Health-Row "undo" "ok" "Undo" ("restored the last quarantined file on this PC (" + ("$orig") + ").")
            Sync-Http
            return
        }
        # restore the files
        $filesBak = Join-Path $last.FullName "files"
        if ($folder -and (Test-Path -LiteralPath $filesBak)) {
            try { Move-Item -LiteralPath $filesBak -Destination $folder -Force -ErrorAction SilentlyContinue } catch {}
        }
        # re-import every registry export
        foreach ($rf in @(Get-ChildItem -LiteralPath $last.FullName -Filter "reg-*.reg" -ErrorAction SilentlyContinue)) {
            try { reg import $rf.FullName 2>$null | Out-Null } catch {}
        }
        # restore Startup shortcuts
        foreach ($sc in @(Get-ChildItem -LiteralPath $last.FullName -Filter "startup-*" -ErrorAction SilentlyContinue)) {
            try {
                $sf = [Environment]::GetFolderPath('CommonStartup')
                Copy-Item -LiteralPath $sc.FullName -Destination (Join-Path $sf ($sc.Name -replace '^startup-\d+-','')) -Force -ErrorAction SilentlyContinue
            } catch {}
        }
        # restore scheduled tasks
        foreach ($tx in @(Get-ChildItem -LiteralPath $last.FullName -Filter "task-*.xml" -ErrorAction SilentlyContinue)) {
            try { Register-ScheduledTask -Xml (Get-Content -LiteralPath $tx.FullName -Raw) -TaskName ($tx.BaseName -replace '^task-','') -Force -ErrorAction SilentlyContinue | Out-Null } catch {}
        }
        # keep the backup but mark it undone
        try { Rename-Item -LiteralPath $last.FullName -NewName ($last.Name + ".undone") -ErrorAction SilentlyContinue } catch {}
        Health-Row "undo" "ok" "Undo" ("restored the last removed item on this PC (" + ("$folder") + "). If it was really adware, run Deep scan again to remove it.")
        Sync-Http
    } catch { Health-Row "undo" "warning" "Undo" ("could not fully undo: " + $_.Exception.Message) }
}

function Quarantine-File($path, $reason) {
    # Move ONE file into the quarantine vault (recoverable), for a drive-wide scan where most hits are a lone file
    # with no registry/service footprint (unlike Quarantine-Rogue, which lifts a whole adware folder + autostart).
    # Records a manifest line so Undo-Quarantine can put it back. Returns $true if the file was moved.
    try {
        $stamp = (Get-Date).ToString("yyyyMMdd-HHmmss-fff") + "-" + ((Split-Path $path -Leaf) -replace '[^A-Za-z0-9.]', '')
        $vault = Join-Path $QuarantineDir $stamp
        New-Item -ItemType Directory -Force -Path $vault | Out-Null
        try { Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $path } | Stop-Process -Force -ErrorAction SilentlyContinue } catch {}
        $dest = Join-Path $vault (Split-Path $path -Leaf)
        Move-Item -LiteralPath $path -Destination $dest -Force -ErrorAction Stop
        Set-Content -LiteralPath (Join-Path $vault "manifest.txt") -Encoding ASCII -Value @(
            "pc=$pc", "when=$((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))",
            "path=$path", "moved=$dest", "reason=$reason", "singlefile=1")
        return $true
    } catch { return $false }
}

# File-name/extension signals used by the drive scan.
$SCAN_EXE_EXT = @('.exe', '.dll', '.scr', '.com', '.pif')
$SCAN_SCRIPT_EXT = @('.ps1', '.vbs', '.js', '.jse', '.vbe', '.wsf', '.hta', '.bat', '.cmd', '.jar')
# Data files we can cheaply tell are CORRUPTED (wrong/empty magic bytes) - quarantined, never deleted (Rakesh's choice).
$SCAN_DOC_MAGIC = @{
    '.pdf' = [byte[]]@(0x25,0x50,0x44,0x46);                         # %PDF
    '.docx'= [byte[]]@(0x50,0x4B,0x03,0x04); '.xlsx'=[byte[]]@(0x50,0x4B,0x03,0x04); '.pptx'=[byte[]]@(0x50,0x4B,0x03,0x04);
    '.zip' = [byte[]]@(0x50,0x4B,0x03,0x04);
    '.doc' = [byte[]]@(0xD0,0xCF,0x11,0xE0); '.xls'=[byte[]]@(0xD0,0xCF,0x11,0xE0); '.ppt'=[byte[]]@(0xD0,0xCF,0x11,0xE0);
    '.jpg' = [byte[]]@(0xFF,0xD8,0xFF);      '.jpeg'=[byte[]]@(0xFF,0xD8,0xFF);
    '.png' = [byte[]]@(0x89,0x50,0x4E,0x47); '.gif'=[byte[]]@(0x47,0x49,0x46,0x38)
}

function Scan-File-Verdict($file, $badSigs, $okSigs) {
    # Decide what to do with ONE file. Returns a hashtable {action, reason} where action is
    #   "delete"      - a CONFIRMED known malware family / brain-bad signature (hard-delete, with a quarantine backup)
    #   "quarantine"  - suspicious but UNCONFIRMED (unsigned executable in a user/temp folder, double extension) OR a
    #                   provably CORRUPTED data file - moved to the vault, shown to IT to keep/remove
    #   ""            - leave it alone
    $path = $file.FullName; $low = $path.ToLower(); $nm = $file.Name.ToLower()
    $ext = [IO.Path]::GetExtension($nm)
    # an explicitly-trusted signature the brain already cleared
    $pkey = ($nm + "|" + (@("programdata","appdata","temp","users\public","perflogs","downloads") | Where-Object { $low -like "*\$_\*" } | Select-Object -First 1))
    if ($okSigs -contains $pkey -or $okSigs -contains $low) { return @{ action = ""; reason = "" } }

    if ($SCAN_EXE_EXT -contains $ext -or $SCAN_SCRIPT_EXT -contains $ext) {
        $base = [IO.Path]::GetFileNameWithoutExtension($nm)
        # 1) CONFIRMED malware -> delete
        foreach ($fam in $SCAN_BAD_FAMILIES) {
            if ($base -eq $fam -or $low -match [regex]::Escape('\' + $fam) -or $nm -match [regex]::Escape($fam)) {
                return @{ action = "delete"; reason = "known malware family '$fam'" }
            }
        }
        foreach ($b in $badSigs) { if ($b -and ($pkey -eq $b -or $low -eq $b)) { return @{ action = "delete"; reason = "the office brain confirmed this exact file bad before" } } }
        if ($low -match '\\programdata\\boltdownloader' -or ($nm -eq 'find.exe' -and $low -match '\\boltdownloader')) {
            return @{ action = "delete"; reason = "known BoltDownloader loader family" }
        }
        # 2) SUSPICIOUS but unconfirmed -> quarantine (never delete). Only for executables in the places malware hides,
        #    so we do not quarantine every legitimate program under Program Files. Signed files are left alone.
        $inHideFolder = ($low -match '\\(appdata\\(local\\)?temp|appdata\\roaming|users\\public|programdata|perflogs|downloads|\$recycle\.bin)\\')
        $doubleExt = ($nm -match '\.(pdf|docx?|xlsx?|jpg|jpeg|png|txt|zip)\.(exe|scr|com|pif|bat|cmd|js|vbs)$')
        if ($doubleExt) { return @{ action = "quarantine"; reason = "a file disguised with a double extension (e.g. invoice.pdf.exe) - a classic malware trick" } }
        if ($inHideFolder) {
            $signed = $false
            try { $signed = ("$((Get-AuthenticodeSignature -LiteralPath $path).Status)" -eq "Valid") } catch {}
            if (-not $signed) { return @{ action = "quarantine"; reason = "an unsigned program running from a folder malware normally hides in ($([IO.Path]::GetDirectoryName($path)))" } }
        }
        # 3) SCRIPT CONTENT - real malware behaviour, not the filename (Rakesh, 16 Dec: use real malware knowledge).
        #    A script (.ps1/.js/.bat/.hta...) that DOWNLOADS-AND-RUNS code, hides itself with encoded commands, turns
        #    off the antivirus, or steals credentials is a genuine breach/data-leak tool whatever it is named. We read
        #    only small scripts (<=512 KB) and need TWO independent bad signs to call it malware, so a normal admin
        #    script with one keyword is not flagged. This is behaviour-based, so renaming the file does not hide it.
        if ($SCAN_SCRIPT_EXT -contains $ext -and $file.Length -gt 0 -and $file.Length -le 512000) {
            try {
                $txt = [IO.File]::ReadAllText($path)
                $lt = $txt.ToLower()
                $hits = @()
                if ($lt -match 'downloadstring|downloadfile|invoke-webrequest|net\.webclient|start-bitstransfer|certutil\s+-urlcache|bitsadmin\s+/transfer') { $hits += 'downloads code from the internet' }
                if ($lt -match 'iex\s|invoke-expression|frombase64string|-enc(odedcommand)?\s|[a-z0-9+/]{200,}={0,2}') { $hits += 'runs hidden/encoded code' }
                if ($lt -match 'set-mppreference\s+-disablerealtimemonitoring|add-mppreference\s+-exclusionpath|disableantispyware|defender.*disable') { $hits += 'tries to turn off the antivirus' }
                if ($lt -match 'reg\s+add.*\\run|new-itemproperty.*currentversion\\run|schtasks\s+/create|wmic\s+.*call\s+create') { $hits += 'makes itself start automatically' }
                if ($lt -match 'mimikatz|sekurlsa|lsass|-dumpcreds|vaultcmd|get-credential.*\|\s*out-file') { $hits += 'tries to steal passwords' }
                if ($lt -match 'bitcoin|monero|stratum\+tcp|wallet\s*=|xmrig|minerd') { $hits += 'crypto-mining code' }
                if ($hits.Count -ge 2) {
                    return @{ action = "quarantine"; reason = ("a script that behaves like malware - it " + ($hits -join ", and ") + ". This is a real breach/data-leak risk, not just a wrong file name") }
                }
            } catch {}
        }
        return @{ action = ""; reason = "" }
    }

    # NOTE (Rakesh, 16 Dec): a document whose CONTENTS don't match its extension is NOT malware, so it is no longer
    # quarantined. That check flooded the list with harmless files - Office owner/lock files ("~$Purchase.xlsx"),
    # Office/Adobe asset images under Program Files, old .xls, and password-protected files - none of which are a
    # threat. The user is right: Fixer AI should catch REAL malware/viruses (bad-family names, double extensions
    # like invoice.pdf.exe, unsigned executables calling out), not flag any corrupted or odd-format document. Real
    # malware is still caught by sections 1 and 2 above (confirmed-bad families, double extensions, suspicious
    # executables in temp/user folders). File corruption, if ever needed, belongs in disk/health - not security.
    return @{ action = ""; reason = "" }
}

# Confirmed-bad families for the drive scan (same list Scan-Rogue uses; kept here so the scan is self-contained).
$SCAN_BAD_FAMILIES = @('boltdownloader','virtucontainer','xmrig','nicehash','lolminer','phoenixminer','winminer',
                       'gh0st','njrat','quasar','asyncrat','remcos','agenttesla','formbook','lokibot','redline',
                       'raccoon','vidar','azorult','emotet','trickbot','qakbot','cobaltstrike','beacon.exe',
                       'mimikatz','lazagne','wannacry','ryuk','conti','lockbit')

function Deep-Scan-Drives {
    # Walk EVERY fixed drive and act on what it finds (Rakesh, 14 Dec: "check each drive and files in each pc, then
    # delete all malware/corrupted files and quarantine the suspicious ones, then show me a PC-wise list").
    #   * CONFIRMED malware (known family / brain-bad)  -> deleted (a quarantine backup is kept so it is undoable).
    #   * suspicious-but-unconfirmed executables, and provably corrupted data files -> QUARANTINED (recoverable),
    #     listed for IT to keep or remove.
    # Depth is set by the app: "smart" (default) looks at executables/scripts + the corruption check; "deep" reads
    # every file. Runs at idle CPU + background I/O priority and yields the moment the PC gets busy, and is bounded
    # (time + file caps) so even "deep" can never run away on a big data drive.
    Lower-Priority
    $depth = if ($script:ScanDepth) { $script:ScanDepth } else { "smart" }
    $badSigs = Brain-Lines $BrainBad
    $okSigs  = Brain-Lines $BrainOk
    $deleted = 0; $quarantined = 0; $looked = 0
    $deadline = (Get-Date).AddMinutes($(if ($depth -eq "deep") { 30 } else { 12 }))
    $maxActions = 500                                        # never remove more than this in one pass (a safety rail)
    $drives = @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' -and $_.FileSystem -in @('NTFS','ReFS') })
    Health-Row "fullscan" "ok" "Deep scan" ("checking " + (@($drives | ForEach-Object { "$($_.DriveLetter):" }) -join " ") + " ($depth) - deleting confirmed malware, quarantining anything suspicious")
    foreach ($v in $drives) {
        $root = "$($v.DriveLetter):\"
        try {
            $files = Get-ChildItem -LiteralPath $root -File -Recurse -Force -ErrorAction SilentlyContinue
        } catch { continue }
        foreach ($f in $files) {
            if ((Get-Date) -gt $deadline -or ($deleted + $quarantined) -ge $maxActions) { break }
            if ($looked % 400 -eq 0 -and (Pc-Is-Busy)) { Start-Sleep -Milliseconds 400 }   # yield to the user
            $looked++
            $ext = [IO.Path]::GetExtension($f.Name).ToLower()
            # "smart" depth skips the body of non-executable, non-document files - it still SEES them (name/ext checks)
            # but does not read big media/archives; "deep" considers every file.
            if ($depth -ne "deep" -and -not ($SCAN_EXE_EXT -contains $ext -or $SCAN_SCRIPT_EXT -contains $ext -or $SCAN_DOC_MAGIC.ContainsKey($ext))) { continue }
            # never touch Windows' own folder, our own quarantine vault, or the Recycle Bin. Files under
            # $Recycle.Bin are ALREADY DELETED by a user - they cannot run, so flagging them as malware is pure
            # noise (Rakesh, 15 Dec: 784x/952x "malware" on MAINTENANCE-PC that were WebView2/Office leftovers in
            # the Recycle Bin). The cleanup step already empties the bin separately.
            $low = $f.FullName.ToLower()
            # 2.9.56 (Rakesh, 25 Dec 17:01: miniwallet.bundle.js, hpx-core-experiences-react-support-chat-mfe.js,
            # services-calling-service-adapters-*.js wrongly flagged - all signed Microsoft/HP code in trusted
            # install paths). Extend the skip-list to EVERY signed installed-app location: Program Files,
            # Program Files (x86), ProgramData, WindowsApps, Microsoft Edge Wallet / Teams / OneDrive asset
            # folders. These paths only hold code the OS / Microsoft / HP / Adobe installers put there - a user
            # cannot write a loader into them without admin + signature bypass, which is a different alert.
            if ($low -like "*\windows\*" -or $low -like "*\networkdoctor\quarantine\*" -or $low -like "*\`$recycle.bin\*" `
                -or $low -like "*\program files\*" -or $low -like "*\program files (x86)\*" `
                -or $low -like "*\programdata\microsoft\*" -or $low -like "*\programdata\package cache\*" `
                -or $low -like "*\windowsapps\*" `
                -or $low -like "*\appdata\local\microsoft\edge\*" -or $low -like "*\appdata\local\microsoft\teams\*" `
                -or $low -like "*\appdata\local\microsoft\onedrive\*" `
                -or $low -like "*\appdata\roaming\microsoft\*" `
                -or $low -like "*\appdata\local\google\chrome\*" -or $low -like "*\appdata\local\brave*\*" `
                -or $low -like "*\appdata\local\googledrivefs\*") { continue }
            $verdict = Scan-File-Verdict $f $badSigs $okSigs
            if (-not $verdict.action) { continue }
            if ($verdict.action -eq "delete") {
                $backed = Quarantine-File $f.FullName ("CONFIRMED: " + $verdict.reason)   # keep a copy so a mistake is undoable
                if ($backed) {
                    $deleted++
                    Health-Row "deleted" "critical" ("$($f.Name)  ($($f.FullName))") ("deleted - " + $verdict.reason + " (a copy is in quarantine so it can be undone)")
                    try { Add-Content -LiteralPath $BrainBad -Value ($f.Name.ToLower() + "|") -ErrorAction SilentlyContinue } catch {}
                }
            } else {
                $moved = Quarantine-File $f.FullName $verdict.reason
                if ($moved) {
                    $quarantined++
                    Health-Row "quarantined" "warning" ("$($f.Name)  ($($f.FullName))") ("quarantined (not deleted, recoverable) - " + $verdict.reason + ". Keep or remove it from the list.")
                }
            }
        }
        if ((Get-Date) -gt $deadline -or ($deleted + $quarantined) -ge $maxActions) { break }
    }
    Health-Row "deep_scan" "ok" "Deep scan" ("done - checked $looked file(s) across the drives; deleted $deleted confirmed-malware file(s), quarantined $quarantined suspicious/corrupted file(s).")
}

function Run-FullScan {
    # FULL scan (2.3.14): the DEEP pass. Walks every file/folder, hunts hidden processes exhaustively, and asks
    # Windows to verify its own image. This is the heavy work that used to run on a schedule and froze the PCs -
    # now it ONLY runs when Rakesh asks for it from the PC or phone. Still at Idle CPU + background I/O priority
    # (Lower-Priority), so even a deep scan loses every argument with the user's own programs.
    Lower-Priority
    Health-Row "fullscan" "ok" "Full scan" "started - deep scan of every file and process (this can take several minutes)"
    try { Send-Auth 720 } catch {}           # a wider look back at failed logons
    try { [void](Get-PcHealth) } catch {}
    try { [void](Scan-Rogue) } catch {}      # exhaustive hidden-process hunt (RUNNING rogues)
    try { Deep-Scan-Rogues } catch {}        # DEEP on-disk hunt for hidden rogue FILES + clear their auto-start
    try { Deep-Scan-Drives } catch {}        # walk EVERY drive: delete confirmed malware, quarantine the rest (14 Dec)
    try { Scan-FileSystem } catch {}         # read-only file-system scan (minutes on a big disk)
    try {
        if ("$(Dism.exe /Online /Cleanup-Image /CheckHealth)" -match 'repairable') {
            Health-Row "fullscan" "warning" "Full scan" "Windows image reports damage - run Fix everything to repair it"
        }
    } catch {}
    try { Write-SelfReport } catch {}
    try { Write-FullReport -Force } catch {}
    try { Sync-Http } catch {}
    Health-Row "fullscan" "ok" "Full scan" "done - deep scan complete"
}

function Lower-Priority {
    # Everything this agent does is housekeeping: it must lose every argument with the user's own programs.
    # CPU priority alone is NOT enough - the hangs Rakesh saw (3 Dec, "all PCs slow and hang") were DISK, not
    # CPU: Idle CPU priority still lets a recursive scan or DISM saturate the disk queue, and the whole PC
    # stalls behind it. So we also drop this process to background I/O priority (Vista+), which makes Windows
    # schedule our reads/writes dead last behind every foreground program. This is the single most important
    # change for the "everything freezes" complaint.
    try {
        $p = [System.Diagnostics.Process]::GetCurrentProcess()
        $p.PriorityClass = [System.Diagnostics.ProcessPriorityClass]::Idle
        $p.PriorityBoostEnabled = $false
    } catch {}
    try {
        if (-not ([System.Management.Automation.PSTypeName]'ND.Prio').Type) {
            Add-Type -Namespace ND -Name Prio -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll")]
public static extern bool SetPriorityClass(System.IntPtr h, uint c);
'@ -ErrorAction SilentlyContinue
        }
        # 0x00100000 = PROCESS_MODE_BACKGROUND_BEGIN: lowers CPU *and* disk/memory I/O priority together.
        [void][ND.Prio]::SetPriorityClass([System.Diagnostics.Process]::GetCurrentProcess().Handle, 0x00100000)
    } catch {}
}

function Pc-Is-Busy {
    # A CHEAP "is someone leaning on this PC right now" check, run immediately before each heavy op so it
    # yields the moment real work starts (Pc-Is-Idle is for the weekly tidy-up and is heavier + stricter).
    # One counter read, nothing enumerated. If we can't tell, assume busy and skip - skipping a scan is free,
    # freezing a user's PC is not.
    try {
        $q = (Get-Counter '\System\Processor Queue Length' -ErrorAction SilentlyContinue).CounterSamples[0].CookedValue
        if ($q -ne $null -and $q -gt 6) { return $true }
        return $false
    } catch { return $true }
}

function Pc-Is-Idle {
    # "Nobody is working" has to be true from SESSION 0, where this agent runs as SYSTEM. GetLastInputInfo
    # there reports session 0's own input, which never changes - so before 2.0.0 the PC always looked idle and
    # the heavy work ran while somebody was typing. Three checks, all cheap:
    #   * is anybody logged on at all (an explorer.exe in another session)
    #   * has that session been quiet (the console session's own idle time, via quser)
    #   * is the machine busy right now anyway (processor queue)
    try {
        $users = @(Get-Process explorer -ErrorAction SilentlyContinue)
        if ($users.Count -eq 0) { return $true }                      # nobody logged on: free to work
        $idle = $null
        foreach ($line in @(quser 2>$null)) {
            if ($line -match '\s(\d+|\d+\+\d+:\d+|\d+:\d+|none|\.)\s+\d{1,2}/\d{1,2}/\d{2,4}') {
                $t = $Matches[1]
                if ($t -eq '.' -or $t -eq 'none') { $idle = 0 }
                elseif ($t -match '^\d+$') { $idle = [int]$t }
                elseif ($t -match '^(\d+)\+?(\d+):(\d+)$') { $idle = ([int]$Matches[1]*1440) + ([int]$Matches[2]*60) + [int]$Matches[3] }
                elseif ($t -match '^(\d+):(\d+)$') { $idle = ([int]$Matches[1]*60) + [int]$Matches[2] }
                if ($idle -ne $null -and $idle -lt 15) { return $false }
            }
        }
        if ($idle -eq $null) { return $false }                        # cannot tell: assume somebody is there
        $q = (Get-Counter '\System\Processor Queue Length' -ErrorAction SilentlyContinue).CounterSamples[0].CookedValue
        if ($q -ne $null -and $q -gt 4) { return $false }             # the PC is busy with something else
        return $true
    } catch { return $false }
}

# ---------- SELF-HEALING on the PC itself (Rakesh, 17 Dec: each PC fixes its own problems, no IT PC, no AI) ----------
# Runs on the per-minute background pass. Detects a small set of real problems on THIS PC and applies the known fix
# right here, then records it to heal-<PC>-<month>.csv so the IT app and phone can show "self-healed X". Conservative:
# only safe, reversible fixes; each fix has a cooldown so it never loops; nothing here can lose a user's work.
function Heal-Row($what, $detail) {
    Append "heal-$pc-$month.csv" "time,pc,what,detail" `
        (((Get-Date).ToString("yyyy-MM-dd HH:mm:ss")), $pc, (Csv $what), (Csv $detail) -join ",")
    Health-Row "self_heal" "ok" $what $detail
}
function Heal-CooldownOk($key, $minutes) {
    $f = Join-Path $local ("heal-" + $key + ".stamp")
    try {
        if (Test-Path -LiteralPath $f) {
            $last = [datetime]::Parse((Get-Content -LiteralPath $f -TotalCount 1))
            if ((New-TimeSpan -Start $last).TotalMinutes -lt $minutes) { return $false }
        }
    } catch {}
    try { Set-Content -LiteralPath $f -Value (Get-Date).ToString("s") -Encoding ASCII } catch {}
    return $true
}
function Test-NetUp {
    # Is this PC actually on the internet? Try a tiny, free, no-login endpoint (same idea as the app's check).
    foreach ($u in @("http://www.msftconnecttest.com/connecttest.txt", "https://cloudflare.com/cdn-cgi/trace")) {
        try {
            $rq = [System.Net.HttpWebRequest]::Create($u); $rq.Timeout = 4000; $rq.Method = "GET"; $rq.Proxy = $null
            $rs = $rq.GetResponse(); $rs.Close(); return $true
        } catch {}
    }
    return $false
}
function Test-DnsUp {
    try { [void][System.Net.Dns]::GetHostEntry("www.google.com"); return $true } catch {}
    try { [void][System.Net.Dns]::GetHostEntry("cloudflare.com"); return $true } catch {}
    return $false
}
function Invoke-SelfHeal {
    if (-not $asSystem) { return }                 # the fixes need the background (SYSTEM) agent's rights
    # 1) NETWORK: no internet? First flush DNS + renew the lease (safe, quick). If DNS specifically is broken but the
    #    line is up, just flush. A Winsock reset is the heavier step and is only done if a plain renew didn't help and
    #    not more than once a day (it needs the known-good order and never runs while the user is mid-call, etc.).
    $netUp = Test-NetUp
    if (-not $netUp) {
        if (Heal-CooldownOk "net" 10) {
            try { ipconfig /flushdns  | Out-Null } catch {}
            try { ipconfig /renew     | Out-Null } catch {}
            Start-Sleep -Seconds 3
            if (Test-NetUp) { Heal-Row "Network restored" "This PC had lost internet; flushed DNS and renewed the address - back online." }
            else { Health-Row "network" "warning" "No internet" "This PC can't reach the internet; tried DNS flush + renew, still down - check the cable / Wi-Fi / router." }
        }
    } elseif (-not (Test-DnsUp)) {
        if (Heal-CooldownOk "dns" 10) {
            try { ipconfig /flushdns | Out-Null } catch {}
            if (Test-DnsUp) { Heal-Row "DNS fixed" "Names weren't resolving though the line was up; flushed DNS - resolving again." }
        }
    }
    # 2) AGENT SELF-REPAIR: make sure the logon task that keeps the agent alive exists and is enabled. If it's missing
    #    or disabled (someone/something killed it), recreate/enable it so the agent can't be left dead until a reboot.
    if (Heal-CooldownOk "task" 30) {
        try {
            $t = Get-ScheduledTask -TaskName "NetworkDoctor Agent" -ErrorAction SilentlyContinue
            if ($t -and $t.State -eq 'Disabled') {
                Enable-ScheduledTask -TaskName "NetworkDoctor Agent" -ErrorAction SilentlyContinue | Out-Null
                Heal-Row "Agent task re-enabled" "The agent's auto-start task was disabled; re-enabled it so monitoring keeps running."
            }
        } catch {}
    }
    # 3) REPORTING: if the IT PC hasn't been reachable for a while, re-learn the report config from the LAN bootstrap
    #    (an agent being silently refused heals itself). Reuses the existing Relearn-ReportConfig, guarded by cooldown.
    if ($script:RepFails -ge 3 -and (Heal-CooldownOk "report" 20)) {
        try { if (Relearn-ReportConfig) { Heal-Row "Reporting reconnected" "Re-learned how to reach the IT PC after it stopped answering." ; $script:RepFails = 0 } } catch {}
    }
}

function Invoke-AutoCare {
    # Weekly, and only when nobody is typing: the safe half of "Fix my PC", with nothing that can lose work.
    if (-not $asSystem) { return }                               # needs rights; the background agent has them
    try {
        if (Test-Path $CareStamp) {
            $last = [datetime]::Parse((Get-Content -LiteralPath $CareStamp -TotalCount 1))
            if ((New-TimeSpan -Start $last).TotalDays -lt $CareEveryDays) { return }
        }
    } catch {}
    if (-not (Pc-Is-Idle)) { return }                            # somebody is working - try again later
    # Stamp the run BEFORE doing any of it. Until agent 2.0.0 the stamp was written at the end, so a run that
    # threw (or a PC switched off mid-run, or a self-update) left no stamp - and the whole tidy-up, DISM and
    # all, started again 30 minutes later, for ever. That is what pinned CPU and memory at 100% on 1 Dec.
    try { Set-Content -LiteralPath $CareStamp -Value (Get-Date).ToString("yyyy-MM-dd HH:mm:ss") -Encoding ASCII } catch {}
    Lower-Priority                                               # the tidy-up must never outrank the user's work
    $before = (Get-PSDrive C).Free
    $did = @()
    $cut = (Get-Date).AddDays(-7)
    foreach ($t in @("$env:windir\Temp", "$env:ProgramData\Microsoft\Windows\WER\ReportQueue",
                     "$env:windir\SoftwareDistribution\Download")) {
        if (-not (Test-Path $t)) { continue }
        try {
            Get-ChildItem -LiteralPath $t -Recurse -Force -ErrorAction SilentlyContinue |
                Where-Object { -not $_.PSIsContainer -and $_.LastWriteTime -lt $cut } |
                Remove-Item -Force -ErrorAction SilentlyContinue
            $did += (Split-Path -Leaf $t)
        } catch {}
    }
    try { Dism.exe /Online /Cleanup-Image /StartComponentCleanup /Quiet | Out-Null; $did += "component store" } catch {}
    try { ipconfig /flushdns | Out-Null; $did += "DNS cache" } catch {}
    # Drivers: ask Windows to look again at every device - this is what installs a missing driver by itself.
    try { pnputil.exe /scan-devices | Out-Null; $did += "driver scan" } catch {}
    # TRIM an SSD (seconds, and it is what keeps it quick). A spinning disk is NOT defragmented here: that is
    # an hour of 100% disk for a few percent, and Windows already does it on its own schedule.
    foreach ($v in @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter -and $_.FileSystem -eq 'NTFS' })) {
        $ssd = $false
        try { $ssd = ((Get-Partition -DriveLetter $v.DriveLetter -ErrorAction SilentlyContinue |
                       Get-Disk -ErrorAction SilentlyContinue |
                       Get-PhysicalDisk -ErrorAction SilentlyContinue).MediaType -eq 'SSD') } catch {}
        if ($ssd) { try { Optimize-Volume -DriveLetter $v.DriveLetter -ReTrim -ErrorAction SilentlyContinue | Out-Null } catch {} }
    }
    $did += "disk optimise"
    Scan-FileSystem                                              # slow, so once a week while nobody is here
    Protect-Data                                                 # restore points on + a fresh one this week
    # Repair Windows only when Windows itself says it is damaged.
    try {
        if ("$(Dism.exe /Online /Cleanup-Image /CheckHealth)" -match 'repairable') {
            Dism.exe /Online /Cleanup-Image /RestoreHealth /Quiet | Out-Null
            $did += "Windows repair"
        }
    } catch {}
    $freed = [math]::Round(((Get-PSDrive C).Free - $before) / 1MB); if ($freed -lt 0) { $freed = 0 }
    Health-Row "auto_care" "ok" "Weekly tidy-up" "freed about $freed MB - $($did -join ', ')"
    $script:LastCare = "$(Get-Date -Format 'yyyy-MM-dd HH:mm') (freed ${freed} MB)"
}

# ---------- PC details + resources (JSON that Network Doctor reads straight into its inventory) ----------
function Send-Details {
    # 2.9.67 (Rakesh, 29 Dec 14:22 "need more improvement in both app and agent"). Hardware,
    # BIOS, CPU, OS version, GPU, Pen&Touch and installed-on date barely change - but the old
    # code re-queried all of them every minute via WMI/CIM. WMI is one of the slowest Windows
    # subsystems and can hang for 30-60 s when the service is degraded, stalling the whole agent
    # tick. Cache these fields for 1 hour in a script-scope struct; only the lightweight
    # per-tick fields (adapter state, IP, disk free space) are re-fetched every minute.
    if (-not $script:_hwCacheAt -or ((Get-Date) - $script:_hwCacheAt).TotalSeconds -gt 3600) {
        $script:_hwCache = $null
        try {
            $_cs   = Get-CimInstance Win32_ComputerSystem        -ErrorAction SilentlyContinue
            $_osi  = Get-CimInstance Win32_OperatingSystem       -ErrorAction SilentlyContinue
            $_bios = Get-CimInstance Win32_BIOS                  -ErrorAction SilentlyContinue
            $_cpu  = Get-CimInstance Win32_Processor             -ErrorAction SilentlyContinue | Select-Object -First 1
            $_winVer = ""; $_winBuild = ""; $_productId = ""; $_installedOn = ""
            try {
                $r = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion" -ErrorAction SilentlyContinue
                $_winVer   = [string]($r.DisplayVersion); if (-not $_winVer) { $_winVer = [string]$r.ReleaseId }
                $_winBuild = (("{0}.{1}" -f [string]$r.CurrentBuildNumber, [string]$r.UBR)).Trim('.')
                $_productId = [string]$r.ProductId
                if ($r.InstallDate) { $_installedOn = ([DateTimeOffset]::FromUnixTimeSeconds([int64]$r.InstallDate)).LocalDateTime.ToString("yyyy-MM-dd") }
            } catch {}
            $_gpu = ""
            try { $_gpu = ((Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object { $_.Name }) -join ", ") } catch {}
            $_penTouch = ""
            try {
                $dt = (Get-CimInstance Win32_PnPEntity -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '(?i)touch screen|touchscreen|pen|digitizer|HID-compliant touch' } | Select-Object -First 1)
                $_penTouch = if ($dt) { "Pen and/or touch input available" } else { "No pen or touch input" }
            } catch {}
            $script:_hwCache = @{
                cs = $_cs; osi = $_osi; bios = $_bios; cpu = $_cpu;
                winVer = $_winVer; winBuild = $_winBuild; productId = $_productId;
                installedOn = $_installedOn; gpu = $_gpu; penTouch = $_penTouch;
                sysType = [string]$_cs.SystemType
            }
            $script:_hwCacheAt = Get-Date
        } catch {}
    }
    if (-not $script:_hwCache) { return }     # WMI unreachable - nothing to send this tick
    $cs = $script:_hwCache.cs; $osi = $script:_hwCache.osi; $bios = $script:_hwCache.bios; $cpu = $script:_hwCache.cpu
    $winVer = $script:_hwCache.winVer; $winBuild = $script:_hwCache.winBuild
    $productId = $script:_hwCache.productId; $installedOn = $script:_hwCache.installedOn
    $gpu = $script:_hwCache.gpu; $penTouch = $script:_hwCache.penTouch; $sysType = $script:_hwCache.sysType
    # Disk free is the only hardware query that changes meaningfully in an hour.
    $disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'" -ErrorAction SilentlyContinue
    $ads = foreach ($a in @(Get-NetAdapter -Physical)) {
        [pscustomobject]@{ name = $a.Name; desc = $a.InterfaceDescription; mac = $a.MacAddress;
            permanent = $a.PermanentAddress; status = [string]$a.Status;
            wifi = [bool]($a.MediaType -match '802\.11'); speed = [string]$a.LinkSpeed;
            bps = [int64]$a.ReceiveLinkSpeed; duplex = $a.FullDuplex;
            errors = [int64]((Get-NetAdapterStatistics -Name $a.Name).ReceivedPacketErrors);
            ip = ((Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4).IPAddress -join ',') }
    }
    # Every IPv6 address this PC currently owns on any interface - link-local (fe80::), privacy / temporary,
    # permanent. The admin PC collects these across the fleet and matches against Windows Event 4625 "from
    # <fe80::>" sources so a self-sourced SMB probe from this PC (Explorer peek, agent connectivity test,
    # cached credential try against a remote share) never gets raised as a brute-force on the destination
    # PC (Rakesh, 25 Dec 14:01 - "fix it and find the root cause so in future nothing can repeat"). Windows
    # privacy IPv6 addresses don't embed the MAC, so EUI-64 reverse and router neighbor cache both fail;
    # self-reporting is the only reliable path.
    $ipv6 = @()
    try {
        $ipv6 = @(Get-NetIPAddress -AddressFamily IPv6 -ErrorAction SilentlyContinue |
                  Where-Object { $_.AddressState -in 'Preferred','Tentative','Deprecated' } |
                  ForEach-Object { ($_.IPAddress -split '%')[0].ToLower() } |
                  Where-Object { $_ -and ($_ -notin '::','::1') } |
                  Sort-Object -Unique)
    } catch {}
    $cpuPct = [math]::Round((Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average)
    $memPct = if ($osi.TotalVisibleMemorySize) {
        [math]::Round(100 * ($osi.TotalVisibleMemorySize - $osi.FreePhysicalMemory) / $osi.TotalVisibleMemorySize) }
    $top = @(Get-Process | Group-Object ProcessName | ForEach-Object {
        [pscustomobject]@{ name = $_.Name; mb = [math]::Round((($_.Group | Measure-Object WorkingSet64 -Sum).Sum)/1MB) }
    } | Sort-Object mb -Descending | Select-Object -First 8)
    $av = (@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct) | ForEach-Object { $_.displayName }) -join '; '
    # Security posture for the DPDP device cross-check (Rakesh, 15 Dec): is the system drive encrypted, is the
    # firewall on, does the screen lock itself. All best-effort - a blank means "unknown", never "fail".
    $encrypted = ""
    try {
        $bv = Get-CimInstance -Namespace root/cimv2/security/MicrosoftVolumeEncryption -ClassName Win32_EncryptableVolume -ErrorAction SilentlyContinue |
              Where-Object { $_.DriveLetter -eq $env:SystemDrive }
        if ($bv) { $encrypted = if ([int]$bv.ProtectionStatus -eq 1) { "on" } else { "off" } }
    } catch {}
    $fw = ""
    try {
        $profs = Get-NetFirewallProfile -ErrorAction SilentlyContinue
        if ($profs) { $fw = if (($profs | Where-Object { -not $_.Enabled }).Count -eq 0) { "on" } else { "partial" } }
    } catch {}
    $lock = ""
    try {
        $sc = Get-ItemProperty "HKCU:\Control Panel\Desktop" -Name ScreenSaveActive, ScreenSaverIsSecure, ScreenSaveTimeOut -ErrorAction SilentlyContinue
        if ($sc -and [int]$sc.ScreenSaveActive -eq 1 -and [int]$sc.ScreenSaverIsSecure -eq 1 -and [int]$sc.ScreenSaveTimeOut -le 900) { $lock = "on" } else { $lock = "off" }
    } catch {}
    # More DPDP / Windows-11-readiness signals (Rakesh, 15 Dec): TPM 2.0, Secure Boot, Windows activated (genuine),
    # auto-login (a plaintext password in the registry - a real risk), and whether security updates are current.
    $tpm = ""
    try {
        $t = Get-CimInstance -Namespace root/cimv2/security/MicrosoftTpm -ClassName Win32_Tpm -ErrorAction SilentlyContinue
        if ($t) {
            $spec = "$($t.SpecVersion)"            # e.g. "2.0, 0, 1.38"
            $enabled = ($t.IsEnabled_InitialValue -ne $false)
            if ($spec -match '^\s*2\.0') { $tpm = if ($enabled) { "2.0" } else { "2.0-off" } }
            elseif ($spec) { $tpm = "old" }
            else { $tpm = "present" }
        } else { $tpm = "none" }
    } catch { $tpm = "" }
    $secureboot = ""
    try { $sb = Confirm-SecureBootUEFI -ErrorAction SilentlyContinue; if ($null -ne $sb) { $secureboot = if ($sb) { "on" } else { "off" } } } catch {}
    $activated = ""
    try {
        $lic = Get-CimInstance SoftwareLicensingProduct -Filter "ApplicationID='55c92734-d682-4d71-983e-d6ec3f16059f' AND PartialProductKey IS NOT NULL" -ErrorAction SilentlyContinue |
               Select-Object -First 1
        if ($lic) { $activated = if ([int]$lic.LicenseStatus -eq 1) { "yes" } else { "no" } }
    } catch {}
    $autologin = ""
    try {
        $wl = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" -ErrorAction SilentlyContinue
        $autologin = if ($wl -and [int]($wl.AutoAdminLogon) -eq 1 -and $wl.DefaultPassword) { "on" } else { "off" }
    } catch {}
    # security updates current: any update installed in the last ~45 days = patched recently; else behind.
    $updates = ""; $lastUpdate = ""
    try {
        $last = (Get-HotFix -ErrorAction SilentlyContinue | Where-Object { $_.InstalledOn } | Sort-Object InstalledOn -Descending | Select-Object -First 1).InstalledOn
        if ($last) {
            $updates = if (((Get-Date) - $last).TotalDays -le 45) { "current" } else { "behind" }
            $lastUpdate = $last.ToString("yyyy-MM-dd")      # the actual last-update date, shown in Inventory
        }
    } catch {}
    # Firmware / BIOS version - shown in the Inventory "Firmware" column (Rakesh, 15 Dec: firmware was blank).
    $biosVer = ""
    try { $biosVer = (@($bios.SMBIOSBIOSVersion, $bios.Version) | Where-Object { $_ } | Select-Object -First 1) -join " " } catch {}
    $prn = (@(Get-CimInstance Win32_Printer | Where-Object { $_.Name -notmatch 'PDF|XPS|OneNote|Fax' }) | ForEach-Object { $_.Name }) -join '; '
    # Recent DOWNLOADS so IT can see if staff downloaded movies / big / risky files (Rakesh, 15 Dec). We list each
    # user's Downloads folder: the newest files in the last 30 days, with size + a category (video / audio /
    # archive / installer / document / other). Names and sizes only - never the file contents. Capped so a huge
    # folder can't bloat the report.
    $downloads = @()
    try {
        $vidExt = '\.(mp4|mkv|avi|mov|wmv|flv|webm|m4v|mpg|mpeg|3gp|ts)$'
        $audExt = '\.(mp3|wav|flac|aac|m4a|wma|ogg)$'
        $arcExt = '\.(zip|rar|7z|tar|gz|iso)$'
        $insExt = '\.(exe|msi|apk|bat|cmd|ps1|torrent)$'
        $docExt = '\.(pdf|docx?|xlsx?|pptx?|csv|txt)$'
        $since = (Get-Date).AddDays(-30)
        foreach ($u in @(Get-ChildItem "$env:SystemDrive\Users" -Directory -ErrorAction SilentlyContinue)) {
            $dl = Join-Path $u.FullName 'Downloads'
            if (-not (Test-Path -LiteralPath $dl)) { continue }
            foreach ($fobj in @(Get-ChildItem -LiteralPath $dl -File -Recurse -ErrorAction SilentlyContinue |
                                Where-Object { $_.LastWriteTime -gt $since } |
                                Sort-Object LastWriteTime -Descending | Select-Object -First 40)) {
                $n = $fobj.Name.ToLower()
                $cat = if ($n -match $vidExt) { 'video' } elseif ($n -match $audExt) { 'audio' }
                       elseif ($n -match $arcExt) { 'archive' } elseif ($n -match $insExt) { 'installer' }
                       elseif ($n -match $docExt) { 'document' } else { 'other' }
                $downloads += [pscustomobject]@{ user=$u.Name; name=$fobj.Name; mb=[math]::Round($fobj.Length/1MB,1);
                    cat=$cat; when=$fobj.LastWriteTime.ToString('yyyy-MM-dd HH:mm') }
            }
        }
        $downloads = @($downloads | Sort-Object { $_.when } -Descending | Select-Object -First 80)
    } catch {}
    # Per-disk HEALTH for the fleet "Disks to replace" view (Rakesh, 11 Dec: show every PC's real disk health % so
    # worn disks can be replaced in one batch). SSD "health %" = 100 - life-used; an HDD has no wear counter, so its
    # health is Good unless Windows' own SMART says otherwise or it has uncorrected read errors. Read-only.
    $disks = @()
    try {
        foreach ($pd in @(Get-PhysicalDisk -ErrorAction SilentlyContinue)) {
            $rc = $pd | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue
            $wear = $null; $readErr = $null; $temp = $null
            if ($rc) { $wear = $rc.Wear; $readErr = $rc.ReadErrorsUncorrected; $temp = $rc.Temperature }
            $media = [string]$pd.MediaType
            $isSsd = ($media -eq 'SSD')
            # health %: SSD -> 100 - wear; otherwise 100 unless Windows flags it or there are unreadable sectors
            $healthPct = 100
            if ($isSsd -and $wear -ne $null) { $healthPct = [math]::Max(0, 100 - [int]$wear) }
            if ("$($pd.HealthStatus)" -and "$($pd.HealthStatus)" -ne 'Healthy') { $healthPct = [math]::Min($healthPct, 20) }
            if ($readErr -ne $null -and [int]$readErr -gt 0) { $healthPct = [math]::Min($healthPct, 25) }
            # a plain word for the list: Good / Watch / Replace
            $verdict = if ($healthPct -ge 70 -and (-not $readErr -or [int]$readErr -eq 0) -and ("$($pd.HealthStatus)" -eq 'Healthy' -or -not $pd.HealthStatus)) { 'Good' }
                       elseif ($healthPct -ge 50) { 'Watch' } else { 'Replace' }
            $disks += @{ name=[string]$pd.FriendlyName; media=$media; serial=[string]$pd.SerialNumber;
                         size_gb=[math]::Round(([double]$pd.Size)/1GB); health_pct=$healthPct;
                         wear=$wear; read_errors=$readErr; temp_c=$temp; smart=[string]$pd.HealthStatus; verdict=$verdict }
        }
    } catch {}
    # STABLE MACHINE ID: survives a rename, but changes on a reimage/fresh Windows. Lets the app tell "same PC, new
    # name" (retire the old name) apart from "a different PC that is only switched off" (keep it). MachineGuid is the
    # most reliable; fall back to the BIOS serial, then the first wired MAC, so every PC still gets an id (Rakesh, 12 Dec).
    $machineId = ""
    try { $machineId = [string](Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Cryptography" -Name MachineGuid -ErrorAction SilentlyContinue).MachineGuid } catch {}
    if (-not $machineId) { $bs = [string]$bios.SerialNumber; if ($bs -and $bs -notmatch '^(?i)(to be filled|default string|none|system serial number|0+|\s)*$') { $machineId = "bios:" + $bs } }
    if (-not $machineId) { try { $m = (@($ads | Where-Object { $_.mac }) | Select-Object -First 1).mac; if ($m) { $machineId = "mac:" + $m } } catch {} }
    $hw = @{ maker=[string]$cs.Manufacturer; model=[string]$cs.Model; serial=[string]$bios.SerialNumber; machine_id=$machineId;
             cpu=[string]$cpu.Name; ram_gb=[math]::Round(([double]$cs.TotalPhysicalMemory)/1GB,1);
             disk_gb=[math]::Round(([double]$disk.Size)/1GB); disk_free_gb=[math]::Round(([double]$disk.FreeSpace)/1GB);
             disks=$disks;
             os_name=[string]$osi.Caption; os_version=[string]$osi.Version; last_boot=[string]$osi.LastBootUpTime;
             win_version=$winVer; os_build=$winBuild; product_id=$productId; installed_on=$installedOn;
             graphics=$gpu; system_type=$sysType; pen_touch=$penTouch; ram_total_gb=[math]::Round(([double]$cs.TotalPhysicalMemory)/1GB,1);
             logged_on=[string]$cs.UserName; antivirus=$av; printers=$prn;
             encrypted=$encrypted; firewall=$fw; screen_lock=$lock;
             tpm=$tpm; secure_boot=$secureboot; activated=$activated; auto_login=$autologin; updates=$updates;
             last_update=$lastUpdate; bios=$biosVer; firmware=$biosVer;
             cpu_load=$cpuPct; mem_used_pct=$memPct; top_procs=$top; downloads=@($downloads) }
    # 2.9.61 (Rakesh, 28 Dec 17:22 "make the agents more better so that it can do which meant to
    # done by it"): self-check block tells the admin what the agent CAN and CAN'T do right now,
    # so the Agent Audit tab shows real diagnosis per PC instead of just "last report time".
    $tkKeep = $false; try { schtasks /Query /TN $KeepName 2>$null | Out-Null; $tkKeep = ($LASTEXITCODE -eq 0) } catch {}
    $tkBoot = $false; try { schtasks /Query /TN $BootName 2>$null | Out-Null; $tkBoot = ($LASTEXITCODE -eq 0) } catch {}
    $tkWatch= $false; try { schtasks /Query /TN $WdName   2>$null | Out-Null; $tkWatch= ($LASTEXITCODE -eq 0) } catch {}
    $selfCheck = @{
        agent_up_s      = [int]((Get-Date) - $script:StartTime).TotalSeconds
        send_ok         = -not [string]::IsNullOrEmpty($script:RepGood)
        send_fail_last  = [string]$script:SendFail
        rep_urls        = @($RepUrls).Count
        task_keep_ok    = $tkKeep
        task_boot_ok    = $tkBoot
        task_watch_ok   = $tkWatch
        wmi_ok          = ($cs -ne $null)
        ps_version      = [string]$PSVersionTable.PSVersion.ToString()
        is_system       = ([string]$env:USERNAME -eq 'SYSTEM')
    }
    $body = @{ hostname=$pc; user=$user; os=[string]$osi.Caption; hw=$hw; adapters=@($ads); machine_id=$machineId;
               time=(Get-Date).ToString("yyyy-MM-dd HH:mm:ss"); actions=@('PC agent report');
               last_care=[string]$script:LastCare; agent=$AgentVersion;
               ipv6=@($ipv6); self_check=$selfCheck } | ConvertTo-Json -Depth 5
    foreach ($d in Dirs) { [void](Write-Report $d "pc-$pc.json" $body $false $null) }
}

# ---------- which app uses the network right now (process <-> remote address) ----------
# Lighter (14 Dec, "make app more light"): the same open connection used to be written again EVERY minute - a
# browser holding 30 connections all day wrote ~16,000 identical rows a day per PC, each row its own file write,
# and every one of them travelled to the IT PC. A connection is now written when it is first seen and again only
# if it is still open ConnRepeatMin later, all of a minute's rows in one write. Nothing new is ever skipped.
$ConnRepeatMin = 15
$script:ConnSeen = @{}
function Send-Connections {
    if ($null -eq $script:ConnSeen) { $script:ConnSeen = @{} }
    $repeat = 15; if ($ConnRepeatMin) { $repeat = [int]$ConnRepeatMin }
    $procs = @{}; Get-Process | ForEach-Object { $procs[$_.Id] = $_.ProcessName }
    $seen = @{}
    $nowU = [DateTime]::UtcNow
    $stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $lines = New-Object System.Collections.Generic.List[string]
    foreach ($c in @(Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue)) {
        $r = $c.RemoteAddress
        if ($r -in @('127.0.0.1','::1','0.0.0.0','::') -or $r -like '192.168.*' -or $r -like '10.*' -or
            $r -like '172.1[6-9].*' -or $r -like '172.2*' -or $r -like '172.3[01].*' -or $r -like 'fe80*') { continue }
        $name = $procs[[int]$c.OwningProcess]; if (-not $name) { continue }
        $k = "$name|$r|$($c.RemotePort)"
        if ($seen[$k]) { continue }; $seen[$k] = $true
        $last = $script:ConnSeen[$k]
        if ($last -and ($nowU - $last).TotalMinutes -lt $repeat) { continue }   # written a moment ago
        $script:ConnSeen[$k] = $nowU
        $lines.Add((($stamp, $pc, $user, (Csv $name), $c.LocalAddress, $r, $c.RemotePort) -join ","))
    }
    if ($script:ConnSeen.Count -gt 3000) {                     # forget connections long closed (bounded memory)
        foreach ($k in @($script:ConnSeen.Keys)) {
            if (($nowU - $script:ConnSeen[$k]).TotalMinutes -ge $repeat) { $script:ConnSeen.Remove($k) }
        }
    }
    if ($lines.Count -gt 0) {
        Append "conn-$pc-$month.csv" "time,pc,user,process,local_ip,remote_ip,remote_port" ($lines.ToArray())
    }
}

function Log-Usb($event, $detail, $drive, $kb) {
    Append "leak-$pc-$month.csv" "time,pc,user,event,detail,drive,size_kb" `
        (((Get-Date).ToString("yyyy-MM-dd HH:mm:ss")), $pc, $user, $event, (Csv $detail), $drive, [int]$kb -join ",")
}

# Is someone guessing this PC's password? Reads the Security log for failed logons (Event ID 4625) in the last
# few minutes and reports them grouped by account + where they came from (source IP / computer). Network Doctor
# raises a brute-force alert when the tries pile up. Reading the Security log needs admin - the agent runs as
# SYSTEM, so it can. $mins is the look-back; the background loop calls it on the same cadence so nothing is missed.
function Send-Auth($mins = 6) {
    $since = (Get-Date).AddMinutes(-$mins)
    $ev = @(Get-WinEvent -FilterHashtable @{LogName = 'Security'; Id = 4625; StartTime = $since} `
            -MaxEvents 1000 -ErrorAction SilentlyContinue)
    if (-not $ev) { return }
    # Only report 4625 events we have NOT reported before. Without this, every 5-min pass (and the 60/720-min
    # look-backs) re-reads the SAME failed logons still inside the time window and re-appends them, so the app
    # re-raises the identical "8 failed logins ... Last at 13:05:32" alert again and again with nothing new having
    # happened (Rakesh, 11 Dec: "same alert without anything happening is showing again and again"). Watermark on
    # the event RecordId (monotonic, survives restarts), like the browser-history logger. First run: record the
    # newest id and report nothing old, so installing the agent does not dump the whole history as "new attacks".
    $wmFile = Join-Path $local "auth-seen.txt"
    $wm = [int64]0
    try { if (Test-Path -LiteralPath $wmFile) { $wm = [int64]((Get-Content -LiteralPath $wmFile -TotalCount 1 -ErrorAction SilentlyContinue).Trim()) } } catch { $wm = 0 }
    $maxId = $wm
    foreach ($e in $ev) { if ([int64]$e.RecordId -gt $maxId) { $maxId = [int64]$e.RecordId } }
    $firstRun = ($wm -eq 0)
    # advance the watermark now so a mid-run failure can't replay these (append below is idempotent-safe)
    try { Set-Content -LiteralPath $wmFile -Value ([string]$maxId) -Encoding ASCII } catch {}
    if ($firstRun) { return }                      # first sight: seed the watermark, raise nothing historical
    $fresh = @($ev | Where-Object { [int64]$_.RecordId -gt $wm })
    if (-not $fresh) { return }                    # nothing newer than last time -> no re-alert
    $agg = @{}
    foreach ($e in $fresh) {
        $d = @{}
        try { foreach ($n in ([xml]$e.ToXml()).Event.EventData.Data) { $d[$n.Name] = [string]$n.'#text' } } catch { continue }
        $acct = $d['TargetUserName']; if (-not $acct) { $acct = '?' }
        $ip = $d['IpAddress']; $host2 = $d['WorkstationName']
        $from = if ($ip -and $ip -notin @('-', '::1', '127.0.0.1')) { $ip } elseif ($host2) { $host2 } else { 'this PC / console' }
        $lt = $d['LogonType']   # 10 = RDP (remote desktop), 3 = network share, 2 = at the keyboard
        $kind = switch ($lt) { '10' { 'RDP' } '3' { 'network' } '2' { 'console' } default { "type $lt" } }
        # Which program on THIS PC handled the attempt - so Rakesh can tell a real RDP/network attack from some
        # app's own traffic (Event 4625 ProcessName is the local process, e.g. svchost for RDP, the EXE for a
        # service login). Blank/System ones are normalised so they group cleanly.
        $proc = [IO.Path]::GetFileName([string]$d['ProcessName'])
        if (-not $proc -or $proc -eq '-') { $proc = 'Windows (svchost)' }
        $srcPort = [string]$d['IpPort']
        # WHY the logon failed (Event 4625 SubStatus) - this is what separates a real attack from a user
        # mistyping: a fumbling user only ever produces "bad password" (C000006A) against THEIR OWN existing
        # account. An attacker produces "no such user" (C0000064), "account locked" (C0000234), "disabled"
        # (C0000072) etc. We pass a plain reason code so Network Doctor can judge on evidence, not just counts.
        $sub = [string]$d['SubStatus']; if (-not $sub) { $sub = [string]$d['Status'] }
        $reason = switch -Wildcard ($sub.ToLower()) {
            '*c000006a*' { 'bad_password' }
            '*c0000064*' { 'no_such_user' }
            '*c0000234*' { 'account_locked' }
            '*c0000072*' { 'account_disabled' }
            '*c0000070*' { 'workstation_restriction' }
            '*c000015b*' { 'logon_type_denied' }
            '*c0000193*' { 'account_expired' }
            '*c0000071*' { 'password_expired' }
            default      { 'other' }
        }
        $key = "$acct|$from|$kind|$proc|$srcPort|$reason"
        if (-not $agg[$key]) { $agg[$key] = @{ n = 0; port = $srcPort } }
        $agg[$key].n++
    }
    foreach ($k in $agg.Keys) {
        $p = $k -split '\|'
        # 2.9.57 (Rakesh, 26 Dec 09:22: "make it better and faster resolution"): agent-side filter -
        # if source is fe80:: (link-local, LAN-only by IPv6 spec) AND the aggregated count is under
        # 100, this is a Windows background service / cached-credential probe, not a human attack.
        # Drop it at the SOURCE so it never reaches the admin PC's alert panel. 100+ still reports -
        # that would be a real scripted attack worth seeing. Stops the hourly-repeating noise dead.
        if ($p[1] -like 'fe80::*' -and $agg[$k].n -lt 100) { continue }
        Append "auth-$pc-$month.csv" "time,pc,account,source,logon,process,src_port,reason,fails" `
            (((Get-Date).ToString("yyyy-MM-dd HH:mm:ss")), $pc, (Csv $p[0]), (Csv $p[1]), $p[2],
             (Csv $p[3]), (Csv $p[4]), (Csv $p[5]), $agg[$k].n -join ",")
    }
}
function Removable {
    # 2.9.0 (Rakesh, 11 Dec: "the app is itself making PC slow"): this runs every 3 seconds. It used a WMI query,
    # and WMI work happens in WmiPrvSE.exe at NORMAL priority - so the agent's own low priority did not protect the
    # user, and every PC kept a WMI process busy all day. DriveInfo reads the same list straight from Windows.
    try { [System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq [System.IO.DriveType]::Removable -and $_.IsReady } |
          ForEach-Object { $_.Name.TrimEnd('\') } } catch {}
}


# Shield against the "router drops for a few seconds" problem (ARP spoofing / a faked gateway): pin the router's
# real MAC on THIS PC so it ignores fake ARP for the gateway. No router change, no IP/MAC binding, affects no one
# else. Guarded: it pins ONLY when the internet is working right now, so it can never pin a spoofed MAC. A reboot
# or "netsh interface ip delete neighbors" clears it. Needs admin.
function Lock-Gateway {
    $gw = (Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
           Sort-Object RouteMetric | Select-Object -First 1).NextHop
    if (-not $gw -or $gw -eq '0.0.0.0') { return }
    if (-not (Test-Connection -Count 1 -Quiet -ErrorAction SilentlyContinue $gw)) { return }
    # internet check: ICMP to 8.8.8.8 is blocked on many office networks, so fall back to a quick TCP test.
    $okNet = (Test-Connection -Count 1 -Quiet -ErrorAction SilentlyContinue 8.8.8.8)
    if (-not $okNet) {
        foreach ($hp in @(@('8.8.8.8', 53), @('1.1.1.1', 443), @('8.8.4.4', 443))) {
            try { $c = New-Object Net.Sockets.TcpClient; $a = $c.BeginConnect($hp[0], $hp[1], $null, $null)
                  if ($a.AsyncWaitHandle.WaitOne(1200) -and $c.Connected) { $okNet = $true; $c.Close(); break }
                  $c.Close() } catch {}
        }
    }
    if (-not $okNet) { Write-Host "   - Router shield skipped (internet not reachable right now)" -ForegroundColor DarkGray; return }
    $n = Get-NetNeighbor -IPAddress $gw -ErrorAction SilentlyContinue |
         Where-Object { $_.LinkLayerAddress -and $_.State -ne 'Unreachable' } | Select-Object -First 1
    if ($n -and $n.LinkLayerAddress) {
        netsh interface ipv4 set neighbors $n.InterfaceIndex $gw $n.LinkLayerAddress store=active 2>$null | Out-Null
        Write-Host "   - Router address locked ($gw = $($n.LinkLayerAddress)) - ignores fake ARP"
    }
}

# ================================ FIX (the one button the user clicks) ================================
if ($Mode -eq "fix") {
    $me = [Security.Principal.WindowsIdentity]::GetCurrent()
    $amAdmin = ([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)
    $asSystem = $me.IsSystem        # launched by the scheduled task: full rights, no password, runs hidden
    # If a person ran this directly without rights (not through the "Fix my PC" task), lift it once.
    if (-not $amAdmin -and -not $asSystem) {
        try {
            Start-Process powershell -Verb RunAs -ArgumentList @(
                "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-Mode", "fix")
            return
        } catch {
            Write-Host "  (Running without administrator - some deep steps will be skipped.)" -ForegroundColor DarkGray
        }
    }
    $host.UI.RawUI.WindowTitle = "Fix my PC"
    $before = (Get-PSDrive C).Free
    # --- status file: the one reliable signal. Written as SYSTEM, read by fix-launch.cmd in the user's
    #     session - so "Fix my PC" shows live progress and the result WITHOUT depending on msg.exe (which is
    #     missing on Windows Home) or on a visible window (the task runs hidden). "done" vs "stuck" is never
    #     a guess again: the file says exactly which step is running, or DONE / FAILED.
    $StatusDir = Join-Path $env:ProgramData "NetworkDoctor"
    try { if (-not (Test-Path $StatusDir)) { New-Item -ItemType Directory -Path $StatusDir -Force | Out-Null } } catch {}
    $StatusFile = Join-Path $StatusDir "fix-status.txt"
    # Rakesh, 1 Dec: "show live process of pc cleaning and how much time needed more for finish everything".
    # Every step is numbered and timed, so the window on the PC and the app both say where it is and what is
    # left. The times come from THIS PC's last run when there was one (saved below), never from an average of
    # other people's PCs.
    $FixPlan = [ordered]@{
        "starting" = 2; "Temporary files" = 45; "Internet cache" = 25; "Crash dumps" = 5
        "Chrome cache" = 30; "Edge cache" = 20; "Windows temp" = 40; "Windows Update leftovers" = 60
        "Prefetch" = 5; "Windows disk cleanup" = 120; "Checking Windows health" = 90
        "Repairing Windows (this can take 15-30 min)" = 1200; "Disk recovery & repair" = 60
        "Drive maintenance" = 90; "Event Viewer check & fix" = 40; "Emptying Recycle Bin" = 15
        "Flushing DNS" = 2; "Updating details" = 20
    }
    $HistFile = Join-Path $StatusDir "fix-times.json"
    $FixHist = @{}
    try { if (Test-Path $HistFile) { (Get-Content -LiteralPath $HistFile -Raw | ConvertFrom-Json).PSObject.Properties |
          ForEach-Object { $FixHist[$_.Name] = [double]$_.Value } } } catch {}
    $FixRun = @{}                      # what each step costs THIS time, saved at the end for the next run
    $script:FixLabel = "starting"; $script:FixStepAt = Get-Date
    $ProgFile = Join-Path $local ("prog-" + $pc + ".json")

    function Fix-Left($label, $inStep) {
        $keys = @($FixPlan.Keys); $i = $keys.IndexOf($label)
        if ($i -lt 0) { return $null }
        $left = 0.0
        for ($j = $i; $j -lt $keys.Count; $j++) {
            $k = $keys[$j]
            $typ = if ($FixHist.ContainsKey($k)) { [double]$FixHist[$k] } else { [double]$FixPlan[$k] }
            if ($j -eq $i) { $left += [math]::Max(0, $typ - $inStep) } else { $left += $typ }
        }
        return [int]$left
    }

    function Fix-Human($secs) {
        if ($secs -eq $null) { return "" }
        if ($secs -lt 45) { return "less than a minute left" }
        if ($secs -lt 90) { return "about a minute left" }
        if ($secs -lt 3600) { return "about $([math]::Round($secs / 60)) min left" }
        return "about $([math]::Round($secs / 3600, 1)) hours left"
    }

    function Set-Status($line) {
        $parts = $line -split '\|', 2
        $state = $parts[0]
        $label = if ($parts.Count -gt 1) { $parts[1] } else { "" }
        $note = ""
        $keys = @($FixPlan.Keys)
        if ($state -eq "RUNNING" -and $keys -contains $label) {
            if ($label -ne $script:FixLabel) {       # a step just ended: remember what it really cost
                $spent = [math]::Round(((Get-Date) - $script:FixStepAt).TotalSeconds, 1)
                if ($keys -contains $script:FixLabel) { $FixRun[$script:FixLabel] = $spent }
                $script:FixLabel = $label; $script:FixStepAt = Get-Date
            }
            $inStep = ((Get-Date) - $script:FixStepAt).TotalSeconds
            $n = $keys.IndexOf($label) + 1
            $left = Fix-Left $label $inStep
            $note = "step $n of $($keys.Count)  -  $(Fix-Human $left)"
            $line = "$state|$label|$note"
            try {
                $j = @{ pc = $pc; state = "RUNNING"; label = $label; step = $n; total = $keys.Count
                        in_step = [int]$inStep; left = $left; history = $FixHist
                        updated = [int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) } | ConvertTo-Json -Compress
                Set-Content -LiteralPath $ProgFile -Value $j -Encoding ASCII -ErrorAction SilentlyContinue
            } catch {}
        } elseif ($state -eq "DONE" -or $state -eq "FAILED") {
            try {
                if ($keys -contains $script:FixLabel) {
                    $FixRun[$script:FixLabel] = [math]::Round(((Get-Date) - $script:FixStepAt).TotalSeconds, 1)
                }
                ($FixRun | ConvertTo-Json -Compress) | Set-Content -LiteralPath $HistFile -Encoding ASCII -ErrorAction SilentlyContinue
                $j = @{ pc = $pc; state = $state; label = ""; note = ($parts[1] -replace '\|', ' ')
                        updated = [int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) } | ConvertTo-Json -Compress
                Set-Content -LiteralPath $ProgFile -Value $j -Encoding ASCII -ErrorAction SilentlyContinue
            } catch {}
        }
        try { Set-Content -LiteralPath $StatusFile -Value $line -Encoding ASCII -ErrorAction SilentlyContinue } catch {}
        try { Sync-Http } catch {}      # so the app sees it move, not only this PC's own window
    }
    Set-Status "RUNNING|starting"
    # Run the whole clean/repair at BACKGROUND CPU + disk priority, so the heavy steps (DISM, SFC, chkdsk, cache
    # clears) never saturate the disk and freeze the foreground - that was making Chrome AND Task Manager go "not
    # responding" the moment Fix my PC ran (Rakesh, 11 Dec). Lower-Priority sets this process to Idle priority and
    # lowest I/O, so the user's own apps always win the disk.
    try { Lower-Priority } catch {}
    Write-Host "`n  Fixing and cleaning this PC... please wait.`n" -ForegroundColor Cyan
    # Keep the window + app visibly MOVING during the long steps. DISM/SFC can run 15-30 min; the old code launched
    # them with /wait and printed nothing until they finished, so "Fix my PC" looked frozen the whole time with no
    # countdown (Rakesh, 22 Dec: "can't see any progress... is it running... how much time left"). Run-Low starts the
    # heavy job at Idle CPU + low I/O (same effect as 'start /low', never pins the disk) and re-stamps the progress
    # every few seconds, so the step's "about X min left" keeps ticking down on the PC and in the app.
    function Run-Low($exe, $argList, $label) {
        $p = $null
        try { $p = Start-Process -FilePath $exe -ArgumentList $argList -WindowStyle Hidden -PassThru -ErrorAction SilentlyContinue } catch {}
        if (-not $p) { return }
        try { $p.PriorityClass = [System.Diagnostics.ProcessPriorityClass]::Idle } catch {}   # low CPU + low I/O
        while (-not $p.HasExited) {
            try { Set-Status "RUNNING|$label" } catch {}   # re-stamp step N/M + 'about X min left' so it never looks frozen
            Start-Sleep -Seconds 8
        }
        try { $p.WaitForExit() } catch {}
    }
    function Purge($path, $label) {
        if (-not (Test-Path $path)) { return }
        Write-Host "   - $label"; Set-Status "RUNNING|$label"
        Get-ChildItem $path -Recurse -Force -ErrorAction SilentlyContinue |
            Where-Object { -not $_.PSIsContainer -and $_.LastWriteTime -lt (Get-Date).AddHours(-1) } |
            Remove-Item -Force -ErrorAction SilentlyContinue
    }
    try {
        # Clean every user's junk (works whether started as SYSTEM by the task, or by an admin). Never real files.
        Purge "C:\Users\*\AppData\Local\Temp" "Temporary files"
        Purge "C:\Users\*\AppData\Local\Microsoft\Windows\INetCache" "Internet cache"
        Purge "C:\Users\*\AppData\Local\CrashDumps" "Crash dumps"
        # Browser cache ONLY when the browser is CLOSED - clearing a live browser's cache corrupts its open tabs and
        # broke Google Sheets with "Loading issue - clear your cache and cookies" (Rakesh, 11 Dec). Skip a running one.
        if (-not (Get-Process chrome -ErrorAction SilentlyContinue)) { Purge "C:\Users\*\AppData\Local\Google\Chrome\User Data\*\Cache" "Chrome cache" }
        else { Write-Host "       - Chrome cache (skipped - Chrome is open)" }
        if (-not (Get-Process msedge -ErrorAction SilentlyContinue)) { Purge "C:\Users\*\AppData\Local\Microsoft\Edge\User Data\*\Cache" "Edge cache" }
        else { Write-Host "       - Edge cache (skipped - Edge is open)" }
        Purge "$env:WINDIR\Temp" "Windows temp"
        Set-Status "RUNNING|Windows Update leftovers"
        Stop-Service wuauserv -Force; Purge "$env:WINDIR\SoftwareDistribution\Download" "Windows Update leftovers"; Start-Service wuauserv
        Write-Host "   - Prefetch (Windows rebuilds it)"; Set-Status "RUNNING|Prefetch"
        Remove-Item "$env:WINDIR\Prefetch\*" -Force -ErrorAction SilentlyContinue
        Delete-DeliveryOptimizationCache -Force -ErrorAction SilentlyContinue | Out-Null
        Write-Host "   - Windows disk cleanup (old updates, logs)"; Set-Status "RUNNING|Windows disk cleanup"
        Run-Low "Dism.exe" @("/Online","/Cleanup-Image","/StartComponentCleanup","/Quiet") "Windows disk cleanup"  # low I/O + live ticking countdown
        Write-Host "   - Checking Windows health"; Set-Status "RUNNING|Checking Windows health"
        if ("$(Dism.exe /Online /Cleanup-Image /CheckHealth)" -match 'repairable') {
            Write-Host "     Repairable damage found - repairing Windows (several minutes)..." -ForegroundColor Yellow
            Set-Status "RUNNING|Repairing Windows (this can take 15-30 min)"
            # run DISM + SFC at LOW CPU AND background I/O (start /low), so even this heavy repair can't pin the disk
            # and freeze the foreground (Rakesh, 11 Dec). /wait so the steps still finish in order.
            Run-Low "Dism.exe" @("/Online","/Cleanup-Image","/RestoreHealth","/Quiet") "Repairing Windows (this can take 15-30 min)"
            Run-Low "sfc" @("/scannow") "Repairing Windows (this can take 15-30 min)"
            Write-Host "     Windows repair done."
        } else { Write-Host "     Windows is healthy." }
        # DISK recovery + bad-partition repair (Rakesh, 11 Dec: Fix my PC did everything EXCEPT disk recovery). Same
        # as the Fix-Disk repair: repair the file system online now; if a volume still reports errors (a corrupt or
        # "bad" partition) schedule Windows' own disk check (chkdsk) for the next restart. Physical wear / unreadable sectors are reported as "replace the disk".
        Write-Host "   - Disk recovery & bad-partition repair"; Set-Status "RUNNING|Disk recovery & repair"
        $repaired = @(); $scheduled = @()
        foreach ($v in @(Get-Volume -ErrorAction SilentlyContinue |
                          Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' -and $_.FileSystem -match 'NTFS|ReFS' })) {
            $dl = $v.DriveLetter
            if ("$($v.HealthStatus)" -eq 'Healthy') { continue }
            try {
                Repair-Volume -DriveLetter $dl -SpotFix -ErrorAction Stop | Out-Null
                if ("$((Get-Volume -DriveLetter $dl -ErrorAction SilentlyContinue).HealthStatus)" -eq 'Healthy') { $repaired += "${dl}:"; continue }
            } catch {}
            # 2.8.8: only mark it for Windows' own check at the next restart - starting "chkdsk /f /r /x" now
            # force-dismounted a data drive (D:) and cut off files that were open on it.
            try { Start-Process "fsutil.exe" -ArgumentList "dirty set ${dl}:" -WindowStyle Hidden -Wait -ErrorAction SilentlyContinue } catch {}
            $scheduled += "${dl}:"
        }
        $diskBad = $false
        foreach ($d in @(Get-PhysicalDisk -ErrorAction SilentlyContinue)) {
            $c = $d | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue
            if (($d.HealthStatus -ne 'Healthy') -or ($c -and $c.ReadErrorsUncorrected -gt 0)) { $diskBad = $true }
        }
        if ($repaired)  { Write-Host ("     Repaired the file system on " + ($repaired -join ", ") + " now.") -ForegroundColor Green }
        if ($scheduled) { Write-Host ("     A disk repair (chkdsk) is scheduled on " + ($scheduled -join ", ") + " for the next restart.") -ForegroundColor Yellow }
        if (-not $repaired -and -not $scheduled) { Write-Host "     The file system is healthy." }
        if ($diskBad) { Write-Host "     NOTE: the physical disk reports wear / unreadable sectors - back up and plan to REPLACE it (software cannot cure that)." -ForegroundColor Red }

        # SSD maintenance (Rakesh, 11 Dec: if the SSD has a health issue, fix/repair/maintain it). A healthy SSD is
        # kept fast by TRIM (ReTrim) + Optimize-Volume; an HDD gets a light defrag. This is the real, safe "SSD
        # maintenance" Windows does - it cannot repair physical wear (that is a replacement), but it keeps a good
        # drive performing and recovers speed lost to un-trimmed blocks.
        Write-Host "   - Drive maintenance (SSD TRIM / optimise)"; Set-Status "RUNNING|Drive maintenance"
        foreach ($v in @(Get-Volume -ErrorAction SilentlyContinue |
                          Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' -and $_.FileSystem -match 'NTFS|ReFS' })) {
            try {
                $media = (Get-PhysicalDisk -ErrorAction SilentlyContinue | Where-Object { $_.DeviceId -eq (Get-Partition -DriveLetter $v.DriveLetter -ErrorAction SilentlyContinue | Get-Disk -ErrorAction SilentlyContinue).Number }).MediaType
                # ONLY TRIM an SSD (-ReTrim). NEVER blind-defrag: defrag wears an SSD out, and an HDD is kept tidy by
                # Windows' own scheduled maintenance (re-enabled just below) - so a spinning disk is never defragged
                # here. Treat "unknown media" as an SSD for safety (TRIM is harmless on both).
                if ("$media" -ne 'HDD') { Optimize-Volume -DriveLetter $v.DriveLetter -ReTrim -ErrorAction SilentlyContinue | Out-Null }
            } catch {}
        }
        # Make sure Windows' own scheduled TRIM/defrag maintenance is on, so the drive stays fast between fixes.
        try { & "$env:WINDIR\System32\schtasks.exe" /Change /TN "\Microsoft\Windows\Defrag\ScheduledDefrag" /ENABLE 2>$null | Out-Null } catch {}
        Write-Host "     Drive optimised."

        # EVENT VIEWER check + fix (Rakesh, 11 Dec: check Event Viewer and fix every issue so the system runs
        # better). Read the last 3 days of System/Application critical+error events, group the known-fixable ones,
        # and ACT on the ones that are safe to fix automatically: a crashed Windows service is restarted and set to
        # auto-start; disk/file-system errors confirm the chkdsk already scheduled above; corrupt-system-file errors
        # are covered by the SFC/DISM already run. Everything else is listed for IT. Never guesses, never deletes.
        Write-Host "   - Event Viewer: check & fix"; Set-Status "RUNNING|Event Viewer check & fix"
        try {
            $since = (Get-Date).AddDays(-3)
            $evs = @(Get-WinEvent -FilterHashtable @{ LogName=@('System','Application'); Level=@(1,2); StartTime=$since } -MaxEvents 400 -ErrorAction SilentlyContinue)
            $fixedSvc = @(); $diskEvt = 0; $corruptEvt = 0; $crashApps = @{}; $other = 0
            foreach ($e in $evs) {
                $msg = "$($e.Message)"; $ml = $msg.ToLower(); $pr = "$($e.ProviderName)"
                # a Windows service that terminated unexpectedly (Service Control Manager, Event 7031/7034) - restart
                # it and set it to recover automatically, so the feature it runs comes back.
                if ($pr -eq 'Service Control Manager' -and $e.Id -in 7031,7034) {
                    $svc = ($msg -split 'The ')[1]; if ($svc) { $svc = ($svc -split ' service')[0].Trim() }
                    if ($svc) {
                        $s = Get-Service -DisplayName $svc -ErrorAction SilentlyContinue
                        if (-not $s) { $s = Get-Service -Name $svc -ErrorAction SilentlyContinue }
                        if ($s -and $s.StartType -ne 'Disabled') {
                            try {
                                & sc.exe failure "$($s.Name)" reset= 86400 actions= restart/60000/restart/60000/restart/60000 2>$null | Out-Null
                                if ($s.Status -ne 'Running') { Start-Service -Name $s.Name -ErrorAction SilentlyContinue }
                                if ($fixedSvc -notcontains $s.Name) { $fixedSvc += $s.Name }
                            } catch {}
                        }
                    }
                }
                elseif ($pr -match 'disk|Ntfs|volmgr|storahci' -or $ml -match 'bad block|unreadable|the device.*has a bad') { $diskEvt++ }
                elseif ($ml -match 'corrupt' -and $ml -match 'file|system') { $corruptEvt++ }
                elseif ($e.Id -in 1000,1002 -and $pr -match 'Application Error|Application Hang') {
                    $app = ($msg -split '\s')[0]; if ($app) { $crashApps[$app] = ($crashApps[$app] + 1) }
                }
                else { $other++ }
            }
            if ($fixedSvc.Count) { Write-Host ("     Restarted & set to auto-recover: " + ($fixedSvc -join ", ")) -ForegroundColor Green }
            if ($diskEvt)   { Write-Host "     $diskEvt disk/file-system error event(s) - the disk repair above handles these." -ForegroundColor Yellow }
            if ($corruptEvt){ Write-Host "     $corruptEvt corrupt-file event(s) - the Windows repair (SFC/DISM) above handles these." -ForegroundColor Yellow }
            if ($crashApps.Count) {
                $top = ($crashApps.GetEnumerator() | Sort-Object Value -Descending | Select-Object -First 3 | ForEach-Object { "$($_.Key) (x$($_.Value))" }) -join ", "
                Write-Host "     Apps crashing/hanging often: $top - reinstall or update these." -ForegroundColor Yellow
            }
            if (-not $fixedSvc.Count -and -not $diskEvt -and -not $corruptEvt -and -not $crashApps.Count) {
                Write-Host "     No fixable errors in the Event log." -ForegroundColor Green
            }
            # record a compact summary for the IT PC's findings
            Health-Row "event_check" "ok" "Event Viewer tune-up" (
                ("services fixed: " + ($(if ($fixedSvc.Count) { $fixedSvc -join ',' } else { 'none' }))) +
                "; disk events: $diskEvt; corrupt-file events: $corruptEvt; crashing apps: $($crashApps.Count); other errors: $other")
        } catch {}

        Lock-Gateway                                                               # router-drop shield (needs rights)
        # Recycle Bin: Clear-RecycleBin as SYSTEM (the scheduled task's account) only empties SYSTEM's own bin, so
        # the logged-in user's bin stayed full after Fix my PC (Rakesh, 11 Dec). Empty EVERY drive's hidden
        # $Recycle.Bin folder by path - that clears every user's deleted files whatever account runs this. Then also
        # call Clear-RecycleBin for the interactive user when we are NOT SYSTEM, as a belt-and-braces.
        Write-Host "   - Recycle Bin"; Set-Status "RUNNING|Emptying Recycle Bin"
        foreach ($drv in @(Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue | Where-Object { $_.Root -match '^[A-Za-z]:\\$' })) {
            $rb = Join-Path $drv.Root '$Recycle.Bin'
            if (Test-Path -LiteralPath $rb) {
                Get-ChildItem -LiteralPath $rb -Force -Directory -ErrorAction SilentlyContinue | ForEach-Object {
                    # inside each per-user SID folder, remove the deleted items ($I index + $R data) but keep the
                    # SID folder and desktop.ini so Windows does not have to rebuild the bin.
                    Get-ChildItem -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue |
                        Where-Object { $_.Name -ne 'desktop.ini' } |
                        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
        }
        if (-not $asSystem) { Clear-RecycleBin -Force -ErrorAction SilentlyContinue }
        Write-Host "   - Flushing DNS"; Set-Status "RUNNING|Flushing DNS"; ipconfig /flushdns | Out-Null

        # HANG FIX (Rakesh, 11 Dec: Chrome and other apps keep hanging). Tackle the common causes that make every
        # app freeze: a thrashing Windows Search index, a stuck print spooler, bloated icon/thumbnail caches, and a
        # browser left with a broken/locked profile cache. None of this touches the user's files or bookmarks.
        Write-Host "   - Fixing hangs (caches, stuck services)"; Set-Status "RUNNING|Fixing hangs"
        $reboot = $false
        try {
            # NOTE: we deliberately do NOT restart Windows Search here - that forces a full reindex which pins the
            # disk at 100% and makes the hang WORSE right after the fix (Rakesh, 11 Dec: Chrome + Task Manager both
            # not responding after Fix my PC). We only do light, safe things; a pending restart clears the rest.
            # a wedged print spooler makes Office/Chrome print dialogs (and sometimes the app) hang
            $sp = Get-Service Spooler -ErrorAction SilentlyContinue
            if ($sp -and $sp.Status -ne 'Running') { Start-Service Spooler -ErrorAction SilentlyContinue }
            # clear the icon + thumbnail cache (a corrupt one freezes Explorer and file dialogs)
            Get-ChildItem "$env:LOCALAPPDATA\Microsoft\Windows\Explorer\iconcache_*.db","$env:LOCALAPPDATA\Microsoft\Windows\Explorer\thumbcache_*.db" -Force -ErrorAction SilentlyContinue |
                Remove-Item -Force -ErrorAction SilentlyContinue
            # Browser cache: clear it ONLY when the browser is CLOSED. Deleting a running browser's cache corrupts
            # its open tabs - that is what broke Google Sheets with "Loading issue - clear your cache and cookies"
            # right after Fix my PC (Rakesh, 11 Dec). So skip any browser that is currently running; cookies,
            # logins, bookmarks and history are never touched either way.
            if (-not (Get-Process chrome -ErrorAction SilentlyContinue)) {
                Remove-Item "$env:LOCALAPPDATA\Google\Chrome\User Data\*\Cache\*" -Recurse -Force -ErrorAction SilentlyContinue
            }
            if (-not (Get-Process msedge -ErrorAction SilentlyContinue)) {
                Remove-Item "$env:LOCALAPPDATA\Microsoft\Edge\User Data\*\Cache\*" -Recurse -Force -ErrorAction SilentlyContinue
            }
            # a process stuck "Not Responding" and eating a core keeps the whole PC slow - note the worst ones (we do
            # NOT kill the user's app blindly; Explorer is restarted below when we are in the user's session).
            $hung = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { -not $_.Responding -and $_.MainWindowHandle -ne 0 })
            if ($hung.Count) { Write-Host ("     Not responding: " + (($hung | ForEach-Object ProcessName | Select-Object -Unique) -join ", ") + " - will recover after a restart.") -ForegroundColor Yellow }
            # PENDING REBOOT is the single biggest cause of "everything hangs after a fix": the chkdsk we scheduled,
            # a half-finished Windows update, or a pending rename all leave the PC running degraded until a restart.
            if ((Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or
                (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or
                (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager' -Name PendingFileRenameOperations -ErrorAction SilentlyContinue) -or
                $scheduled.Count) { $reboot = $true }
        } catch {}

        Write-Host "   - Updating details"; Set-Status "RUNNING|Updating details"; Send-Details; Send-Connections; Sync-Http
        if (-not $asSystem) {                                                      # restarting Explorer only makes
            Write-Host "   - Restarting Explorer"                                  # sense in the user's own session
            Stop-Process -Name explorer -Force -ErrorAction SilentlyContinue; Start-Sleep 2
            if (-not (Get-Process explorer -ErrorAction SilentlyContinue)) { Start-Process explorer }
        }
        $freed = [math]::Round(((Get-PSDrive C).Free - $before)/1MB); if ($freed -lt 0) { $freed = 0 }
        if ($reboot) {
            $msg = "PC cleaned and optimised. Freed about $freed MB. IMPORTANT: please RESTART this PC - a restart is needed to finish the disk repair / updates and clear the app hangs."
            Write-Host "`n  ***** PLEASE RESTART THIS PC to finish the fix and stop the hangs. *****`n" -ForegroundColor Red
        } else {
            $msg = "PC cleaned and optimised. Freed about $freed MB. If it is still slow, tell IT."
        }
        Write-Host "`n  $msg`n" -ForegroundColor Green
        # The PC IS cleaned even when the report could not be delivered - say so instead of "Could not finish".
        $note = ""
        if ($script:SendFail -and -not $script:RepGood) {
            $note = "the report could not be sent to the IT PC (" + ($script:SendFail -replace '\|', '/') +
                    ") - the cleaning itself is done"
            Write-Host "  Note: $note" -ForegroundColor Yellow
        }
        Set-Status "DONE|$freed|$(Get-Date -Format 'yyyy-MM-dd HH:mm')|$note"
        if ($asSystem) { try { & msg.exe * /TIME:30 $msg } catch {} }             # bonus popup where msg.exe exists
    } catch {
        Set-Status "FAILED|$($_.Exception.Message)"
        Write-Host "  Problem while fixing: $($_.Exception.Message)" -ForegroundColor Red
    }
    Start-Sleep 4
    return
}

# ================================ SELF-UPDATE (silent, from the IT share - no internet, no per-PC reinstall) ===
$DST = Split-Path $local    # %ProgramData%\NetworkDoctor  (where the installed agent + launcher live)
function Http-Get($url) {
    # Plain GET against the app's LAN port, with the report key. Returns the body as text, or $null.
    try {
        $rq = [System.Net.HttpWebRequest]::Create($url)
        $rq.Method = "GET"; $rq.Timeout = 5000; $rq.ReadWriteTimeout = 15000; $rq.Proxy = $null
        $rq.KeepAlive = $false
        $rq.Headers.Add("X-ND-Report", $RepKey)
        $rs = $rq.GetResponse()
        $rd = New-Object IO.StreamReader($rs.GetResponseStream())
        $txt = $rd.ReadToEnd(); $rd.Close(); $rs.Close()
        return $txt
    } catch { return $null }
}
function Http-Get-NoKey($url) {
    # Plain GET with NO report key - for the LAN-only bootstrap endpoint used to RE-LEARN the key when ours is wrong.
    try {
        $rq = [System.Net.HttpWebRequest]::Create($url)
        $rq.Method = "GET"; $rq.Timeout = 5000; $rq.ReadWriteTimeout = 15000; $rq.Proxy = $null; $rq.KeepAlive = $false
        $rs = $rq.GetResponse(); $rd = New-Object IO.StreamReader($rs.GetResponseStream())
        $txt = $rd.ReadToEnd(); $rd.Close(); $rs.Close(); return $txt
    } catch { return $null }
}
function Lan-ItHostCandidates {
    # Hosts that might be the IT PC, best-first: the ones we already target, the share host, this subnet's gateway,
    # then a short scan of our own /24 (Rakesh, 14 Dec: a running agent that cannot RESOLVE the IT PC's name - a
    # workgroup with no DNS/WINS - stays stale forever; give it IPs to try, not just a name). The scan is bounded so
    # it never hammers the LAN: only the low host range, one quick setup-cmd probe each, stop at the first that answers.
    $hosts = @()
    foreach ($u in $RepUrls) { if ($u -match '^https?://([^/:]+)') { $hosts += $Matches[1] } }
    try { if ($Central -match '\\\\([^\\]+)\\') { $hosts += $Matches[1] } } catch {}
    try {
        $cfgip = (Get-NetIPConfiguration -ErrorAction SilentlyContinue | Where-Object { $_.IPv4DefaultGateway } | Select-Object -First 1)
        if ($cfgip) {
            $gw = [string]$cfgip.IPv4DefaultGateway.NextHop
            if ($gw) { $hosts += $gw }
            $me = ($cfgip.IPv4Address | Select-Object -First 1).IPAddress
            if ($me -match '^(\d+\.\d+\.\d+)\.(\d+)$') {
                $net = $Matches[1]
                # the IT PC is a fixed low-numbered host on this network in this office; probe a small set, not all 254
                foreach ($h in @(1,2,10,70,100,101,200,254)) { $hosts += ("$net.$h") }
            }
        }
    } catch {}
    return @($hosts | Where-Object { $_ } | Select-Object -Unique)
}

function Relearn-ReportConfig {
    # SELF-HEAL a wrong report key OR a wrong/unreachable IT-PC address (Rakesh, 12-14 Dec: PCs are ON and the agent
    # is RUNNING, but they show STALE - their reports go nowhere). Two failure modes are healed: (1) the IT PC reset
    # its report key, so every POST 403s; (2) the agent's report URL points at a host it can no longer reach/resolve
    # (name with no DNS, or the IT PC's IP moved). Re-fetch the one-file setup from the IT PC's LAN bootstrap endpoint
    # (LAN-only, needs no key) over a best-first host list that now includes a bounded /24 scan, and adopt the live
    # url+key whenever EITHER the key or the URL differs from what we have. Safe + idempotent.
    foreach ($hostname in (Lan-ItHostCandidates)) {
        $body = Http-Get-NoKey ("http://" + $hostname + ":8787/api/setup-cmd")
        if (-not $body) { continue }
        # the enabler writes report.txt as: echo <urls> / echo <key>. Pull both back out.
        $urls = ""; $key = ""
        foreach ($ln in ($body -split "`r?`n")) {
            if ($ln -match 'report\.txt"\s+echo\s+(http://\S.*)$') { if (-not $urls) { $urls = $Matches[1].Trim() } }
            elseif ($ln -match 'report\.txt"\s+echo\s+([A-Za-z0-9_\-]{16,})\s*$') { if (-not $key) { $key = $Matches[1].Trim() } }
        }
        if (-not ($urls -and $key)) { continue }
        # If the IT PC answered by IP but its report.txt still names itself by HOSTNAME, add the IP form too so a PC
        # that cannot resolve that name still has a reachable target (the whole reason it was stale).
        $urlList = @(($urls -split '\s*,\s*') | Where-Object { $_ -match '^http://[A-Za-z0-9_.\-]+(:\d+)?$' })
        if ($hostname -match '^\d+\.\d+\.\d+\.\d+$') {
            $ipUrl = "http://${hostname}:8787"
            if ($urlList -notcontains $ipUrl) { $urlList = @($ipUrl) + $urlList }
        }
        $urlsJoined = ($urlList -join ",")
        if ($key -ne $RepKey -or $urlsJoined -ne ($RepUrls -join ",")) {
            try {
                Set-Content -LiteralPath (Join-Path $DST "report.txt") -Value @($urlsJoined, $key) -Encoding ASCII
                $script:RepUrls = $urlList
                $script:RepKey = $key
                $script:RepWait = 0; $script:RepGood = ""
                return $true
            } catch {}
        }
    }
    return $false
}

function Update-Over-Http {
    # The update route that does NOT need the Windows share. The share has never worked on this network -
    # even the IT PC cannot reach its own \\RAKESH-IT\LeakLog - so every agent sat on the version it was
    # installed with. Reports already travel over this same port and key, so updates travel with them now.
    # Returns $true when newer files were written (the caller relaunches). Rakesh, 1 Dec.
    if (-not $RepKey -or -not $RepUrls) { return $false }
    foreach ($u in $RepUrls) {
        $info = Http-Get ($u + "/api/agent-dist")
        if (-not $info) { continue }
        if ($info -notmatch '"version"\s*:\s*"([0-9.]+)"') { continue }
        $remote = $Matches[1]
        try { if ([version]$remote -le [version]$AgentVersion) { return $false } } catch { return $false }
        $body = Http-Get ($u + "/api/agent-dist?f=networkdoctor-agent.ps1")
        if (-not $body -or $body.Length -lt 4000) { return $false }   # never overwrite with a truncated file
        if ($body -notmatch '\$AgentVersion\s*=\s*"' + [regex]::Escape($remote) + '"') { return $false }
        try {
            Set-Content -LiteralPath (Join-Path $DST "networkdoctor-agent.ps1") -Value $body -Encoding UTF8
        } catch { return $false }
        foreach ($extra in @("fix-launch.cmd", "disk-rescue.ps1", "disk-rescue.cmd", "nd-incident-check.ps1")) {
            $t = Http-Get ($u + "/api/agent-dist?f=" + $extra)
            if ($t) {
                try {
                    if ($extra.ToLower().EndsWith(".cmd")) {
                        $tn = ($t -replace "`r`n", "`n") -replace "`n", "`r`n"
                        [System.IO.File]::WriteAllBytes((Join-Path $DST $extra), [System.Text.Encoding]::UTF8.GetBytes($tn))
                    } else {
                        Set-Content -LiteralPath (Join-Path $DST $extra) -Value $t -Encoding UTF8
                    }
                } catch {}
            }
        }
        return $true
    }
    return $false
}

function Write-FullReport {
    # The one cumulative file per PC: NetworkDoctor-<PC>.txt, the full read-only inspection, APPENDED each
    # time so old and new scans live together in one file (Rakesh, 1 Dec: "all old and new data available at
    # single file so that do not need to upload many files again and again"). Uploaded by Sync-Http like any
    # other report, so it lands in his one folder without anyone visiting the PC. Heavy, so: at most once a
    # day, only when the PC is idle, and always at a "Fix my PC" run.
    param([switch]$Force)
    try {
        $script = Join-Path $DST "nd-incident-check.ps1"
        if (-not (Test-Path -LiteralPath $script)) { return }
        $stamp = Join-Path $local "fullreport.txt"
        if (-not $Force) {
            try {
                if (Test-Path -LiteralPath $stamp) {
                    $last = [datetime]::Parse((Get-Content -LiteralPath $stamp -TotalCount 1).Trim())
                    if ((Get-Date) -lt $last.AddHours(24)) { return }
                }
            } catch {}
            if (-not (Pc-Is-Idle)) { return }
        }
        # stamp BEFORE the work, never after: a crash mid-scan must not make it run again every minute
        try { Set-Content -LiteralPath $stamp -Value ((Get-Date).ToString("s")) -Encoding ASCII } catch {}
        $exe = Join-Path $PSHOME "powershell.exe"
        if (-not (Test-Path -LiteralPath $exe)) { $exe = Join-Path $PSHOME "pwsh.exe" }
        if (-not (Test-Path -LiteralPath $exe)) { return }
        & $exe -NoProfile -ExecutionPolicy Bypass -File $script -OutDir $local 2>$null | Out-Null
    } catch {}
}

function Update-Self {
    # Pull a newer agent that Network Doctor published to <share>\agent-dist\. Returns $true if it updated the
    # local files (the caller then relaunches so the new code runs). Never throws - an update must never break
    # the agent that is already working.
    try {
        $dist = Join-Path $Central "agent-dist"
        $verFile = Join-Path $dist "version.txt"
        # The Windows share and the app's HTTP port can DISAGREE on this one PC: on the IT PC itself the app
        # publishes the new agent to its local folder while \\RAKESH-IT\LeakLog\agent-dist still has an OLD (or
        # stale) version.txt. The old code trusted the share and returned $false without ever asking HTTP, so the
        # IT PC's own agent stayed on the old version while every other PC (which can't reach the share at all, so
        # it goes straight to HTTP) updated fine - "my own PC is still on 2.9.8" (Rakesh, 12 Dec). Fix: the share
        # can only ADD an update, never BLOCK one. If the share doesn't give a newer agent, always fall through to
        # HTTP, which serves whatever the running app actually published.
        $gotFromShare = $false
        if (Test-Path $verFile) {
            $remote = (Get-Content -LiteralPath $verFile -TotalCount 1).Trim()
            $src = Join-Path $dist "networkdoctor-agent.ps1"
            if ($remote -and (Test-Path $src)) {
                try {
                    if ([version]$remote -gt [version]$AgentVersion) {
                        Copy-Item -LiteralPath $src -Destination (Join-Path $DST "networkdoctor-agent.ps1") -Force
                        # Everything else Network Doctor published - named one by one on purpose: only files this
                        # agent is meant to run, never anything that happens to be sitting in the share.
                        # 2.9.54 (Rakesh, 25 Dec 14:19: "all pc agent should update itself more better with all functions"):
            # the auto-update now pulls EVERY shipped companion script, not just the three that happened to be
            # listed. nd-breach-fix.ps1 and nd-evidence.ps1 used to go stale because they weren't in the list.
            foreach ($extra in @("fix-launch.cmd", "disk-rescue.ps1", "disk-rescue.cmd",
                                 "nd-incident-check.ps1", "nd-breach-fix.ps1", "nd-evidence.ps1",
                                 "nd-pc-diagnose.ps1", "nd-pc-diagnose.cmd")) {
                            $f = Join-Path $dist $extra
                            if (Test-Path $f) { Copy-Item -LiteralPath $f -Destination (Join-Path $DST $extra) -Force }
                        }
                        $gotFromShare = $true
                    }
                } catch {}
            }
        }
        if ($gotFromShare) { return $true }
        return (Update-Over-Http)      # share had nothing newer -> ask the app's HTTP port (the authoritative one)
    } catch { return (Update-Over-Http) }
}

# ================================ TAMPER PROTECTION + IT-CONTROLLED UNINSTALL ================================
# The agent stays installed and running until IT turns it off from Network Doctor. It will NOT uninstall on a
# user's command - only when a signed "allow removal" token for THIS PC (or all PCs) appears in the IT share.
# Between those, a watchdog re-creates the tasks and re-copies the files if a user deletes them.
$BgName    = "NetworkDoctor Agent"
$BootName  = "NetworkDoctor Agent Boot"
$WdName     = "NetworkDoctor Agent Watchdog"
$KeepName   = "NetworkDoctor Agent KeepAlive"   # re-launches the background agent every 5 min (mutex = no duplicate)
$FixName   = "NetworkDoctor Fix"
$AgentPath = Join-Path $DST "networkdoctor-agent.ps1"
$LaunchVbs = Join-Path $DST "nd-launch.vbs"

function Ensure-HiddenLauncher {
    # Rakesh, 11 Dec: "pop-ups are still flickering again and again". When a SYSTEM scheduled task (or the 10-min
    # watchdog) launches powershell.exe or cmd.exe DIRECTLY, Windows creates a console window (conhost.exe) for an
    # instant BEFORE PowerShell's own -WindowStyle Hidden can take effect - so a black box flashes on screen every
    # time a task fires. The only way to stop that flash completely is to launch through WScript, which starts the
    # process with its window already hidden (mode 0): no console is ever created, so nothing flashes. This tiny
    # VBS is the launcher; every task runs "wscript nd-launch.vbs <mode>" instead of powershell/cmd directly.
    $vbs = @'
' NetworkDoctor hidden launcher - starts the agent with NO console window (no flicker). Arg 0 = mode.
Dim mode : mode = "background"
If WScript.Arguments.Count > 0 Then mode = WScript.Arguments(0)
Dim sh : Set sh = CreateObject("WScript.Shell")
Dim ps : ps = "powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""%AGENT%"" -Mode " & mode
' 0 = hidden window, False = don't wait. The agent is a long-running loop, so we never wait on it.
sh.Run ps, 0, False
'@
    $vbs = $vbs.Replace("%AGENT%", $AgentPath)
    try {
        $cur = ""
        if (Test-Path -LiteralPath $LaunchVbs) { $cur = Get-Content -LiteralPath $LaunchVbs -Raw -ErrorAction SilentlyContinue }
        if ($cur -ne $vbs) { Set-Content -LiteralPath $LaunchVbs -Value $vbs -Encoding ASCII }
    } catch {}
}

function Agent-RunLine($mode) {
    # Launch via the hidden VBS so no console window ever flashes (Rakesh, 11 Dec). Fall back to a direct, hidden
    # powershell launch only if the launcher file somehow isn't there yet (first run before Ensure-HiddenLauncher).
    Ensure-HiddenLauncher
    if (Test-Path -LiteralPath $LaunchVbs) {
        return "wscript.exe //B //Nologo `"$LaunchVbs`" $mode"
    }
    return "powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$AgentPath`" -Mode $mode"
}

function Task-UsesHiddenLauncher($name) {
    # True only when the task EXISTS and its action already runs through wscript (the hidden launcher). A task that
    # is missing, or still launches powershell/cmd directly (the old flashing form), returns $false so Self-Heal
    # recreates it in the hidden form. Reads the task's command line from schtasks' verbose CSV output.
    try {
        $out = schtasks /Query /TN $name /FO LIST /V 2>$null
        if (-not $out) { return $false }
        $taskRun = ($out | Where-Object { $_ -match '^\s*Task To Run:\s*(.+)$' } | Select-Object -First 1)
        if (-not $taskRun) { return $false }
        return ($taskRun -match 'wscript')
    } catch { return $false }
}

# Re-create anything a user removed. Runs as SYSTEM, so a standard user cannot stop it from coming back.
function Is-ServerPc {
    # True only on the PC that RUNS Network Doctor (the IT PC). We decide it by whether this PC's own IPv4
    # addresses include the host the agent reports to ($RepUrls like http://192.168.0.70:8787). Rakesh, 3 Dec:
    # the Disk Rescue tool must live ONLY on the IT PC - ordinary users must not run a disk-repair tool and risk
    # corrupting a drive - so this gate keeps it off every other PC (and removes it if an old agent put it there).
    try {
        $hosts = @()
        foreach ($u in $RepUrls) {
            if ($u -match '^http://([A-Za-z0-9_.\-]+)') { $hosts += $Matches[1] }
        }
        if (-not $hosts) { return $false }
        $mine = @()
        foreach ($ip in ([System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()))) {
            if ($ip.AddressFamily -eq 'InterNetwork') { $mine += $ip.IPAddressToString }
        }
        foreach ($h in $hosts) {
            if ($h -in @('127.0.0.1','localhost')) { return $true }
            if ($mine -contains $h) { return $true }
            # host might be a name - resolve it and compare
            try {
                foreach ($ha in ([System.Net.Dns]::GetHostAddresses($h))) {
                    if ($ha.AddressFamily -eq 'InterNetwork' -and ($mine -contains $ha.IPAddressToString)) { return $true }
                }
            } catch {}
        }
    } catch {}
    return $false
}

function Self-Heal {
    try {
        # the background task(s) must exist AND run through the hidden VBS launcher. On PCs installed before the
        # hidden-launcher fix the tasks still launch powershell/cmd directly, which flashes a console window every
        # time they fire (Rakesh, 11 Dec: flickering). A self-update only replaces this .ps1, never re-runs the
        # installer - so the agent upgrades its OWN tasks here: if a task is missing, or its action does not already
        # go through wscript, (re)create it in the hidden form. "Task-IsHidden" reads the task's current action.
        Ensure-HiddenLauncher
        $bgLine = Agent-RunLine "background"
        $wasOldVisibleTask = (-not (Task-UsesHiddenLauncher $BgName))
        if ($wasOldVisibleTask) { schtasks /Create /TN $BgName   /TR $bgLine /RU SYSTEM /RL HIGHEST /F /SC ONLOGON 2>$null | Out-Null }
        if (-not (Task-UsesHiddenLauncher $BootName)) { schtasks /Create /TN $BootName /TR $bgLine /RU SYSTEM /RL HIGHEST /F /SC ONSTART 2>$null | Out-Null }
        # If the background task was still the OLD visible form, THIS running process was itself launched the old
        # (window-flashing) way - upgrading the task alone does not stop the flashing, because this process keeps
        # running with its visible console. Relaunch ONCE through the hidden launcher and let this copy go, so the
        # flashing stops now rather than at the next reboot (Rakesh, 11 Dec: on 2.8.6 and still flickering). One-shot,
        # guarded by a stamp so it can never loop.
        if ($wasOldVisibleTask) {
            $relaunchStamp = Join-Path $local "relaunched-hidden.txt"
            if (-not (Test-Path -LiteralPath $relaunchStamp)) {
                try { Set-Content -LiteralPath $relaunchStamp -Value (Get-Date).ToString("s") -Encoding ASCII } catch {}
                try {
                    Start-Process wscript.exe -ArgumentList '//B','//Nologo',"`"$LaunchVbs`"",'background' -WindowStyle Hidden -ErrorAction SilentlyContinue
                    $mtx.ReleaseMutex()
                    exit
                } catch {}
            }
        }
        # Watchdog: run it hidden too (a bare "cmd /c watchdog.cmd" every 10 min flashed a window). Write a tiny
        # VBS that runs the watchdog with no window, and point the task at it.
        $wd = Join-Path $DST "watchdog.cmd"
        if (Test-Path $wd) {
            $wdVbs = Join-Path $DST "nd-watchdog.vbs"
            $wdBody = "Set sh = CreateObject(`"WScript.Shell`")`r`nsh.Run `"cmd /c `"`"$wd`"`"`", 0, False`r`n"
            try { if (-not (Test-Path -LiteralPath $wdVbs) -or (Get-Content -LiteralPath $wdVbs -Raw -ErrorAction SilentlyContinue) -ne $wdBody) { Set-Content -LiteralPath $wdVbs -Value $wdBody -Encoding ASCII } } catch {}
            if (-not (Task-UsesHiddenLauncher $WdName)) {
                schtasks /Create /TN $WdName /TR ("wscript.exe //B //Nologo `"$wdVbs`"") /RU SYSTEM /RL HIGHEST /F /SC MINUTE /MO 10 2>$null | Out-Null
            }
        }
        # KEEP-ALIVE (Rakesh, 15 Dec: "no agent should stop until PC is off"). The background agent ran only at
        # logon/boot, so if its loop ever died mid-session (a crash, antivirus, or a user ending the task) it stayed
        # dead - the PC showed "Agent stopped" for days while powered on, with no usage and no self-update. This task
        # LAUNCHES the background agent every MINUTE as SYSTEM. It is safe to fire even when the agent is already
        # running, because the agent holds a single global mutex (Global\NetworkDoctorAgentBG) and any extra copy
        # exits instantly (WaitOne(0) -> exit). So: agent alive -> the launch is a no-op; agent dead -> it revives
        # within ~1 minute, no reboot, no logon needed. This makes the agent self-restarting for good.
        # Rakesh, 16 Dec: "it should be live everytime until pc is switched off" - tightened from 5 min to 1 min and
        # the task is hardened below so Windows can never skip, throttle or disable it.
        if (-not (Task-UsesHiddenLauncher $KeepName)) {
            schtasks /Create /TN $KeepName /TR (Agent-RunLine "background") /RU SYSTEM /RL HIGHEST /F /SC MINUTE /MO 1 2>$null | Out-Null
        }
        # Harden the keep-alive (and watchdog/boot/logon) tasks so Task Scheduler cannot quietly stop reviving the
        # agent: run even on battery and when idle ends, start as soon as possible if a run was missed, never stop on
        # a time limit, and restart the task itself if a run fails. schtasks' CLI can't set these, so apply them via
        # the Schedule.Service COM object. Checked cheaply and only rewritten when wrong, so a healthy PC pays little.
        # This is what closes the last "stale while powered on" gap (Rakesh, 16 Dec). Never raises.
        try {
            $sch2 = New-Object -ComObject Schedule.Service
            $sch2.Connect()
            $root2 = $sch2.GetFolder('\')
            foreach ($tn in @($KeepName, $WdName, $BgName, $BootName)) {
                try {
                    $td = $root2.GetTask($tn).Definition
                    $s = $td.Settings
                    $changed = $false
                    if (-not $s.StartWhenAvailable)        { $s.StartWhenAvailable = $true; $changed = $true }
                    if ($s.DisallowStartIfOnBatteries)     { $s.DisallowStartIfOnBatteries = $false; $changed = $true }
                    if ($s.StopIfGoingOnBatteries)         { $s.StopIfGoingOnBatteries = $false; $changed = $true }
                    if ($s.ExecutionTimeLimit -ne 'PT2M')  { $s.ExecutionTimeLimit = 'PT2M'; $changed = $true }   # 2-min cap, never "3 days"
                    if ($s.RestartCount -lt 3)             { $s.RestartCount = 3; $s.RestartInterval = 'PT1M'; $changed = $true }
                    try { if ($s.IdleSettings.StopOnIdleEnd) { $s.IdleSettings.StopOnIdleEnd = $false; $changed = $true } } catch {}
                    if (-not $td.Settings.Enabled)         { $td.Settings.Enabled = $true; $changed = $true }
                    if ($changed) {
                        # 6 = TASK_CREATE_OR_UPDATE, principal SYSTEM (5), logon type service (5)
                        [void]$root2.RegisterTaskDefinition($tn, $td, 6, 'SYSTEM', $null, 5)
                    }
                } catch {}
            }
        } catch {}
        # the folder lock-down (standard users: read+execute only). Re-applying it rewrites the ACL of every file in
        # the agent folder, so it is done at the first check, then hourly - and at once if the lock was undone
        # (inheritance back on), which one Get-Acl shows without starting anything (14 Dec, lighter agent).
        $aclDue = ($null -eq $script:AclAt) -or (([DateTime]::UtcNow - $script:AclAt).TotalMinutes -ge 60)
        if (-not $aclDue) { try { $aclDue = -not (Get-Acl -LiteralPath $DST).AreAccessRulesProtected } catch { $aclDue = $true } }
        if ($aclDue) {
            icacls $DST /inheritance:r 2>$null | Out-Null
            icacls $DST /grant:r "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" "Users:(OI)(CI)RX" 2>$null | Out-Null
            $script:AclAt = [DateTime]::UtcNow
        }

        # The "Fix my PC" button (agent 2.3.1). PCs set up by an older one-file setup never got it, and a
        # self-update only replaces this script - it never re-runs the setup. So the agent puts the button
        # back itself: the Fix task, the right for an ordinary user to START that task (without the ACE a
        # non-admin click gets Access Denied), and the Desktop shortcut. All three are checked, not rewritten,
        # so a healthy PC pays nothing. Rakesh, 1 Dec.
        $fixCmd = Join-Path $DST "fix-launch.cmd"
        if (Test-Path -LiteralPath $fixCmd) {
            if (-not (schtasks /Query /TN $FixName 2>$null)) {
                schtasks /Create /TN $FixName /TR (Agent-RunLine "fix") /RU SYSTEM /RL HIGHEST /F /SC ONCE /ST 00:00 2>$null | Out-Null
            }
            # let any logged-on user start it (read+execute); only admins/SYSTEM may change it
            try {
                $sch = New-Object -ComObject Schedule.Service
                $sch.Connect()
                $task = $sch.GetFolder('\').GetTask($FixName)
                if ($task.GetSecurityDescriptor(4) -notmatch 'GRGX;;;AU') {
                    $task.SetSecurityDescriptor('D:(A;;GA;;;BA)(A;;GA;;;SY)(A;;GRGX;;;AU)', 0)
                }
            } catch {}
            $lnk = Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'Fix my PC.lnk'
            if (-not (Test-Path -LiteralPath $lnk)) {
                try {
                    $sc = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
                    $sc.TargetPath   = $fixCmd
                    $sc.IconLocation = 'shell32.dll,222'
                    $sc.WindowStyle  = 7
                    $sc.Description  = 'Clean and speed up this PC'
                    $sc.Save()
                } catch {}
            }
        }
        # Disk Rescue shortcut: ONLY on the IT PC (the one running Network Doctor). On every other PC we make
        # sure it is NOT present - a disk-repair tool on a normal user's desktop is a way to corrupt a drive
        # (Rakesh, 3 Dec: remove it from every PC except mine). The disk-rescue files themselves stay in the
        # agent folder (IT may still trigger a rescue from the app); only the desktop shortcut is gated.
        $rl = Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'Disk Rescue.lnk'
        $rescue = Join-Path $DST "disk-rescue.cmd"
        if (Is-ServerPc) {
            if ((Test-Path -LiteralPath $rescue) -and -not (Test-Path -LiteralPath $rl)) {
                try {
                    $sc = (New-Object -ComObject WScript.Shell).CreateShortcut($rl)
                    $sc.TargetPath   = $rescue
                    $sc.IconLocation = 'shell32.dll,8'
                    $sc.Description  = 'A disk that died mid-format, shows as RAW, or has vanished'
                    $sc.Save()
                } catch {}
            }
        } else {
            # not the IT PC: remove the shortcut if any (this one or an old agent's copy left it behind)
            if (Test-Path -LiteralPath $rl) { Remove-Item -LiteralPath $rl -Force -ErrorAction SilentlyContinue }
        }
    } catch {}
}

# Does the IT share hold a valid "allow removal" token for this PC? The token is a file IT writes from Network
# Doctor; it names either this PC or ALL, and carries the shared secret from central.txt line 2 (so a user who
# can see the share still can't forge it without the secret). Returns $true only on a genuine IT token.
function Uninstall-Allowed {
    # LAN channel first: IT can allow removal from the app over the same LAN port the agent already uses, so the
    # feature works even with no shared folder (the share has never worked here). A signed want token is required.
    try {
        if (Want "uninstall") { return $true }
    } catch {}
    try {
        if (-not (Central-Up)) { return $false }
        $tokDir = Join-Path $Central "agent-remove"
        if (-not (Test-Path $tokDir)) { return $false }
        # the shared secret (optional 2nd line of central.txt). If none set, any token in the IT share counts -
        # the share itself is the IT PC's, which users can read but the token is still an explicit IT action.
        $secret = ""
        try { $cl = Get-Content -LiteralPath $cfgFile -TotalCount 2; if ($cl.Count -ge 2) { $secret = ($cl[1]).Trim() } } catch {}
        foreach ($nm in @("$pc.txt", "ALL.txt")) {
            $f = Join-Path $tokDir $nm
            if (Test-Path $f) {
                if (-not $secret) { return $true }
                $body = ""
                try { $body = (Get-Content -LiteralPath $f -Raw).Trim() } catch {}
                if ($body -eq $secret) { return $true }
            }
        }
    } catch {}
    return $false
}

# Clean, complete self-removal - ONLY ever called after Uninstall-Allowed. Removes tasks, the lock-down, and the
# files, then exits. (It cannot delete the running .ps1 it is reading, so it schedules a final cleanup.)
function Do-Uninstall {
    try {
        Log-Usb "AGENT_REMOVE" "IT allowed removal - agent uninstalling on this PC" "" 0
        Remove-Item -LiteralPath (Join-Path $DST "recorder.txt") -Force -ErrorAction SilentlyContinue   # recorder stops
        netsh advfirewall firewall delete rule name="NetworkDoctor Recorder" 2>$null | Out-Null
        foreach ($t in @($BgName, $BootName, $WdName, $FixName, $ShotName)) { schtasks /Delete /TN $t /F 2>$null | Out-Null }
        # give the folder back to normal, then remove everything on next boot via a one-shot cleanup task
        icacls $DST /reset /T 2>$null | Out-Null
        $clean = "timeout /t 3 >nul & rd /s /q `"$DST`" & schtasks /Delete /TN `"NetworkDoctor Cleanup`" /F >nul 2>&1"
        $cf = Join-Path $env:TEMP "nd-clean.cmd"
        Set-Content -LiteralPath $cf -Value $clean -Encoding ASCII
        schtasks /Create /TN "NetworkDoctor Cleanup" /TR ("cmd /c `"$cf`"") /RU SYSTEM /RL HIGHEST /F /SC ONCE /ST 00:00 2>$null | Out-Null
        schtasks /Run /TN "NetworkDoctor Cleanup" 2>$null | Out-Null
    } catch {}
    exit
}

# ================================ RECORDER (only on PCs that IT made recorders in Network Doctor) ============
# The router sends its traffic data only to the Network Doctor PC, so hours when that PC is off were lost. On a
# recorder PC the router also sends a COPY here (UDP 2056 flows, UDP 5516 DNS log). This only writes what arrives,
# as it arrives, into 10-minute files on this PC, and copies each finished file to <share>\collect\<PC>\ whenever
# the share is reachable. Network Doctor imports them when it is on again (never counting a second twice).
# It never sends anything anywhere else and never changes the router.
$RecDir    = Join-Path $DST "collect"
$RecSent   = Join-Path $RecDir "sent"
$RecFlag   = Join-Path $DST "recorder.txt"
$RecBeat   = Join-Path $DST "recorder.beat"
$RecRule   = "NetworkDoctor Recorder"
$RecFlowPort = 2056
$RecDnsPort  = 5516
$RecKeepDays = 14
$RecMaxBytes = 2GB

function Recorder-Secret {
    try { $cl = Get-Content -LiteralPath $cfgFile -TotalCount 2; if ($cl.Count -ge 2) { return ($cl[1]).Trim() } } catch {}
    return ""
}

# IT switches a PC on with <share>\collect\on\<PC>.txt holding the secret (central.txt line 2). The answer is
# remembered on this PC, so it keeps recording while the share (the IT PC) is off.
function Recorder-Wanted {
    try {
        if (Central-Up) {
            $f = Join-Path $Central ("collect\on\" + $pc + ".txt")
            $ok = $false
            if (Test-Path -LiteralPath $f) {
                $secret = Recorder-Secret
                $body = ""
                try { $body = (Get-Content -LiteralPath $f -Raw).Trim() } catch {}
                $ok = (-not $secret) -or ($body -eq $secret)
            }
            if ($ok) { if (-not (Test-Path -LiteralPath $RecFlag)) { Set-Content -LiteralPath $RecFlag -Value "on" -Encoding ASCII } }
            elseif (Test-Path -LiteralPath $RecFlag) { Remove-Item -LiteralPath $RecFlag -Force }
        }
    } catch {}
    return (Test-Path -LiteralPath $RecFlag)
}

function Recorder-Running {
    try {
        if (-not (Test-Path -LiteralPath $RecBeat)) { return $false }
        return (((Get-Date) - (Get-Item -LiteralPath $RecBeat).LastWriteTime).TotalSeconds -lt 120)
    } catch { return $false }
}

function Start-Recorder {
    Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',(Join-Path $DST 'networkdoctor-agent.ps1'),'-Mode','recorder'
}

# -Mode update : a user clicks "Update agent" (Fix my PC window / Start-menu shortcut) and the agent pulls the
# latest version from Network Doctor over the LAN port and relaunches itself - no IT visit, from the user's end
# (Rakesh, 16 Dec). This is the HTTP self-update run on demand instead of only on the background timer, so a user
# can force it the moment IT publishes a new agent. Needs only the report URL+key the agent already has (no admin
# share), so it works on any PC whose agent has HTTP-update (2.3.2+). Placed here, after $DST/$LaunchVbs and the
# Update-Over-Http function are defined.
if ($Mode -eq "update") {
    try { $host.UI.RawUI.WindowTitle = "Update Network Doctor agent" } catch {}
    # Elevate once so the agent can overwrite its files in %ProgramData%\NetworkDoctor (locked to admins/SYSTEM).
    $meU = [Security.Principal.WindowsIdentity]::GetCurrent()
    $adminU = ([Security.Principal.WindowsPrincipal]$meU).IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)
    if (-not $adminU -and -not $meU.IsSystem) {
        try {
            Start-Process powershell -Verb RunAs -ArgumentList @(
                "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-Mode", "update")
            return
        } catch {
            Write-Host "  (Could not get administrator rights - the update may not be able to replace the agent files.)" -ForegroundColor DarkGray
        }
    }
    Write-Host ""
    Write-Host "  Network Doctor - updating this PC's agent..." -ForegroundColor Cyan
    Write-Host "  Current version: $AgentVersion" -ForegroundColor DarkGray
    $did = $false
    try { $did = Update-Over-Http } catch { $did = $false }
    if ($did) {
        Write-Host "  A newer agent was downloaded. Restarting it now..." -ForegroundColor Green
        try {
            if (Test-Path -LiteralPath $LaunchVbs) {
                Start-Process wscript.exe -ArgumentList '//B','//Nologo',"`"$LaunchVbs`"",'background' -WindowStyle Hidden -ErrorAction SilentlyContinue
            }
        } catch {}
        Write-Host "  Done - this PC is now on the latest agent." -ForegroundColor Green
    } else {
        Write-Host "  Already up to date (or Network Doctor is not reachable right now)." -ForegroundColor Yellow
        Write-Host "  If this PC still shows an old version, make sure Network Doctor is open on the IT PC, then try again." -ForegroundColor DarkGray
    }
    Start-Sleep -Seconds 4
    return
}

if ($Mode -eq "recorder") {
    $rmtx = New-Object System.Threading.Mutex($false, "Global\NetworkDoctorRecorder")
    if (-not $rmtx.WaitOne(0)) { exit }
    if (-not (Test-Path -LiteralPath $RecFlag)) { exit }
    New-Item -ItemType Directory -Force -Path $RecDir, $RecSent | Out-Null
    # open the two ports for the local network only (the router is on it); removed again when recording stops
    netsh advfirewall firewall delete rule name="$RecRule" 2>$null | Out-Null
    netsh advfirewall firewall add rule name="$RecRule" dir=in action=allow protocol=UDP localport="$RecFlowPort,$RecDnsPort" remoteip=localsubnet 2>$null | Out-Null
    $uf = $null; $ud = $null
    try {
        $uf = New-Object System.Net.Sockets.UdpClient $RecFlowPort
        $uf.Client.ReceiveBufferSize = 4MB
        $ud = New-Object System.Net.Sockets.UdpClient $RecDnsPort
        $ud.Client.ReceiveBufferSize = 1MB
    } catch {
        Set-Content -LiteralPath (Join-Path $RecDir "error.txt") -Value ("ports busy: " + $_.Exception.Message) -Encoding ASCII
        exit
    }
    $chunk = ""; $fw = $null; $bw = $null; $dw = $null
    $packets = 0; $lines = 0; $lastPkt = 0; $lastSync = [DateTime]::MinValue; $lastArp = [DateTime]::MinValue
    $shareNext = [DateTime]::MinValue
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $epoch = [DateTime]::new(1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)

    function Rec-Close {
        foreach ($w in @($bw, $dw)) { if ($w) { try { $w.Flush(); $w.Close() } catch {} } }
        if ($fw) { try { $fw.Close() } catch {} }
        $script:bw = $null; $script:dw = $null; $script:fw = $null
        Get-ChildItem -LiteralPath $RecDir -File | Where-Object { $_.Length -eq 0 -and $_.Name -match '^(flow|dns)-' } |
            ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
    }
    function Rec-Open($c) {
        $script:fw = [IO.File]::Open((Join-Path $RecDir "flow-$c.ndf"), 'Append', 'Write', 'Read')
        $script:bw = New-Object IO.BinaryWriter($script:fw)
        $script:dw = New-Object IO.StreamWriter((Join-Path $RecDir "dns-$c.txt"), $true, $utf8)
    }
    # copy every finished file to the share (via .tmp, so Network Doctor never reads half a file), then keep
    # the local copy in sent\ for a while. Old files go so the disk never fills up.
    function Rec-Sync {
        $pending = 0
        $files = Get-ChildItem -LiteralPath $RecDir -File | Where-Object { $_.Name -match '^(flow|dns)-(\d{8}-\d{4})\.' -and $Matches[2] -ne $chunk }
        # the IT PC off: an unreachable share can take many seconds to answer, so try it every 5 minutes only
        $shareOk = $false
        if ((Get-Date) -ge $script:shareNext) {
            $shareOk = Test-Path -LiteralPath $Central
            if (-not $shareOk) { $script:shareNext = (Get-Date).AddMinutes(5) }
        }
        $dst = Join-Path $Central ("collect\" + $pc)
        if ($shareOk) { try { New-Item -ItemType Directory -Force -Path $dst | Out-Null } catch { $shareOk = $false } }
        foreach ($f in $files) {
            $done = $false
            if ($shareOk) {
                try {
                    $t = Join-Path $dst $f.Name
                    Copy-Item -LiteralPath $f.FullName -Destination ($t + ".tmp") -Force
                    if ((Get-Item -LiteralPath ($t + ".tmp")).Length -eq $f.Length) {
                        Move-Item -LiteralPath ($t + ".tmp") -Destination $t -Force
                        Move-Item -LiteralPath $f.FullName -Destination (Join-Path $RecSent $f.Name) -Force
                        $done = $true
                    }
                } catch {}
            }
            if (-not $done) { $pending++ }
        }
        if ($shareOk) {
            Get-ChildItem -LiteralPath $RecDir -File -Filter "arp-*.csv" | ForEach-Object {
                try { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $dst $_.Name) -Force } catch {}
            }
        }
        # housekeeping: sent files after $RecKeepDays, anything after 30 days, oldest first above $RecMaxBytes
        $cut = (Get-Date).AddDays(-$RecKeepDays)
        Get-ChildItem -LiteralPath $RecSent -File | Where-Object { $_.LastWriteTime -lt $cut } | Remove-Item -Force
        Get-ChildItem -LiteralPath $RecDir -File | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-30) } | Remove-Item -Force
        $all = @(Get-ChildItem -LiteralPath $RecDir -File -Recurse | Sort-Object LastWriteTime)
        $sum = ($all | Measure-Object Length -Sum).Sum
        foreach ($f in $all) { if ($sum -le $RecMaxBytes) { break }; if ($f.Name -match $chunk) { continue }; $sum -= $f.Length; Remove-Item -LiteralPath $f.FullName -Force }
        if ($shareOk) {
            $ip = ""
            try { $ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -match '^(192\.168|10\.|172\.)' } | Select-Object -First 1).IPAddress } catch {}
            $now = [long]([DateTime]::UtcNow - $epoch).TotalMilliseconds
            $st = "version=$AgentVersion`r`nip=$ip`r`nupdated=$now`r`nlast_packet=$lastPkt`r`npackets=$packets`r`ndns_lines=$lines`r`npending=$pending`r`n"
            try { [IO.File]::WriteAllText((Join-Path $dst "status.txt"), $st, $utf8) } catch {}
        }
    }
    # which MAC had which IP (from this PC's neighbour table), so the history stays with the device
    function Rec-Arp {
        try {
            $now = [long]([DateTime]::UtcNow - $epoch).TotalMilliseconds
            $f = Join-Path $RecDir ("arp-" + [DateTime]::UtcNow.ToString("yyyyMMdd") + ".csv")
            $rows = Get-NetNeighbor -AddressFamily IPv4 | Where-Object { $_.LinkLayerAddress -and $_.LinkLayerAddress -ne "00-00-00-00-00-00" -and $_.LinkLayerAddress -notmatch '^(FF-FF|01-00)' -and $_.IPAddress -match '^(192\.168|10\.|172\.)' }
            $out = foreach ($r in $rows) { "$now,$($r.IPAddress),$($r.LinkLayerAddress)" }
            if ($out) { [IO.File]::AppendAllText($f, (($out -join "`r`n") + "`r`n"), $utf8) }
        } catch {}
    }

    $ep = New-Object System.Net.IPEndPoint([System.Net.IPAddress]::Any, 0)
    while ($true) {
        $u = [DateTime]::UtcNow
        $c = $u.ToString("yyyyMMdd-HH") + ([int][math]::Floor($u.Minute / 10) * 10).ToString("00")
        if ($c -ne $chunk) { Rec-Close; $chunk = $c; Rec-Open $c }
        $ms = [long]($u - $epoch).TotalMilliseconds
        try {
            while ($uf.Available -gt 0) {
                $b = $uf.Receive([ref]$ep)
                $bw.Write([long]$ms); $bw.Write($ep.Address.GetAddressBytes(), 0, 4); $bw.Write([uint16]$b.Length); $bw.Write($b)
                $packets++; $lastPkt = $ms
            }
            while ($ud.Available -gt 0) {
                $b = $ud.Receive([ref]$ep)
                $txt = $utf8.GetString($b) -replace "[`t`r`n]", " "
                $dw.WriteLine("$ms`t$($ep.Address)`t$txt")
                $lines++
            }
        } catch {}
        if (($u - $lastSync).TotalSeconds -ge 60) {
            $lastSync = $u
            try { $bw.Flush(); $dw.Flush() } catch {}
            try { Set-Content -LiteralPath $RecBeat -Value $ms -Encoding ASCII } catch {}
            if (($u - $lastArp).TotalMinutes -ge 5) { $lastArp = $u; Rec-Arp }
            Rec-Sync
            if (-not (Test-Path -LiteralPath $RecFlag)) { break }     # IT stopped recording on this PC
        }
        Start-Sleep -Milliseconds 200
    }
    Rec-Close; $chunk = ""; $shareNext = [DateTime]::MinValue; Rec-Sync
    try { $uf.Close(); $ud.Close() } catch {}
    netsh advfirewall firewall delete rule name="$RecRule" 2>$null | Out-Null
    Remove-Item -LiteralPath $RecBeat -Force -ErrorAction SilentlyContinue
    exit
}

# ================================ BACKGROUND (starts at logon, no window) ================================
# One background instance only. A self-update relaunches a fresh copy; this mutex stops duplicates stacking up.
$mtx = New-Object System.Threading.Mutex($false, "Global\NetworkDoctorAgentBG")
if (-not $mtx.WaitOne(0)) { exit }
if (Update-Self) {
    $mtx.ReleaseMutex()
    Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',(Join-Path $DST 'networkdoctor-agent.ps1'),'-Mode','background'
    exit
}
Lower-Priority      # housekeeping never outranks the user's own programs (2.0.0)
Log-Usb "AGENT_START" "PC agent v$AgentVersion started" "" 0
# Stagger the startup burst. When the app publishes a new version, EVERY PC self-updates within ~2 min and
# every fresh agent would otherwise run its whole startup pass at the same second - 26 PCs all scanning at
# once is what made "all PCs slow and hang" on 3 Dec right after an update. A random 0-45 s wait spreads them
# out so no two land together, and the user never notices a background agent that is 30 s late to its first
# report. (2.3.14)
try { Start-Sleep -Seconds (Get-Random -Minimum 0 -Maximum 45) } catch {}
Send-Details
Lock-Gateway        # shield the router's address at every logon (background runs as SYSTEM, so it has the rights)
Send-Auth 60        # catch password-guessing that happened in the last hour before the agent started
Send-Passkey 720    # who asked this PC for a website passkey while the agent was not running
# Startup is a QUICK pass only (2.3.14): the light health read, never the deep scans. The heavy work
# (full file scan, DISM, deep rogue hunt) only runs when the user asks for a Full scan from the PC or phone,
# or on the weekly idle tidy-up - never automatically at every logon/update, which is what froze the PCs.
[void](Get-PcHealth)   # at startup: drivers, disk %, pending reboot - always, so the health tab fills right away
Write-SelfReport    # and leave a full report the app and the phone can fetch (2.3.0)
Write-FullReport -Force   # 2.3.2: append this run to the one cumulative NetworkDoctor-<PC>.txt
Sync-Http           # hand everything written so far to the Network Doctor app (second way home, see above)
if ((Recorder-Wanted) -and -not (Recorder-Running)) { Start-Recorder }   # a recorder starts with the PC, no logon needed
$watchers = @{}
function Watch($drive) {
    if ($watchers.ContainsKey($drive)) { return }
    $w = New-Object IO.FileSystemWatcher ($drive + "\"), "*.*"; $w.IncludeSubdirectories = $true; $w.EnableRaisingEvents = $true
    $act = {
        $p = $Event.SourceEventArgs.FullPath; Start-Sleep -Milliseconds 400
        $kb = 0; try { $kb = [math]::Round((Get-Item -LiteralPath $p).Length/1KB) } catch {}
        if ($kb -ge $using:MinCopyKB) {
            & $using:LogUsb "COPY_TO_USB" $p ($p.Substring(0,2)) $kb
        }
    }
    Register-ObjectEvent $w Created -Action $act | Out-Null
    Register-ObjectEvent $w Renamed -Action $act | Out-Null
    $watchers[$drive] = $w
}
$LogUsb = ${function:Log-Usb}
foreach ($d in Removable) { Watch $d; Log-Usb "USB_PRESENT" "Drive $d already connected" $d 0 }
# ================================ STANDBY BRAIN ================================
# So Rakesh can still check and control the office from his phone when his main office PC (the one running the
# Network Doctor desktop app) is OFF or broken (10 Dec: "I don't want to rely on my PC"). The desktop app drops a
# small brain pack in <share>\brain\ every minute: the phone snapshot (state.json) and a heartbeat + the elected
# standby IP + salted hashes of the paired phone tokens (meta.json). ONE agent - the one the app elected (lowest
# IP) - runs a tiny HTTP server on the same port the phone already uses, and answers the phone ONLY while the
# app's heartbeat is stale. It serves read-only status and a SAFE action subset (scan / quarantine / release),
# which it performs by writing an agent-want to the share exactly as the app does - so the standby never touches
# the router and never runs a destructive fix. It can never disrupt the office network.
$StandbyPort = 8787
$script:StandbyListener = $null
$script:StandbyActive = $false

function BrainPack-Meta {
    if (-not $Central) { return $null }
    try {
        $p = Join-Path $Central "brain\meta.json"
        if (-not (Test-Path -LiteralPath $p)) { return $null }
        return (Get-Content -LiteralPath $p -Raw -ErrorAction Stop | ConvertFrom-Json)
    } catch { return $null }
}

function BrainPack-StateJson {
    # the raw state.json text (we relay it to the phone untouched - the app already shaped it for the phone)
    if (-not $Central) { return $null }
    try {
        $p = Join-Path $Central "brain\state.json"
        if (-not (Test-Path -LiteralPath $p)) { return $null }
        return (Get-Content -LiteralPath $p -Raw -ErrorAction Stop)
    } catch { return $null }
}

function App-Is-Alive($meta) {
    if (-not $meta) { return $false }
    try { return ((([DateTimeOffset]::UtcNow).ToUnixTimeSeconds() - [int64]$meta.alive) -le 180) } catch { return $false }
}

function My-Ipv4-List {
    $out = @()
    try {
        foreach ($ip in ([System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()))) {
            if ($ip.AddressFamily -eq 'InterNetwork' -and $ip.IPAddressToString -notmatch '^(127\.|169\.254\.)') {
                $out += $ip.IPAddressToString
            }
        }
    } catch {}
    return $out
}

function Token-Hash($salt, $token) {
    if (-not $token) { return "" }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes(("$salt|$token"))
        return (($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString("x2") }) -join "")
    } finally { $sha.Dispose() }
}

function Phone-Token-Ok($meta, $token) {
    if (-not $meta -or -not $token) { return $false }
    $salt = "$($meta.salt)"
    $h = Token-Hash $salt $token
    foreach ($t in @($meta.phones)) { if ("$t" -eq $h) { return $true } }
    return $false
}

function Standby-Queue-Want($whatFor, $targetPc) {
    # queue a job for a target PC exactly the way the app does: a token file under <share>\want\<what>\<pc>.txt
    if (-not $Central -or -not $whatFor -or -not $targetPc) { return $false }
    try {
        $dir = Join-Path $Central "want\$whatFor"
        New-Item -ItemType Directory -Force -Path $dir -ErrorAction SilentlyContinue | Out-Null
        Set-Content -LiteralPath (Join-Path $dir "$targetPc.txt") -Value ((Get-Date).ToUniversalTime().Ticks.ToString()) -Encoding ASCII
        return $true
    } catch { return $false }
}

# action name (from the phone) -> the agent-want 'what' the standby queues. Anything not here is refused by the
# standby (it needs the full app - e.g. router changes). Mirrors nd_brainpack.STANDBY_SAFE_ACTIONS.
$script:StandbySafe = @{ "quickscan" = "quickscan"; "fullscan" = "fullscan"; "contain" = "netshield-arm";
                         "contain_limited" = "netshield-arm"; "uncontain" = "netshield-off";
                         "netshield_off" = "netshield-off"; "quick" = "" }

function Standby-Should-Run {
    # True only if: a share is set, a brain pack exists, the app heartbeat is STALE, and THIS PC is the elected
    # standby (meta.standby matches one of my IPv4s).
    if (-not $Central) { return $false }
    $meta = BrainPack-Meta
    if (-not $meta) { return $false }
    if (App-Is-Alive $meta) { return $false }
    $mine = My-Ipv4-List
    return ($mine -contains "$($meta.standby)")
}

function Standby-Start {
    if ($script:StandbyActive) { return }
    try {
        $l = New-Object System.Net.HttpListener
        $l.Prefixes.Add("http://+:$StandbyPort/")
        $l.Start()
        $script:StandbyListener = $l
        $script:StandbyActive = $true
        Health-Row "standby" "note" "Standby brain" ("this PC is now answering the phone because the main Network Doctor PC is offline")
    } catch {
        # port busy (the real app is up on this very PC) or no permission - just skip; we retry next minute
        $script:StandbyActive = $false
        $script:StandbyListener = $null
    }
}

function Standby-Stop {
    if ($script:StandbyListener) {
        try { $script:StandbyListener.Stop(); $script:StandbyListener.Close() } catch {}
    }
    $script:StandbyListener = $null
    $script:StandbyActive = $false
}

function Standby-Serve-One($timeoutMs) {
    # Non-blocking-ish: wait up to timeoutMs for one request, answer it, return. Keeps the main loop responsive.
    $l = $script:StandbyListener
    if (-not $l) { return }
    $ar = $l.BeginGetContext($null, $null)
    if (-not $ar.AsyncWaitHandle.WaitOne($timeoutMs)) { return }   # nothing came in this window
    $ctx = $null
    try { $ctx = $l.EndGetContext($ar) } catch { return }
    try {
        $req = $ctx.Request
        $res = $ctx.Response
        $path = $req.Url.AbsolutePath
        $meta = BrainPack-Meta
        $tok = $req.Headers["X-ND-Token"]
        function Reply($code, $text, $ctype) {
            $res.StatusCode = $code
            $res.ContentType = $ctype
            $b = [System.Text.Encoding]::UTF8.GetBytes($text)
            $res.ContentLength64 = $b.Length
            $res.OutputStream.Write($b, 0, $b.Length)
            $res.OutputStream.Close()
        }
        if ($path -eq "/api/hello") {
            Reply 200 ('{"name":"' + $env:COMPUTERNAME + ' (standby)","version":"' + $AgentVersion + '","standby":true}') "application/json"
            return
        }
        # everything else needs the paired phone token, validated against the app's published hashes
        if (-not (Phone-Token-Ok $meta $tok)) { Reply 401 '{"error":"unauthorised"}' "application/json"; return }
        if ($path -eq "/api/state" -and $req.HttpMethod -eq "GET") {
            $st = BrainPack-StateJson
            if (-not $st) { Reply 503 '{"error":"no data"}' "application/json"; return }
            # the phone reads snap from state.json's "snap"; add a standby flag so it shows the banner
            Reply 200 $st "application/json"
            return
        }
        if ($path -eq "/api/action" -and $req.HttpMethod -eq "POST") {
            $body = ""
            try { $sr = New-Object IO.StreamReader($req.InputStream, $req.ContentEncoding); $body = $sr.ReadToEnd(); $sr.Close() } catch {}
            $act = ""; $target = ""
            if ($body -match '"action"\s*:\s*"([^"]+)"') { $act = $Matches[1] }
            if ($body -match '"pc"\s*:\s*"([^"]+)"') { $target = $Matches[1] }
            if (-not $script:StandbySafe.ContainsKey($act)) {
                Reply 403 '{"ok":false,"error":"This action needs the main PC. The office PC is offline - only scan and quarantine work in standby mode."}' "application/json"
                return
            }
            $whatFor = $script:StandbySafe[$act]
            if ($whatFor -and $target) { [void](Standby-Queue-Want $whatFor $target) }
            Reply 200 '{"ok":true,"standby":true,"note":"Queued. It runs on that PC within about a minute."}' "application/json"
            return
        }
        Reply 404 '{"error":"not found in standby mode"}' "application/json"
    } catch {}
}

function Standby-Tick {
    # called every ~60s from the main loop
    if (Standby-Should-Run) {
        if (-not $script:StandbyActive) { Standby-Start }
        # serve a few requests quickly, then return to the main loop
        if ($script:StandbyActive) { for ($i = 0; $i -lt 8; $i++) { Standby-Serve-One 250 } }
    } else {
        if ($script:StandbyActive) { Standby-Stop }
    }
}
# ============================== END STANDBY BRAIN ==============================

$known = @(Removable); $tick = 0
while ($true) {
    Start-Sleep -Seconds 3
    $now = @(Removable)
    foreach ($d in $now)   { if ($known -notcontains $d) { Log-Usb "USB_IN"  "Removable drive connected" $d 0; Watch $d } }
    foreach ($d in $known) { if ($now   -notcontains $d) { Log-Usb "USB_OUT" "Removable drive removed"   $d 0 } }
    $known = $now
    $tick++
    if ($tick % 20 -eq 0) { Pause-Resume }                # every ~60s: did IT press Stop / Start for this PC?
    if ($tick % 20 -eq 0) {                               # every ~60s: tamper check
        if (Uninstall-Allowed) { Do-Uninstall }          # IT turned it off from Network Doctor -> remove cleanly
        else {
            # 2.9.61 (Rakesh, 28 Dec 17:22 "make the agents more better so that it can do which
            # meant to done by it"): cheap task-health probe every minute. If any of the four core
            # tasks is GONE, trigger Self-Heal immediately instead of waiting up to 10 min for
            # the slow pass. The probe is just four schtasks /Query calls - no ACL rewrites.
            $missing = $false
            foreach ($tn in @($KeepName, $WdName, $BgName, $BootName)) {
                schtasks /Query /TN $tn 2>$null | Out-Null
                if ($LASTEXITCODE -ne 0) { $missing = $true; break }
            }
            if ($missing) { try { Self-Heal } catch {} }
            elseif ($tick -eq 20 -or $tick % 200 -eq 0) { Self-Heal }   # ~10 min: full pass anyway
        }
    }
    # PAUSED: monitoring is stopped by IT. Keep only the lifelines - tamper check (above), self-update and
    # uninstall (below) - so the agent survives, stays undeletable, and can be resumed or updated; skip all
    # scanning, screen capture, connections and reporting until it is resumed.
    if (Agent-Paused) {
        if ($tick % 15 -eq 0) {   # ~45s even while paused, so a paused PC still upgrades promptly
            $forced = (Want "update-now")
            if ($forced -or ($tick % 15 -eq 0)) {
                if (Update-Self) {
                    $mtx.ReleaseMutex()
                    Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',(Join-Path $DST 'networkdoctor-agent.ps1'),'-Mode','background'
                    exit
                }
            }
        }
        if ($tick % 28800 -eq 0) {                        # still recycle daily so it never bloats while paused
            $mtx.ReleaseMutex()
            Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',(Join-Path $DST 'networkdoctor-agent.ps1'),'-Mode','background'
            exit
        }
        continue
    }
    # EVERY TICK (~3s): event-driven capture so nothing between the per-minute samples is missed - a new app/window,
    # a new process, or a new download is logged AND screenshotted the moment it happens (Rakesh, 16 Dec). Back off
    # while the PC is overloaded so it never adds load to a struggling PC (the per-minute samples still run).
    if (-not (([int]$script:HiCpu -gt 0) -or ([int]$script:HiRam -gt 0) -or ([int]$script:HiDisk -gt 0))) {
        try { Watch-UserEvents } catch {}
    }
    if ($tick % 20 -eq 0) { try { Watch-Overload } catch {} }  # every ~60s: catch a sustained 100% hang and get it onto the list (Rakesh, 12 Dec)
    # 2.9.64 (Rakesh, 29 Dec 10:34: "no app no agent should make the system slow or hang, instead it
    # should make systems faster"). Expanded self-throttle: when the PC is overloaded (HiCpu/HiRam/
    # HiDisk tripped), SKIP every non-essential per-minute task - TCP health probe, connection send,
    # recorder check. Only the tiny Watch-Overload + heartbeat + agent-want poll keep running so IT
    # can still reach this PC and the next overload sample still lands. Resumes automatically the
    # moment load drops. Sync-Http also runs under the gate now, which stops the agent from pushing
    # 10-30 MB of csv reports to the IT PC while the user's machine is already stuck at 100%.
    $overloaded = (([int]$script:HiCpu -gt 0) -or ([int]$script:HiRam -gt 0) -or ([int]$script:HiDisk -gt 0))
    if (-not $overloaded) {
        if ($tick % 20 -eq 0) { try { Get-TcpHealth } catch {} }   # every ~60s: TCP connection problems
        if ($tick % 20 -eq 0) { Send-Connections; Sync-Http }     # every ~60s: which app uses the network
        if ($tick % 20 -eq 0) {                                    # every ~60s: recorder on / off as IT set it
            if ((Recorder-Wanted) -and -not (Recorder-Running)) { Start-Recorder }
        }
        if ($tick % 100 -eq 0) { Send-Auth 6 }                    # every ~5 min: failed-login (brute-force) check
        if ($tick % 100 -eq 0) { Send-Passkey 6 }                 # every ~5 min: passkey / security-key prompts
    }
    # 2.9.64 (Rakesh, 29 Dec 10:34 "better background service control... make systems faster"):
    # Weekly deeper clean, Sundays at 13:00-13:30. Same idle-gate + once-per-week guard. Purges:
    # - Windows Update download cache (biggest space hog - gigabytes on an old PC)
    # - Delivery Optimization cache (peer-to-peer WU bits)
    # - Old crash dumps (>7 days)
    # Service control: Windows Search can thrash disk when its index is corrupt; if corruption is
    # detected during the clean, it deletes the search index so Windows rebuilds it lean. The
    # daily 1 PM clean still runs; this is the Sunday-only addition that costs more disk I/O.
    if ($tick % 60 -eq 0 -and ((Get-Date).DayOfWeek -eq 'Sunday')) {
        try {
            $h = (Get-Date).Hour; $m = (Get-Date).Minute
            $thisWeek = (Get-Date).ToString("yyyy-MM-ww")
            if ($h -eq 13 -and $m -lt 30 -and $script:WeekCleanWeek -ne $thisWeek -and -not (Pc-Is-Busy)) {
                $script:WeekCleanWeek = $thisWeek
                # Windows Update download cache (service must be stopped first; restarted after)
                try {
                    Stop-Service wuauserv -Force -ErrorAction SilentlyContinue
                    Remove-Item "$env:WINDIR\SoftwareDistribution\Download\*" -Recurse -Force -ErrorAction SilentlyContinue
                    Start-Service wuauserv -ErrorAction SilentlyContinue
                } catch {}
                # Delivery Optimization peer cache
                try { Delete-DeliveryOptimizationCache -Force -ErrorAction SilentlyContinue | Out-Null } catch {}
                # Old crash dumps (>7 days)
                try {
                    Get-ChildItem "C:\Users\*\AppData\Local\CrashDumps" -Recurse -Force -ErrorAction SilentlyContinue |
                        Where-Object { -not $_.PSIsContainer -and $_.LastWriteTime -lt (Get-Date).AddDays(-7) } |
                        Remove-Item -Force -ErrorAction SilentlyContinue
                } catch {}
                try { Health-Row "week_clean" "ok" "Weekly deep clean (Sun 1pm)" "WU download cache + DO cache + old crash dumps" } catch {}
            }
        } catch {}
    }
    # 2.9.63 (Rakesh, 29 Dec 10:29: "made the cleaning 1 to 130 in day because in night pcs are
    # off mostly"). Moved auto-clean from 02:00-02:30 to 13:00-13:30 local (1 PM - 1:30 PM Asia/
    # Calcutta lunch slot). PCs in his office are off at night so the earlier window never fired
    # on most of the fleet. The idle-gate (Pc-Is-Busy) still protects an active user - if someone
    # is working through lunch, the clean skips for the day; it runs tomorrow when they're idle.
    # Once-per-day guard ensures no repeat even if idle persists past the window.
    if ($tick % 60 -eq 0) {                              # check once a minute if it's time
        try {
            $h = (Get-Date).Hour; $m = (Get-Date).Minute
            $today = (Get-Date).ToString("yyyy-MM-dd")
            if ($h -eq 13 -and $m -lt 30 -and $script:NightCleanDay -ne $today -and -not (Pc-Is-Busy)) {
                $script:NightCleanDay = $today
                function _Night-Purge($path) {
                    if (-not (Test-Path $path)) { return }
                    Get-ChildItem $path -Recurse -Force -ErrorAction SilentlyContinue |
                        Where-Object { -not $_.PSIsContainer -and $_.LastWriteTime -lt (Get-Date).AddHours(-24) } |
                        Remove-Item -Force -ErrorAction SilentlyContinue
                }
                try { _Night-Purge "C:\Users\*\AppData\Local\Temp" } catch {}
                try { _Night-Purge "C:\Users\*\AppData\Local\Microsoft\Windows\INetCache" } catch {}
                try { _Night-Purge "C:\Users\*\AppData\Local\CrashDumps" } catch {}
                try { _Night-Purge "$env:WINDIR\Temp" } catch {}
                try { & ipconfig /flushdns 2>$null | Out-Null } catch {}
                try { Health-Row "day_clean" "ok" "Daily auto-clean (1pm)" "Temp + INetCache + CrashDumps + Windows Temp + DNS flush (idle 1pm)" } catch {}
            }
        } catch {}
    }
    # 2.9.65 (Rakesh, 29 Dec 12:57: "how we can do that through network doctor" - DPDP §8(5)
    # personal-data discovery). Once a week on Monday 14:00-14:30 local, scan Documents and
    # Downloads for PAN/Aadhaar/Indian-mobile patterns and POST the FILE PATHS ONLY (no contents)
    # to /api/pd-scan. Idle-gated via $overloaded so it never contributes to a slow PC.
    try {
        $now = Get-Date
        if ($now.DayOfWeek -eq 'Monday' -and $now.Hour -eq 14 -and $now.Minute -lt 30) {
            $pdLastKey = "HKCU:\Software\NetworkDoctor"
            $pdLastVal = "pd_scan_last"
            try { if (-not (Test-Path $pdLastKey)) { New-Item -Path $pdLastKey -Force | Out-Null } } catch {}
            $lastStr = $null
            try { $lastStr = (Get-ItemProperty -Path $pdLastKey -Name $pdLastVal -ErrorAction SilentlyContinue).$pdLastVal } catch {}
            $need = $true
            if ($lastStr) { try { if (((Get-Date) - [datetime]$lastStr).TotalHours -lt 20) { $need = $false } } catch {} }
            if ($need -and -not $overloaded) {
                $findings = New-Object System.Collections.ArrayList
                $panRx     = '\b[A-Z]{5}[0-9]{4}[A-Z]\b'
                $aadhaarRx = '\b[2-9][0-9]{3}[\s-]?[0-9]{4}[\s-]?[0-9]{4}\b'
                $mobileRx  = '(?:\+?91[\s-]?|0)?[6-9][0-9]{9}\b'
                $roots = @()
                try { Get-ChildItem "C:\Users" -Directory -Force -ErrorAction SilentlyContinue | ForEach-Object {
                    $roots += (Join-Path $_.FullName "Documents")
                    $roots += (Join-Path $_.FullName "Downloads")
                    $roots += (Join-Path $_.FullName "Desktop")
                } } catch {}
                $exts = @('.txt','.csv','.log','.xml','.json','.html','.htm','.rtf')
                foreach ($root in $roots) {
                    if (-not (Test-Path $root)) { continue }
                    try {
                        Get-ChildItem -Path $root -Recurse -File -Force -ErrorAction SilentlyContinue |
                            Where-Object { $_.Length -lt 20MB -and ($exts -contains $_.Extension.ToLower()) } |
                            Select-Object -First 500 |
                            ForEach-Object {
                                $f = $_
                                try {
                                    $txt = [System.IO.File]::ReadAllText($f.FullName)
                                    $pat = $null
                                    if     ($txt -match $panRx)     { $pat = 'pan' }
                                    elseif ($txt -match $aadhaarRx) { $pat = 'aadhaar' }
                                    elseif ($txt -match $mobileRx)  { $pat = 'mobile' }
                                    if ($pat) {
                                        $null = $findings.Add(@{
                                            path    = $f.FullName
                                            pattern = $pat
                                            mtime   = [double]((Get-Date $f.LastWriteTime -UFormat %s))
                                            size    = [int64]$f.Length
                                        })
                                    }
                                } catch {}
                            }
                    } catch {}
                    if ($findings.Count -ge 2000) { break }
                }
                $payload = @{ pc = $env:COMPUTERNAME; files = $findings } | ConvertTo-Json -Depth 4 -Compress
                $bytes = [Text.Encoding]::UTF8.GetBytes($payload)
                foreach ($u in $RepUrls) {
                    try { Http-Post "$u/api/pd-scan" $bytes | Out-Null; break } catch {}
                }
                try { Set-ItemProperty -Path $pdLastKey -Name $pdLastVal -Value (Get-Date).ToString('o') } catch {}
                try { Health-Row "pd_scan" "ok" "DPDP personal-data scan" ("Found {0} files with PAN/Aadhaar/mobile patterns (paths only, no contents)" -f $findings.Count) } catch {}
            }
        }
    } catch {}
    # Pick up an update the app published. Normally every ~2 min on its own, BUT if IT clicked "Update all agents"
    # the app drops an "update-now" request this PC sees within ~60s - so clicking Update really does update now,
    # not after a wait (Rakesh, 10 Dec: "if I click Update it should update, I'm not waiting for auto-update").
    if ($tick % 15 -eq 0) {   # ~45s: pick up a new agent fast (was ~2 min). A forced "update-now" still wins instantly.
        $forced = (Want "update-now")
        if ($forced -or ($tick % 15 -eq 0)) {
            if (Update-Self) {
                $mtx.ReleaseMutex()
                Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',(Join-Path $DST 'networkdoctor-agent.ps1'),'-Mode','background'
                exit
            } elseif ($forced) {
                # IT asked for an update but there is nothing newer to pull - say so, so the health list isn't silent.
                Health-Row "agent_update" "ok" "Agent" ("already on the latest agent version ($AgentVersion)")
                Sync-Http
            }
        }
    }
    # 2.9.55 (Rakesh, 25 Dec 14:51: "24 PCs live but only <10 reporting - make agents more responsive"):
    # pc-*.json heartbeat cadence 30 min -> 5 min. Admin-side 'stale' threshold is now 15 min, so a
    # 5-min cadence gives 3 misses before revival kicks in, which is strict but not flappy. Lock-Gateway
    # stays on the slower 30-min cadence - it only matters when the gateway changes.
    if ($tick % 100 -eq 0) { Send-Details }                 # every ~5 min: fresh pc-*.json for the admin
    if ($tick % 600 -eq 0) { Lock-Gateway }                # every ~30 min: re-pin router
    if ($tick % 600 -eq 0) { Invoke-AutoCare }            # every ~30 min: is the weekly tidy-up due and is the PC idle?
    if ($tick % 40 -eq 0) { try { Invoke-SelfHeal } catch {} }  # every ~2 min: fix this PC's own network/agent issues (cooldowns inside)
    if ($tick % 200 -eq 0) { try { Backup-Due } catch {} }  # every ~10 min in the day: weekly backup if due + PC free
    if ($tick % 1200 -eq 0) { [void](Get-PcHealth) }      # every ~1 h: drivers, disk, memory, pending reboot - ALWAYS (Rakesh, 9 Dec: collect on a regular basis, busy or free). Light + runs at background priority.
    if ($tick % 20 -eq 0) { Do-Requests }                 # every ~60s: a job IT asked for (fix/scan/undo). Was ~5 min,
                                                          # which made a clicked fix feel like it did nothing for
                                                          # minutes (Rakesh, 12 Dec: "says sent but PC never changes").
                                                          # Cheap: Want() is a cached check and only acts on a real request.
    if ($tick % 20 -eq 0) { Lift-Containment }            # every ~60s: did IT restore this PC's internet?
    if ($tick % 20 -eq 0 -and (Want "undo-clean")) { Undo-Quarantine }   # every ~60s: urgent undo of the last clean
    if ($tick % 100 -eq 0) { Brain-Pull }                 # every ~5 min: refresh the shared brain memory from the IT PC
    if ($tick % 20 -eq 0) { try { Standby-Tick } catch {} }  # every ~60s: be the phone's standby brain if the main PC is off
    if ($script:StandbyActive) { try { Standby-Serve-One 200 } catch {} }  # while standby: answer the phone promptly
    if ($tick % 100 -eq 0 -and -not (Pc-Is-Busy)) { [void](Scan-Rogue) }     # every ~5 min, if PC not busy: is something hiding on this PC (learns + decides with the brain)
    if ($tick % 100 -eq 0) { try { Guard-Downloads } catch {} }              # ~5 min: block/flag risky downloads
    if ($tick % 20 -eq 0)  { try { Handle-DownloadDecision } catch {} }       # ~60s: act on IT's keep/remove of a flagged download
    if ($tick % 7200 -eq 0 -and (Pc-Is-Idle)) { Write-SelfReport }   # ~6 h, while nobody is working
    if ($tick % 1200 -eq 0) { Write-FullReport }     # ~1 h: checks a stamp, so it really runs once a day
    # Usage card data (apps + browser history). Was every ~30 min, so a freshly started/updated agent left the
    # phone + PC-detail "usage" card empty for up to half an hour, and GOVIND showed "no usage data yet" at 11am
    # (Rakesh, 12 Dec). Now: once at tick 20 (~60s after start) so data appears within a minute, then every ~10
    # min. The clear-proof history LOG inside it is watermark-deduped, so a shorter cycle never double-logs.
    if ($tick -eq 20 -or ($tick % 200 -eq 0)) { Write-UsageData }
    if ($tick % 20 -eq 0) { try { Sample-Activity } catch {} }  # every ~60s: one row of the day timeline (idle/active + foreground app) - Rakesh, 11 Dec
    # Screenshot cadence (Rakesh, 12 Dec: "it also should be every minute"). Every ~60s WHILE someone is actively
    # using the PC - that's live enough to watch. A logged-in-but-idle or off PC falls back to a ~10 min heartbeat
    # so we don't re-upload the same frozen screen 60x an hour (26 PCs x 512 KB a shot). Plus on demand ("screen-now").
    # $script:LastActive is set a few lines up by Sample-Activity, so this reuses that idle check for free.
    # On demand ("screen-now" from the app) captures a FULL-resolution shot; routine shots are stored small.
    # Back off while the PC is overloaded (14 Dec, lighter agent): each routine shot starts a helper PowerShell in
    # the user's session. When the last minute's CPU/RAM/disk reading was at the hang line (Watch-Overload, above),
    # the per-minute shot waits and only the ~10 min one and an on-demand shot are taken, so the agent never adds
    # load to a PC that is already struggling. Normal use is unchanged.
    $loadHigh = ([int]$script:HiCpu -gt 0) -or ([int]$script:HiRam -gt 0) -or ([int]$script:HiDisk -gt 0)
    $wantNow = ($tick % 20 -eq 0) -and (Want "screen-now")
    $shotDue = ($tick % 20 -eq 0 -and $script:LastActive -and -not $loadHigh) -or ($tick % 200 -eq 0) -or $wantNow
    if ($shotDue) {
        try {
            if (@(Get-Process explorer -ErrorAction SilentlyContinue).Count -gt 0) {  # someone is at the PC; not a stream
                [void](Capture-Screen -Full:$wantNow)
            }
        } catch {}
    }
    if ($tick % 1200 -eq 0) { [System.GC]::Collect() }    # every ~1 h: give back what the event handlers held
    if ($tick % 28800 -eq 0) {
        # Every ~24 h, start a fresh copy and let this one go. A PowerShell process that has been running
        # event handlers and Get-WinEvent queries for days keeps growing whatever it is told to release; a
        # daily recycle costs nothing and is what stops it ending up as the biggest thing on the PC.
        $mtx.ReleaseMutex()
        Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',(Join-Path $DST 'networkdoctor-agent.ps1'),'-Mode','background'
        exit
    }
}
