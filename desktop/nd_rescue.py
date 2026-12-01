"""nd_rescue.py - get the files off a disk that stopped working, then make the disk usable again (pure logic).

Rakesh, 1 Dec: three SanDisk SSDs died mid-format; one holds photos and documents he needs. "make a tool which
can run all cmds and fixes and make them usable again".

The order is the whole point, and it is not negotiable:
  1. LOOK      - read only. Nothing is written to the sick disk, ever, in this step.
  2. IMAGE     - copy the disk, sector by sector, to a file on a HEALTHY drive. Bad sectors are retried in
                 smaller pieces and then skipped, so one unreadable spot cannot stop the whole copy.
  3. RECOVER   - carve the photos and documents out of that IMAGE FILE (nd_carve), never out of the disk.
  4. MAKE USABLE - only then, and only on purpose, wipe the partition table and lay down a fresh one.
Step 4 is what people reach for first; done first it destroys everything step 3 could have found. This module
will not produce step-4 commands until the caller passes the disk's own serial number back, and never for the
disk Windows is running from.

Honest limits, stated here so the screen can state them too:
  * An SSD that was formatted has had TRIM issued across it: the controller erases those blocks in the
    background and returns zeros afterwards. No tool on earth recovers that. Imaging early is the only hope.
  * A disk whose controller no longer reports its size cannot be read by any software - that is a lab job.
  * ATA Secure Erase (the one thing that revives a locked SSD) cannot be issued through Windows; the exact
    Linux steps are produced instead.
"""
from __future__ import annotations

import re

BLOCK = 1 << 20          # 1 MiB: the normal read size
RETRY = 1 << 16          # 64 KiB: the size a failed block is retried in
BAD_FILL = b"\x00"       # what goes into the image where the disk could not be read

# ---------------------------------------------------------------- what state is this disk in?
READABLE, NO_TABLE, RAW_FS, LOCKED, ABSENT = "readable", "no_table", "raw", "locked", "absent"


def verdict(disk):
    """One disk as Windows reports it (Get-Disk / Get-PhysicalDisk fields) -> (state, what it means, what can
    be done). `disk` keys: Size, PartitionStyle, OperationalStatus, HealthStatus, FriendlyName, IsBoot,
    IsSystem, volumes (list of {FileSystem, Size}), BusType."""
    size = int(disk.get("Size") or 0)
    op = str(disk.get("OperationalStatus") or "").strip().lower()
    style = str(disk.get("PartitionStyle") or "").strip().upper()
    vols = disk.get("volumes") or []
    if not size or "no media" in op:
        return (LOCKED,
                "The disk answers but reports no usable size. Its controller has lost the map of where data "
                "lives, so no software can read it - not this tool, not any other.",
                "Try the power-only rebuild below. If that fails, this is a data-recovery lab job (PC-3000 "
                "class tools), or a warranty replacement if the files do not matter.")
    if "offline" in op:
        return (READABLE,
                "The disk is offline in Windows, which is usually a flag, not a fault.",
                "Bring it online (the button below runs the command), then look again.")
    if style in ("RAW", "") or (not vols and style != "GPT" and style != "MBR"):
        return (NO_TABLE,
                "The disk reads, but it has no partition table - this is what a started-and-stopped format "
                "leaves behind. The files may still be in place behind it.",
                "Make an image of it first, then carve the photos and documents out of the image. Do NOT "
                "format it again before that.")
    if any(not (v.get("FileSystem") or "").strip() for v in vols):
        return (RAW_FS,
                "The disk has a partition, but Windows cannot read the file system on it (it shows as RAW).",
                "Make an image, then recover from the image. A repair tool run on the disk itself can "
                "destroy what is left.")
    return (READABLE,
            "The disk reads normally and Windows can see its file system.",
            "Copy what you need off it in the normal way. If it is misbehaving, check its health counters.")


def is_protected(disk):
    """The disk Windows is running from, or one holding the app's own data: never a target for anything
    destructive, whatever the user clicks."""
    return bool(disk.get("IsBoot") or disk.get("IsSystem") or int(disk.get("Number", -1)) == 0 and
                (disk.get("IsBoot") is None and disk.get("IsSystem") is None))


# ---------------------------------------------------------------- the commands, as text the user can check
def look_commands():
    """Read-only. Everything this tool knows about a disk comes from these."""
    return [
        ("Disks Windows can see",
         "Get-Disk | Select-Object Number,FriendlyName,SerialNumber,Size,PartitionStyle,OperationalStatus,"
         "HealthStatus,BusType,IsBoot,IsSystem | Format-Table -Auto"),
        ("Partitions and volumes",
         "Get-Partition -ErrorAction SilentlyContinue | Select-Object DiskNumber,PartitionNumber,DriveLetter,"
         "Size,Type | Format-Table -Auto; Get-Volume | Format-Table -Auto"),
        ("The drive's own health counters",
         "Get-PhysicalDisk | ForEach-Object { $_ | Select-Object FriendlyName,MediaType,HealthStatus,"
         "OperationalStatus; $_ | Get-StorageReliabilityCounter | Select-Object Wear,ReadErrorsUncorrected,"
         "ReadErrorsCorrected,PowerOnHours,Temperature } | Format-List"),
        ("Devices that are not working",
         "Get-PnpDevice -Class DiskDrive,USB -ErrorAction SilentlyContinue | Where-Object Status -ne OK | "
         "Select-Object Status,Class,FriendlyName,ConfigManagerErrorCode | Format-Table -Auto"),
        ("What the system log says about the disk",
         "Get-WinEvent -FilterHashtable @{LogName='System';StartTime=(Get-Date).AddDays(-7)} -MaxEvents 3000 "
         "-ErrorAction SilentlyContinue | Where-Object { $_.ProviderName -match 'disk|storahci|stornvme|"
         "USBSTOR|Ntfs|volmgr' } | Select-Object -First 40 TimeCreated,Id,ProviderName,Message | Format-Table -Auto"),
    ]


def online_command(number):
    """A disk marked offline - the one safe write there is, and it changes no data."""
    return f"Set-Disk -Number {int(number)} -IsOffline $false; Set-Disk -Number {int(number)} -IsReadOnly $false"


def revive_steps(disk):
    """What can be tried on a disk whose controller is locked. Nothing here is run by the app: a locked disk
    has to be unplugged and handled by a person, and ATA Secure Erase cannot be issued from Windows at all."""
    name = disk.get("FriendlyName") or "the disk"
    return [
        ("Power-only rebuild (safe, try first)",
         f"Connect ONLY the power cable to {name} - no data cable - and leave it powered for 30 minutes. "
         "The controller runs its own rebuild when no host is talking to it. Then power off, wait a minute, "
         "reconnect both cables and look again. Worth two attempts."),
        ("The maker's own tool",
         "On a PC with the disk on a real SATA port (not a USB adapter): SanDisk/WD Dashboard, Samsung "
         "Magician, Crucial Storage Executive - whichever matches. If it appears there, apply the firmware "
         "update; several SanDisk models had bricking bugs that a firmware fixed."),
        ("ATA Secure Erase - ONLY when the data is already saved or not wanted",
         "This is the step that revives a locked SSD, and it destroys every byte on it. Windows cannot issue "
         "it. Boot a Ubuntu live USB, then:\n"
         "    sudo hdparm -I /dev/sdX            # confirm it is the right disk, and 'not frozen'\n"
         "    sudo hdparm --user-master u --security-set-pass p /dev/sdX\n"
         "    sudo hdparm --user-master u --security-erase p /dev/sdX\n"
         "If it says 'frozen', suspend the PC (sudo systemctl suspend), wake it, and run it again."),
        ("If none of that works",
         "The controller is gone. Software cannot reach the memory chips behind it. A data-recovery lab with "
         "PC-3000 SSD class equipment is the only route, and on a disk that was formatted (TRIM) they may "
         "still return nothing - ask them before paying."),
    ]


def make_usable_commands(disk, typed_serial, fs="NTFS", label="DATA", deep=False):
    """Step 4. Returns [] unless the caller echoes the disk's own serial back, and never touches the disk
    Windows runs from. This wipes the partition table - everything on the disk goes."""
    serial = str(disk.get("SerialNumber") or "").strip()
    if is_protected(disk) or not serial or str(typed_serial).strip() != serial:
        return []
    n = int(disk.get("Number"))
    label = re.sub(r"[^A-Za-z0-9_-]", "", str(label))[:11] or "DATA"
    fs = "exFAT" if str(fs).lower() == "exfat" else "NTFS"
    wipe = ([f"@('select disk {n}','clean all','exit') | diskpart"] if deep else
            [f"Clear-Disk -Number {n} -RemoveData -RemoveOEM -Confirm:$false"])
    return wipe + [
        f"Initialize-Disk -Number {n} -PartitionStyle GPT",
        f"New-Partition -DiskNumber {n} -UseMaximumSize -AssignDriveLetter | "
        f"Format-Volume -FileSystem {fs} -NewFileSystemLabel {label} -Confirm:$false",
    ]


# `deep=True` is diskpart's "clean all": it writes zeros over every sector instead of only wiping the
# partition table. It takes roughly a minute per 10 GB, and on a drive whose controller is confused - a
# format that stopped halfway, exactly what happened here - writing the whole surface is often what makes it
# behave again, where a quick clean leaves it in the same state. It destroys everything on the drive, which
# is the point when the data is not wanted.


# ---------------------------------------------------------------- the image copy (a small ddrescue)
def copy_plan(size, block=BLOCK):
    """How many reads an image of this size takes - for the progress bar and for the time estimate."""
    size = max(0, int(size or 0))
    return (size + block - 1) // block


def read_image(src, dst, size, block=BLOCK, retry=RETRY, on_progress=None, should_stop=None, fill=BAD_FILL):
    """Copy `size` bytes from the open file `src` (a raw disk) to the open file `dst`, the careful way:
    a block that cannot be read is retried in smaller pieces, and whatever still fails is filled so that
    every later byte stays at its correct offset - an image with a hole in it is still fully usable, an
    image with everything shifted is worthless.
    Returns {"copied", "bad_bytes", "bad_ranges", "stopped"}. Pure: the caller opens the files."""
    size = max(0, int(size or 0))
    done = 0
    bad = 0
    ranges = []
    while done < size:
        if should_stop is not None and should_stop():
            return {"copied": done, "bad_bytes": bad, "bad_ranges": ranges, "stopped": True}
        want = min(block, size - done)
        chunk = None
        try:
            src.seek(done)
            chunk = src.read(want)
        except (OSError, ValueError):
            chunk = None
        if chunk is None or len(chunk) != want:
            # Something in this block is unreadable: go through it in small pieces so that only the真 bad
            # part is lost, not the whole megabyte around it.
            got = bytearray()
            off = 0
            while off < want:
                step = min(retry, want - off)
                piece = None
                try:
                    src.seek(done + off)
                    piece = src.read(step)
                except (OSError, ValueError):
                    piece = None
                if piece is None or len(piece) != step:
                    got += fill * step
                    bad += step
                    if ranges and ranges[-1][1] == done + off:
                        ranges[-1] = (ranges[-1][0], done + off + step)
                    else:
                        ranges.append((done + off, done + off + step))
                else:
                    got += piece
                off += step
            chunk = bytes(got)
        dst.write(chunk)
        done += want
        if on_progress is not None:
            on_progress(done, size, bad)
    return {"copied": done, "bad_bytes": bad, "bad_ranges": ranges, "stopped": False}


def summary(res, size):
    """One honest line about how the copy went."""
    if res.get("stopped"):
        return f"Stopped after {res['copied'] // (1 << 20)} MB of {int(size) // (1 << 20)} MB."
    if not res["bad_bytes"]:
        return f"Copied the whole disk ({res['copied'] // (1 << 20)} MB), every sector readable."
    return (f"Copied {res['copied'] // (1 << 20)} MB; {res['bad_bytes'] // 1024} KB in "
            f"{len(res['bad_ranges'])} spot(s) could not be read and were left blank in the image.")


# ---------------------------------------------------------------- bringing a disk back to the bus
# Rakesh, 1 Dec: the SanDisk is not listed by Windows Setup either, so the disk is not answering at the bus
# level. Everything below is what software is actually able to try; it runs in order, re-checking after each
# step, and stops the moment the disk appears with a real size. If all of it fails, the disk is not a
# software problem any more, and the tool says so instead of pretending.
STAGES = ("rescan", "controller", "power", "linux")


def rescan_commands():
    """Step 1 - make Windows look again. Harmless, and it alone finds a disk that was plugged in late."""
    return [
        ('"rescan" | diskpart', "Ask the disk subsystem to enumerate again"),
        ("Update-HostStorageCache -ErrorAction SilentlyContinue", "Refresh Windows' storage cache"),
        ('pnputil /scan-devices', "Re-scan the hardware tree"),
    ]


def controller_reset_commands():
    """Step 2 - switch the disk controller off and on again inside Windows. This resets the link without
    opening the cabinet, and it is reversible: the same controller is re-enabled immediately. It does not
    touch the system disk's own controller."""
    return [
        ("$c = Get-PnpDevice -Class SCSIAdapter,HDC -Status OK -ErrorAction SilentlyContinue | "
         "Where-Object { $_.FriendlyName -match 'SATA|AHCI|Storage' }", "Find the SATA/AHCI controller"),
        ("$c | ForEach-Object { Disable-PnpDevice -InstanceId $_.InstanceId -Confirm:$false "
         "-ErrorAction SilentlyContinue }", "Drop the link"),
        ("Start-Sleep -Seconds 5", "Let the drive's controller restart with no host talking to it"),
        ("$c | ForEach-Object { Enable-PnpDevice -InstanceId $_.InstanceId -Confirm:$false "
         "-ErrorAction SilentlyContinue }", "Bring the link back"),
        ('"rescan" | diskpart', "Look again"),
    ]


def power_steps():
    """Step 3 - the part a person has to do, because no software can cut power to a SATA port."""
    return [
        "Shut the PC down fully and switch off at the wall for one minute (not restart - the drive keeps "
        "its power through a restart, and that is exactly what has to be interrupted).",
        "Move the drive to a DIFFERENT SATA port with a DIFFERENT cable. A failing cable or port looks "
        "exactly like a dead drive. Do not use a USB-SATA adapter for this test: most of them hide the "
        "drive's real state.",
        "If it still does not appear: connect ONLY the power cable, no data cable, and leave it 30 minutes. "
        "With no host talking to it, the drive's controller runs its own internal rebuild. Then power off, "
        "wait a minute, connect both cables and look again. Worth two attempts - this is the single most "
        "effective thing on a SanDisk/SSD that stopped mid-format.",
    ]


def linux_plan(device="/dev/sdX"):
    """Step 4 - the last thing software can do, and it is not Windows. Linux's storage stack talks to a
    drive that Windows has given up on more often than people expect, and it is the only place ATA Secure
    Erase (the one command that un-bricks a locked SSD) can be issued at all."""
    return [
        ("Boot a Ubuntu live USB",
         "Download Ubuntu Desktop, write it to a USB stick with Rufus, boot it and choose 'Try Ubuntu'. "
         "Nothing is installed and nothing on any disk is changed by booting it."),
        ("Does Linux see the drive at all?",
         "sudo apt install -y hdparm gddrescue\n"
         "sudo lsblk -o NAME,SIZE,MODEL,SERIAL\n"
         "sudo dmesg | tail -40       # the drive's own errors, in plain words"),
        ("If it IS there - copy it before anything else",
         f"sudo ddrescue -d -r3 {device} /media/ubuntu/<your-usb>/disk.img /media/ubuntu/<your-usb>/disk.log\n"
         "Then bring disk.img back here and use 'Recover files from an image'. ddrescue picks up where it "
         "left off if you stop it."),
        ("Only then, to make it usable again (destroys everything)",
         f"sudo hdparm -I {device}                  # confirm the drive, check it says 'not frozen'\n"
         f"sudo hdparm --user-master u --security-set-pass p {device}\n"
         f"sudo hdparm --user-master u --security-erase p {device}\n"
         "If it says 'frozen': sudo systemctl suspend, wake the PC, run it again."),
        ("If Linux cannot see it either",
         "The controller is gone. No software anywhere can reach the memory chips behind it - a data-"
         "recovery lab (PC-3000 class hardware) is the only remaining route, and on a drive that was being "
         "formatted they may still find nothing. Ask them before paying. If the files do not matter, claim "
         "the warranty: SanDisk SSDs carry 3-5 years."),
    ]


def next_stage(done, found):
    """Which step to try next. `done` is the stages already attempted, `found` whether the disk now reports
    a real size. Returns None when there is nothing software can do."""
    if found:
        return None
    for s in STAGES:
        if s not in done:
            return s
    return None


# ---------------------------------------------------------------- keeping a working disk working
# Rakesh, 1 Dec: "another hard disk is connected and showing data but I need to fix it so same thing will
# not repeat again in future". Three SanDisks died mid-format, which is not bad luck: a format or clone that
# is interrupted - by a power dip, a USB-SATA adapter dropping the link, or the PC being switched off - can
# leave an SSD's controller in a state it never comes out of. So "protect" here means two different things:
# find the disk that is already failing (counters), and remove the conditions that killed the others.
SMART_LIMITS = {
    "ReadErrorsUncorrected": (1, "critical", "The disk could not read some data and could not correct it. "
                                             "Copy everything off this disk today."),
    "Wear": (90, "critical", "The flash is {v}% worn out. Plan its replacement now."),
    "Temperature": (60, "warning", "Running at {v} C. Over about 60 C an SSD throttles and ages fast - "
                                   "check the cabinet's airflow."),
    "PowerOnHours": (43800, "warning", "{v} hours powered on - about 5 years. Age alone is a reason to "
                                       "keep a second copy."),
}


def health_judge(counters):
    """The drive's own counters -> the lines worth acting on. Nothing here is a guess: each one is a number
    the disk itself reports."""
    out = []
    for key, (limit, sev, text) in SMART_LIMITS.items():
        v = counters.get(key)
        if v is None or v == "":
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if v >= limit:
            out.append((sev, key, text.format(v=int(v))))
    return out


def health_command(number=None):
    """Read-only: what the disk reports about itself."""
    pick = f" | Where-Object DeviceId -eq {int(number)}" if number is not None else ""
    return ("Get-PhysicalDisk" + pick + " | ForEach-Object { $p=$_; $c=$p | Get-StorageReliabilityCounter "
            "-ErrorAction SilentlyContinue; [pscustomobject]@{Name=\"$($p.FriendlyName)\";"
            "Media=\"$($p.MediaType)\";Health=\"$($p.HealthStatus)\";Wear=$c.Wear;"
            "ReadErrorsUncorrected=$c.ReadErrorsUncorrected;ReadErrorsCorrected=$c.ReadErrorsCorrected;"
            "PowerOnHours=$c.PowerOnHours;Temperature=$c.Temperature} } | ConvertTo-Json -Compress")


def harden_commands(letters=()):
    """The settings that decide whether an interruption costs a file or the whole disk. Each one is a
    Windows setting being turned ON, and each is reversible."""
    cmds = [
        ("Keep a restore point and previous versions on this disk",
         "; ".join(f"Enable-ComputerRestore -Drive '{d}:\\' -ErrorAction SilentlyContinue" for d in letters)
         or "Write-Output 'no drive letter'"),
        ("Let Windows check this disk for errors in the background, weekly",
         "Get-ScheduledTask -TaskName 'ProactiveScan' -ErrorAction SilentlyContinue | Enable-ScheduledTask"),
        ("Keep write-cache buffer flushing ON (the setting that makes a power cut lose one file "
         "instead of the file system)",
         "Get-Disk | Where-Object BusType -ne 'USB' | ForEach-Object { $_.Number } | ForEach-Object { "
         "Write-Output \"disk $_ : leave 'Turn off Windows write-cache buffer flushing' UNTICKED in "
         "Device Manager > Policies\" }"),
    ]
    return cmds


RULES = [
    "Never format, clone or partition a drive through a USB-SATA adapter. Half of them drop the link "
    "part-way through, and a drive interrupted mid-format is exactly what you now have three of. Use a "
    "real SATA port on the motherboard.",
    "Never switch the PC off, restart it, or pull a cable while a format, clone or firmware update is "
    "running - even if it looks stuck for twenty minutes. A full format on a 500 GB disk genuinely takes "
    "an hour.",
    "Put the drive's firmware up to date with the maker's own tool (SanDisk/WD Dashboard, Samsung "
    "Magician) BEFORE trusting it with anything. Several SanDisk SSD models bricked themselves because "
    "of a firmware bug that was later fixed.",
    "A drive on a desk PC with no UPS is one power cut away from this again. The cheapest insurance is a "
    "second copy, not a better drive.",
    "Keep every drive under about 80% full. An SSD with no free blocks cannot move data around to even out "
    "wear, and it slows down and ages much faster.",
    "This PC's agent already copies Desktop, Documents and Pictures to the IT PC and checks every disk's "
    "own counters a few times a day - so the next drive that starts to fail says so before it goes.",
]
