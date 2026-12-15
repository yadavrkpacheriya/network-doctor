import 'dart:convert';

import 'package:crypto/crypto.dart' show sha512;
import 'package:shared_preferences/shared_preferences.dart';

/// Pro licence for the phone app.
///
/// A licence is the string  <body>.<sig>  where <body> is base64url(JSON payload)
/// and <sig> is base64url(Ed25519 signature of the <body> ASCII bytes). This mirrors
/// desktop/nd_license.py exactly, so a licence made with the owner's phone licence
/// maker (or the desktop signer) activates Pro here too.
///
/// The verify is a pure-Dart Ed25519 (RFC 8032) check - no new package, no native
/// code - using SHA-512 from the `crypto` package already in the build. Only the
/// owner's PUBLIC key is embedded; the private signing key never ships in any app.

// Owner's real Ed25519 public key (base64, 32 bytes). Same key as the desktop app.
const String kPublicKeyB64 = "J1QGWFa0Ewz4B2fJXa/ThOjkLUSA+SCAE4yMtvZTpG8=";

const String _kPrefKey = "nd_pro_licence";

// ---- Ed25519 field constants (RFC 8032, edwards25519) ------------------------
final BigInt _q =
    (BigInt.one << 255) - BigInt.from(19); // 2^255 - 19
final BigInt _l = (BigInt.one << 252) +
    BigInt.parse("27742317777372353535851937790883648493");
final BigInt _d = (BigInt.from(-121665) * _inv(BigInt.from(121666))) % _q;
final BigInt _i = _expmod(BigInt.two, (_q - BigInt.one) ~/ BigInt.from(4), _q);

BigInt _expmod(BigInt b, BigInt e, BigInt m) {
  if (e == BigInt.zero) return BigInt.one;
  var t = _expmod((b * b) % m, e >> 1, m);
  if ((e & BigInt.one) != BigInt.zero) t = (t * b) % m;
  return t;
}

BigInt _inv(BigInt x) => _expmod(x % _q, _q - BigInt.two, _q);

// Point arithmetic on the curve, points as [x, y].
List<BigInt> _edwards(List<BigInt> p, List<BigInt> q) {
  final x1 = p[0], y1 = p[1], x2 = q[0], y2 = q[1];
  final dxy = (_d * x1 * x2 * y1 * y2) % _q;
  final x3 = ((x1 * y2 + x2 * y1) * _inv(BigInt.one + dxy)) % _q;
  final y3 = ((y1 * y2 + x1 * x2) * _inv(BigInt.one - dxy)) % _q;
  return [x3 % _q, y3 % _q];
}

List<BigInt> _scalarmult(List<BigInt> p, BigInt e) {
  if (e == BigInt.zero) return [BigInt.zero, BigInt.one];
  var q = _scalarmult(p, e >> 1);
  q = _edwards(q, q);
  if ((e & BigInt.one) != BigInt.zero) q = _edwards(q, p);
  return q;
}

final List<BigInt> _bPoint = () {
  final by = (BigInt.from(4) * _inv(BigInt.from(5))) % _q;
  final bx = _xrecover(by);
  return [bx % _q, by % _q];
}();

BigInt _xrecover(BigInt y) {
  final xx = ((y * y - BigInt.one) * _inv(_d * y * y + BigInt.one)) % _q;
  var x = _expmod(xx, (_q + BigInt.from(3)) ~/ BigInt.from(8), _q);
  if (((x * x - xx) % _q) != BigInt.zero) x = (x * _i) % _q;
  if ((x & BigInt.one) != BigInt.zero) x = _q - x;
  return x;
}

BigInt _decodeint(List<int> s) {
  var r = BigInt.zero;
  for (var i = 0; i < s.length; i++) {
    r += BigInt.from(s[i]) << (8 * i);
  }
  return r;
}

List<BigInt> _decodepoint(List<int> s) {
  var y = BigInt.zero;
  for (var i = 0; i < 32; i++) {
    y += BigInt.from(s[i]) << (8 * i);
  }
  y &= (BigInt.one << 255) - BigInt.one; // clear the sign bit
  var x = _xrecover(y);
  final sign = (s[31] >> 7) & 1;
  if ((x & BigInt.one).toInt() != sign) x = _q - x;
  final p = [x, y];
  if (!_isoncurve(p)) throw const FormatException("point not on curve");
  return p;
}

bool _isoncurve(List<BigInt> p) {
  final x = p[0], y = p[1];
  return ((-x * x + y * y - BigInt.one - _d * x * x * y * y) % _q) ==
      BigInt.zero;
}

BigInt _hint(List<int> m) => _decodeint(sha512.convert(m).bytes);

/// Verify an Ed25519 signature. Returns true iff valid.
bool ed25519Verify(List<int> pub, List<int> msg, List<int> sig) {
  if (sig.length != 64 || pub.length != 32) return false;
  try {
    final r = _decodepoint(sig.sublist(0, 32));
    final a = _decodepoint(pub);
    final s = _decodeint(sig.sublist(32));
    final h = _hint([...sig.sublist(0, 32), ...pub, ...msg]);
    final lhs = _scalarmult(_bPoint, s);
    final rhs = _edwards(r, _scalarmult(a, h % _l));
    return lhs[0] == rhs[0] && lhs[1] == rhs[1];
  } catch (_) {
    return false;
  }
}

// ---- base64url without padding ----------------------------------------------
List<int> _b64uDecode(String s) {
  var t = s.replaceAll('-', '+').replaceAll('_', '/');
  while (t.length % 4 != 0) {
    t += '=';
  }
  return base64.decode(t);
}

/// Result of checking a licence string.
class LicenceResult {
  final bool ok;
  final String reason;
  final String email;
  final int exp; // epoch seconds, 0 = never expires
  final String plan;
  const LicenceResult(this.ok, this.reason,
      {this.email = '', this.exp = 0, this.plan = ''});

  String get expiryText {
    if (exp == 0) return 'Never expires';
    final d = DateTime.fromMillisecondsSinceEpoch(exp * 1000);
    return 'Valid until ${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
  }
}

/// Verify a licence string against the owner's public key. Pure check; stores nothing.
LicenceResult verifyLicence(String lic) {
  lic = lic.trim();
  if (lic.isEmpty || !lic.contains('.')) {
    return const LicenceResult(false, 'Paste a licence key first.');
  }
  try {
    final dot = lic.lastIndexOf('.');
    final body = lic.substring(0, dot);
    final sig = lic.substring(dot + 1);
    final pub = base64.decode(kPublicKeyB64);
    if (!ed25519Verify(pub, utf8.encode(body), _b64uDecode(sig))) {
      return const LicenceResult(false,
          'This key is not valid for this app. Check you copied the whole key.');
    }
    final payload =
        jsonDecode(utf8.decode(_b64uDecode(body))) as Map<String, dynamic>;
    final email = (payload['email'] ?? '').toString();
    final exp = (payload['exp'] is num) ? (payload['exp'] as num).toInt() : 0;
    final plan = (payload['plan'] ?? 'pro').toString();
    if (email.isEmpty) {
      return const LicenceResult(false, 'Licence has no customer name.');
    }
    if (exp != 0 && DateTime.now().millisecondsSinceEpoch ~/ 1000 > exp) {
      return LicenceResult(false, 'This licence has expired.',
          email: email, exp: exp, plan: plan);
    }
    return LicenceResult(true, 'ok', email: email, exp: exp, plan: plan);
  } catch (e) {
    return LicenceResult(false, 'Could not read this key ($e).');
  }
}

/// App-level Pro licence store (the phone's own Pro, not a per-PC sign-in).
class LicenceStore {
  /// Verify and, if valid, persist the licence. Returns the result either way.
  static Future<LicenceResult> activate(String lic) async {
    final r = verifyLicence(lic);
    if (r.ok) {
      final p = await SharedPreferences.getInstance();
      await p.setString(_kPrefKey, lic.trim());
    }
    return r;
  }

  /// Re-verify the stored licence (also catches a now-expired one).
  static Future<LicenceResult> status() async {
    final p = await SharedPreferences.getInstance();
    final lic = p.getString(_kPrefKey) ?? '';
    if (lic.isEmpty) return const LicenceResult(false, 'No licence');
    return verifyLicence(lic);
  }

  static Future<bool> isPro() async => (await status()).ok;

  static Future<void> clear() async {
    final p = await SharedPreferences.getInstance();
    await p.remove(_kPrefKey);
  }
}
