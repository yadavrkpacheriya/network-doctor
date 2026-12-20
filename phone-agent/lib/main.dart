/// Network Doctor Agent - the app a company phone runs.
///
/// Deliberately plain: a staff member opens it once, the IT PC's address and key go in (or are scanned from
/// the office app), permission is granted, and it is never touched again. Everything it reports is listed on
/// this one screen, because a monitoring app that hides what it sends is the kind staff learn to uninstall.
library;

import 'package:flutter/material.dart';

import 'core/agent.dart';
import 'core/geo.dart';

void main() => runApp(const AgentApp());

class AgentApp extends StatelessWidget {
  const AgentApp({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'Network Doctor Agent',
        theme: ThemeData(colorSchemeSeed: const Color(0xFF1D4ED8), useMaterial3: true),
        home: const HomePage(),
      );
}

class HomePage extends StatefulWidget {
  const HomePage({super.key});
  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  AgentSettings? _s;
  Agent? _agent;
  String _status = 'Loading...';
  Fix? _where;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final s = await AgentSettings.load();
    final a = Agent(s)..onStatus = (m) => mounted ? setState(() => _status = m) : null;
    setState(() {
      _s = s;
      _agent = a;
      _status = s.paired ? (s.running ? 'Starting...' : 'Set up. Not running.') : 'Not set up yet.';
    });
    if (s.paired && s.running) await a.start();
  }

  Future<void> _edit() async {
    final s = _s!;
    final server = TextEditingController(text: s.serverUrl);
    final key = TextEditingController(text: s.reportKey);
    final device = TextEditingController(text: s.deviceId);
    final owner = TextEditingController(text: s.owner);
    final dept = TextEditingController(text: s.dept);
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Office details'),
        content: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            _f(server, 'Office address', 'https://nd.pacheriya.com'),
            _f(key, 'Report key', 'from Network Doctor on the IT PC'),
            _f(device, 'Phone name', 'Sales phone 1'),
            _f(owner, 'Used by', 'name'),
            _f(dept, 'Department', 'Sales'),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Save')),
        ],
      ),
    );
    if (ok != true) return;
    s
      ..serverUrl = server.text
      ..reportKey = key.text
      ..deviceId = device.text
      ..owner = owner.text
      ..dept = dept.text;
    await s.save();
    setState(() => _status = s.paired ? 'Set up. Press Start.' : 'Address, key and phone name are all needed.');
  }

  Widget _f(TextEditingController c, String label, String hint) => Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: TextField(
            controller: c,
            decoration: InputDecoration(labelText: label, hintText: hint, border: const OutlineInputBorder())),
      );

  Future<void> _checkNow() async {
    setState(() => _status = 'Looking for a fix...');
    final f = await _agent?.currentFix();
    setState(() {
      _where = f;
      _status = f == null ? 'No location yet - is permission set to "Allow all the time"?' : 'Location updated.';
    });
    if (f != null) await _agent?.flush();
  }

  @override
  Widget build(BuildContext context) {
    final s = _s;
    if (s == null) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    final w = _where;
    return Scaffold(
      appBar: AppBar(title: const Text('Network Doctor Agent')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Card(
          child: ListTile(
            leading: Icon(s.running ? Icons.location_on : Icons.location_off,
                color: s.running ? Colors.green : Colors.grey),
            title: Text(s.running ? 'Reporting to the office' : 'Not reporting'),
            subtitle: Text(_status),
          ),
        ),
        const SizedBox(height: 8),
        Card(
          child: Column(children: [
            ListTile(
                title: const Text('Office address'),
                subtitle: Text(s.serverUrl.isEmpty ? 'not set' : s.serverUrl)),
            ListTile(title: const Text('This phone'), subtitle: Text(s.deviceId.isEmpty ? 'not set' : s.deviceId)),
            ListTile(
                title: const Text('Used by'),
                subtitle: Text([s.owner, s.dept].where((x) => x.isNotEmpty).join(' - '))),
            Align(
              alignment: Alignment.centerRight,
              child: Padding(
                padding: const EdgeInsets.all(8),
                child: TextButton.icon(
                    onPressed: _edit, icon: const Icon(Icons.edit), label: const Text('Change')),
              ),
            ),
          ]),
        ),
        const SizedBox(height: 8),
        if (w != null)
          Card(
            child: ListTile(
              leading: const Icon(Icons.place),
              title: Text(w.site.isEmpty ? 'Away from every office site' : 'At ${w.site}'),
              subtitle: Text('${w.lat.toStringAsFixed(5)}, ${w.lon.toStringAsFixed(5)}  '
                  '(±${w.accuracyM.round()} m)   battery ${w.battery}%'),
            ),
          ),
        const SizedBox(height: 8),
        if ((_agent?.needsScreenConsent ?? false))
          Card(
            color: const Color(0xFFFFF4E5),
            child: ListTile(
              leading: const Icon(Icons.screenshot_monitor, color: Colors.orange),
              title: const Text('Screen check needs one tap'),
              subtitle: const Text('The office asked for periodic screen checks on this phone. Tap to allow '
                  'it once - you will not be asked again (until the phone restarts).'),
              trailing: FilledButton(
                  onPressed: () async {
                    await _agent?.enableScreenCheck();
                    setState(() {});
                  },
                  child: const Text('Allow')),
            ),
          ),
        if ((_agent?.needsBattery ?? false))
          Card(
            color: const Color(0xFFFFF4E5),
            child: ListTile(
              leading: const Icon(Icons.battery_alert, color: Colors.orange),
              title: const Text('Keep running needs one tap'),
              subtitle: const Text('Let the agent run without battery optimisation so monitoring and controls '
                  'do not stop in the background. Tap, then choose "Allow".'),
              trailing: FilledButton(
                  onPressed: () async {
                    await _agent?.enableBatterySaverExempt();
                    setState(() {});
                  },
                  child: const Text('Allow')),
            ),
          ),
        if ((_agent?.needsAdmin ?? false))
          Card(
            color: const Color(0xFFFFF4E5),
            child: ListTile(
              leading: const Icon(Icons.lock_outline, color: Colors.orange),
              title: const Text('Uninstall lock needs one tap'),
              subtitle: const Text('The office asked that this app not be removable from this phone. Tap to turn '
                  'on device admin once - after that, uninstalling is blocked until it is turned off again.'),
              trailing: FilledButton(
                  onPressed: () async {
                    await _agent?.enableUninstallLock();
                    setState(() {});
                  },
                  child: const Text('Allow')),
            ),
          ),
        Row(children: [
          Expanded(
            child: FilledButton.icon(
              onPressed: !s.paired
                  ? null
                  : () async {
                      if (s.running) {
                        await _agent?.stop();
                      } else {
                        await _agent?.start();
                      }
                      setState(() {});
                    },
              icon: Icon(s.running ? Icons.stop : Icons.play_arrow),
              label: Text(s.running ? 'Stop' : 'Start'),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: OutlinedButton.icon(
                onPressed: s.paired ? _checkNow : null,
                icon: const Icon(Icons.my_location),
                label: const Text('Check now')),
          ),
        ]),
        const SizedBox(height: 16),
        const Card(
          child: Padding(
            padding: EdgeInsets.all(14),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('What this phone sends', style: TextStyle(fontWeight: FontWeight.bold)),
              SizedBox(height: 6),
              Text('• Where the phone is, when it moves - and which office / branch / client site that is.\n'
                  '• Battery level, so a phone about to die is not mistaken for one switched off.\n'
                  '• How long each app is used and how much data it uses (time on WhatsApp, Instagram, '
                  'YouTube and the rest).\n'
                  '• Call and SMS records: the number, in or out, the time and how long - a log that a call '
                  'or text happened.\n'
                  '• The phone name, the person and the department it was given to.\n\n'
                  'It does NOT read the words of your messages or WhatsApp/Instagram chats, does NOT record '
                  'calls, and does NOT see your photos or your screen. Nothing is sent while it is stopped, '
                  'and everything waits on the phone until it can reach the office.'),
            ]),
          ),
        ),
      ]),
    );
  }
}
