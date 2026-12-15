import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../net/license.dart';

/// Activate Pro on this phone with a licence key.
///
/// A customer downloads the app for free from the store, buys Pro, and the owner
/// sends them a licence key (made on the owner's phone). They paste it here; the
/// app verifies it offline against the owner's public key and unlocks Pro - no
/// server, no account needed.
class ProScreen extends StatefulWidget {
  const ProScreen({super.key});

  @override
  State<ProScreen> createState() => _ProScreenState();
}

class _ProScreenState extends State<ProScreen> {
  final _ctrl = TextEditingController();
  LicenceResult? _current; // the licence already stored on this phone
  LicenceResult? _tried; // result of the last paste+check
  bool _busy = false;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  Future<void> _refresh() async {
    final s = await LicenceStore.status();
    if (!mounted) return;
    setState(() {
      _current = s.ok ? s : null;
      _loading = false;
    });
  }

  Future<void> _paste() async {
    final data = await Clipboard.getData('text/plain');
    if (data?.text != null) _ctrl.text = data!.text!.trim();
  }

  Future<void> _activate() async {
    setState(() {
      _busy = true;
      _tried = null;
    });
    final r = await LicenceStore.activate(_ctrl.text);
    if (!mounted) return;
    setState(() {
      _busy = false;
      _tried = r;
    });
    if (r.ok) {
      _ctrl.clear();
      await _refresh();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Pro activated. Thank you!')));
      }
    }
  }

  Future<void> _remove() async {
    final ok = await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: const Text('Remove Pro from this phone?'),
            content: const Text(
                'The licence key stays valid - you can paste it again any time '
                'to turn Pro back on.'),
            actions: [
              TextButton(
                  onPressed: () => Navigator.pop(ctx, false),
                  child: const Text('Cancel')),
              FilledButton(
                  onPressed: () => Navigator.pop(ctx, true),
                  child: const Text('Remove')),
            ],
          ),
        ) ??
        false;
    if (!ok) return;
    await LicenceStore.clear();
    await _refresh();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final cs = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Network Doctor Pro')),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(padding: const EdgeInsets.all(16), children: [
              if (_current != null) _activeCard(t, cs) else _buyCard(t),
              const SizedBox(height: 16),
              Text(_current != null ? 'Replace licence key' : 'Activate Pro',
                  style: t.titleMedium),
              const SizedBox(height: 8),
              const Text(
                  'Paste the licence key your Network Doctor provider sent you.'),
              const SizedBox(height: 10),
              TextField(
                controller: _ctrl,
                minLines: 2,
                maxLines: 4,
                autocorrect: false,
                enableSuggestions: false,
                decoration: InputDecoration(
                  border: const OutlineInputBorder(),
                  hintText: 'eyJ...  .  ...',
                  suffixIcon: IconButton(
                    icon: const Icon(Icons.paste),
                    tooltip: 'Paste',
                    onPressed: _paste,
                  ),
                ),
              ),
              if (_tried != null && !_tried!.ok) ...[
                const SizedBox(height: 8),
                Row(children: [
                  Icon(Icons.error_outline, color: cs.error, size: 18),
                  const SizedBox(width: 6),
                  Expanded(
                      child: Text(_tried!.reason,
                          style: TextStyle(color: cs.error))),
                ]),
              ],
              const SizedBox(height: 12),
              FilledButton.icon(
                onPressed: _busy ? null : _activate,
                icon: _busy
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2))
                    : const Icon(Icons.check_circle_outline),
                label: Text(_busy ? 'Checking...' : 'Activate'),
              ),
              const SizedBox(height: 24),
              Text('Pro unlocks', style: t.titleSmall),
              const SizedBox(height: 6),
              ..._features.map((f) => Padding(
                    padding: const EdgeInsets.symmetric(vertical: 2),
                    child: Row(children: [
                      Icon(Icons.check, size: 16, color: cs.primary),
                      const SizedBox(width: 8),
                      Expanded(child: Text(f)),
                    ]),
                  )),
            ]),
    );
  }

  Widget _activeCard(TextTheme t, ColorScheme cs) => Card(
        color: cs.primaryContainer,
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Icon(Icons.workspace_premium, color: cs.primary),
              const SizedBox(width: 8),
              Text('Pro is active', style: t.titleMedium),
            ]),
            const SizedBox(height: 8),
            Text('Licensed to: ${_current!.email}'),
            Text(_current!.expiryText),
            const SizedBox(height: 8),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton.icon(
                onPressed: _remove,
                icon: const Icon(Icons.logout, size: 18),
                label: const Text('Remove from this phone'),
              ),
            ),
          ]),
        ),
      );

  Widget _buyCard(TextTheme t) => Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Free version', style: t.titleMedium),
            const SizedBox(height: 6),
            const Text(
                'You are on the free version. To unlock Pro, get a licence key '
                'from your Network Doctor provider and paste it below.'),
          ]),
        ),
      );

  static const _features = [
    'Auto-defence and continuous security checks on your PCs',
    'Remote access to your PCs from this phone - no Tailscale',
    'Deep drive scan with auto-clean and quarantine',
    'Live diagnostics you can copy and share for a fix',
  ];
}
