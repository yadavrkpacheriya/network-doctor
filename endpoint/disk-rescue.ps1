<#
  Network Doctor - Disk Rescue (standalone)
  --------------------------------------------------------------------------------------------------
  One file, no install. Copy it to a pen drive with disk-rescue.cmd and run it on the PC with the sick
  disk - that PC does not need Network Doctor, or even a working Windows of its own.

  It keeps one order on purpose, because the usual order destroys the files:
      1  LOOK          read only; nothing is written to any disk
      2  REVIVE        everything software can try, in order, re-checking after each step
      3  IMAGE         copy the whole disk to a file on a healthy drive, skipping bad spots
      4  MAKE USABLE   wipe and re-create the partition - destroys everything, so it asks for the
                       disk's own serial number first and refuses the disk Windows is running from

  Rakesh, 1 Dec 2026: three SanDisk SSDs stopped mid-format. Windows Setup does not list one of them at
  all, which means it is not answering on the bus - no software anywhere can read or format a disk in
  that state, and this script says so rather than pretending.
#>
[CmdletBinding()]
param([switch]$NoMenu)

$ErrorActionPreference = "Continue"
$Version = "1.1.0"

function Say($t, $c = "Gray") { Write-Host $t -ForegroundColor $c }
function Head($t) { Say ""; Say ("-" * 78) "DarkGray"; Say "  $t" "Cyan"; Say ("-" * 78) "DarkGray" }

function Get-Disks {
    $out = @()
    try { $all = @(Get-Disk -ErrorAction SilentlyContinue) } catch { $all = @() }
    foreach ($d in $all) {
        $vols = @(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue |
                  Get-Volume -ErrorAction SilentlyContinue)
        $size = [int64]$d.Size
        $style = "$($d.PartitionStyle)"
        $state = "readable"
        if ($size -le 0 -or "$($d.OperationalStatus)" -match "No Media") { $state = "locked" }
        elseif ("$($d.OperationalStatus)" -match "Offline") { $state = "offline" }
        elseif ($style -eq "RAW" -or $style -eq "") { $state = "no partition table" }
        elseif ($vols | Where-Object { -not $_.FileSystem }) { $state = "raw file system" }
        $out += [pscustomobject]@{
            Number = $d.Number; Name = "$($d.FriendlyName)".Trim(); Serial = "$($d.SerialNumber)".Trim()
            SizeGB = [math]::Round($size / 1GB, 0); Bus = "$($d.BusType)"; Style = $style
            Health = "$($d.HealthStatus)"; State = $state
            Protected = ($d.IsBoot -or $d.IsSystem)
        }
    }
    return $out
}

function Show-Disks {
    Head "What Windows can see right now (read only - nothing is written)"
    $disks = Get-Disks
    if (-not $disks) { Say "  No disks at all. Run this as Administrator." "Red"; return @() }
    $disks | Format-Table @{L="Disk";E={$_.Number}}, Name, @{L="GB";E={$_.SizeGB}}, Bus, Style, Health,
                          State, Serial, @{L="Windows disk";E={if($_.Protected){"YES"}else{""}}} -AutoSize |
        Out-String | Write-Host
    Say "  If the disk you are looking for is NOT in this list, it is not answering on the bus." "Yellow"
    Say "  Windows Setup, Disk Management and every recovery tool see exactly the same nothing." "Yellow"
    Say "  Choose 2 - it runs everything software can try." "Yellow"
    return $disks
}

function Invoke-Revive {
    Head "Step 1 of 4 - asking Windows to look again"
    "rescan" | diskpart | Out-Null
    Update-HostStorageCache -ErrorAction SilentlyContinue
    pnputil /scan-devices | Out-Null
    Say "  done"
    $before = (Get-Disks | Where-Object SizeGB -gt 0).Count

    Head "Step 2 of 4 - resetting the disk controller (the link is dropped and brought straight back)"
    Say "  Nothing on any disk is changed by this." "DarkGray"
    $c = Get-PnpDevice -Class SCSIAdapter, HDC -Status OK -ErrorAction SilentlyContinue |
         Where-Object { $_.FriendlyName -match 'SATA|AHCI|Storage' }
    foreach ($dev in $c) { Disable-PnpDevice -InstanceId $dev.InstanceId -Confirm:$false -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 5
    foreach ($dev in $c) { Enable-PnpDevice -InstanceId $dev.InstanceId -Confirm:$false -ErrorAction SilentlyContinue }
    "rescan" | diskpart | Out-Null
    Say "  done"
    $after = (Get-Disks | Where-Object SizeGB -gt 0).Count
    if ($after -gt $before) {
        Say ""
        Say "  A disk has come back. Make an IMAGE of it (choice 3) before anything else touches it." "Green"
        return
    }

    Head "Step 3 of 4 - this part needs you; software cannot cut power to a SATA port"
    Say "  * Shut the PC down fully and switch it off at the wall for one minute. Not a restart - the" "Yellow"
    Say "    drive keeps its power through a restart, and that is exactly what has to be interrupted." "Yellow"
    Say "  * Move the drive to a DIFFERENT SATA port with a DIFFERENT cable. A failing cable or port" "Yellow"
    Say "    looks exactly like a dead drive. Do not test with a USB-SATA adapter - most of them hide" "Yellow"
    Say "    the drive's real state." "Yellow"
    Say "  * If it still does not appear: connect ONLY the power cable, no data cable, and leave it 30" "Yellow"
    Say "    minutes. With no host talking to it the drive's controller runs its own internal rebuild." "Yellow"
    Say "    Then power off, wait a minute, reconnect both cables and look again. Worth two attempts -" "Yellow"
    Say "    this is the single most effective thing on an SSD that stopped mid-format." "Yellow"

    Head "Step 4 of 4 - the last thing software can do, and it is not Windows"
    Say "  Linux talks to a drive Windows has given up on more often than people expect, and it is the"
    Say "  only place ATA Secure Erase - the one command that un-bricks a locked SSD - can be issued."
    Say ""
    Say "  Boot a Ubuntu live USB ('Try Ubuntu' - nothing is installed, nothing is changed), then:" "Cyan"
    Say "      sudo apt install -y hdparm gddrescue"
    Say "      sudo lsblk -o NAME,SIZE,MODEL,SERIAL"
    Say "      sudo dmesg | tail -40"
    Say ""
    Say "  If the drive IS there, copy it before anything else:" "Cyan"
    Say "      sudo ddrescue -d -r3 /dev/sdX /media/ubuntu/<usb>/disk.img /media/ubuntu/<usb>/disk.log"
    Say ""
    Say "  Only then, to make it usable again (this destroys everything on it):" "Cyan"
    Say "      sudo hdparm -I /dev/sdX                 # check it says 'not frozen'"
    Say "      sudo hdparm --user-master u --security-set-pass p /dev/sdX"
    Say "      sudo hdparm --user-master u --security-erase p /dev/sdX"
    Say "      (if it says 'frozen': sudo systemctl suspend, wake the PC, run it again)"
    Say ""
    Say "  If Linux cannot see it either, the controller is gone. No software anywhere can reach the" "Red"
    Say "  memory chips behind it - a data-recovery lab (PC-3000 class hardware) is the only route," "Red"
    Say "  and on a drive that was mid-format they may still find nothing. Ask before paying. If the" "Red"
    Say "  files do not matter, claim the warranty: SanDisk SSDs carry 3-5 years." "Red"
}

function Save-Image($disk, $path) {
    $size = [int64]$disk.SizeGB * 1GB
    Head "Copying disk $($disk.Number) ($($disk.SizeGB) GB) to $path"
    Say "  Read only on the source. A spot that cannot be read is retried in small pieces and then left"
    Say "  blank, so everything after it stays at its correct place in the image."
    $block = 1MB; $retry = 64KB
    $src = $null; $dst = $null; $bad = 0; $done = [int64]0; $spots = 0
    try {
        $src = [System.IO.File]::Open("\\.\PHYSICALDRIVE$($disk.Number)", "Open", "Read", "ReadWrite")
        $dst = [System.IO.File]::Create($path)
        $buf = New-Object byte[] $block
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        while ($done -lt $size) {
            $want = [math]::Min($block, $size - $done)
            $ok = $false
            try { $src.Position = $done; $n = $src.Read($buf, 0, $want); $ok = ($n -eq $want) } catch { $ok = $false }
            if ($ok) {
                $dst.Write($buf, 0, $want)
            } else {
                $off = 0
                while ($off -lt $want) {
                    $step = [math]::Min($retry, $want - $off)
                    $small = New-Object byte[] $step
                    $got = $false
                    try { $src.Position = $done + $off; $m = $src.Read($small, 0, $step); $got = ($m -eq $step) } catch { $got = $false }
                    if (-not $got) { $small = New-Object byte[] $step; $bad += $step; $spots++ }
                    $dst.Write($small, 0, $step)
                    $off += $step
                }
            }
            $done += $want
            if ($sw.Elapsed.TotalSeconds -ge 2) {
                $sw.Restart()
                $pct = [math]::Round(100 * $done / $size, 1)
                Write-Host ("`r  {0}%  {1} MB of {2} MB{3}   " -f $pct, [int]($done / 1MB), [int]($size / 1MB),
                            $(if ($bad) { "  ($([int]($bad/1KB)) KB unreadable)" } else { "" })) -NoNewline
            }
        }
    } catch {
        Say "`n  Could not read the disk: $($_.Exception.Message)" "Red"
        Say "  Run this as Administrator, and close anything using the disk." "Red"
    } finally {
        if ($dst) { $dst.Close() }; if ($src) { $src.Close() }
    }
    Say ""
    if ($bad -eq 0) { Say "  Copied the whole disk, every sector readable." "Green" }
    else { Say "  Copied $([int]($done/1MB)) MB; $([int]($bad/1KB)) KB in $spots spot(s) could not be read and were left blank." "Yellow" }
    Say "  Bring this image to the PC with Network Doctor and use Tools > Disk rescue >" "Cyan"
    Say "  'Recover files from an image' - it pulls the photos and documents out of it." "Cyan"
}

function Make-Usable($disk) {
    if ($disk.Protected) { Say "  That is the disk Windows is running from. This script will not touch it." "Red"; return }
    if (-not $disk.Serial) { Say "  This disk reports no serial number, so there is no safe way to be sure which disk you mean. Not continuing." "Red"; return }
    if ($disk.SizeGB -le 0) {
        Say "  This disk reports no size. Windows cannot format what it cannot address - use choice 2" "Red"
        Say "  first; for a locked SSD the step that works is the Linux secure erase it shows you." "Red"
        return
    }
    Head "This destroys everything on disk $($disk.Number) - $($disk.Name)"
    Say "  Nothing here can bring it back. If there are files you want, choose 3 first and save an image." "Yellow"
    Say ""
    Say "  Type this disk's serial number exactly to continue:  $($disk.Serial)" "Cyan"
    $typed = Read-Host "  Serial"
    if ($typed -ne $disk.Serial) { Say "  That did not match. Nothing was done." "Yellow"; return }
    $deep = (Read-Host "  Deep clean - write zeros over the whole disk? Slower (about a minute per 10 GB) but it revives a disk a quick format cannot. [Y/n]")
    Say ""
    if ($deep -notmatch '^[nN]') {
        Say "  Writing zeros over the whole disk. Leave it running." "Yellow"
        @("select disk $($disk.Number)", "clean all", "exit") | diskpart | Out-String | Write-Host
    } else {
        Clear-Disk -Number $disk.Number -RemoveData -RemoveOEM -Confirm:$false
    }
    Initialize-Disk -Number $disk.Number -PartitionStyle GPT -ErrorAction SilentlyContinue
    New-Partition -DiskNumber $disk.Number -UseMaximumSize -AssignDriveLetter |
        Format-Volume -FileSystem NTFS -NewFileSystemLabel DATA -Confirm:$false
    Say ""
    Say "  Done. Choose 1 - it should now show a partition and a drive letter." "Green"
}

function Protect-Disk($disk) {
    Head "What disk $($disk.Number) says about itself (read only)"
    $p = Get-PhysicalDisk -ErrorAction SilentlyContinue | Where-Object DeviceId -eq $disk.Number
    if ($p) {
        $c = $p | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue
        $p | Select-Object FriendlyName, MediaType, HealthStatus | Format-List | Out-String | Write-Host
        if ($c) { $c | Select-Object Wear, ReadErrorsUncorrected, ReadErrorsCorrected, PowerOnHours,
                                     Temperature | Format-List | Out-String | Write-Host }
        if ($c.ReadErrorsUncorrected -ge 1) {
            Say "  The disk could not read some data and could not correct it. Copy everything off it today." "Red" }
        if ($c.Wear -ge 90) { Say "  The flash is $($c.Wear)% worn out. Plan its replacement now." "Red" }
        if ($c.Temperature -ge 60) { Say "  Running at $($c.Temperature) C - check the cabinet's airflow." "Yellow" }
    } else { Say "  No counters for this disk (common on a USB adapter - connect it to a SATA port)." "Yellow" }

    Head "Why the other drives died, and how this one avoids it"
    Say "  * Never format, clone or partition through a USB-SATA adapter. Half of them drop the link"
    Say "    part-way, and a drive interrupted mid-format is exactly what you now have three of."
    Say "  * Never switch off, restart or pull a cable during a format, clone or firmware update - even"
    Say "    if it looks stuck for twenty minutes. A full format on 500 GB really does take an hour."
    Say "  * Update the firmware with the maker's own tool (SanDisk/WD Dashboard, Samsung Magician)"
    Say "    BEFORE trusting the drive. Several SanDisk SSDs bricked themselves over a firmware bug."
    Say "  * No UPS means one power cut can do this again. A second copy is cheaper than a better drive."
    Say "  * Keep every drive under about 80% full, or an SSD cannot even out its wear."

    Head "Switching on the Windows settings that limit the damage"
    foreach ($v in (Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue |
                    Where-Object DriveLetter)) {
        Say "  Restore points / previous versions on $($v.DriveLetter):"
        Enable-ComputerRestore -Drive "$($v.DriveLetter):\" -ErrorAction SilentlyContinue
    }
    Say "  Weekly background error check"
    Get-ScheduledTask -TaskName 'ProactiveScan' -ErrorAction SilentlyContinue | Enable-ScheduledTask |
        Out-Null
    Say "  In Device Manager > this disk > Policies, leave 'Turn off Windows write-cache buffer flushing'"
    Say "  UNTICKED. That one tick is the difference between a power cut losing one file and losing the"
    Say "  file system."
    Say ""
    Say "  Done." "Green"
}

function Pick-Disk($disks) {
    $n = Read-Host "  Disk number"
    $d = $disks | Where-Object { "$($_.Number)" -eq "$n" }
    if (-not $d) { Say "  No disk with that number." "Red" }
    return $d
}

# ------------------------------------------------------------------------------------- the menu
Say ""
Say "  Network Doctor - Disk Rescue $Version" "Cyan"
Say "  A disk that died mid-format, shows as RAW, or has vanished." "DarkGray"
try {
    $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
             ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
} catch { $admin = $true }   # not Windows: there is nothing to warn about
if (-not $admin) {
    Say ""
    Say "  Not running as Administrator - start it with disk-rescue.cmd, or right-click > Run as administrator." "Red"
}
$disks = Show-Disks
if ($NoMenu) { return }
while ($true) {
    Say ""
    Say "  1  Look at the disks again (safe)"
    Say "  2  Try to revive a disk that is not showing"
    Say "  3  Save an image of a disk  (do this BEFORE 4 if you want the files)"
    Say "  4  Make a disk usable again  (destroys everything on it)"
    Say "  5  Check & protect a disk that still works (stop this happening again)"
    Say "  6  Quit"
    switch (Read-Host "  Choice") {
        "1" { $disks = Show-Disks }
        "2" { Invoke-Revive; $disks = Show-Disks }
        "3" {
            $d = Pick-Disk $disks
            if ($d) {
                Say "  Where to save it - a path on a DIFFERENT, healthy drive, e.g. E:\disk$($d.Number).img" "Cyan"
                $p = Read-Host "  Image file"
                if ($p) { Save-Image $d $p }
            }
        }
        "4" { $d = Pick-Disk $disks; if ($d) { Make-Usable $d; $disks = Get-Disks } }
        "5" { $d = Pick-Disk $disks; if ($d) { Protect-Disk $d } }
        "6" { return }
        default { Say "  1 to 6." "DarkGray" }
    }
}
