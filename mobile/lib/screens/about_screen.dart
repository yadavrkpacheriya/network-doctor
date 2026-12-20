import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:url_launcher/url_launcher.dart';

import '../main.dart' show appVersion;
import '../net/license.dart';
import '../net/telemetry.dart';
import '../net/update.dart';
import 'pro_screen.dart';

class AboutScreen extends StatelessWidget {
  const AboutScreen({super.key});

  static final _repo = Uri.parse('https://github.com/yadavrkpacheriya/network-doctor');
  static final _privacy = Uri.parse('https://github.com/yadavrkpacheriya/network-doctor/blob/main/mobile/PRIVACY.md');

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: const Text('About')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Row(children: [
          Icon(Icons.health_and_safety, size: 48, color: Theme.of(context).colorScheme.primary),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Network Doctor', style: t.titleLarge, overflow: TextOverflow.ellipsis),
              Text('Version $appVersion'),
            ]),
          ),
        ]),
        const SizedBox(height: 12),
        // The in-app GitHub-APK updater is hidden in Google Play builds (--dart-define=ND_PLAY=true): Play
        // delivers updates itself and forbids self-install. Sideloaded / office-pushed APKs still show it.
        if (!kPlayBuild) const UpdateCard(),
        if (!kPlayBuild) const SizedBox(height: 12),
        // Pro activation card hidden for now (Rakesh, 15 Dec): ship the free app to the stores first, revisit a paid
        // tier once downloads grow. Keeping ProCard/ProScreen in the codebase so it can be switched back on later.
        // const ProCard(),
        // const SizedBox(height: 12),
        const TelemetryCard(),
        const SizedBox(height: 12),
        const InstallAgentsCard(),
        const SizedBox(height: 12),
        const ResetCard(),
        const SizedBox(height: 16),
        const Text('Finds the devices on your Wi-Fi, sorts them into categories, and lets you ping them and open '
            'them in the browser. Paired with the Network Doctor PC app it also shows loops, ports going down, '
            'IP conflicts, rogue DHCP servers, bandwidth per device and dangerous sites.'),
        const SizedBox(height: 16),
        Text('What a phone can and cannot see', style: t.titleSmall),
        const Text('• Android and iPhone do not allow apps to read other devices\' MAC addresses or their traffic.\n'
            '• Devices that block every connection may not appear in the phone scan.\n'
            '• The PC app sees everything; the "Office PC" tab shows its results.'),
        const SizedBox(height: 16),
        Text('Privacy', style: t.titleSmall),
        const Text('Everything stays on your network: no accounts, no tracking, no ads. Scans only talk to devices '
            'on your own Wi-Fi. The only internet requests are the check for a new version on GitHub (once a day; '
            'it can be switched off above) and, only if you turn it on below, anonymous usage & crash reports.'),
        const SizedBox(height: 16),
        Wrap(spacing: 8, children: [
          OutlinedButton.icon(
              onPressed: () => launchUrl(_privacy, mode: LaunchMode.externalApplication),
              icon: const Icon(Icons.privacy_tip_outlined),
              label: const Text('Privacy policy')),
          OutlinedButton.icon(
              onPressed: () => launchUrl(_repo, mode: LaunchMode.externalApplication),
              icon: const Icon(Icons.code),
              label: const Text('Source code')),
        ]),
      ]),
    );
  }
}


/// "Check for updates": newest Android release on GitHub, and a button that downloads the APK.
class UpdateCard extends StatefulWidget {
  const UpdateCard({super.key});

  @override
  State<UpdateCard> createState() => _UpdateCardState();
}

class _UpdateCardState extends State<UpdateCard> {
  String _msg = '';
  bool _busy = false;
  bool _auto = true;
  double? _progress; // 0..1 while downloading; null when not downloading or the size is unknown
  AppUpdate? _u;

  @override
  void initState() {
    super.initState();
    _loadAuto();
    cleanupDownloadedApk(); // clears a half-finished download left from a previous attempt
  }

  Future<void> _loadAuto() async {
    try {
      final p = await SharedPreferences.getInstance();
      if (mounted) setState(() => _auto = p.getBool('update_auto') ?? true);
    } catch (_) {}
  }

  Future<void> _check() async {
    setState(() {
      _busy = true;
      _msg = 'Checking GitHub...';
    });
    try {
      final u = await checkForUpdate(appVersion);
      setState(() {
        _u = u;
        _msg = u == null ? 'You have the newest version ($appVersion).' : 'Version ${u.version} is available.';
      });
    } on UpdateError catch (e) {
      setState(() => _msg = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _updateNow() async {
    final u = _u;
    if (u == null) return;
    setState(() {
      _busy = true;
      _progress = 0;
      _msg = 'Downloading ${u.version}...';
    });
    try {
      final apk = await downloadApk(u, onProgress: (received, total) {
        if (!mounted) return;
        setState(() => _progress = total > 0 ? received / total : null);
      });
      if (!mounted) return;
      setState(() {
        _progress = null;
        _msg = 'Opening the installer...';
      });
      final err = await installApk(apk);
      if (!mounted) return;
      setState(() => _msg = err ?? 'Follow the prompt to finish installing, then reopen Network Doctor.');
    } on UpdateError catch (e) {
      if (!mounted) return;
      setState(() => _msg = e.message);
    } catch (e) {
      if (!mounted) return;
      setState(() => _msg = 'Update failed: $e');
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          _progress = null;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final u = _u;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Icon(Icons.system_update),
            const SizedBox(width: 8),
            Expanded(child: Text('Updates', style: Theme.of(context).textTheme.titleSmall)),
            FilledButton.tonal(onPressed: _busy ? null : _check, child: const Text('Check for updates')),
          ]),
          if (_msg.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 8), child: Text(_msg)),
          if (u != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
                FilledButton.icon(
                    onPressed: _busy ? null : _updateNow,
                    icon: const Icon(Icons.system_update_alt),
                    label: Text('Update to ${u.version}')),
                OutlinedButton(
                    onPressed: () => launchUrl(Uri.parse(u.pageUrl), mode: LaunchMode.externalApplication),
                    child: const Text("What's new")),
              ]),
            ),
          if (_progress != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                LinearProgressIndicator(value: _progress),
                const SizedBox(height: 2),
                Text('${(_progress! * 100).round()}%', style: Theme.of(context).textTheme.bodySmall),
              ]),
            ),
          if (u != null)
            const Padding(
              padding: EdgeInsets.only(top: 6),
              child: Text('Downloads and installs itself - Android will ask you to allow "Install unknown apps" '
                  'for Network Doctor the first time. Your pairing with the PC is kept.'),
            ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            title: const Text('Check automatically once a day'),
            value: _auto,
            onChanged: (v) async {
              setState(() => _auto = v);
              try {
                (await SharedPreferences.getInstance()).setBool('update_auto', v);
              } catch (_) {}
            },
          ),
        ]),
      ),
    );
  }
}

/// "Help improve Network Doctor": opt-in usage & crash reports (off by default, and never sent
/// anywhere until an admin address is also filled in - see net/telemetry.dart).
class TelemetryCard extends StatefulWidget {
  const TelemetryCard({super.key});

  @override
  State<TelemetryCard> createState() => _TelemetryCardState();
}

class _TelemetryCardState extends State<TelemetryCard> {
  bool _enabled = false;
  final _urlCtrl = TextEditingController();
  String _msg = '';
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _urlCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final t = Telemetry.instance;
    await t.load();
    if (!mounted) return;
    setState(() {
      _enabled = t.enabled;
      _urlCtrl.text = t.adminUrl;
    });
  }

  Future<void> _preview() async {
    final rep = Telemetry.instance.pendingReport(appVersion: appVersion);
    if (!mounted) return;
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('What gets sent right now'),
        content: SingleChildScrollView(
            child: Text(const JsonEncoder.withIndent('  ').convert(rep), style: const TextStyle(fontFamily: 'monospace', fontSize: 12))),
        actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close'))],
      ),
    );
  }

  Future<void> _sendNow() async {
    await Telemetry.instance.setAdminUrl(_urlCtrl.text);
    setState(() {
      _busy = true;
      _msg = 'Sending...';
    });
    final (ok, detail) = await Telemetry.instance.sendNow(appVersion: appVersion);
    if (!mounted) return;
    setState(() {
      _busy = false;
      _msg = (ok ? 'Sent: ' : 'Not sent: ') + detail;
    });
  }

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Icon(Icons.insights_outlined),
            const SizedBox(width: 8),
            Expanded(child: Text('Help improve Network Doctor', style: Theme.of(context).textTheme.titleSmall)),
          ]),
          const Padding(
            padding: EdgeInsets.only(top: 6, bottom: 4),
            child: Text('Never sent: Wi-Fi names, IPs, host names, user names, passwords or anything found in a '
                'scan - only which features get used and sanitised crash details, tagged with a random id no one '
                'can trace back to you. Nothing is sent unless both this is on and an admin address is set.'),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            title: const Text('Send anonymous usage & crash reports'),
            value: _enabled,
            onChanged: (v) async {
              setState(() => _enabled = v);
              await Telemetry.instance.setEnabled(v);
            },
          ),
          TextField(
            controller: _urlCtrl,
            decoration: const InputDecoration(labelText: 'Admin address (the developer\'s Remote access tunnel)', isDense: true),
            onChanged: (v) => Telemetry.instance.setAdminUrl(v),
          ),
          const SizedBox(height: 8),
          Wrap(spacing: 8, children: [
            OutlinedButton(onPressed: _preview, child: const Text('What gets sent?')),
            FilledButton.tonal(onPressed: _busy ? null : _sendNow, child: const Text('Send now')),
          ]),
          if (_msg.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 8), child: Text(_msg)),
        ]),
      ),
    );
  }
}

/// A card on the About screen showing Pro status and opening the Activate Pro screen.
class ProCard extends StatefulWidget {
  const ProCard({super.key});

  @override
  State<ProCard> createState() => _ProCardState();
}

class _ProCardState extends State<ProCard> {
  LicenceResult? _s;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final s = await LicenceStore.status();
    if (mounted) setState(() => _s = s);
  }

  Future<void> _open() async {
    await Navigator.of(context)
        .push(MaterialPageRoute(builder: (_) => const ProScreen()));
    _load(); // refresh after returning
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final pro = _s?.ok ?? false;
    return Card(
      child: ListTile(
        leading: Icon(pro ? Icons.workspace_premium : Icons.lock_open,
            color: cs.primary),
        title: Text(pro ? 'Pro is active' : 'Network Doctor Pro'),
        subtitle: Text(pro
            ? (_s!.email.isEmpty ? 'Licensed' : 'Licensed to ${_s!.email}')
            : 'Tap to activate with a licence key'),
        trailing: const Icon(Icons.chevron_right),
        onTap: _open,
      ),
    );
  }
}

/// Full reset of the admin app: forget every paired PC, sign-ins, remembered addresses and settings, back to a
/// fresh install. For moving to a new phone or starting clean (Rakesh, 20 Dec). Two confirmations; irreversible.
/// It only clears THIS app's own storage - the office PC, its report key and its data are untouched.
class ResetCard extends StatelessWidget {
  const ResetCard({super.key});

  Future<void> _reset(BuildContext context) async {
    final ok1 = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Reset app?'),
        content: const Text('This forgets every paired PC, your sign-in, remembered addresses and all settings '
            'on THIS phone, back to a fresh install.\n\nThe office PC and its data are not touched. You can pair '
            'again afterwards. This cannot be undone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Reset')),
        ],
      ),
    );
    if (ok1 != true) return;
    if (!context.mounted) return;
    final ok2 = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Last check'),
        content: const Text('Really forget everything and start over on this phone?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Yes, reset')),
        ],
      ),
    );
    if (ok2 != true) return;
    final p = await SharedPreferences.getInstance();
    await p.clear();
    if (!context.mounted) return;
    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (c) => AlertDialog(
        title: const Text('Done'),
        content: const Text('The app has been reset. Close it fully and open it again to start fresh.'),
        actions: [TextButton(onPressed: () => Navigator.pop(c), child: const Text('OK'))],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: const [
            Icon(Icons.restart_alt, color: Colors.red),
            SizedBox(width: 8),
            Text('Reset / change device', style: TextStyle(fontWeight: FontWeight.bold)),
          ]),
          const SizedBox(height: 6),
          const Text('Forget every paired PC, sign-in and setting on this phone — back to a fresh install. Use '
              'it before switching to a new phone or to start clean. The office PC and its data are not touched.',
              style: TextStyle(fontSize: 13, color: Colors.black54)),
          const SizedBox(height: 10),
          Align(
            alignment: Alignment.centerLeft,
            child: OutlinedButton.icon(
              style: OutlinedButton.styleFrom(foregroundColor: Colors.red),
              onPressed: () => _reset(context),
              icon: const Icon(Icons.restart_alt),
              label: const Text('Full reset'),
            ),
          ),
        ]),
      ),
    );
  }
}

/// Get the latest agents straight from the app (Rakesh, 20 Dec: no more APK/EXE by hand). The PHONE agent is
/// downloaded here (open the link on the child's phone, or copy it to send there); the PC agent/app is offered
/// too (download on any PC). Both resolve the newest build from GitHub, so they are always current.
class InstallAgentsCard extends StatefulWidget {
  const InstallAgentsCard({super.key});
  @override
  State<InstallAgentsCard> createState() => _InstallAgentsCardState();
}

class _InstallAgentsCardState extends State<InstallAgentsCard> {
  String? _phoneUrl;
  String? _pcUrl;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _resolve();
  }

  Future<void> _resolve() async {
    final phone = await latestAssetUrl('agent-v', 'NetworkDoctor-Agent.apk');
    final pc = await latestAssetUrl('v', 'NetworkDoctor-Setup.exe');
    if (!mounted) return;
    setState(() {
      _phoneUrl = phone;
      _pcUrl = pc;
      _loading = false;
    });
  }

  Future<void> _open(String? url) async {
    if (url == null) return;
    if (!await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication)) {
      await _copy(url);
    }
  }

  Future<void> _copy(String? url) async {
    if (url == null) return;
    await Clipboard.setData(ClipboardData(text: url));
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Link copied')));
    }
  }

  Widget _row(String title, String sub, String? url) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(title, style: const TextStyle(fontWeight: FontWeight.w600)),
          Text(sub, style: const TextStyle(fontSize: 12, color: Colors.black54)),
          const SizedBox(height: 6),
          Row(children: [
            FilledButton.icon(
                onPressed: url == null ? null : () => _open(url),
                icon: const Icon(Icons.download, size: 18),
                label: const Text('Download')),
            const SizedBox(width: 8),
            OutlinedButton.icon(
                onPressed: url == null ? null : () => _copy(url),
                icon: const Icon(Icons.link, size: 18),
                label: const Text('Copy link')),
          ]),
        ]),
      );

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: const [
            Icon(Icons.download_for_offline, color: Colors.indigo),
            SizedBox(width: 8),
            Text('Install agents', style: TextStyle(fontWeight: FontWeight.bold)),
          ]),
          const SizedBox(height: 6),
          const Text('Always the latest version, straight from here. The apps also update themselves, so you '
              'only install once.', style: TextStyle(fontSize: 13, color: Colors.black54)),
          const SizedBox(height: 8),
          if (_loading)
            const Padding(padding: EdgeInsets.all(8), child: Center(child: CircularProgressIndicator()))
          else ...[
            _row('Phone agent', 'Open this on the child\'s / family phone to install it (or Copy link and send '
                'it there).', _phoneUrl),
            const Divider(),
            _row('PC agent / app', 'Download on any office PC to monitor and fix it.', _pcUrl),
            if (_phoneUrl == null && _pcUrl == null)
              const Padding(
                padding: EdgeInsets.only(top: 6),
                child: Text('Couldn\'t reach the download server — check the connection and reopen this screen.',
                    style: TextStyle(fontSize: 12, color: Colors.redAccent)),
              ),
          ],
        ]),
      ),
    );
  }
}
