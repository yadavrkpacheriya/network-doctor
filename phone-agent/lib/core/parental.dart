/// Parental / device controls: given a policy and how the phone has been used today, decide what to block
/// right now and why. Pure logic, fully tested - the native side only enforces the decision this file makes
/// (show a block screen over the app, keep safe DNS on). Rakesh (20 Dec) wants to control a child's screen
/// time and keep them away from adult content; this is the rule layer for both.
library;

import 'apps.dart';

/// Packages that are adult-only or clearly unsuitable for a child; auto-blocked when "safe content" is on.
/// The web/YouTube side is handled by safe DNS (see dns.dart) - this list is for installed apps.
const adultApps = {
  'com.tinder',
  'com.bumble.app',
  'com.okcupid.okcupid',
  'in.mohalla.video', // adult-heavy short video
  'com.ewa.adult',
  'com.cam4.android',
  'com.ppcls.hardx',
};

/// One child/phone's rules. Minutes are per day; the schedule is local wall-clock.
class Policy {
  const Policy({
    this.enabled = false,
    this.dailyLimitMin = 0, // 0 = no overall limit
    this.bedtimeStartHour = -1, // -1 = no bedtime
    this.bedtimeEndHour = -1,
    this.perAppLimitMin = const {}, // package -> minutes/day
    this.blocked = const {}, // packages always blocked
    this.allowDuringBedtime = const {}, // e.g. phone dialer, so a child can always call home
    this.safeContent = true, // block adult apps + force safe DNS
    this.screenshots = false, // periodic screen check (one-time on-phone approval)
    this.shotEveryMin = 15,
    this.lockUninstall = false, // block uninstall via Device Admin (one-time on-phone approval)
  });

  final bool enabled;
  final int dailyLimitMin;
  final int bedtimeStartHour;
  final int bedtimeEndHour;
  final Map<String, int> perAppLimitMin;
  final Set<String> blocked;
  final Set<String> allowDuringBedtime;
  final bool safeContent;
  final bool screenshots;
  final int shotEveryMin;
  final bool lockUninstall;

  Map<String, dynamic> toJson() => {
        'enabled': enabled,
        'daily_limit_min': dailyLimitMin,
        'bedtime_start': bedtimeStartHour,
        'bedtime_end': bedtimeEndHour,
        'per_app_limit_min': perAppLimitMin,
        'blocked': blocked.toList(),
        'allow_during_bedtime': allowDuringBedtime.toList(),
        'safe_content': safeContent,
        'screenshots': screenshots,
        'shot_every_min': shotEveryMin,
        'lock_uninstall': lockUninstall,
      };

  static Policy fromJson(Map<String, dynamic> j) => Policy(
        enabled: j['enabled'] == true,
        dailyLimitMin: (j['daily_limit_min'] as num?)?.toInt() ?? 0,
        bedtimeStartHour: (j['bedtime_start'] as num?)?.toInt() ?? -1,
        bedtimeEndHour: (j['bedtime_end'] as num?)?.toInt() ?? -1,
        perAppLimitMin: {
          for (final e in ((j['per_app_limit_min'] as Map?) ?? const {}).entries)
            e.key.toString(): (e.value as num).toInt()
        },
        blocked: {for (final x in ((j['blocked'] as List?) ?? const [])) x.toString()},
        allowDuringBedtime: {for (final x in ((j['allow_during_bedtime'] as List?) ?? const [])) x.toString()},
        safeContent: j['safe_content'] != false,
        screenshots: j['screenshots'] == true,
        shotEveryMin: (j['shot_every_min'] as num?)?.toInt() ?? 15,
        lockUninstall: j['lock_uninstall'] == true,
      );
}

/// True when [hour] falls in a bedtime window that may wrap past midnight (e.g. 21 -> 6).
bool inBedtime(int hour, int start, int end) {
  if (start < 0 || end < 0 || start == end) return false;
  if (start < end) return hour >= start && hour < end;
  return hour >= start || hour < end; // wraps midnight
}

/// Why an app is blocked, for the block screen shown to the child.
class BlockDecision {
  const BlockDecision(this.blocked, this.reason);
  final bool blocked;
  final String reason;
  static const allow = BlockDecision(false, '');
}

/// Should [package] be blocked right now?
///
/// [usedTodaySec] is per-package foreground seconds so far today; [totalTodaySec] is the whole phone's.
/// Order: an always-allowed app (dialer during bedtime) is never blocked; then hard blocklist; then adult
/// apps when safe-content is on; then bedtime; then the overall daily limit; then the per-app limit.
BlockDecision decide(
  Policy p,
  String package, {
  required int hour,
  int usedTodaySec = 0,
  int totalTodaySec = 0,
}) {
  if (!p.enabled) return BlockDecision.allow;
  final cat = identify(package).category;
  // never block the phone's own agent or the system UI - blocking those bricks the phone
  if (package == 'com.pacheriya.nd_agent' || cat == AppCategory.system) return BlockDecision.allow;
  if (p.allowDuringBedtime.contains(package)) {
    // still allowed, unless it is also hard-blocked
    if (p.blocked.contains(package)) return const BlockDecision(true, 'This app is blocked.');
    return BlockDecision.allow;
  }
  if (p.blocked.contains(package)) return const BlockDecision(true, 'This app is blocked.');
  if (p.safeContent && adultApps.contains(package)) {
    return const BlockDecision(true, 'Blocked for safety (adult content).');
  }
  if (inBedtime(hour, p.bedtimeStartHour, p.bedtimeEndHour)) {
    return const BlockDecision(true, 'It is bedtime - the phone is resting.');
  }
  if (p.dailyLimitMin > 0 && totalTodaySec >= p.dailyLimitMin * 60) {
    return BlockDecision(true, 'Today\'s screen time (${p.dailyLimitMin} min) is used up.');
  }
  final lim = p.perAppLimitMin[package];
  if (lim != null && lim > 0 && usedTodaySec >= lim * 60) {
    final name = identify(package).name;
    return BlockDecision(true, '$name limit for today ($lim min) is used up.');
  }
  return BlockDecision.allow;
}

/// Minutes left on the overall daily limit (null = no limit).
int? minutesLeft(Policy p, int totalTodaySec) {
  if (p.dailyLimitMin <= 0) return null;
  final left = p.dailyLimitMin - totalTodaySec ~/ 60;
  return left < 0 ? 0 : left;
}
