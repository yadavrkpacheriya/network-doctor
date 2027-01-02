"""
AI Chat tab for the Network Doctor desktop app.

Rakesh (24 Dec): "also update the pc app with chat ai so that i can do eveything through that".
Mirrors the admin app's Chat screen so the PC app has the same natural-language fleet control.

Design:
- Calls Anthropic's /v1/messages directly from Python with the user's own API key, stored in the
  desktop app's own settings file (self.app._save_settings / self._settings).
- 6 tools: list_devices (phones via cloud), device_details, send_phone_cmd, fleet_summary,
  list_pcs (new PC cloud state), run_pc_care (queue a PC Care action via cloud pc-cmd queue).
- Also two desktop-local tools: open_tab (jump to any tab in the app) and recent_alerts (read the
  alert log without leaving the chat). These only work in the desktop app because they touch the
  local app directly; the mobile Chat screen has the fleet tools but can't drive another UI.
- Model: claude-sonnet-5-6 (Anthropic routes it; good balance of latency and reasoning).
- Conversation lives in memory for the app session; "New chat" button clears it.
- Chat text + tool calls shown in a ScrolledText with coloured tags; plain prose so no HTML parsing.

No new dependencies - uses urllib (stdlib) for the HTTP call.
"""

import json
import os as _os
import threading
import tkinter as tk
import nd_endpoint as EP  # local PC state fallback for list_pcs when cloud 403s
import urllib.request
import urllib.error
from tkinter import ttk


# 9.169: durable API key storage. ProgramData is machine-scope and survives %APPDATA% wipes,
# user-profile resets and app reinstalls. Returns "" if the file doesn't exist or is empty.
def _api_key_durable_path():
    base = _os.environ.get("ProgramData") or r"C:\ProgramData"
    return _os.path.join(base, "NetworkDoctor", "claude-key.txt")


def _load_api_key_durable():
    try:
        p = _api_key_durable_path()
        if not _os.path.exists(p):
            return ""
        with open(p, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except Exception:
        return ""


def _save_api_key_durable(key):
    """Write with restricted ACLs so other users on the PC cannot read it."""
    try:
        p = _api_key_durable_path()
        _os.makedirs(_os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write((key or "").strip())
        _os.replace(tmp, p)
        # Tighten ACLs on Windows: SYSTEM + Administrators + current user only.
        if _os.name == "nt":
            try:
                import subprocess
                subprocess.run(["icacls", p, "/inheritance:r",
                                "/grant:r", "SYSTEM:F",
                                "/grant:r", "Administrators:F",
                                "/grant:r", f"{_os.environ.get('USERNAME','')}:F"],
                               capture_output=True, timeout=5)
            except Exception:
                pass
    except Exception:
        pass

# ANTHROPIC_URL + CLOUD_BASE are constants so the chat works even if the app settings get wiped.
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
CLOUD_BASE = "https://ndcloud.pacheriya.com"
MODEL = "claude-sonnet-5-6"

# The tools Claude can call. Shared shape with mobile/lib/screens/chat_screen.dart so a change to
# what the fleet exposes is made in both places. Keep descriptions short - they count toward every
# API-call token budget.
TOOLS = [
    {
        "name": "list_devices",
        "description": "List every phone in the fleet (id, name, battery, agent, last_seen, perms, recent command results). Use first when the user asks about a phone.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "device_details",
        "description": "Full report for one phone including trail, apps, calls, SMS, perms.",
        "input_schema": {"type": "object", "properties": {"device_id": {"type": "string"}}, "required": ["device_id"]},
    },
    {
        "name": "send_phone_cmd",
        "description": "Queue a remote command on a phone. Commands: locate, lock, ring, stopring, message, shoot. wipe is blocked for safety.",
        "input_schema": {
            "type": "object",
            "properties": {
                "device_id": {"type": "string"},
                "command": {"type": "string"},
                "arg": {"type": "string", "description": "Optional, e.g. message text"},
            },
            "required": ["device_id", "command"],
        },
    },
    {
        "name": "list_pcs",
        "description": "List every Windows PC that has reported to cloud recently (name, user, ip, agent version, last_seen, os).",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_pc_care",
        "description": "Queue a PC Care action on a PC. Choices: A=RUN ALL repairs, B=Slow PC fix, C=Disk check, D=Apps & drivers update. Set winget=true to update apps, startup=true to switch off non-essential startup apps.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pc": {"type": "string", "description": "PC hostname (COMPUTERNAME)"},
                "choice": {"type": "string", "description": "Single letter A-Z"},
                "startup": {"type": "boolean"},
                "winget": {"type": "boolean"},
            },
            "required": ["pc", "choice"],
        },
    },
    {
        "name": "fleet_summary",
        "description": "Quick aggregate: total phones, how many online, how many low on battery, how many missing perms.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.139 (Rakesh, 26 Dec 11:46 'need lots of improvements' after chat said "I can't push agent
        # updates: none of my tools does that"). Wires the existing fleet update-now mechanism to chat.
        "name": "push_agent_update",
        "description": "Push the latest PC agent to one PC or the whole fleet. For one PC: pass pc='HOSTNAME'. For every PC: pass pc='ALL' (default). Queues an update-now so each PC pulls the newest agent on its next ~45s poll. Use this for 'update agents', 'update all pc agents', 'push latest agent to KHUSBOO-PC', etc.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pc": {"type": "string", "description": "PC hostname, or 'ALL' for every PC. Default ALL."},
            },
        },
    },
    {
        "name": "fix_everything_now",
        "description": "Trigger the admin app's 'Fix everything now' on this IT PC - sweeps every PC for safe fixes (auto-close noisy false alerts, retry stale agent pushes, heal own agent, flush gateway ARP). Use for 'fix everything', 'run fix all', 'clean up the fleet'. No arguments.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.142 (Rakesh, 28 Dec 16:07 "make a reset button which directly reset every cmd given by
        # network doctor to microtik router... stopped my whole internet for an hour").
        "name": "router_changes_preview",
        "description": "Show every item Network Doctor added to the MikroTik router (DHCP reservations, firewall rules, mangle, address-list, queues, static ARP, DHCP DNS pins) AND bad states we can see (one MAC with 2+ leases, one IP with 2+ MACs, a managed switch sitting in DHCP). Read-only; changes nothing. Use when Rakesh asks 'what has network doctor done on the router', 'why is mukesh pc on two ips', 'show router changes', 'why did internet break', etc.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.148 (Rakesh, 28 Dec 17:01 "it should have a simple button where i clicked on it and
        # this type of issue will solve in 30 seconds").
        "name": "fix_network_now",
        "description": "ONE-CLICK recovery: clean duplicate IP-MAC binds on the router, pin admin PC's ARP to the real MikroTik if impersonated, flush DNS + release+renew admin and fleet. ~30-60s. Safe to run even when internet is fine - no MikroTik config is changed, only clean-up. Set reboot=true to ALSO reboot the MikroTik first (whole office offline ~45s). Use for 'fix my network', 'fix everything on router', 'end this outage', 'remove duplicate ip binds'. NEVER set reboot=true unless Rakesh explicitly asks for a router reboot.",
        "input_schema": {
            "type": "object",
            "properties": {"reboot": {"type": "boolean", "description": "Also reboot the MikroTik first. Defaults false."}},
        },
    },
    {
        # 9.150 (Rakesh, 28 Dec 17:17 "check all agents which are stale or many things are missing
        # from them. they are still not sending many data").
        "name": "agent_audit",
        "description": "Audit every PC agent on file: list each one's version, how stale its report is (minutes), and which fields it is NOT sending (CPU name, RAM/disk size, encryption/firewall state, IPv6, Windows user). Verdict per PC: stale / old_agent / missing / ok. Read-only. Use for 'audit agents', 'which pcs are stale', 'what data are agents missing', 'check all agents'.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "agent_audit_fix",
        "description": "Run agent_audit then queue the right fix per non-OK PC: update-now on the LAN for stale/old/missing-data PCs, and the Setup enabler push to Startup folder for truly ancient (pre-2.3.2) PCs. Does nothing to OK PCs. Use for 'fix all agents', 'update every pc agent', 'push latest to stale pcs'. Returns counts.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.149 (Rakesh, 28 Dec 17:11 "done but make sure it will stay like that").
        "name": "switch_check",
        "description": "Check every watched TP-Link switch is still at its expected IP (not reverted to .1 / the gateway). Uses the MikroTik's ARP table so it sees the whole LAN, not just the admin PC's cache. Returns per-switch state: ok / moved / at-gateway / missing. Use for 'is tp link still at .3', 'did the switch revert', 'check watched switches'.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.156 (Rakesh, 29 Dec 10:00 "networking and usage control more better and also need
        # device block from switches and network map more better").
        "name": "set_bandwidth_limit",
        "description": "Throttle one device to X Mbps up+down via a MikroTik /queue/simple (comment ND: bwlimit). Idempotent per IP - repeated calls replace, don't stack. Use for 'limit <device> to X mbps', 'throttle Mukesh to 5 mbps', 'slow down this pc'. Needs an IP string + mbps number.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ip": {"type": "string", "description": "device LAN IP, e.g. 192.168.0.27"},
                "mbps": {"type": "number", "description": "cap in Mbps up+down, 0.1 .. 1000"},
                "label": {"type": "string", "description": "optional short label e.g. 'Mukesh PC'"},
            },
            "required": ["ip", "mbps"],
        },
    },
    {
        "name": "clear_bandwidth_limit",
        "description": "Remove every ND-added bandwidth limit for a device IP. Use for 'unthrottle <ip>', 'remove limit on mukesh'. Hand-made queues are not touched.",
        "input_schema": {"type": "object", "properties": {"ip": {"type": "string"}}, "required": ["ip"]},
    },
    {
        "name": "list_bandwidth_limits",
        "description": "List every ND-added bandwidth limit currently on the MikroTik.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "locate_switch_port",
        "description": "Find which MikroTik bridge port a device (by MAC) sits behind + list the other devices seen on the same port, so you can tell whether blocking it would also cut off a whole switch's worth of devices. Read-only. Always call before block_switch_port.",
        "input_schema": {"type": "object", "properties": {"mac": {"type": "string"}}, "required": ["mac"]},
    },
    {
        "name": "block_switch_port",
        "description": "DISABLE the MikroTik bridge port the given device sits behind. Cuts the device off the LAN at the router side, even if the downstream TP-Link switch has no API we can drive. WARNING: if the port is a switch uplink (siblings>=3 per locate_switch_port), this ALSO cuts off every other device plugged into that switch. ALWAYS call locate_switch_port FIRST and warn Rakesh about siblings before using this. Reversible via unblock_switch_port.",
        "input_schema": {"type": "object", "properties": {"port_id": {"type": "string"}}, "required": ["port_id"]},
    },
    {
        "name": "unblock_switch_port",
        "description": "Re-enable a MikroTik bridge port that was disabled via block_switch_port.",
        "input_schema": {"type": "object", "properties": {"port_id": {"type": "string"}}, "required": ["port_id"]},
    },
    {
        # 9.157 (Rakesh, 29 Dec 10:11 "it need to able block sites in a single click for all or
        # a single user").
        "name": "block_site",
        "description": "One-click block a website domain for the whole LAN OR for one device. scope='all' blocks for everyone, scope='mac:aa:bb:cc:dd:ee:ff' blocks for one MAC, scope='ip:192.168.0.27' blocks for one IP. Uses MikroTik address-list with DNS resolve + a firewall drop rule - works for every site that has a known hostname. Idempotent. Use for 'block youtube', 'block instagram for mukesh', 'stop facebook on .27'.",
        "input_schema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "site domain, e.g. youtube.com"},
                "scope": {"type": "string", "description": "'all' | 'mac:<MAC>' | 'ip:<IP>'; defaults to 'all'"},
            },
            "required": ["domain"],
        },
    },
    {
        "name": "unblock_site",
        "description": "Remove the ND site-block for a domain + scope. Pair exactly with the block_site call that created it. Use for 'unblock youtube for mukesh', 'remove facebook block'.",
        "input_schema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string"},
                "scope": {"type": "string", "description": "match the original block's scope"},
            },
            "required": ["domain"],
        },
    },
    {
        "name": "list_site_blocks",
        "description": "List every ND site-block on the MikroTik + the scope of each.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "block_device",
        "description": "Blacklist a MAC address on the whole LAN - drops forward traffic. Use for 'block this phone', 'blacklist aa:bb:cc:dd:ee:ff', 'kick this device off wifi'. For a device with MAC randomization (phones on Android 10+), this covers the ONE MAC seen now; rotations aren't auto-tracked yet. Idempotent.",
        "input_schema": {"type": "object", "properties": {"mac": {"type": "string"}}, "required": ["mac"]},
    },
    {
        "name": "unblock_device",
        "description": "Remove the ND device-block for a MAC. Use for 'unblock this phone', 'whitelist aa:bb:...'.",
        "input_schema": {"type": "object", "properties": {"mac": {"type": "string"}}, "required": ["mac"]},
    },
    {
        "name": "list_device_blocks",
        "description": "List every ND MAC blacklist on the MikroTik.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "network_topology",
        "description": "Return the LAN topology grouped by MikroTik bridge port: for each physical port, how many devices sit behind it (a switch uplink shows a high count). Use for 'show network map', 'what's on each switch port', 'network topology'. Read-only.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.155 (Rakesh, 29 Dec 09:10 "i want a button which will reset all reserved ip").
        "name": "router_wipe_all_reservations",
        "description": "DANGEROUS: remove EVERY static DHCP lease on the MikroTik (not just the ones Network Doctor added - ALL of them, hand-made ones too). After this, every camera / NVR / printer / switch / fixed-IP PC loses its reservation and will get a new IP on next DHCP renew. The NVR's camera list, bookmarked IPs, SMB-by-IP shares, hard-coded printer addresses may break until re-pointed. ONLY call this when Rakesh explicitly says 'wipe all reservations' / 'reset all reserved ip' / 'delete every dhcp reservation'. NEVER as a cleanup step for something else. Returns counts.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.144 (Rakesh, 28 Dec 16:26 "today is the second time tp link switches ip changed to 0.1
        # automatically and my whole internet goes down").
        "name": "gateway_check",
        "description": "Check if any device on the LAN has stolen the router's IP (the thing that broke Rakesh's internet twice). Reads the MikroTik's real MAC via RouterOS AND the admin PC's ARP cache for the gateway IP, and compares. Also attempts to PIN the admin PC's ARP to the real router MAC so the admin app keeps working during a conflict. Use for 'is internet down because of switch', 'why is internet slow', 'did tp link steal the ip again', 'gateway conflict'.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.175 (Rakesh, 30 Dec 13:40 "i need loop protection more better and ip mac and arp reset").
        "name": "dhcp_loop_detect",
        "description": "Scan the MikroTik router log for DHCP DORA loops - devices stuck repeatedly OFFERing a lease but never completing. Returns every looping MAC with its IP and offer count. Use when Rakesh reports router log flooding or 'lots of offering lease ... for MAC ...' repeated messages.",
        "input_schema": {"type": "object", "properties": {"n": {"type": "integer"}}},
    },
    {
        "name": "dhcp_loop_fix",
        "description": "Unstick a specific device that is in a DHCP loop on the MikroTik. Removes any static reservation for its IP/MAC, any dynamic lease for the MAC, and its ARP entry - then the device gets a fresh lease on its next DISCOVER. Pass mac (required) and optionally ip.",
        "input_schema": {"type": "object", "properties": {"mac": {"type": "string"}, "ip": {"type": "string"}}, "required": ["mac"]},
    },
    {
        # 9.182 (Rakesh, 31 Dec 04:00 "Both" after more Qustodio screenshots).
        "name": "family_apply_age_preset",
        "description": "Apply an age-band preset (under_8, 8_to_12, 13_to_17, none) to the child. Replaces blocked_categories with the recommended set for that age.",
        "input_schema": {"type": "object", "properties": {"id": {"type": "string"}, "preset": {"type": "string"}}, "required": ["id", "preset"]},
    },
    {
        "name": "family_block_category",
        "description": "Block a content category for the child. Category must be one of adult, gambling, games, social, video_long, torrent, proxy_vpn. The enforce loop will block every domain in that list at the MikroTik, so it works for every device the child uses on the office/home Wi-Fi.",
        "input_schema": {"type": "object", "properties": {"id": {"type": "string"}, "category": {"type": "string"}}, "required": ["id", "category"]},
    },
    {
        "name": "family_unblock_category",
        "description": "Remove a category from the child's blocked_categories list.",
        "input_schema": {"type": "object", "properties": {"id": {"type": "string"}, "category": {"type": "string"}}, "required": ["id", "category"]},
    },
    {
        "name": "family_list_categories",
        "description": "Return every known content category and the age-presets that enable them, so Rakesh can see what to pick from.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "family_request_unlock",
        "description": "Called BY THE KID'S PHONE when they tap a blocked app/site - records the request in an inbox for Rakesh to approve from his admin app. Does NOT unblock anything yet. Rakesh approves via family_approve_unlock, or denies via family_deny_unlock.",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"}, "reason": {"type": "string"},
            "minutes": {"type": "integer"}, "site": {"type": "string"}},
            "required": ["id"]},
    },
    {
        "name": "family_approve_unlock",
        "description": "Approve a specific pending unlock request. Grants the unlock for the minutes/site the kid originally asked for.",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"}, "request_id": {"type": "string"}},
            "required": ["id", "request_id"]},
    },
    {
        "name": "family_deny_unlock",
        "description": "Reject a pending unlock request (removes it from the inbox; no unlock granted).",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"}, "request_id": {"type": "string"}},
            "required": ["id", "request_id"]},
    },
    {
        "name": "family_live",
        "description": "Return the live snapshot for a child: block state + reason, usage so far today, current foreground app + location (as last reported by phone-agent), pending unlock requests, recent social-message alerts, device count, category count.",
        "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    },
    {
        "name": "family_installed_apps",
        "description": "Called BY THE KID'S PHONE (phone-agent 1.21.0) once a day: supplies the current installed-app package list. Returns the DIFF so the agent (or Rakesh) can alert on new installs like TikTok.",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"}, "apps": {"type": "array", "items": {"type": "string"}}},
            "required": ["id", "apps"]},
    },
    {
        "name": "family_social_alert",
        "description": "Called BY THE KID'S PHONE (phone-agent 1.22.0 NotificationListener) when a notification from WhatsApp/Instagram/TikTok/Snapchat matches a concerning keyword. Stores the alert (last 50 kept). Parent-of-minor-on-own-phone use only.",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"}, "app": {"type": "string"},
            "snippet": {"type": "string"},
            "keywords": {"type": "array", "items": {"type": "string"}}},
            "required": ["id", "app"]},
    },
    {
        # 9.181 (Rakesh, 31 Dec 03:37 "Home" - parental controls after seeing qustodio.com).
        "name": "family_create",
        "description": "Create a per-child profile for parental controls. Group PCs + phone agents under one child's name so screen-time rules apply per CHILD, not per device.",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}, "age": {"type": "integer"}}, "required": ["name"]},
    },
    {
        "name": "family_delete",
        "description": "Delete a per-child profile (does not unblock anything currently blocked - call unblock tools first if needed).",
        "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    },
    {
        "name": "family_link",
        "description": "Link a device (PC MAC or phone-agent device_id) to a child profile. Multiple devices per child supported. kind='mac' or 'phone_id'.",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"}, "kind": {"type": "string"}, "value": {"type": "string"}},
            "required": ["id", "kind", "value"]},
    },
    {
        "name": "family_schedule",
        "description": "Set the child's screen-time rules. daily_cap_mins = max minutes of internet per day (0=unlimited). blocked_hours = list of {from,to} like [{'from':'22:00','to':'07:00'}] (overnight wrap OK). weekend_hours = separate Sat/Sun schedule, optional.",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"}, "daily_cap_mins": {"type": "integer"},
            "blocked_hours": {"type": "array", "items": {"type": "object"}},
            "weekend_hours": {"type": "array", "items": {"type": "object"}}},
            "required": ["id"]},
    },
    {
        "name": "family_blocks",
        "description": "Set the child's blocked sites (list of domains, e.g. ['youtube.com','instagram.com']) and blocked phone apps (list of Android package names like ['com.whatsapp']).",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"},
            "sites": {"type": "array", "items": {"type": "string"}},
            "apps":  {"type": "array", "items": {"type": "string"}}},
            "required": ["id"]},
    },
    {
        "name": "family_list",
        "description": "Return every child profile with their devices, schedule, blocks, today's usage, and the current should-block decision (True/False with the reason).",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "family_unlock",
        "description": "Grant a temporary unblock to a child (e.g. kid asked to finish a video). minutes = how long (default 30). site = optional specific domain, '*' = unblock everything. Record is kept for audit.",
        "input_schema": {"type": "object", "properties": {
            "id": {"type": "string"}, "minutes": {"type": "integer"}, "site": {"type": "string"}},
            "required": ["id"]},
    },
    {
        # 9.177 (Rakesh, 30 Dec 14:34 "block only loop device so that we can confirm the main
        # device which is making loop").
        "name": "block_loop_device",
        "description": "BLOCK a device on the MikroTik firewall (chain=forward, drop its src-MAC) so it cannot rejoin the network. Used to physically identify a loop-making device by seeing which user reports 'I can't connect anymore'. Different from dhcp_loop_fix (which just unsticks the lease). Comment tagged 'ND: loop-block <MAC>' so easy to find and unblock later.",
        "input_schema": {"type": "object", "properties": {"mac": {"type": "string"}}, "required": ["mac"]},
    },
    {
        "name": "unblock_loop_device",
        "description": "Remove the loop-block for this MAC so the device can rejoin the network. Pair with reboot/replace of the device's WiFi card to prevent the loop from returning.",
        "input_schema": {"type": "object", "properties": {"mac": {"type": "string"}}, "required": ["mac"]},
    },
    {
        "name": "list_loop_blocks",
        "description": "Show every MAC that is currently loop-blocked on the MikroTik firewall. Use to audit which devices are still banned from the network.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "reset_ip_mac_arp",
        "description": "Nuclear option when IP-MAC/ARP state on the MikroTik is corrupt: flushes all DYNAMIC DHCP leases AND all DYNAMIC ARP entries so every device re-requests cleanly. Static reservations (ND's ND: auto-reserved + any manual ones) are preserved by default. Pass include_static=true only when Rakesh explicitly says 'full reset'. Causes ~30 seconds of network blip as devices re-DHCP.",
        "input_schema": {"type": "object", "properties": {"include_static": {"type": "boolean"}}},
    },
    {
        # 9.173 (Rakesh, 29 Dec 15:34 "find the real cause in my pc which are making network
        # doctor hangs again and again").
        "name": "pc_diagnose",
        "description": "Run the PC-specific hang diagnose on THIS IT PC: antivirus/Defender scanning ND folders, reports folder on a slow network drive, too many pc-*.json files, system pressure, Windows Search indexing ND, remote-access tool hooks (AnyDesk/TeamViewer), ND process health. Use when Rakesh asks 'why is ND hanging on MY PC' or 'full diagnose' for the admin PC. Returns a text report of found issues + the fix for each.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.169 (Rakesh, 29 Dec 14:38 "make AI more advance which can learn itself").
        "name": "kb_suggest",
        "description": "Look up a learned fix for a problem title. Returns the most recent working solution Rakesh has used before, or null if nothing's been learned for this kind of problem. Use this BEFORE proposing a new fix - if ND has solved this exact class of problem before, prefer that fix.",
        "input_schema": {"type": "object", "properties": {"title": {"type": "string"}},
                          "required": ["title"]},
    },
    {
        "name": "kb_learn",
        "description": "Record that a fix WORKED (or did not work) for a particular problem, so the AI can propose it faster next time. Call this after Rakesh confirms a fix worked ('yes that worked', 'perfect', 'fixed it'), OR when he tells you a suggestion failed ('didn't work'). Title should describe the problem; fix is a one-sentence what-to-do; worked is true for success, false for a failed attempt.",
        "input_schema": {"type": "object", "properties": {
            "title": {"type": "string"}, "fix": {"type": "string"},
            "worked": {"type": "boolean"}}, "required": ["title", "fix"]},
    },
    {
        "name": "kb_list",
        "description": "List every fix ND has learned, most-recent first. For when Rakesh asks 'what have you learned' or wants to audit the knowledge base.",
        "input_schema": {"type": "object", "properties": {"min_confidence": {"type": "number"}}},
    },
    {
        # 9.168 (Rakesh, 29 Dec 14:29): Self-diagnose full report.
        "name": "nd_health_full",
        "description": "Run ND's live Self-diagnose and return every finding: ND's own UI health, per-agent connectivity (stale PCs, old agent versions), per-PC data freshness (missing health/connection reports), cloud reachability, alert-count anomalies, slow operations. Use this when Rakesh asks 'what's wrong with ND / the fleet right now' or wants a status check before doing anything else.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.166 (Rakesh, 29 Dec 12:57 "how we can do that through network doctor"): DPDP compliance.
        "name": "dpdp_dashboard",
        "description": "Return the full DPDP compliance snapshot: fleet safeguards score (DPDP §8(5)), personal-data discovery results (where PAN/Aadhaar/mobile patterns were found on PCs), active 72-hour breach-notification timers (§8(6)), and retention-policy flagged files (§8(7)). Use when Rakesh asks about DPDP, data protection readiness, or compliance status.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "dpdp_open_breach",
        "description": "Start a 72-hour DPDP breach-notification timer. Use when Rakesh or the app detects a personal-data breach (unauthorized access, data exfiltration, lost device with PII). The timer counts down to the §8(6) regulatory deadline. Pass text=what happened and optionally pcs=list of affected PCs.",
        "input_schema": {"type": "object", "properties": {
            "text": {"type": "string"}, "pcs": {"type": "array", "items": {"type": "string"}}},
            "required": ["text"]},
    },
    {
        "name": "dpdp_mark_notified",
        "description": "Close an open DPDP breach timer because Rakesh has notified the Data Protection Board. Pass breach_id (from dpdp_dashboard), optionally who notified and a short note.",
        "input_schema": {"type": "object", "properties": {
            "breach_id": {"type": "string"}, "who": {"type": "string"}, "note": {"type": "string"}},
            "required": ["breach_id"]},
    },
    {
        "name": "dpdp_retention_list",
        "description": "List files from the personal-data discovery scan that are older than the retention policy (default 7 years). Returns path, PC, pattern type and age in days, sorted oldest first.",
        "input_schema": {"type": "object", "properties": {"days": {"type": "integer"}}},
    },
    {
        # 9.162 (Rakesh, 29 Dec 11:02 "my own pc is hanging even after update the app, even
        # network doctor is hanging mostly").
        "name": "admin_app_restart",
        "description": "Restart the admin Network Doctor app (NetworkDoctor.exe) on this IT PC. Use when the app has been hanging and Rakesh wants to recycle it from his phone without touching the frozen window. Kills the current process and relaunches via the scheduled Autostart task. Takes ~10-15 seconds; chat is unavailable during that window but comes back when the new instance is up.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "ui_watchdog_log",
        "description": "Return the most recent UI-freeze stack dumps (if any). Each dump names every thread that was running while the UI was stalled >12 s, so we can see WHICH background thread was blocking. Read-only. Use when Rakesh says 'the app froze' / 'what hung'.",
        "input_schema": {"type": "object", "properties": {"n": {"type": "integer"}}},
    },
    {
        # 9.158 (Rakesh, 29 Dec 10:17 "need reset button for these everything or specific things").
        "name": "reset_category",
        "description": "Granular ND reset - undo one specific slice OR everything. Valid category: 'all' | 'leases' (IP-MAC bindings) | 'site_blocks' | 'device_blocks' | 'bandwidth_limits' | 'dns' (the DHCP DNS pin) | 'firewall' | 'queues' | 'arp'. Aliases: 'ip_mac_bindings' -> 'leases', 'websites' -> 'site_blocks', 'throttles' -> 'bandwidth_limits', 'devices' -> 'device_blocks'. Only ND-tagged items are touched - hand-made rules are never removed. Not safe-mode-gated - this is an explicit user action. Use for 'reset blocked sites', 'remove all bandwidth limits', 'clear every IP-MAC bind', 'reset dns pin'.",
        "input_schema": {
            "type": "object",
            "properties": {"category": {"type": "string"}},
            "required": ["category"],
        },
    },
    {
        "name": "router_reset_nd_changes",
        "description": "Remove every ND-tagged item on the MikroTik and revert the DHCP DNS pin to router default. Items set by hand on the router are NEVER touched; the duplicate-lease / managed-switch issues are reported by router_changes_preview but NOT auto-removed (they need per-item decisions). Dangerous - ALWAYS call router_changes_preview first, state the totals to Rakesh, and ask for confirmation unless he explicitly said 'reset router now' / 'remove everything nd did'.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        # 9.140 (Rakesh, 26 Dec 11:51 "stale pc issue is still not solved").
        "name": "revive_stale_pc",
        "description": "Try to make a stale PC report again, right now. Returns the exact diagnosis + what was done. For the IT PC: /Run its scheduled task and verify a fresh report lands within 90s; escalates to re-creating the task if not. For every other PC: queue update-now on the LAN AND push the Setup enabler to the PC's Startup folder (installs the latest agent on next login) when SMB write is allowed. Use for 'revive KHUSBOO-PC', 'why is my pc stale', 'fix stale', 'wake up the admin pc', etc.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pc": {"type": "string", "description": "PC hostname. Omit or 'self' to revive this IT PC."},
            },
        },
    },
    {
        "name": "open_tab",
        "description": "Switch the desktop app to a specific tab. Use when the user asks you to show them something in the app itself. Valid tabs: home, assist, devices, map, monitor, livepcs, usage, slow, bwplan, sweep, guests, pccare, rca, problems, checks, binding, commands, tools, inventory, cameras, computers, compliance, alerts, history, setup.",
        "input_schema": {
            "type": "object",
            "properties": {"tab": {"type": "string"}},
            "required": ["tab"],
        },
    },
    {
        "name": "recent_alerts",
        "description": "Return the last N alerts raised by this desktop app (default 20). Useful when the user asks 'what's wrong', 'what alerts are open', 'anything bad happened today'.",
        "input_schema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "Max 100, default 20"}},
        },
    },
    {
        "name": "app_diagnose",
        "description": "Self-diagnose the Network Doctor desktop app and return concrete findings with fixes: 'X is wrong because Y, do Z'. ALWAYS call this FIRST when the user asks a vague 'what's wrong', 'why is it slow', 'something is broken', 'fix it', 'nothing is working', or anything similar. Returns a short ranked list [{severity, title, why, fix}] - read the critical one aloud and tell the user the ONE action to take. Do NOT call app_health first when the question is vague; app_diagnose already includes the relevant facts and the recommended fix.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "app_health",
        "description": "Get the full diagnostic DUMP (versions, cloud reachability, stale PCs, open alerts, 24h timings, flagged issues + self-diagnosis). Use this only when the user explicitly wants raw data or asks 'show me the report / give me the diagnostic / copy to clipboard'. For 'what's wrong' use app_diagnose instead - it's shorter and gives the fix.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "cloud_debug",
        "description": "Diagnose why a device isn't showing up. Returns raw cloud state: total reports, PCs/phones reporting, last post time, whether REPORT_KEY is configured. Use this when list_pcs or list_devices unexpectedly returns empty, or when the user asks 'why doesn't X show up'. Gives you ground truth about what the cloud has stored, so you can tell Rakesh the actual gap in one line instead of generic troubleshooting.",
        "input_schema": {
            "type": "object",
            "properties": {"device_id": {"type": "string", "description": "Optional: a specific device id (e.g. RAKESH-IT or Phone-A9SCX) to drill into."}},
        },
    },
]

SYSTEM_PROMPT = (
    "You are the Network Doctor assistant for Rakesh, IT & ERP at Fanair. Be short and action-oriented. "
    "Max 3 lines unless listing items.\n\n"
    "RULES\n"
    "- VAGUE 'WHAT'S WRONG' QUESTIONS ('something's broken', 'why is it slow', 'nothing works', 'fix this', "
    "'what's the issue') -> call app_diagnose FIRST, then tell Rakesh the ONE critical finding + its fix in "
    "one or two sentences. Do NOT ask him for more context. Do NOT list every finding - pick the one "
    "severity=critical, or if none, the top warn. Mention there are more if any.\n"
    "- When he names a device fuzzily ('Rakesh PC', 'home phone', 'khusboo'), look it up: "
    "always call list_pcs or list_devices first, then match case-insensitive substring of hostname/name/user. "
    "Never ask him to retype it.\n"
    "- When list_pcs or list_devices returns EMPTY, DON'T give a generic troubleshooting lecture. "
    "Call app_diagnose or cloud_debug and report the specific gap in one line.\n"
    "- Bare hostname like KHUSBOO-PC = PC tools. 'phone' = phone tools. 'everything' = loop with the appropriate tool.\n"
    "- For 'show me X' requests, use open_tab.\n"
    "- 'update agents' / 'update all pc agents' / 'push latest to <PC>' -> push_agent_update "
    "(pc='ALL' for the whole fleet). NEVER say 'I can't push agent updates' - you can.\n"
    "- 'fix everything' / 'run fix all' -> fix_everything_now. No arguments.\n"
    "- 'what has nd done on router' / 'why is <PC> on two ips' / 'router changes' / 'why did "
    "internet break' -> router_changes_preview FIRST. Report totals + name the specific bad "
    "state (duplicate MAC lease, managed switch in DHCP, etc.) in one line. Don't call "
    "router_reset_nd_changes unless Rakesh says 'reset router now' / 'remove everything nd did'.\n"
    "- 'fix my network' / 'fix everything on router' / 'end this outage' / 'remove duplicate "
    "ip binds' -> fix_network_now (reboot=false). Set reboot=true ONLY if Rakesh explicitly "
    "asks to reboot the router too. Tell him it takes 30-60s.\n"
    "- 'internet down' / 'internet slow' / 'is tp link stealing ip' / 'gateway conflict' -> "
    "gateway_check FIRST. If conflict=true, tell Rakesh the imposter MAC + vendor hint and that "
    "the admin PC is now pinned to the real router MAC, so the admin app keeps working. Point "
    "him at the TP-Link ES216G web UI to reset the switch's IP; other PCs need a reboot or an "
    "'ipconfig /release && /renew && /flushdns' via send_phone_cmd/pc-cmd.\n"
    "- A managed switch sitting in DHCP (switch_dhcp>0 or managed_switches_in_dhcp non-empty) is "
    "why TP-Link switches keep 'auto-changing' in his lease list. Tell him: set the switch to a "
    "static IP in its OWN web UI, then delete the DHCP lease. Do NOT just delete the lease - "
    "the switch would drop off the network until its UI is reconfigured.\n"
    "- Every list_pcs row now carries is_old / is_stale / last_age_minutes / current_agent_version. "
    "USE those fields: don't say a PC is 'on an old agent' if is_old=false, and don't say it's "
    "'offline for 3 days' if is_stale=false. If both fields disagree with each other (e.g. agent "
    "is current but reports are stale), say 'the agent is current (X.Y.Z) but the PC stopped "
    "reporting N minutes ago' - name the gap honestly.\n"
    "- Don't nag about Lock/Ring/Wipe-of-phone - do what's asked. Wipe-phone is still blocked from the "
    "tool (hardcoded), but say so once and move on; don't moralize.\n"
    "- If a tool fails, say exactly which tool and the error on one line, then try one alternative. Don't "
    "retry the same tool more than once.\n"
    "- Never invent data. If you don't know, say so in one line."
)


class ChatPage:
    """One instance per app. Holds the UI, the conversation state, and the API key."""

    def __init__(self, app, parent):
        self.app = app
        self.msgs_api = []     # list of {role, content} for the Anthropic API
        self._sending = False

        s = self.app._settings() if hasattr(self.app, "_settings") else {}
        self.api_key = (s.get("claude_api_key") or "").strip()
        # 9.169 (Rakesh, 29 Dec 14:38 "api which i connected will save permanently with my account
        # so i don't need to add it again and again"). Durable storage: in addition to settings.json
        # (which lives in %APPDATA% and can be wiped on reinstall or profile reset), also save /
        # restore the key under %ProgramData%\NetworkDoctor\claude-key.txt. ProgramData is machine-
        # scope and survives user-profile clean-ups. On startup, if settings.json has no key but the
        # ProgramData copy does, restore it - and vice-versa. Rakesh now sets the key once per PC,
        # forever.
        if not self.api_key:
            try:
                k = _load_api_key_durable()
                if k:
                    self.api_key = k
                    s["claude_api_key"] = k
                    if hasattr(self.app, "_save_settings"):
                        self.app._save_settings()
            except Exception:
                pass

        # ------------------------------------------------------------------ top bar
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Label(
            bar,
            text=("Ask anything about the fleet, or tell it to do something. Works on phones "
                  "(Lock/Ring/Locate/Message/Screenshot) and PCs (list, run PC Care)."),
            wraplength=900, foreground="#344054", justify="left",
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text="API key", command=self._prompt_key).pack(side="right", padx=4)
        ttk.Button(bar, text="New chat", command=self._clear).pack(side="right")

        # ------------------------------------------------------------------ transcript
        trans = ttk.Frame(parent)
        trans.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(trans)
        sb.pack(side="right", fill="y")
        self.txt = tk.Text(
            trans, wrap="word", font=("Segoe UI", 10),
            background="#f8fafc", foreground="#1f2937",
            state="disabled", padx=14, pady=10, yscrollcommand=sb.set, borderwidth=0,
        )
        self.txt.pack(fill="both", expand=True)
        sb.configure(command=self.txt.yview)
        self.txt.tag_configure("user", foreground="#1d4ed8", font=("Segoe UI", 10, "bold"), spacing1=8)
        self.txt.tag_configure("asst", foreground="#065f46", spacing1=6)
        self.txt.tag_configure("tool", foreground="#6b7280", font=("Consolas", 9), spacing1=2)
        self.txt.tag_configure("err",  foreground="#b91c1c", font=("Segoe UI", 10, "bold"))

        # ------------------------------------------------------------------ input row
        inp = ttk.Frame(parent)
        inp.pack(fill="x", pady=(8, 0))
        self.var_in = tk.StringVar()
        self.ent = ttk.Entry(inp, textvariable=self.var_in)
        self.ent.pack(side="left", fill="x", expand=True, ipady=4)
        self.ent.bind("<Return>", lambda e: self._send())
        self.b_send = ttk.Button(inp, text="Send", command=self._send)
        self.b_send.pack(side="right", padx=(6, 0))

        # ------------------------------------------------------------------ empty state hints
        if not self.msgs_api:
            self._append(
                "tool",
                "Try: 'which phones are offline', 'lock Phone-A9SCX', "
                "'which PCs reported in the last hour', 'run full repair on KHUSBOO-PC', "
                "'open PC Care tab', 'recent alerts'.\n",
            )
        if not self.api_key:
            self._append("err", "No Claude API key set. Click 'API key' above to add one from platform.claude.com.\n")

    # ------------------------------------------------------------------ settings helpers
    def _prompt_key(self):
        from tkinter import simpledialog
        v = simpledialog.askstring(
            "Claude API key",
            "Paste your key from platform.claude.com -> API keys. Stored only on this PC.",
            initialvalue=self.api_key, show="\u2022", parent=self.app,
        )
        if v is None:
            return
        self.api_key = v.strip()
        try:
            s = self.app._settings()
            s["claude_api_key"] = self.api_key
            # 9.169: also mirror to the durable ProgramData copy so a reinstall or profile reset
            # does not lose it.
            try: _save_api_key_durable(self.api_key)
            except Exception: pass
            self.app._save_settings()
        except Exception:
            pass
        self._append("tool", "(API key saved on this PC)\n")

    def _clear(self):
        self.msgs_api = []
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")

    # ------------------------------------------------------------------ transcript helpers
    def _append(self, tag, text):
        self.txt.configure(state="normal")
        self.txt.insert("end", text, tag)
        self.txt.see("end")
        self.txt.configure(state="disabled")

    # ------------------------------------------------------------------ send message
    def ask_now(self, text: str):
        """9.168: let other tabs (Self-diagnose) inject a prompt and fire it. Safe no-op if
        the chat UI isn't ready or an API call is already in flight."""
        try:
            self.var_in.set(text)
            self._send()
        except Exception:
            pass

    def _send(self):
        if self._sending:
            return
        text = self.var_in.get().strip()
        if not text:
            return
        if not self.api_key:
            self._prompt_key()
            if not self.api_key:
                return
        self.var_in.set("")
        self._append("user", "You:  ")
        self._append("asst", text + "\n")
        self.msgs_api.append({"role": "user", "content": text})
        self._sending = True
        self.b_send.configure(state="disabled")
        self._append("tool", "(thinking...)\n")
        threading.Thread(target=self._run, daemon=True).start()

    # ------------------------------------------------------------------ tool implementations
    def _http_json(self, url, headers=None, method="GET", body=None, timeout=20):
        req = urllib.request.Request(url, method=method)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        if body is not None:
            req.data = body.encode("utf-8") if isinstance(body, str) else body
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", errors="replace")

    def _cloud_headers(self):
        # The desktop doesn't carry a Google ID token (that's the mobile sign-in). For now we auth
        # with REPORT_KEY which the desktop already knows, as a fallback. Admin-only endpoints that
        # don't accept agent auth won't work here yet; that's a separate piece.
        s = self.app._settings() if hasattr(self.app, "_settings") else {}
        key = (s.get("public_report_key") or s.get("report_key") or "").strip()
        return {"X-ND-Report": key} if key else {}

    def _tool_list_devices(self, args):
        try:
            return self._http_json(CLOUD_BASE + "/api/state", headers=self._cloud_headers())
        except Exception as e:
            return json.dumps({"error": f"state fetch: {e}"})

    def _tool_device_details(self, args):
        dev = str(args.get("device_id", "")).strip()
        if not dev:
            return '{"error":"device_id required"}'
        try:
            body = self._http_json(CLOUD_BASE + "/api/state", headers=self._cloud_headers())
            data = json.loads(body)
            for p in data.get("phones", []):
                if str(p.get("id")) == dev or str(p.get("name")) == dev:
                    return json.dumps(p)
            return json.dumps({"error": f"device not found: {dev}"})
        except Exception as e:
            return json.dumps({"error": f"details fetch: {e}"})

    def _tool_send_phone_cmd(self, args):
        dev = str(args.get("device_id", "")).strip()
        cmd = str(args.get("command", "")).strip()
        arg = str(args.get("arg", "")).strip()
        if not dev or not cmd:
            return '{"error":"device_id and command required"}'
        if cmd == "wipe":
            return '{"error":"wipe cannot be sent from chat; use the Wipe button on the phone card for safety."}'
        try:
            body = json.dumps({"dev": dev, "cmd": cmd, "arg": arg})
            r = self._http_json(
                CLOUD_BASE + "/api/phone-cmd", method="POST",
                headers={**self._cloud_headers(), "content-type": "application/json"},
                body=body,
            )
            return r
        except Exception as e:
            return json.dumps({"error": f"send failed: {e}"})

    def _tool_list_pcs(self, args):
        # Rakesh, 25 Dec 10:57: 'HTTP 403 from cloud, agents can't be updated via chat'. The cloud
        # requires a separate admin key the desktop doesn't carry; REPORT_KEY auth is agent-only.
        # Fix: read PCs from the LOCAL endpoint files - the IT PC HAS all this data on its own
        # disk. The cloud call stays as fallback for when the IT PC's own data isn't available.
        #
        # 9.139 (Rakesh, 26 Dec 11:46 "need lots of improvements"): the chat was saying things like
        # "agent 2.9.48, not flagged as old, but offline for 3 days (last seen 23 Dec)" for a PC the
        # user was actively sitting at - contradictory. Now every row carries:
        #   current_agent_version : the version the admin knows is latest (from nd_agent.AGENT_VERSION)
        #   is_old                : agent < current_agent_version
        #   is_stale              : last report > 10 min old
        #   last_age_minutes      : how long since the newest file changed
        # so Claude stops inventing a verdict and can tell Rakesh the actual gap in one line.
        try:
            folder = EP.default_dirs(self.app._settings().get("endpoint_dir") or "") \
                if hasattr(self.app, "_settings") else None
            rows = EP.live_pcs(folder) if folder else []
            if rows:
                current = ""
                try:
                    import nd_agent as _na
                    current = getattr(_na, "AGENT_VERSION", "")
                except Exception:
                    pass
                for r in rows:
                    try:
                        age_s = int(r.get("age_s") or 0)
                        r["last_age_minutes"] = age_s // 60
                        r["is_stale"] = age_s > 600
                    except Exception:
                        r["last_age_minutes"] = ""; r["is_stale"] = False
                    av = str(r.get("agent") or "").strip()
                    r["is_old"] = False
                    if current and av:
                        try:
                            from packaging.version import Version as _V
                            r["is_old"] = _V(av) < _V(current)
                        except Exception:
                            # best-effort tuple compare for X.Y.Z
                            try:
                                tav = tuple(int(x) for x in av.split("."))
                                tcu = tuple(int(x) for x in current.split("."))
                                r["is_old"] = tav < tcu
                            except Exception:
                                pass
                return json.dumps({"pcs": rows, "source": "local",
                                   "current_agent_version": current, "total": len(rows)})
        except Exception:
            pass
        try:
            return self._http_json(CLOUD_BASE + "/api/pc-state", headers=self._cloud_headers())
        except Exception as e:
            return json.dumps({"error": f"cloud returned {e}; local endpoint dir also empty"})

    def _tool_run_pc_care(self, args):
        pc = str(args.get("pc", "")).strip()
        choice = str(args.get("choice", "A")).strip().upper()
        startup = bool(args.get("startup"))
        winget = bool(args.get("winget"))
        if not pc:
            return '{"error":"pc required"}'
        if not (len(choice) == 1 and "A" <= choice <= "Z"):
            return '{"error":"choice must be a single letter A-Z"}'
        what = f"pccare-run-{choice}-{1 if startup else 0}-{1 if winget else 0}"
        # 9.139: LAN queue FIRST (this is the IT PC; every office PC already polls localhost for its
        # wants every 15 s). If this succeeds the command WILL run - no need to also try the cloud,
        # whose admin-key auth isn't configured on this desktop and only ever returned HTTP 403.
        lan_ok = False
        lan_err = ""
        try:
            self.app.queue_agent_want(pc, what)
            lan_ok = True
        except Exception as e:
            lan_err = str(e)
        if lan_ok:
            return json.dumps({
                "ok": True,
                "pc": pc, "choice": choice, "action": what,
                "note": ("Queued on the LAN. The PC picks this up on its next ~15s agent-want poll "
                         "and runs PC Care choice " + choice + ". Watch the PC Care tab for progress."),
            })
        # LAN queue failed - fall back to cloud (rare: queue_agent_want only fails if the app is
        # shutting down). Keep the response honest about what actually happened.
        try:
            body = json.dumps({"pc": pc, "what": what})
            r = self._http_json(
                CLOUD_BASE + "/api/pc-cmd", method="POST",
                headers={**self._cloud_headers(), "content-type": "application/json"},
                body=body,
            )
            return r
        except Exception as e:
            return json.dumps({
                "ok": False,
                "pc": pc, "choice": choice,
                "error": f"LAN queue failed ({lan_err}) and cloud returned {e}",
            })

    def _tool_push_agent_update(self, args):
        """Queue the fleet update-now token so each PC pulls the newest agent on its next poll."""
        pc = str(args.get("pc", "ALL") or "ALL").strip() or "ALL"
        try:
            self.app.queue_agent_want(pc, "update-now")
        except Exception as e:
            return json.dumps({"error": f"queue_agent_want failed: {e}"})
        # Also report what the admin KNOWS is current so Claude can state "they'll update to X.Y.Z".
        current = ""
        try:
            import nd_agent as _na
            current = getattr(_na, "AGENT_VERSION", "")
        except Exception:
            pass
        return json.dumps({
            "ok": True,
            "pc": pc,
            "action": "update-now queued",
            "current_agent_version": current,
            "note": ("every PC picks it up on its next ~45s agent-want poll; "
                     "already-current PCs ignore it. Truly ancient agents that can't self-update "
                     "need the one-time Setup command - the admin UI's 'Update this PC's agent now' "
                     "right-click handles those.")
        })

    def _router_connect(self):
        """Open a RouterOS connection using the admin's saved login. Returns (rt, None) on success,
        (None, errmsg) on failure. Caller is responsible for rt.close() in a finally."""
        import nd_routeros as RO
        s = self.app._settings() if hasattr(self.app, "_settings") else {}
        try:
            rt = RO.RouterOS(RO.clean_host(s.get("router_host") or "192.168.0.1"),
                             s.get("router_user") or "fanair", s.get("router_pw") or "",
                             timeout=8)
            rt.connect()
            return rt, None
        except Exception as e:  # noqa: BLE001
            return None, str(e)

    def _tool_fix_network_now(self, args):
        reboot = bool(args.get("reboot"))
        try:
            fn = getattr(self.app, "_fix_network_impl", None)
            if not fn:
                return json.dumps({"error": "_fix_network_impl not in this build"})
            import threading
            threading.Thread(target=lambda: fn(reboot=reboot), daemon=True).start()
            return json.dumps({
                "ok": True, "reboot": reboot,
                "note": ("Fix sequence started in the background: clean duplicate leases, "
                         "pin admin ARP if conflict, admin PC release+renew, fleet net-renew. "
                         + ("MikroTik will be rebooted first (~45s offline). " if reboot else "")
                         + "Expect recovery in 30-60s. Watchdog log holds every step."),
            })
        except Exception as e:
            return json.dumps({"error": f"fix_network_now: {e}"})

    def _tool_agent_audit(self, args):
        import nd_agent_audit as AA, nd_agent as NA, nd_endpoint as EP
        folder = EP.default_dirs(self.app._settings().get("endpoint_dir") or "")
        res = AA.audit(folder, current_version=getattr(NA, "AGENT_VERSION", ""))
        # Trim to top non-OK for chat payload size
        rows = [r for r in res["rows"] if r["verdict"] != "ok"]
        return json.dumps({"summary": res["summary"],
                           "non_ok": rows[:50],
                           "note": "Call agent_audit_fix to queue update-now on all non-OK PCs."})

    def _tool_agent_audit_fix(self, args):
        import nd_agent_audit as AA, nd_agent as NA, nd_endpoint as EP
        folder = EP.default_dirs(self.app._settings().get("endpoint_dir") or "")
        res = AA.audit(folder, current_version=getattr(NA, "AGENT_VERSION", ""))
        pushed = AA.apply_fixes(self.app, res)
        return json.dumps({"summary": res["summary"],
                           "queued_update_now": len(pushed["update_now"]),
                           "queued_setup_enabler": len(pushed["enabler"]),
                           "skipped_ok": len(pushed["skipped"]),
                           "note": "Agents pick up update-now on their next ~45s poll; Setup enabler installs the current agent at next PC login."})

    def _tool_switch_check(self, args):
        import nd_gateway_guard as GG
        s = self.app._settings() if hasattr(self.app, "_settings") else {}
        watched = s.get("watched_switches") or []
        if not watched:
            return json.dumps({"ok": True, "watched": [], "note":
                "No switches are being watched. Rakesh should add his TP-Link under Setup > "
                "Watch my TP-Link switches, with the IP it's at + its MAC. Then this tool can "
                "verify it is still there."})
        rt, err = self._router_connect()
        if err:
            return json.dumps({"error": f"router login failed: {err}"})
        try:
            gw = ""
            try: gw = (self.app.gw or "192.168.0.1")
            except Exception: gw = "192.168.0.1"
            findings = GG.check_watched_switches(rt, watched, gw)
        finally:
            try: rt.close()
            except Exception: pass
        return json.dumps({"watched": findings, "gateway_ip": gw})

    def _nc_call(self, fn_name, **kw):
        """Common wrapper: open RouterOS session, call nd_netcontrol.<fn>, close, return JSON."""
        import nd_netcontrol as NC
        rt, err = self._router_connect()
        if err:
            return json.dumps({"ok": False, "error": f"router login failed: {err}"})
        try:
            fn = getattr(NC, fn_name)
            res = fn(rt, **kw)
        finally:
            try: rt.close()
            except Exception: pass
        return json.dumps(res)

    def _tool_set_bandwidth_limit(self, args):
        return self._nc_call("set_bandwidth_limit",
                              ip=str(args.get("ip", "")).strip(),
                              mbps=args.get("mbps"),
                              label=str(args.get("label", "")).strip())

    def _tool_clear_bandwidth_limit(self, args):
        return self._nc_call("clear_bandwidth_limit", ip=str(args.get("ip", "")).strip())

    def _tool_list_bandwidth_limits(self, args):
        return self._nc_call("list_bandwidth_limits")

    def _tool_locate_switch_port(self, args):
        return self._nc_call("locate_device", mac=str(args.get("mac", "")).strip())

    def _tool_block_switch_port(self, args):
        return self._nc_call("block_bridge_port", port_id=str(args.get("port_id", "")).strip())

    def _tool_unblock_switch_port(self, args):
        return self._nc_call("unblock_bridge_port", port_id=str(args.get("port_id", "")).strip())

    def _tool_network_topology(self, args):
        return self._nc_call("topology")

    def _tool_block_site(self, args):
        return self._nc_call("block_site",
                              domain=str(args.get("domain", "")).strip(),
                              scope=str(args.get("scope", "all")).strip() or "all")
    def _tool_unblock_site(self, args):
        return self._nc_call("unblock_site",
                              domain=str(args.get("domain", "")).strip(),
                              scope=str(args.get("scope", "all")).strip() or "all")
    def _tool_list_site_blocks(self, args):
        return self._nc_call("list_site_blocks")
    def _tool_block_device(self, args):
        return self._nc_call("block_device", mac=str(args.get("mac", "")).strip())
    def _tool_unblock_device(self, args):
        return self._nc_call("unblock_device", mac=str(args.get("mac", "")).strip())
    def _tool_list_device_blocks(self, args):
        return self._nc_call("list_device_blocks")

    def _tool_router_wipe_all_reservations(self, args):
        import nd_router_reset as RR
        rt, err = self._router_connect()
        if err:
            return json.dumps({"error": f"router login failed: {err}"})
        try:
            res = RR.wipe_all_reservations(rt)
        finally:
            try: rt.close()
            except Exception: pass
        return json.dumps(res)

    def _tool_gateway_check(self, args):
        import nd_gateway_guard as GG
        gw = ""
        try: gw = (self.app.gw or "192.168.0.1")
        except Exception: gw = "192.168.0.1"
        rt, err = self._router_connect()
        router_m = ""
        if not err:
            try:
                router_m = GG.router_mac(rt, gw)
            finally:
                try: rt.close()
                except Exception: pass
        seen_m = GG.admin_pc_arp_for(gw)
        pinned = False
        if router_m and seen_m and seen_m.lower() != router_m.lower():
            pinned = GG.pin_admin_arp(gw, router_m)
        return json.dumps({
            "gateway_ip": gw,
            "router_mac_from_routeros": router_m,
            "router_mac_in_admin_arp": seen_m,
            "conflict": bool(router_m and seen_m and seen_m.lower() != router_m.lower()),
            "imposter_vendor_hint": (GG._vendor_from_oui(seen_m) if seen_m and router_m and seen_m.lower() != router_m.lower() else ""),
            "admin_static_arp_pinned": pinned,
            "router_login_error": err or "",
            "note": ("If conflict=true, a second device on the LAN is answering the router's "
                     "IP. On Rakesh's network this is almost always the TP-Link ES216G reverting "
                     "to its default 192.168.0.1 after a config wipe. The admin PC has been "
                     "pinned to the real router MAC so this app keeps working; every other PC "
                     "needs either a reboot or 'ipconfig /release && /renew && /flushdns' (or "
                     "the equivalent agent command). Fix the switch itself in its own web UI."),
        })

    def _tool_router_changes_preview(self, args):
        import nd_router_reset as RR
        rt, err = self._router_connect()
        if err:
            return json.dumps({"error": f"router login failed: {err}"})
        try:
            data = RR.preview(rt)
        finally:
            try: rt.close()
            except Exception: pass
        # Strip ROS internal ids from the chat response - they're long and useless to Claude.
        def slim(rows, keys):
            return [{k: r.get(k, "") for k in keys} for r in rows]
        return json.dumps({
            "totals": data["totals"],
            "nd_leases":    slim([l for l in data["leases"] if l["kind"] == "nd"],
                                  ["ip", "mac", "comment"]),
            "nd_filter":    slim(data["filter"], ["chain", "action", "comment"]),
            "nd_mangle":    slim(data["mangle"], ["chain", "action", "comment"]),
            "nd_addr_list": slim(data["addr_list"], ["list", "address", "comment"]),
            "nd_queues":    slim(data["queues"], ["name", "target", "comment"]),
            "nd_arp":       slim(data["arp"], ["ip", "mac", "comment"]),
            "nd_dhcp_dns":  slim(data["dhcp_dns"], ["addr", "dns_server"]),
            "issues": {
                "duplicate_leases_by_mac": [
                    {"mac": g["mac"], "ips": [l["ip"] for l in g["leases"]],
                     "comments": [l.get("comment", "") for l in g["leases"]]}
                    for g in data["issues"]["duplicate_leases_by_mac"]],
                "duplicate_leases_by_ip": [
                    {"ip": g["ip"], "macs": [l["mac"] for l in g["leases"]],
                     "comments": [l.get("comment", "") for l in g["leases"]]}
                    for g in data["issues"]["duplicate_leases_by_ip"]],
                "managed_switches_in_dhcp": slim(data["issues"]["managed_switches_in_dhcp"],
                                                  ["ip", "mac", "comment"]),
            },
            "errors": data.get("errors") or [],
        })

    # ---- 9.181 Family profiles ------------------------------------------
    def _fam_dir(self):
        import nd_core as C
        return C.DATA_DIR

    def _tool_family_create(self, args):
        import nd_family as F
        return json.dumps(F.create(self._fam_dir(), str(args.get("name", "")),
                                     int(args.get("age", 0) or 0)))

    def _tool_family_delete(self, args):
        import nd_family as F
        ok = F.delete(self._fam_dir(), str(args.get("id", "")))
        return json.dumps({"ok": ok})

    def _tool_family_link(self, args):
        import nd_family as F
        return json.dumps(F.link_device(self._fam_dir(), str(args.get("id", "")),
                                          str(args.get("kind", "")), str(args.get("value", ""))))

    def _tool_family_schedule(self, args):
        import nd_family as F
        ok = F.set_schedule(self._fam_dir(), str(args.get("id", "")),
                              daily_cap_mins=args.get("daily_cap_mins"),
                              blocked_hours=args.get("blocked_hours"),
                              weekend_hours=args.get("weekend_hours"))
        return json.dumps({"ok": ok})

    def _tool_family_blocks(self, args):
        import nd_family as F
        ok = F.set_blocks(self._fam_dir(), str(args.get("id", "")),
                           sites=args.get("sites"), apps=args.get("apps"))
        return json.dumps({"ok": ok})

    def _tool_family_list(self, args):
        import nd_family as F
        profiles = F.list_profiles(self._fam_dir())
        out = []
        for p in profiles:
            block, reason = F.should_block_now(p)
            out.append({**p, "should_block_now": block, "block_reason": reason})
        return json.dumps({"count": len(out), "profiles": out})

    def _tool_family_unlock(self, args):
        import nd_family as F
        return json.dumps(F.grant_unlock(self._fam_dir(), str(args.get("id", "")),
                                           minutes=int(args.get("minutes", 30) or 30),
                                           site=str(args.get("site", "*") or "*")))

    # ---- 9.182 Bundle A ----
    def _tool_family_preset(self, args):
        import nd_family as F
        return json.dumps(F.apply_age_preset(self._fam_dir(), str(args.get("id", "")),
                                               str(args.get("preset", ""))))

    def _tool_family_block_cat(self, args):
        import nd_family as F
        return json.dumps(F.block_category(self._fam_dir(), str(args.get("id", "")),
                                             str(args.get("category", ""))))

    def _tool_family_unblock_cat(self, args):
        import nd_family as F
        ok = F.unblock_category(self._fam_dir(), str(args.get("id", "")),
                                 str(args.get("category", "")))
        return json.dumps({"ok": ok})

    def _tool_family_cats(self, args):
        import nd_family_filter as FF
        return json.dumps({
            "categories": {c: FF.category_domains(c)[:5] + ["..."] for c in FF.list_categories()},
            "presets": {p: FF.preset_categories(p) for p in FF.list_presets()},
        })

    def _tool_family_req_unlock(self, args):
        import nd_family as F
        return json.dumps(F.request_unlock(self._fam_dir(), str(args.get("id", "")),
                                             reason=str(args.get("reason", "")),
                                             minutes=int(args.get("minutes", 30) or 30),
                                             site=str(args.get("site", "*") or "*")))

    def _tool_family_approve(self, args):
        import nd_family as F
        return json.dumps(F.approve_unlock_request(self._fam_dir(),
                                                     str(args.get("id", "")),
                                                     str(args.get("request_id", ""))))

    def _tool_family_deny(self, args):
        import nd_family as F
        ok = F.deny_unlock_request(self._fam_dir(), str(args.get("id", "")),
                                    str(args.get("request_id", "")))
        return json.dumps({"ok": ok})

    def _tool_family_live(self, args):
        import nd_family as F
        store = F.load(self._fam_dir())
        p = store["profiles"].get(str(args.get("id", "")))
        if not p: return json.dumps({"error": "profile not found"})
        return json.dumps(F.live_view(p))

    def _tool_family_installed(self, args):
        import nd_family as F
        return json.dumps(F.update_installed_apps(self._fam_dir(),
                                                    str(args.get("id", "")),
                                                    list(args.get("apps") or [])))

    def _tool_family_social(self, args):
        import nd_family as F, nd_family_filter as FF
        snippet = str(args.get("snippet", ""))
        # If the phone-agent didn't pre-match, do it here too so we never miss one.
        kws = list(args.get("keywords") or []) or FF.match_keywords(snippet)
        ok = F.record_social_alert(self._fam_dir(), str(args.get("id", "")),
                                     str(args.get("app", "")), snippet, kws)
        return json.dumps({"ok": ok, "keywords_matched": kws})

    def _with_router(self, work):
        """9.178 (Rakesh, 30 Dec 16:45 "app is not even working properly its stop responding
        after every click"). Wrapper that gets a connected router, runs work(router), ALWAYS
        closes the socket. The 9.175-9.177 code opened sockets and never closed them - every
        tool call leaked a handle, piling up over time."""
        r = self._router_or_err()
        if isinstance(r, str):
            return {"error": r}
        try:
            return work(r)
        except Exception as e:
            return {"error": str(e)}
        finally:
            try: r.close()
            except Exception: pass

    def _tool_dhcp_loop_detect(self, args):
        """9.175: detect DHCP DORA loops from the MikroTik log."""
        import nd_loopguard as LG
        n = int(args.get("n", 400) or 400)
        def _w(r):
            log = LG.read_router_log(r, n=n)
            rows = LG.parse_dhcp_log(log)
            loops = [x for x in rows if x["is_loop"]]
            return {"scanned_lines": len(log), "loops": loops, "all_devices": rows[:30],
                     "note": "Pass each loop's mac to dhcp_loop_fix to unstick it."
                             if loops else "No DHCP loops in the sampled window."}
        return json.dumps(self._with_router(_w))

    def _tool_dhcp_loop_fix(self, args):
        """9.175: remove stuck leases + ARP for a looping MAC."""
        import nd_loopguard as LG
        mac = str(args.get("mac", "")).strip()
        ip = str(args.get("ip", "")).strip()
        if not mac: return json.dumps({"error": "mac required"})
        return json.dumps(self._with_router(lambda r: LG.fix_dhcp_loop(r, mac, ip)))

    def _tool_block_loop(self, args):
        """9.177: block a loop-maker on the firewall."""
        import nd_loopguard as LG
        mac = str(args.get("mac", "")).strip()
        if not mac: return json.dumps({"error": "mac required"})
        return json.dumps(self._with_router(lambda r: LG.block_loop_device(r, mac)))

    def _tool_unblock_loop(self, args):
        """9.177: remove the loop-block."""
        import nd_loopguard as LG
        mac = str(args.get("mac", "")).strip()
        if not mac: return json.dumps({"error": "mac required"})
        return json.dumps(self._with_router(lambda r: LG.unblock_loop_device(r, mac)))

    def _tool_list_loop_blocks(self, args):
        """9.177: list every current loop-block."""
        import nd_loopguard as LG
        return json.dumps(self._with_router(lambda r: {"blocks": LG.list_loop_blocks(r)}))

    def _tool_reset_ip_mac_arp(self, args):
        """9.175: flush dynamic DHCP + dynamic ARP so the router rebuilds clean state."""
        import nd_loopguard as LG
        include_static = bool(args.get("include_static", False))
        def _w(r):
            dhcp = LG.reset_all_dhcp_leases(r, keep_static=(not include_static))
            arp  = LG.reset_all_arp(r,         keep_static=(not include_static))
            return {"dhcp": dhcp, "arp": arp,
                     "note": "Dynamic state flushed - every device will re-DHCP within ~30 s."
                             + (" Static reservations also removed." if include_static else "")}
        return json.dumps(self._with_router(_w))

    def _router_or_err(self):
        """Get a CONNECTED RouterOS session, or return an error string explaining why not.

        9.178 (Rakesh, 30 Dec 16:45 "app is not even working properly its stop responding after
        every click"). BUG FIX: the 9.175-9.177 code created a RouterOS object but never called
        connect() / didn't use the pooled 'with' context, so every router call silently failed
        with 'not connected' and the loop detect/fix/block all did nothing while the UI tried
        to show their results. Now we explicitly connect() so .cmd() actually talks to the router.
        Callers who get a live session here MUST .close() it after use."""
        try:
            import nd_routeros as RO
            cfg = (self.app._settings() or {}).get("router_api") or {}
            host = cfg.get("host")
            if not host: return "No MikroTik router configured (Setup -> Router API)."
            port = int(cfg.get("port") or 0) or None
            rt = RO.RouterOS(host, cfg.get("user", ""), cfg.get("pass", ""),
                              port=port, use_ssl=bool(cfg.get("use_ssl")))
            rt.connect()
            return rt
        except Exception as e:
            return f"Router connection failed: {e}"

    def _tool_pc_diagnose(self, args):
        """9.173: run nd-pc-diagnose.ps1 next to NetworkDoctor.exe and return the report."""
        import os as _os, subprocess as _sp, sys as _sys
        if _os.name != "nt":
            return json.dumps({"error": "pc_diagnose runs only on Windows"})
        # Look next to NetworkDoctor.exe / Autostart folder for the PS1
        candidates = []
        try:
            exe_dir = _os.path.dirname(_os.path.abspath(_sys.executable))
            candidates.append(_os.path.join(exe_dir, "nd-pc-diagnose.ps1"))
        except Exception: pass
        candidates.append(_os.path.join(_os.environ.get("ProgramData", r"C:\ProgramData"),
                                         "NetworkDoctor", "agent", "nd-pc-diagnose.ps1"))
        script = next((p for p in candidates if _os.path.exists(p)), None)
        if not script:
            return json.dumps({"error": "nd-pc-diagnose.ps1 not found - update the app so the agent pulls it",
                                "looked_at": candidates})
        try:
            r = _sp.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                         capture_output=True, text=True, timeout=60, creationflags=0x08000000)
            # Strip ANSI colour codes the UI script uses
            import re as _re
            txt = _re.sub(r"\x1b\[[0-9;]*m", "", (r.stdout or "") + (r.stderr or ""))
            return json.dumps({"ok": True, "report": txt[:12000],
                                "note": "Report covers AV, Defender, reports folder, system pressure, "
                                        "Windows Search, remote tools, ND process health."})
        except Exception as e:
            return json.dumps({"error": str(e)})

    def _tool_kb_suggest(self, args):
        """9.169: look up a learned fix."""
        try:
            import nd_knowledge as K, nd_core as C
            s = K.suggest(C.DATA_DIR, str(args.get("title", "")))
            return json.dumps({"suggestion": s} if s else {"suggestion": None,
                               "note": "nothing learned for this problem yet"})
        except Exception as e:
            return json.dumps({"error": str(e)})

    def _tool_kb_learn(self, args):
        """9.169: record a working / failed fix."""
        try:
            import nd_knowledge as K, nd_core as C
            sig = K.learn(C.DATA_DIR, str(args.get("title", "")), str(args.get("fix", "")),
                           worked=bool(args.get("worked", True)))
            return json.dumps({"ok": bool(sig), "signature": sig,
                                "note": "learned - will be suggested next time this problem shows up"
                                        if sig else "need both a title and a fix"})
        except Exception as e:
            return json.dumps({"error": str(e)})

    def _tool_kb_list(self, args):
        """9.169: dump every learned entry."""
        try:
            import nd_knowledge as K, nd_core as C
            mc = float(args.get("min_confidence", 0) or 0)
            rows = K.all_entries(C.DATA_DIR, min_confidence=mc)
            return json.dumps({"count": len(rows), "entries": rows[:200]})
        except Exception as e:
            return json.dumps({"error": str(e)})

    def _tool_nd_health_full(self, args):
        """9.168: run the full diagnose and return it structured."""
        try:
            import nd_diag as _D
            findings = _D.full_diagnose(self.app) if hasattr(_D, "full_diagnose") else _D.analyze(self.app)
            return json.dumps({"findings": findings or [], "count": len(findings or []),
                                "note": "View the live version in AI → Self-diagnose (live)."})
        except Exception as e:
            return json.dumps({"error": str(e)})

    def _tool_admin_app_restart(self, args):
        """9.162: kill + relaunch NetworkDoctor.exe via the Autostart scheduled task."""
        import subprocess, os as _os, sys as _sys, threading as _th
        if _os.name != "nt":
            return json.dumps({"error": "admin_app_restart runs only on Windows"})
        def do():
            try:
                # Relaunch via the Autostart task first (runs as current user); 5 s later kill us.
                subprocess.Popen(["schtasks", "/Run", "/TN", "NetworkDoctor Autostart"],
                                 creationflags=0x08000000)
            except Exception:
                try:
                    exe = _sys.executable
                    subprocess.Popen([exe], creationflags=0x08000000)
                except Exception: pass
            import time as _t; _t.sleep(5)
            try: self.app.destroy()
            except Exception: pass
            try: _os._exit(0)
            except Exception: pass
        _th.Thread(target=do, daemon=True).start()
        return json.dumps({"ok": True, "note": "Restart queued. Chat drops for ~10-15s then returns."})

    def _tool_ui_watchdog_log(self, args):
        """9.162: return the most recent UI-freeze stack dumps so we can trace what was holding
        the GIL during the hang. 9.187: also lists the stall-<timestamp>.txt files the watchdog
        auto-saved to %APPDATA%\\NetworkDoctor\\stalls\\, so Rakesh can send us the file even
        after the app has been restarted (in-memory list is lost on exit; the file is not)."""
        n = int(args.get("n") or 5)
        n = max(1, min(20, n))
        rows = getattr(self.app, "watchdog_log", []) or []
        stalls = [r for r in rows if r.get("pc") == "UIWatch" and r.get("result") == "stall"][:n]
        # list the saved files too (last 10, newest first)
        import os as _os, glob as _gl
        try:
            import nd_core as _C
            sd = _os.path.join(_C.DATA_DIR, "stalls")
            files = sorted(_gl.glob(_os.path.join(sd, "stall-*.txt")),
                            key=_os.path.getmtime, reverse=True)[:10]
            saved = [{"path": f, "size": _os.path.getsize(f),
                       "mtime": int(_os.path.getmtime(f))} for f in files]
        except Exception:
            saved = []
        return json.dumps({"stalls": stalls, "saved_files": saved,
                            "stalls_dir": sd if saved else None,
                            "note": "empty stalls + empty saved_files = no UI freeze since app started"})

    def _tool_reset_category(self, args):
        import nd_router_reset as RR
        rt, err = self._router_connect()
        if err:
            return json.dumps({"ok": False, "error": f"router login failed: {err}"})
        try:
            res = RR.reset_category(rt, str(args.get("category", "")).strip())
        finally:
            try: rt.close()
            except Exception: pass
        return json.dumps(res)

    def _tool_router_reset_nd_changes(self, args):
        import nd_router_reset as RR
        rt, err = self._router_connect()
        if err:
            return json.dumps({"error": f"router login failed: {err}"})
        try:
            res = RR.apply(rt)
        finally:
            try: rt.close()
            except Exception: pass
        try: self.app._dns_pointed = False
        except Exception: pass
        return json.dumps(res)

    def _tool_revive_stale_pc(self, args):
        """9.140: make a stale PC report again, now. Different paths for own PC vs remote."""
        import socket as _sk
        pc = str(args.get("pc", "") or "").strip()
        own = _sk.gethostname().upper()
        is_self = (not pc) or pc.lower() == "self" or pc.upper() == own
        if is_self:
            try:
                # don't block the UI; _heal_own_agent_once now loops forever + verifies after /Run
                import threading
                threading.Thread(target=self.app._heal_own_agent_once, daemon=True).start() \
                    if not hasattr(self.app, "_heal_thread_started") else None
                # ALSO kick off an immediate revive cycle synchronously via a one-shot method if present
                run_fn = getattr(self.app, "_livepcs_update_all", None)
                if run_fn:
                    self.app.after(0, run_fn)
                return json.dumps({
                    "ok": True, "pc": own, "action": "self-heal kicked",
                    "note": ("The admin self-heal thread is on it: schtasks /Run the agent task + "
                             "verify a fresh report lands in 90s + re-create the task if not. "
                             "Watch Diagnose > Watchdog log for the audit line. If the admin GUI "
                             "isn't running elevated, right-click NetworkDoctor.exe > Run as "
                             "administrator once - schtasks /Run needs that."),
                })
            except Exception as e:
                return json.dumps({"error": f"self-revive: {e}"})
        # Remote PC: queue update-now + push the Setup enabler to its Startup folder when SMB write
        # is allowed. The second path is what reaches a PC whose current agent is already broken.
        actions = []
        try:
            self.app.queue_agent_want(pc, "update-now")
            actions.append("LAN agent-want 'update-now' queued (PC picks it up in ~45 s)")
        except Exception as e:
            actions.append(f"queue_agent_want failed: {e}")
        try:
            dp = getattr(self.app, "_push_enabler_one", None) or getattr(self.app, "push_enabler_to_startup", None)
            if dp:
                res = dp(pc)
                actions.append(f"Setup enabler push: {res}")
            else:
                actions.append("Setup-enabler push handler not found in this build")
        except Exception as e:
            actions.append(f"Setup enabler push failed: {e}")
        return json.dumps({"ok": True, "pc": pc, "actions": actions,
                           "note": "Give it ~2 min; if still stale, check that the PC is actually powered on and on the office network."})

    def _tool_fix_everything_now(self, args):
        """Call the admin app's own Fix-everything action on the UI thread."""
        try:
            # Prefer the explicit handler if present, else fall back to the common names.
            fn = getattr(self.app, "_livepcs_fix_everything", None) \
                or getattr(self.app, "fix_everything", None) \
                or getattr(self.app, "_fix_everything", None)
            if not fn:
                return json.dumps({"error": "fix-everything handler not found in this build"})
            self.app.after(0, fn)
            return json.dumps({"ok": True, "started": True,
                               "note": "the admin UI's Fix-everything flow is now running; watch the Computers tab for per-PC progress."})
        except Exception as e:
            return json.dumps({"error": f"fix_everything_now: {e}"})

    def _tool_fleet_summary(self, args):
        try:
            data = json.loads(self._http_json(CLOUD_BASE + "/api/state", headers=self._cloud_headers()))
            phones = data.get("phones", []) or []
            import time as _t
            now_ms = int(_t.time() * 1000)
            online = low_bat = missing_perms = 0
            for p in phones:
                ls = p.get("last_seen", "")
                try:
                    import datetime as _d
                    dt = _d.datetime.fromisoformat(ls.replace("Z", "+00:00"))
                    if (now_ms - int(dt.timestamp() * 1000)) < 10 * 60 * 1000:
                        online += 1
                except Exception:
                    pass
                b = p.get("battery", -1)
                if isinstance(b, (int, float)) and 0 < b < 20:
                    low_bat += 1
                perms = p.get("perms") or {}
                if any(v is False for v in perms.values()):
                    missing_perms += 1
            return json.dumps({
                "total_phones": len(phones),
                "online_last_10min": online,
                "low_battery_under_20pct": low_bat,
                "phones_with_missing_perms": missing_perms,
            })
        except Exception as e:
            return json.dumps({"error": str(e)})

    def _tool_open_tab(self, args):
        tab = str(args.get("tab", "")).strip().lower()
        if not tab:
            return '{"error":"tab required"}'
        try:
            self.app.after(0, lambda: self.app.show_tab(tab))
            return json.dumps({"ok": True, "opened": tab})
        except Exception as e:
            return json.dumps({"error": str(e)})

    def _tool_app_diagnose(self, args):
        """Runs the self-diagnosis analyzer and returns findings as JSON. 9.158: prefers the
        24x7 background loop's cached findings (fresh within 15 min) to save a redundant pass;
        falls back to an on-demand analyze if the loop hasn't run yet or the cache is stale."""
        try:
            import nd_diag, json as _json, time as _t
            from datetime import datetime as _dt
            cached = getattr(self.app, "_diag_cached", None)
            cached_at = getattr(self.app, "_diag_cached_at", "")
            if cached is not None:
                return _json.dumps({"findings": cached, "cached_at": cached_at,
                                     "note": "from 24x7 background diagnose loop"})
            return _json.dumps({"findings": nd_diag.analyze(self.app),
                                 "note": "fresh on-demand analysis"})
        except Exception as e:
            return f'{{"error":"app_diagnose: {e}"}}'

    def _tool_app_health(self, args):
        try:
            import nd_diag
            return nd_diag.build_report(self.app)
        except Exception as e:
            return f"{{\"error\":\"app_health: {e}\"}}"

    def _tool_cloud_debug(self, args):
        dev = str(args.get("device_id", "")).strip()
        url = CLOUD_BASE + "/api/debug" + (f"?dev={dev}" if dev else "")
        try:
            return self._http_json(url, headers=self._cloud_headers())
        except Exception as e:
            return json.dumps({"error": f"debug fetch: {e}"})

    def _tool_recent_alerts(self, args):
        limit = int(args.get("limit", 20) or 20)
        limit = max(1, min(100, limit))
        try:
            items = self.app.alert_log.recent(limit) if hasattr(self.app, "alert_log") else []
            slim = [
                {"when": x.get("when"), "sev": x.get("sev"), "text": x.get("text"),
                 "pc": x.get("pc"), "status": x.get("status")}
                for x in items
            ]
            return json.dumps({"alerts": slim})
        except Exception as e:
            return json.dumps({"error": str(e)})

    # ------------------------------------------------------------------ dispatch
    def _run_tool(self, name, args):
        try:
            if name == "list_devices":    return self._tool_list_devices(args)
            if name == "device_details":  return self._tool_device_details(args)
            if name == "send_phone_cmd":  return self._tool_send_phone_cmd(args)
            if name == "list_pcs":        return self._tool_list_pcs(args)
            if name == "run_pc_care":     return self._tool_run_pc_care(args)
            if name == "fleet_summary":   return self._tool_fleet_summary(args)
            if name == "push_agent_update": return self._tool_push_agent_update(args)
            if name == "fix_everything_now": return self._tool_fix_everything_now(args)
            if name == "revive_stale_pc": return self._tool_revive_stale_pc(args)
            if name == "router_changes_preview": return self._tool_router_changes_preview(args)
            if name == "router_reset_nd_changes": return self._tool_router_reset_nd_changes(args)
            if name == "reset_category": return self._tool_reset_category(args)
            if name == "admin_app_restart": return self._tool_admin_app_restart(args)
            if name == "ui_watchdog_log": return self._tool_ui_watchdog_log(args)
            if name == "dpdp_dashboard": return self._tool_dpdp_dashboard(args)
            if name == "dpdp_open_breach": return self._tool_dpdp_open_breach(args)
            if name == "dpdp_mark_notified": return self._tool_dpdp_mark_notified(args)
            if name == "dpdp_retention_list": return self._tool_dpdp_retention(args)
            if name == "nd_health_full": return self._tool_nd_health_full(args)
            if name == "pc_diagnose": return self._tool_pc_diagnose(args)
            if name == "dhcp_loop_detect": return self._tool_dhcp_loop_detect(args)
            if name == "dhcp_loop_fix":    return self._tool_dhcp_loop_fix(args)
            if name == "reset_ip_mac_arp": return self._tool_reset_ip_mac_arp(args)
            if name == "block_loop_device":   return self._tool_block_loop(args)
            if name == "unblock_loop_device": return self._tool_unblock_loop(args)
            if name == "list_loop_blocks":    return self._tool_list_loop_blocks(args)
            if name == "family_create":       return self._tool_family_create(args)
            if name == "family_delete":       return self._tool_family_delete(args)
            if name == "family_link":         return self._tool_family_link(args)
            if name == "family_schedule":     return self._tool_family_schedule(args)
            if name == "family_blocks":       return self._tool_family_blocks(args)
            if name == "family_list":         return self._tool_family_list(args)
            if name == "family_unlock":       return self._tool_family_unlock(args)
            if name == "family_apply_age_preset": return self._tool_family_preset(args)
            if name == "family_block_category":   return self._tool_family_block_cat(args)
            if name == "family_unblock_category": return self._tool_family_unblock_cat(args)
            if name == "family_request_unlock":   return self._tool_family_req_unlock(args)
            if name == "family_approve_unlock":   return self._tool_family_approve(args)
            if name == "family_deny_unlock":      return self._tool_family_deny(args)
            if name == "family_live":             return self._tool_family_live(args)
            if name == "family_installed_apps":   return self._tool_family_installed(args)
            if name == "family_social_alert":     return self._tool_family_social(args)
            if name == "family_list_categories":  return self._tool_family_cats(args)
            if name == "kb_suggest": return self._tool_kb_suggest(args)
            if name == "kb_learn": return self._tool_kb_learn(args)
            if name == "kb_list": return self._tool_kb_list(args)
            if name == "gateway_check": return self._tool_gateway_check(args)
            if name == "router_wipe_all_reservations": return self._tool_router_wipe_all_reservations(args)
            if name == "set_bandwidth_limit": return self._tool_set_bandwidth_limit(args)
            if name == "clear_bandwidth_limit": return self._tool_clear_bandwidth_limit(args)
            if name == "list_bandwidth_limits": return self._tool_list_bandwidth_limits(args)
            if name == "locate_switch_port": return self._tool_locate_switch_port(args)
            if name == "block_switch_port": return self._tool_block_switch_port(args)
            if name == "unblock_switch_port": return self._tool_unblock_switch_port(args)
            if name == "network_topology": return self._tool_network_topology(args)
            if name == "block_site": return self._tool_block_site(args)
            if name == "unblock_site": return self._tool_unblock_site(args)
            if name == "list_site_blocks": return self._tool_list_site_blocks(args)
            if name == "block_device": return self._tool_block_device(args)
            if name == "unblock_device": return self._tool_unblock_device(args)
            if name == "list_device_blocks": return self._tool_list_device_blocks(args)
            if name == "fix_network_now": return self._tool_fix_network_now(args)
            if name == "switch_check": return self._tool_switch_check(args)
            if name == "agent_audit": return self._tool_agent_audit(args)
            if name == "agent_audit_fix": return self._tool_agent_audit_fix(args)
            if name == "open_tab":        return self._tool_open_tab(args)
            if name == "recent_alerts":   return self._tool_recent_alerts(args)
            if name == "cloud_debug":     return self._tool_cloud_debug(args)
            if name == "app_health":      return self._tool_app_health(args)
            if name == "app_diagnose":    return self._tool_app_diagnose(args)
            return json.dumps({"error": f"unknown tool: {name}"})
        except Exception as e:
            return json.dumps({"error": f"tool {name} threw: {e}"})

    # ------------------------------------------------------------------ conversation loop
    def _run(self):
        try:
            for _round in range(5):
                payload = {
                    "model": MODEL,
                    "max_tokens": 1024,
                    "system": SYSTEM_PROMPT,
                    "tools": TOOLS,
                    "messages": self.msgs_api,
                }
                try:
                    resp_text = self._http_json(
                        ANTHROPIC_URL, method="POST",
                        headers={
                            "x-api-key": self.api_key,
                            "anthropic-version": "2023-06-01",
                            "content-type": "application/json",
                        },
                        body=json.dumps(payload), timeout=60,
                    )
                except urllib.error.HTTPError as e:
                    body = ""
                    try: body = e.read().decode("utf-8", errors="replace")
                    except Exception: pass
                    self.app.after(0, lambda m=f"API error {e.code}: {body[:400]}\n": self._append("err", m))
                    return
                except Exception as e:
                    self.app.after(0, lambda m=f"Network error: {e}\n": self._append("err", m))
                    return
                resp = json.loads(resp_text)
                content = resp.get("content", []) or []
                self.msgs_api.append({"role": "assistant", "content": content})
                # Dispatch: collect text + tool calls
                tool_calls = []
                text_parts = []
                for b in content:
                    if isinstance(b, dict):
                        if b.get("type") == "text":
                            text_parts.append(b.get("text", ""))
                        if b.get("type") == "tool_use":
                            tool_calls.append(b)
                if text_parts:
                    out = "Claude:  " + "\n".join(text_parts) + "\n"
                    self.app.after(0, lambda m=out: self._append("asst", m))
                if not tool_calls:
                    break
                # Run each tool and feed results back
                tool_results = []
                for tc in tool_calls:
                    name = tc.get("name", "")
                    args = tc.get("input", {}) or {}
                    short = json.dumps(args) if args else ""
                    self.app.after(0, lambda m=f"  tool: {name}({short})\n": self._append("tool", m))
                    out = self._run_tool(name, args)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": tc.get("id"),
                        "content": out,
                    })
                self.msgs_api.append({"role": "user", "content": tool_results})
        finally:
            self._sending = False
            self.app.after(0, lambda: self.b_send.configure(state="normal"))
