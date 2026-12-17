"""Self-healing engine (Rakesh, 17 Dec): Network Doctor fixes its own problems and common network problems by
itself, with no internet and no AI - just known problem -> known fix rules. The goal is that routine issues get
fixed automatically so Rakesh doesn't have to come back and ask for help.

How it works: a list of RULES. Each rule knows how to DETECT one problem (from signals the app hands it) and how to
FIX it (by calling back into the app). The engine runs on a timer. For each rule it:
  - checks if the problem is present,
  - if yes and the fix is safe to run unattended, runs the fix,
  - records the result, and backs off a rule that keeps failing so it never loops forever,
  - writes a plain-English line to the heal log so Rakesh can see what was fixed.

This module is pure logic and fully testable: the actual actions (restart the agent, flush DNS, re-apply a binding,
relaunch a feed, etc.) live in small callables the app passes in via the `actions` object, so no GUI or OS here.

Safety: a rule marked auto=False is only ever SUGGESTED, never run on its own (e.g. anything that could cut the
network). A rule that fails N times in a row is paused (backoff) and surfaced to Rakesh instead of retried blindly.
Every fix the engine runs is one it would have told Rakesh to run anyway.
"""
import time

# severity order for reporting
SEV = {"critical": 0, "warning": 1, "info": 2}


class Rule:
    """One self-healing rule.
      name     : short id
      title    : what the problem is, in plain words
      detect   : (signals) -> True if the problem is present now
      fix      : (actions) -> True if the fix ran (actions is the app's callback bundle)
      auto     : True = safe to run unattended; False = only suggest, never auto-run
      severity : critical / warning / info
      cooldown : seconds to wait after a successful fix before checking again
      max_fails: after this many failed fixes in a row, pause the rule and surface it
    """

    def __init__(self, name, title, detect, fix, auto=True, severity="warning",
                 cooldown=120, max_fails=3, explain=""):
        self.name = name
        self.title = title
        self.detect = detect
        self.fix = fix
        self.auto = auto
        self.severity = severity
        self.cooldown = cooldown
        self.max_fails = max_fails
        self.explain = explain


class HealEngine:
    def __init__(self, rules=None):
        self.rules = list(rules or [])
        # per-rule runtime state: last fix time, consecutive failures, paused flag
        self.state = {}        # name -> {"last_fix":0, "fails":0, "paused":False, "last_check":0}
        self.log = []          # recent heal events (newest last): {t, name, title, action, ok, severity}

    def _st(self, name):
        return self.state.setdefault(name, {"last_fix": 0, "fails": 0, "paused": False, "last_check": 0})

    def add(self, rule):
        self.rules.append(rule)

    def run_once(self, signals, actions, now=None, auto=True):
        """Run one pass over all rules.
          signals : a dict/obj the detect() functions read (app health, network health).
          actions : the app's callback bundle the fix() functions use.
          auto    : if False, NOTHING is fixed - problems are only detected and returned as suggestions
                    (used for a 'what would you fix?' dry run).
        Returns {"fixed":[...], "suggested":[...], "paused":[...]} - lists of plain dicts for the UI/log."""
        now = now or time.time()
        fixed, suggested, paused = [], [], []
        for r in self.rules:
            st = self._st(r.name)
            st["last_check"] = now
            try:
                present = bool(r.detect(signals))
            except Exception:  # noqa: BLE001
                present = False
            if not present:
                st["fails"] = 0          # problem cleared -> reset the failure counter
                st["paused"] = False
                continue
            if now - st["last_fix"] < r.cooldown:
                continue                 # fixed recently; give it time to take effect
            if st["paused"]:
                paused.append(self._row(r, "paused (keeps failing - needs you)"))
                continue
            if not (auto and r.auto):
                suggested.append(self._row(r, "suggest"))
                continue
            # run the fix
            ok = False
            try:
                ok = bool(r.fix(actions))
            except Exception:  # noqa: BLE001
                ok = False
            st["last_fix"] = now
            if ok:
                st["fails"] = 0
                row = self._row(r, "fixed", ok=True)
                fixed.append(row)
            else:
                st["fails"] += 1
                if st["fails"] >= r.max_fails:
                    st["paused"] = True
                row = self._row(r, "fix tried, did not clear", ok=False)
                suggested.append(row)
            self.log.append(row)
            del self.log[:-200]
        return {"fixed": fixed, "suggested": suggested, "paused": paused}

    def _row(self, r, action, ok=None):
        return {"t": time.time(), "name": r.name, "title": r.title, "action": action,
                "ok": ok, "severity": r.severity, "explain": r.explain}

    def recent(self, n=50):
        return self.log[-n:]

    def status(self):
        """One-line summary for the UI."""
        paused = [n for n, s in self.state.items() if s.get("paused")]
        healed = sum(1 for e in self.log if e.get("ok"))
        return {"rules": len(self.rules), "paused": paused, "healed_total": healed}


# =====================================================================================================
# The built-in rules. detect() reads `s` (signals); fix() calls `a` (actions). Both are simple objects the
# app fills in, so this file stays OS-free and testable. Signals and actions are documented in build_rules().
# =====================================================================================================
def build_rules():
    """The standard self-healing rule set: the app's own health, the network feeds, and the agent fleet.
    Each detect reads attributes off the signals object `s`; each fix calls a method on the actions object `a`.
    Kept conservative: anything that could cut the office network is auto=False (suggest only)."""
    R = []

    # ---- APP HEALTH ----
    R.append(Rule(
        "monitor_down", "Live monitor stopped (no router feeds)",
        detect=lambda s: s.share_on and not s.monitor_running,
        fix=lambda a: a.restart_monitor(),
        severity="warning", cooldown=180,
        explain="The live monitor wasn't running, so router log and bandwidth feeds stopped. Restarted it."))

    R.append(Rule(
        "share_down", "Phone link / PC reports server stopped",
        detect=lambda s: s.reports_enabled and not s.share_running,
        fix=lambda a: a.restart_share(),
        severity="warning", cooldown=180,
        explain="The reporting server (phone link + PC agents) was off while it should be on. Restarted it."))

    R.append(Rule(
        "feeds_stale", "Router feeds stopped arriving",
        detect=lambda s: s.share_on and s.monitor_running and s.router_configured
                         and s.feeds_age is not None and s.feeds_age > 1800,
        fix=lambda a: a.rearm_feeds(),
        severity="warning", cooldown=600,
        explain="No router log/flow data for over 30 minutes though monitoring is on - re-armed the feed listeners."))

    R.append(Rule(
        "data_dir_missing", "Data folder missing or unwritable",
        detect=lambda s: not s.data_dir_ok,
        fix=lambda a: a.ensure_data_dir(),
        severity="critical", cooldown=120,
        explain="The app's data folder couldn't be written - recreated it so settings and reports can be saved."))

    # ---- NETWORK HEALTH ----
    R.append(Rule(
        "dns_broken", "DNS not resolving on this PC",
        detect=lambda s: s.dns_broken,
        fix=lambda a: a.fix_dns(),
        severity="warning", cooldown=300,
        explain="Names weren't resolving (DNS) - flushed the DNS cache and reset the resolver."))

    R.append(Rule(
        "gateway_unreachable", "Router (gateway) not responding",
        detect=lambda s: s.gateway_set and s.gateway_down,
        fix=lambda a: a.renew_ip(),
        severity="critical", cooldown=300,
        explain="The router stopped answering - renewed this PC's DHCP lease to re-establish the link."))

    # an IP conflict is real but the fix (changing an IP) could disrupt a device, so SUGGEST, don't auto-run
    R.append(Rule(
        "ip_conflict", "Two devices sharing one IP",
        detect=lambda s: s.ip_conflicts > 0,
        fix=lambda a: a.resolve_ip_conflict(),
        auto=False, severity="warning", cooldown=300,
        explain="Two devices claim the same IP. Binding them to separate IPs fixes it - review before applying."))

    # ---- AGENT FLEET ----
    R.append(Rule(
        "stale_agents", "Some PCs stopped reporting (stale agent)",
        detect=lambda s: s.stale_agents > 0,
        fix=lambda a: a.rewake_stale_agents(),
        severity="warning", cooldown=600,
        explain="Some PCs' agents had stopped reporting - asked them to restart and self-update."))

    R.append(Rule(
        "agent_outdated", "PCs running an old agent",
        detect=lambda s: s.outdated_agents > 0,
        fix=lambda a: a.push_agent_update(),
        severity="info", cooldown=1800,
        explain="Some PCs were on an older agent - queued the newest agent for them to self-update."))

    return R
