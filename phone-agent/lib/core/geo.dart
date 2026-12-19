/// Where a phone is, and whether that is worth reporting. Pure maths - no plugins, no I/O, so every rule
/// here is unit-tested on CI instead of being discovered on a staff member's phone.
///
/// Rakesh (16 Dec) chose location as the phone agent's PRIMARY job: for his field and remote users he wants
///   1. on-site vs elsewhere, against the office and each branch / client site;
///   2. the whole day's trail per user;
///   3. the current location on demand;
///   4. an alert when a field user is away from every expected site during work hours.
/// Everything below serves those four, and nothing reports more often than it must - a phone that is sitting
/// still must not drain its battery sending the same point over and over.
library;

import 'dart:math' as math;

/// A place that counts as "on site": the office, a branch, a client.
class Site {
  const Site(this.name, this.lat, this.lon, {this.radiusM = 150});
  final String name;
  final double lat;
  final double lon;
  final double radiusM;

  Map<String, dynamic> toJson() => {'name': name, 'lat': lat, 'lon': lon, 'radius_m': radiusM};

  static Site fromJson(Map<String, dynamic> j) => Site(
        (j['name'] ?? '').toString(),
        (j['lat'] as num?)?.toDouble() ?? 0,
        (j['lon'] as num?)?.toDouble() ?? 0,
        radiusM: (j['radius_m'] as num?)?.toDouble() ?? 150,
      );
}

const double _earthRadiusM = 6371008.8;

/// Great-circle distance in metres between two fixes.
double metresBetween(double lat1, double lon1, double lat2, double lon2) {
  final p1 = lat1 * math.pi / 180, p2 = lat2 * math.pi / 180;
  final dp = (lat2 - lat1) * math.pi / 180, dl = (lon2 - lon1) * math.pi / 180;
  final a = math.sin(dp / 2) * math.sin(dp / 2) +
      math.cos(p1) * math.cos(p2) * math.sin(dl / 2) * math.sin(dl / 2);
  return 2 * _earthRadiusM * math.atan2(math.sqrt(a), math.sqrt(1 - a));
}

/// The site this fix is inside, or null for "elsewhere". The CLOSEST site wins when two overlap, so a client
/// office across the road from a branch is never reported as the wrong one.
Site? siteFor(List<Site> sites, double lat, double lon) {
  Site? best;
  double bestD = double.infinity;
  for (final s in sites) {
    final d = metresBetween(lat, lon, s.lat, s.lon);
    if (d <= s.radiusM && d < bestD) {
      best = s;
      bestD = d;
    }
  }
  return best;
}

/// One fix as the agent records it.
class Fix {
  const Fix(this.at, this.lat, this.lon, {this.accuracyM = 0, this.battery = -1, this.site = ''});
  final DateTime at;
  final double lat;
  final double lon;
  final double accuracyM;
  final int battery;
  final String site;
}

/// Is this fix worth sending?
///
/// Reports go out ON MOVEMENT, which is what keeps the battery cost honest: a phone on a desk sends one point
/// every [stillEvery], a phone in a car sends when it has actually gone somewhere. A fix whose accuracy is
/// worse than the distance it claims to have moved is noise (a GPS wobble indoors) and is never sent - that
/// false "he left the office" is exactly the alert that would make the whole feature untrusted.
bool worthSending(
  Fix? last,
  Fix now, {
  double minMetres = 150,
  Duration minGap = const Duration(minutes: 2),
  Duration stillEvery = const Duration(minutes: 30),
  double maxAccuracyM = 200,
}) {
  if (now.accuracyM > maxAccuracyM) return false;
  if (last == null) return true;
  final gap = now.at.difference(last.at);
  if (gap.isNegative || gap < minGap) return false;
  if (gap >= stillEvery) return true;
  if (last.site != now.site) return true; // arrived at or left a site: always worth knowing
  final moved = metresBetween(last.lat, last.lon, now.lat, now.lon);
  if (moved < minMetres) return false;
  return moved > now.accuracyM; // a move smaller than the error bar is not a move
}

/// Working hours a field user is expected to be at one of the sites. Saturday is a working day here;
/// Sunday is not (Rakesh's office works six days).
class WorkHours {
  const WorkHours({this.startHour = 9, this.endHour = 18, this.offDays = const {DateTime.sunday}});
  final int startHour;
  final int endHour;
  final Set<int> offDays;

  bool covers(DateTime t) =>
      !offDays.contains(t.weekday) && t.hour >= startHour && t.hour < endHour;
}

/// True when this fix should raise "away from every expected site during working hours".
bool offSiteAlert(Fix fix, WorkHours hours) => fix.site.isEmpty && hours.covers(fix.at);

/// The day's trail, thinned for sending: consecutive points at the same place collapse into one, so a phone
/// that sat in the office all day sends a handful of rows rather than hundreds.
List<Fix> thinTrail(List<Fix> fixes, {double minMetres = 100}) {
  final out = <Fix>[];
  for (final f in fixes) {
    if (out.isEmpty) {
      out.add(f);
      continue;
    }
    final prev = out.last;
    if (prev.site != f.site || metresBetween(prev.lat, prev.lon, f.lat, f.lon) >= minMetres) {
      out.add(f);
    }
  }
  return out;
}
