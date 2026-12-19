/// The app list: turn an Android package name into a friendly name and a category, and flag the ones an
/// employer usually watches (chat, social, video, games, torrent). Pure data + logic, fully tested - the
/// native side only hands over package name + seconds + bytes, this file decides what each one IS.
///
/// Rakesh (19 Dec) asked to "add chat apps like WhatsApp, Instagram, Facebook or any other on the list". This
/// is that list. It records how long each app was used and how much data it moved - never what was typed or
/// said inside it.
library;

enum AppCategory { chat, social, video, shopping, game, browser, work, system, other }

String categoryLabel(AppCategory c) {
  switch (c) {
    case AppCategory.chat:
      return 'Chat';
    case AppCategory.social:
      return 'Social';
    case AppCategory.video:
      return 'Video';
    case AppCategory.shopping:
      return 'Shopping';
    case AppCategory.game:
      return 'Game';
    case AppCategory.browser:
      return 'Browser';
    case AppCategory.work:
      return 'Work';
    case AppCategory.system:
      return 'System';
    case AppCategory.other:
      return 'Other';
  }
}

/// The categories an employer typically wants flagged on a company phone.
const watchedCategories = {
  AppCategory.chat,
  AppCategory.social,
  AppCategory.video,
  AppCategory.game,
};

/// Known packages -> (friendly name, category). Covers the common ones on an Indian office phone; anything
/// not here is still listed, named from what the phone reports, and categorised by the fallbacks below.
const Map<String, (String, AppCategory)> _known = {
  // chat / messaging
  'com.whatsapp': ('WhatsApp', AppCategory.chat),
  'com.whatsapp.w4b': ('WhatsApp Business', AppCategory.chat),
  'org.telegram.messenger': ('Telegram', AppCategory.chat),
  'com.facebook.orca': ('Messenger', AppCategory.chat),
  'com.snapchat.android': ('Snapchat', AppCategory.chat),
  'com.google.android.apps.messaging': ('Messages', AppCategory.chat),
  'org.thoughtcrime.securesms': ('Signal', AppCategory.chat),
  // social
  'com.instagram.android': ('Instagram', AppCategory.social),
  'com.facebook.katana': ('Facebook', AppCategory.social),
  'com.facebook.lite': ('Facebook Lite', AppCategory.social),
  'com.zhiliaoapp.musically': ('TikTok', AppCategory.social),
  'com.twitter.android': ('X (Twitter)', AppCategory.social),
  'com.linkedin.android': ('LinkedIn', AppCategory.social),
  'in.mohalla.sharechat': ('ShareChat', AppCategory.social),
  'com.google.android.apps.youtube.creator': ('YouTube Studio', AppCategory.social),
  'com.reddit.frontpage': ('Reddit', AppCategory.social),
  'com.pinterest': ('Pinterest', AppCategory.social),
  // video / streaming
  'com.google.android.youtube': ('YouTube', AppCategory.video),
  'com.netflix.mediaclient': ('Netflix', AppCategory.video),
  'in.startv.hotstar': ('Hotstar', AppCategory.video),
  'com.amazon.avod.thirdpartyclient': ('Prime Video', AppCategory.video),
  'com.google.android.apps.youtube.music': ('YouTube Music', AppCategory.video),
  'com.mxtech.videoplayer.ad': ('MX Player', AppCategory.video),
  'com.jio.media.ondemand': ('JioCinema', AppCategory.video),
  // shopping
  'com.amazon.mShop.android.shopping': ('Amazon', AppCategory.shopping),
  'com.flipkart.android': ('Flipkart', AppCategory.shopping),
  'com.myntra.android': ('Myntra', AppCategory.shopping),
  'com.einnovation.temu': ('Temu', AppCategory.shopping),
  // browsers
  'com.android.chrome': ('Chrome', AppCategory.browser),
  'org.mozilla.firefox': ('Firefox', AppCategory.browser),
  'com.microsoft.emmx': ('Edge', AppCategory.browser),
  'com.opera.mini.native': ('Opera Mini', AppCategory.browser),
  'com.pacheriya.vpbrowser': ('VP Browser', AppCategory.browser),
  // work
  'com.google.android.gm': ('Gmail', AppCategory.work),
  'com.microsoft.office.outlook': ('Outlook', AppCategory.work),
  'com.google.android.apps.docs': ('Google Drive', AppCategory.work),
  'com.google.android.apps.sheets': ('Google Sheets', AppCategory.work),
  'com.microsoft.teams': ('Teams', AppCategory.work),
  'us.zoom.videomeetings': ('Zoom', AppCategory.work),
  'com.anydesk.anydeskandroid': ('AnyDesk', AppCategory.work),
  'com.sand.airdroid': ('AirDroid', AppCategory.work),
  'com.pacheriya.networkdoctor': ('Network Doctor', AppCategory.work),
  'com.pacheriya.nd_agent': ('Network Doctor Agent', AppCategory.system),
};

// substring hints for the long tail, in priority order
const List<(String, AppCategory)> _hints = [
  ('game', AppCategory.game),
  ('torrent', AppCategory.video),
  ('.chat', AppCategory.chat),
  ('messeng', AppCategory.chat),
  ('dialer', AppCategory.system),
  ('camera', AppCategory.system),
  ('launcher', AppCategory.system),
  ('settings', AppCategory.system),
];

/// One app as it will appear in the list.
class AppInfo {
  const AppInfo(this.package, this.name, this.category);
  final String package;
  final String name;
  final AppCategory category;
  bool get watched => watchedCategories.contains(category);
}

String _prettyFromPackage(String pkg) {
  // com.example.coolApp -> "CoolApp"
  final last = pkg.split('.').where((p) => p.isNotEmpty).toList();
  if (last.isEmpty) return pkg;
  var w = last.last;
  if (w.length <= 2 && last.length >= 2) w = last[last.length - 2];
  w = w.replaceAll(RegExp(r'[_\-]+'), ' ');
  w = w.replaceAllMapped(RegExp(r'([a-z])([A-Z])'), (m) => '${m[1]} ${m[2]}');
  return w.isEmpty ? pkg : (w[0].toUpperCase() + w.substring(1));
}

/// Identify a package. [reportedName] is the label Android gave the native side, used when we don't know it.
AppInfo identify(String package, {String reportedName = ''}) {
  final k = _known[package];
  if (k != null) return AppInfo(package, k.$1, k.$2);
  final low = package.toLowerCase();
  if (low.startsWith('com.android.') || low.startsWith('com.google.android.gms') ||
      low.startsWith('com.samsung.') || low.startsWith('com.qualcomm.') ||
      low.startsWith('com.sec.android')) {
    final name = reportedName.isNotEmpty ? reportedName : _prettyFromPackage(package);
    return AppInfo(package, name, AppCategory.system);
  }
  for (final h in _hints) {
    if (low.contains(h.$1)) {
      final name = reportedName.isNotEmpty ? reportedName : _prettyFromPackage(package);
      return AppInfo(package, name, h.$2);
    }
  }
  return AppInfo(package, reportedName.isNotEmpty ? reportedName : _prettyFromPackage(package), AppCategory.other);
}

/// Seconds -> "2h 05m" / "45m" / "30s", for display.
String humanTime(int seconds) {
  if (seconds >= 3600) {
    final h = seconds ~/ 3600, m = (seconds % 3600) ~/ 60;
    return '${h}h ${m.toString().padLeft(2, '0')}m';
  }
  if (seconds >= 60) return '${seconds ~/ 60}m';
  return '${seconds}s';
}

/// Bytes -> "1.2 GB" / "340 MB" / "12 KB".
String humanBytes(int bytes) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  double v = bytes.toDouble();
  var i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return i == 0 ? '$bytes B' : '${v.toStringAsFixed(v >= 10 ? 0 : 1)} ${units[i]}';
}
