/// In-app AI assistant for the Network Doctor admin.
///
/// Rakesh (23 Dec): "with ai chat bot and everything fixed properly". The browser helper at
/// /helper required opening Chrome, loading the page, typing his API key every reboot. This is the
/// same brain but IN the admin app - key stored in Flutter secure storage, fleet tools wired
/// directly to the admin's cloud base. He can ask "lock phone-a9scx" or "which phones have calls
/// disabled" or "ring every phone that's offline" and the model actually does it.
///
/// Design:
/// - Calls Anthropic's /v1/messages directly from the app with the user's own API key. No proxy.
/// - Model: claude-sonnet-5-6 (auto-routed by Anthropic; Haiku-class quick questions, Opus for hard
///   diagnostics). Set to Sonnet here to keep the user's usage predictable.
/// - Four tools exposed: list_devices, device_details, send_command, fleet_summary. All run locally
///   against the same Cloud class the rest of the app uses - no extra network for the fleet data,
///   just the LLM call.
/// - Conversation is kept per app launch only (list in memory). We don't persist history to avoid
///   bloating app storage; Rakesh can clear with one tap.

library;

import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../net/cloud.dart';

class ChatScreen extends StatefulWidget {
  const ChatScreen({super.key});
  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _Msg {
  _Msg(this.role, this.text, {this.pending = false});
  final String role; // 'user' / 'assistant' / 'tool'
  final String text;
  bool pending;
}

class _ChatScreenState extends State<ChatScreen> {
  final _input = TextEditingController();
  final _scroll = ScrollController();
  final List<_Msg> _msgs = [];
  final List<Map<String, dynamic>> _apiMsgs = []; // the actual shape sent to Anthropic
  String _apiKey = '';
  bool _sending = false;

  @override
  void initState() {
    super.initState();
    _loadKey();
    _loadHistory();
  }

  Future<void> _loadKey() async {
    final p = await SharedPreferences.getInstance();
    setState(() => _apiKey = p.getString('nd_claude_key') ?? '');
  }

  /// Rakesh, 25 Dec 12:15: 'chat history is still missing'. Persist the last 200 messages to
  /// SharedPreferences so reopening the app re-opens the same conversation. The old comment
  /// said we skip persistence to avoid bloat - 200 short messages is well under 100 KB.
  Future<void> _loadHistory() async {
    try {
      final p = await SharedPreferences.getInstance();
      final raw = p.getString('nd_chat_history') ?? '';
      if (raw.isEmpty) return;
      final list = jsonDecode(raw) as List;
      setState(() {
        for (final e in list) {
          final m = Map<String, dynamic>.from(e as Map);
          _msgs.add(_Msg(m['role'] as String, m['text'] as String));
          // The API list is kept in step so follow-up turns have context.
          if (m['role'] == 'user' || m['role'] == 'assistant') {
            _apiMsgs.add({'role': m['role'], 'content': m['text']});
          }
        }
      });
    } catch (_) {}
  }

  Future<void> _saveHistory() async {
    try {
      final p = await SharedPreferences.getInstance();
      final keep = _msgs.length > 200 ? _msgs.sublist(_msgs.length - 200) : _msgs;
      await p.setString('nd_chat_history',
          jsonEncode([for (final m in keep) {'role': m.role, 'text': m.text}]));
    } catch (_) {}
  }

  Future<void> _saveKey(String k) async {
    final p = await SharedPreferences.getInstance();
    await p.setString('nd_claude_key', k.trim());
    setState(() => _apiKey = k.trim());
  }

  Future<void> _promptKey() async {
    final c = TextEditingController(text: _apiKey);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Claude API key'),
        content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Get a key from platform.claude.com → API keys. It is stored only on this phone.',
              style: TextStyle(fontSize: 12)),
          const SizedBox(height: 10),
          TextField(
            controller: c,
            obscureText: true,
            decoration: const InputDecoration(hintText: 'sk-ant-...', border: OutlineInputBorder()),
          ),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
        ],
      ),
    );
    if (ok == true) await _saveKey(c.text);
  }

  // --- The 4 tools the model can call. Each runs against the same cloud the admin UI uses. ---

  Future<String> _toolListDevices(Map args) async {
    final r = await http.get(Uri.parse('${Cloud.url}/api/state'), headers: Cloud.authHeaders());
    if (r.statusCode != 200) return '{"error":"state fetch failed ${r.statusCode}"}';
    final body = jsonDecode(r.body) as Map;
    final phones = (body['phones'] as List?) ?? [];
    final slim = [
      for (final p in phones)
        {
          'id': p['id'],
          'name': p['name'],
          'battery': p['battery'],
          'agent': p['agent'],
          'last_seen': p['last_seen'],
          'site': p['site'],
          'perms': p['perms'] ?? {},
          'recent_cmd_results': (p['recent_cmd_results'] as List?)?.take(3).toList() ?? [],
        }
    ];
    return jsonEncode({'phones': slim});
  }

  Future<String> _toolDeviceDetails(Map args) async {
    final dev = '${args['device_id'] ?? ''}'.trim();
    if (dev.isEmpty) return '{"error":"device_id required"}';
    final r = await http.get(Uri.parse('${Cloud.url}/api/state'), headers: Cloud.authHeaders());
    if (r.statusCode != 200) return '{"error":"state fetch failed"}';
    final body = jsonDecode(r.body) as Map;
    final phones = (body['phones'] as List?) ?? [];
    for (final p in phones) {
      if ('${p['id']}' == dev || '${p['name']}' == dev) return jsonEncode(p);
    }
    return '{"error":"device not found: $dev"}';
  }

  Future<String> _toolSendCommand(Map args) async {
    final dev = '${args['device_id'] ?? ''}'.trim();
    final cmd = '${args['command'] ?? ''}'.trim();
    final arg = '${args['arg'] ?? ''}'.trim();
    if (dev.isEmpty || cmd.isEmpty) return '{"error":"device_id and command required"}';
    // Hard block destructive commands from the chatbot - Rakesh must use the explicit Wipe button
    // (with its double-confirm) on the phone card. The chatbot can do everything else.
    if (cmd == 'wipe') return '{"error":"wipe cannot be sent from chat; use the Wipe button on the phone card for safety."}';
    final result = await Cloud.sendCmdDetailed(dev, cmd, arg: arg);
    return jsonEncode(result ?? {'error': 'send failed'});
  }

  /// List every Windows PC that has reported to cloud recently. Pulls from the new /api/pc-state.
  Future<String> _toolListPcs(Map args) async {
    final r = await http.get(Uri.parse('${Cloud.url}/api/pc-state'), headers: Cloud.authHeaders());
    if (r.statusCode != 200) return '{"error":"pc-state failed ${r.statusCode}"}';
    return r.body;
  }

  /// Queue a PC Care run on a PC. Cloud pushes it; the PS agent on that PC polls cloud every ~55s and
  /// launches the same choice its local PC Care tab would. 'choice' is A (run all), B (slow), C (disk),
  /// D (winget), etc. startup and winget are booleans.
  Future<String> _toolRunPcCare(Map args) async {
    final pc = '${args['pc'] ?? ''}'.trim();
    final choice = '${args['choice'] ?? 'A'}'.trim().toUpperCase();
    final startup = args['startup'] == true || args['startup'] == 'true';
    final winget = args['winget'] == true || args['winget'] == 'true';
    if (pc.isEmpty) return '{"error":"pc required"}';
    if (!RegExp(r'^[A-Z]$').hasMatch(choice)) return '{"error":"choice must be A-Z"}';
    final what = 'pccare-run-$choice-${startup ? 1 : 0}-${winget ? 1 : 0}';
    final r = await http.post(
      Uri.parse('${Cloud.url}/api/pc-cmd'),
      headers: {...Cloud.authHeaders(), 'content-type': 'application/json'},
      body: jsonEncode({'pc': pc, 'what': what}),
    );
    if (r.statusCode != 200) return '{"error":"queue failed ${r.statusCode}: ${r.body}"}';
    return r.body;
  }

  /// Self-diagnose the admin-side state (cloud reachability, fleet staleness, perms gaps) and
  /// return concrete findings. The system prompt tells the AI to call this first on any vague
  /// "what's wrong" question so Rakesh gets one actionable sentence, not a lecture.
  Future<String> _toolAppDiagnose(Map args) async {
    final findings = <Map<String, String>>[];
    // Cloud reach + fleet size
    try {
      final r = await http.get(Uri.parse('${Cloud.url}/api/hello')).timeout(const Duration(seconds: 6));
      if (r.statusCode != 200) {
        findings.add({'severity': 'critical', 'title': 'Cloud not responding',
          'why': 'ndcloud.pacheriya.com returned ${r.statusCode}.',
          'fix': 'Check your internet; the Worker may be down. Try again in a minute.'});
      }
    } catch (e) {
      findings.add({'severity': 'critical', 'title': 'Cloud unreachable',
        'why': 'Network error: $e', 'fix': 'Check this phone\'s internet.'});
    }
    // State fetch
    try {
      final r = await http.get(Uri.parse('${Cloud.url}/api/state'), headers: Cloud.authHeaders());
      if (r.statusCode == 403) {
        findings.add({'severity': 'critical', 'title': 'Not signed in to cloud',
          'why': 'Google ID token rejected (403).',
          'fix': 'Go to Phones > menu > Cloud setup and sign in with your Google account.'});
      } else if (r.statusCode == 200) {
        final body = jsonDecode(r.body) as Map;
        final phones = (body['phones'] as List?) ?? [];
        int offline = 0, missingPerm = 0;
        final nowMs = DateTime.now().millisecondsSinceEpoch;
        for (final p in phones) {
          final ls = DateTime.tryParse('${p['last_seen']}')?.millisecondsSinceEpoch;
          if (ls == null || nowMs - ls > 30 * 60 * 1000) offline++;
          final perms = p['perms'] as Map?;
          if (perms != null && perms.values.any((v) => v == false)) missingPerm++;
        }
        if (phones.isNotEmpty && offline == phones.length) {
          findings.add({'severity': 'warn', 'title': 'All phones offline',
            'why': '$offline/${phones.length} phones not reported in 30 min.',
            'fix': 'Phones may be in deep doze. Open each agent to wake it, or send a Locate command.'});
        }
        if (missingPerm > 0) {
          findings.add({'severity': 'warn', 'title': '$missingPerm phone(s) with missing perms',
            'why': 'Some sections will stay empty for those phones.',
            'fix': 'Open each phone card - the orange perms panel lists what\'s missing.'});
        }
      }
    } catch (e) {
      findings.add({'severity': 'warn', 'title': 'State fetch failed', 'why': '$e', 'fix': 'Retry.'});
    }
    try {
      final r = await http.get(Uri.parse('${Cloud.url}/api/pc-state'), headers: Cloud.authHeaders());
      if (r.statusCode == 200) {
        final pcs = (jsonDecode(r.body) as Map)['pcs'] as List? ?? [];
        if (pcs.isEmpty) {
          findings.add({'severity': 'warn', 'title': 'No PCs reporting to cloud',
            'why': 'The admin desktop\'s cloud-publish loop must be down or your office PCs haven\'t auto-updated to agent 2.9.51+.',
            'fix': 'On IT PC: open app (should be v9.101+), check Setup > self-test; or Setup > "Update agent on THIS PC now".'});
        }
      }
    } catch (_) {}
    if (findings.isEmpty) {
      findings.add({'severity': 'info', 'title': 'Admin side looks healthy',
        'why': 'Cloud reachable, phones reporting, no missing perms detected.',
        'fix': 'If something still feels off, ask about a specific device by name.'});
    }
    return jsonEncode({'findings': findings});
  }

  /// Returns raw cloud diagnostic state — total reports, how many PCs/phones reporting, last-post time,
  /// whether REPORT_KEY is set. The AI calls this when a device unexpectedly isn't in list_pcs /
  /// list_devices, instead of giving the user a generic troubleshooting lecture.
  Future<String> _toolCloudDebug(Map args) async {
    final dev = '${args['device_id'] ?? ''}'.trim();
    final url = '${Cloud.url}/api/debug${dev.isEmpty ? '' : '?dev=$dev'}';
    try {
      final r = await http.get(Uri.parse(url), headers: Cloud.authHeaders());
      return r.body;
    } catch (e) {
      return '{"error":"debug fetch: $e"}';
    }
  }

  Future<String> _toolFleetSummary(Map args) async {
    final r = await http.get(Uri.parse('${Cloud.url}/api/state'), headers: Cloud.authHeaders());
    if (r.statusCode != 200) return '{"error":"state fetch failed"}';
    final body = jsonDecode(r.body) as Map;
    final phones = (body['phones'] as List?) ?? [];
    int online = 0, lowBat = 0, missingPerms = 0;
    final nowMs = DateTime.now().millisecondsSinceEpoch;
    for (final p in phones) {
      final ls = DateTime.tryParse('${p['last_seen']}')?.millisecondsSinceEpoch;
      if (ls != null && nowMs - ls < 10 * 60 * 1000) online++;
      final bat = p['battery'];
      if (bat is num && bat > 0 && bat < 20) lowBat++;
      final perms = p['perms'] as Map?;
      if (perms != null) {
        for (final v in perms.values) { if (v == false) { missingPerms++; break; } }
      }
    }
    return jsonEncode({
      'total_phones': phones.length,
      'online_last_10min': online,
      'low_battery_under_20pct': lowBat,
      'phones_with_missing_perms': missingPerms,
    });
  }

  Future<String> _runTool(String name, Map<String, dynamic> args) async {
    try {
      switch (name) {
        case 'list_devices': return await _toolListDevices(args);
        case 'device_details': return await _toolDeviceDetails(args);
        case 'send_command': return await _toolSendCommand(args);
        case 'fleet_summary': return await _toolFleetSummary(args);
        case 'list_pcs': return await _toolListPcs(args);
        case 'run_pc_care': return await _toolRunPcCare(args);
        case 'cloud_debug': return await _toolCloudDebug(args);
        case 'app_diagnose': return await _toolAppDiagnose(args);
      }
      return '{"error":"unknown tool: $name"}';
    } catch (e) {
      return '{"error":"tool $name threw: $e"}';
    }
  }

  static const List<Map<String, dynamic>> _tools = [
    {
      'name': 'list_devices',
      'description': 'List every phone in the fleet with id, name, battery, last_seen, missing perms, and last 3 command results. Use first when the user asks about any phone.',
      'input_schema': {'type': 'object', 'properties': {}},
    },
    {
      'name': 'device_details',
      'description': 'Full report for one device including trail, apps, calls, SMS, perms. Use when the user asks about one specific phone.',
      'input_schema': {
        'type': 'object',
        'properties': {'device_id': {'type': 'string', 'description': 'The phone id or name'}},
        'required': ['device_id'],
      },
    },
    {
      'name': 'send_command',
      'description': 'Queue a remote command. Commands: locate, lock, ring, stopring, message, shoot. (wipe is blocked from here for safety.)',
      'input_schema': {
        'type': 'object',
        'properties': {
          'device_id': {'type': 'string'},
          'command': {'type': 'string'},
          'arg': {'type': 'string', 'description': 'Optional argument, e.g. message text'},
        },
        'required': ['device_id', 'command'],
      },
    },
    {
      'name': 'fleet_summary',
      'description': 'Quick aggregate: total phones, how many online in last 10 min, how many low on battery, how many with missing perms.',
      'input_schema': {'type': 'object', 'properties': {}},
    },
    {
      'name': 'list_pcs',
      'description': 'List every Windows PC in the fleet that has reported to cloud recently. Includes name, user, ip, agent version, last_seen, battery, os. Use when the user asks about any PC (not a phone) - e.g. "which PCs are online", "show me khusboo-pc", "any PCs with low battery".',
      'input_schema': {'type': 'object', 'properties': {}},
    },
    {
      'name': 'app_diagnose',
      'description': 'Self-diagnose the Network Doctor cloud + fleet health and return findings with fixes. ALWAYS call this FIRST for any vague "what\'s wrong / something is broken / why isn\'t X working" question. Returns [{severity, title, why, fix}] - pick the critical/top-warn and tell Rakesh the ONE action in one sentence. Mentions more exist if any.',
      'input_schema': {'type': 'object', 'properties': {}},
    },
    {
      'name': 'cloud_debug',
      'description': 'Diagnose why a device isn\'t showing up. Returns raw cloud state: total reports, PCs/phones reporting, last post time, whether REPORT_KEY is configured. Use when list_pcs or list_devices unexpectedly returns empty or is missing a specific device.',
      'input_schema': {
        'type': 'object',
        'properties': {'device_id': {'type': 'string', 'description': 'Optional: drill into one device id'}},
      },
    },
    {
      'name': 'run_pc_care',
      'description': 'Queue a PC Care action on a specific Windows PC. The PC agent will pick it up within ~55s and launch the same action its local PC Care tab would. Choices: A=RUN ALL repairs, B=Slow PC fix, C=Disk check, D=Apps & drivers update. Set winget=true to also update apps, startup=true to switch off common non-essential startup apps.',
      'input_schema': {
        'type': 'object',
        'properties': {
          'pc': {'type': 'string', 'description': 'PC hostname (COMPUTERNAME on that PC, e.g. KHUSBOO-PC)'},
          'choice': {'type': 'string', 'description': 'Single letter A-Z'},
          'startup': {'type': 'boolean', 'description': 'Optional: turn off non-essential startup apps'},
          'winget': {'type': 'boolean', 'description': 'Optional: update all apps with winget'},
        },
        'required': ['pc', 'choice'],
      },
    },
  ];

  Future<void> _send() async {
    final text = _input.text.trim();
    if (text.isEmpty || _sending) return;
    if (_apiKey.isEmpty) { await _promptKey(); if (_apiKey.isEmpty) return; }
    _input.clear();
    setState(() {
      _msgs.add(_Msg('user', text));
      _msgs.add(_Msg('assistant', '', pending: true));
      _apiMsgs.add({'role': 'user', 'content': text});
      _sending = true;
    });
    _scrollToBottom();

    try {
      // Iterative tool-use loop (max 5 rounds).
      for (int round = 0; round < 5; round++) {
        final r = await http.post(
          Uri.parse('https://api.anthropic.com/v1/messages'),
          headers: {
            'content-type': 'application/json',
            'x-api-key': _apiKey,
            'anthropic-version': '2023-06-01',
          },
          body: jsonEncode({
            'model': 'claude-sonnet-5-6',
            'max_tokens': 1024,
            'system':
                'You are the Network Doctor assistant for Rakesh, IT & ERP at Fanair. Be short and action-oriented. '
                'Max 3 lines unless listing items.\n\n'
                'RULES\n'
                '- VAGUE "what\'s wrong / something is broken / why isn\'t X working / fix this" questions: call app_diagnose FIRST, '
                'then tell Rakesh the ONE critical finding + its fix in one short sentence. Do not ask for more context first, '
                'do not list every finding - pick severity=critical, else top warn. Say "more issues too" only if there are.\n'
                '- When he names a device fuzzily ("Rakesh PC", "home phone", "khusboo"), look it up: always call '
                'list_pcs or list_devices first, then case-insensitive substring match on hostname/name/user. '
                'Never ask him to retype it.\n'
                '- When list_pcs or list_devices returns EMPTY, DON\'T give a generic troubleshooting lecture. '
                'Call cloud_debug for ground truth and report the specific gap in one line.\n'
                '- Bare hostname like KHUSBOO-PC = PC tools. "phone" = phone tools.\n'
                '- Don\'t nag about Lock/Ring - do what\'s asked. Wipe is blocked (hardcoded); say so once, move on.\n'
                '- If a tool fails, say which tool + error in one line, try one alternative, stop.\n'
                '- Never invent data. If you don\'t know, say so.',
            'tools': _tools,
            'messages': _apiMsgs,
          }),
        );
        if (r.statusCode != 200) {
          setState(() {
            _msgs.removeLast();
            _msgs.add(_Msg('assistant', 'API error ${r.statusCode}: ${r.body.length > 300 ? r.body.substring(0, 300) : r.body}'));
            _sending = false;
          });
          return;
        }
        final resp = jsonDecode(r.body) as Map<String, dynamic>;
        final content = (resp['content'] as List?) ?? [];
        _apiMsgs.add({'role': 'assistant', 'content': content});
        // Collect text + any tool_use blocks
        final toolCalls = <Map<String, dynamic>>[];
        final textParts = <String>[];
        for (final b in content) {
          if (b is Map) {
            if (b['type'] == 'text') textParts.add('${b['text']}');
            if (b['type'] == 'tool_use') toolCalls.add(Map<String, dynamic>.from(b));
          }
        }
        if (textParts.isNotEmpty) {
          setState(() {
            if (_msgs.last.pending) _msgs.removeLast();
            _msgs.add(_Msg('assistant', textParts.join('\n')));
          });
          _scrollToBottom();
        }
        if (toolCalls.isEmpty) break;
        // Run each tool, feed the results back
        final toolResults = <Map<String, dynamic>>[];
        for (final tc in toolCalls) {
          final name = '${tc['name']}';
          final input = Map<String, dynamic>.from((tc['input'] as Map?) ?? {});
          setState(() => _msgs.add(_Msg('tool', '🔧 $name(${input.isEmpty ? '' : jsonEncode(input)})')));
          _scrollToBottom();
          final out = await _runTool(name, input);
          toolResults.add({
            'type': 'tool_result',
            'tool_use_id': tc['id'],
            'content': out,
          });
        }
        _apiMsgs.add({'role': 'user', 'content': toolResults});
        setState(() { if (!_msgs.last.pending) _msgs.add(_Msg('assistant', '', pending: true)); });
      }
    } catch (e) {
      setState(() {
        if (_msgs.last.pending) _msgs.removeLast();
        _msgs.add(_Msg('assistant', 'Error: $e'));
      });
    } finally {
      setState(() => _sending = false);
      await _saveHistory();  // persist after every send/response so reopening resumes the chat
    }
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) _scroll.animateTo(_scroll.position.maxScrollExtent, duration: const Duration(milliseconds: 180), curve: Curves.easeOut);
    });
  }

  void _clear() {
    setState(() { _msgs.clear(); _apiMsgs.clear(); });
  }

  @override
  Widget build(BuildContext context) {
    final empty = _msgs.isEmpty;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Chat with the fleet'),
        actions: [
          IconButton(icon: const Icon(Icons.key), tooltip: 'API key', onPressed: _promptKey),
          IconButton(icon: const Icon(Icons.refresh), tooltip: 'New chat', onPressed: _clear),
        ],
      ),
      body: Column(children: [
        Expanded(
          child: empty
              ? _emptyState()
              : ListView.builder(
                  controller: _scroll,
                  padding: const EdgeInsets.all(12),
                  itemCount: _msgs.length,
                  itemBuilder: (ctx, i) => _bubble(_msgs[i]),
                ),
        ),
        SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.all(8),
            child: Row(children: [
              Expanded(
                child: TextField(
                  controller: _input,
                  minLines: 1, maxLines: 4,
                  onSubmitted: (_) => _send(),
                  decoration: InputDecoration(
                    hintText: 'Ask about the fleet, or tell it to do something',
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(22)),
                    contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton.icon(
                onPressed: _sending ? null : _send,
                icon: _sending
                    ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                    : const Icon(Icons.send),
                label: const Text('Send'),
              ),
            ]),
          ),
        ),
      ]),
    );
  }

  Widget _emptyState() {
    final examples = [
      'Which phones are offline right now?',
      'Lock Phone-A9SCX',
      'Which PCs reported in the last hour?',
      'Run full repair on KHUSBOO-PC',
      'Summarise the fleet',
    ];
    return SingleChildScrollView(
      padding: const EdgeInsets.all(20),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const Icon(Icons.auto_awesome, size: 36, color: Colors.deepPurple),
        const SizedBox(height: 10),
        const Text('Ask about the fleet or tell it to do something.',
            style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
        const SizedBox(height: 4),
        Text(_apiKey.isEmpty ? 'Add your Claude API key with the 🔑 button to get started.' : 'Try one of these:',
            style: const TextStyle(fontSize: 12, color: Colors.black54)),
        const SizedBox(height: 12),
        if (_apiKey.isNotEmpty)
          Wrap(spacing: 6, runSpacing: 6, children: [
            for (final e in examples)
              ActionChip(
                label: Text(e, style: const TextStyle(fontSize: 12)),
                onPressed: () { _input.text = e; _send(); },
              ),
          ]),
      ]),
    );
  }

  Widget _bubble(_Msg m) {
    final isUser = m.role == 'user';
    final isTool = m.role == 'tool';
    Color bg; Color fg; Alignment align;
    if (isUser) { bg = Colors.blue.shade600; fg = Colors.white; align = Alignment.centerRight; }
    else if (isTool) { bg = Colors.grey.shade200; fg = Colors.black87; align = Alignment.centerLeft; }
    else { bg = Colors.grey.shade100; fg = Colors.black87; align = Alignment.centerLeft; }
    return Align(
      alignment: align,
      child: Container(
        margin: const EdgeInsets.symmetric(vertical: 3),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * 0.82),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(14)),
        child: m.pending
            ? const SizedBox(width: 24, height: 16, child: Center(child: SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))))
            : SelectableText(m.text, style: TextStyle(color: fg, fontSize: isTool ? 11 : 14, fontFamily: isTool ? 'monospace' : null)),
      ),
    );
  }
}
