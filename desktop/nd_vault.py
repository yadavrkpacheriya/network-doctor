"""Password-encrypt the screenshots and monitoring records on the IT PC (Rakesh, 11 Dec: put a password on that
folder). The password is set in the app's Settings and NEVER written into the source or pushed anywhere - only a
salted verifier and salt are stored, so the app can check the password, and the key is derived from the password
each time it is needed.

Pure standard library (hashlib + hmac + secrets) - no extra package, so it works in the frozen Windows build which
does NOT bundle `cryptography`. The construction is a standard encrypt-then-MAC stream cipher:
  key   = PBKDF2-HMAC-SHA256(password, salt, 200k)                      (32 bytes)
  keystream = HMAC-SHA256(key_enc, nonce || counter) for counter = 0,1,2...
  ciphertext = plaintext XOR keystream
  tag   = HMAC-SHA256(key_mac, nonce || ciphertext)                     (authenticates it)
File on disk:  magic "NDV1" | salt(16) | nonce(16) | tag(32) | ciphertext.
Without the password the bytes are indistinguishable from random and any tampering is detected by the tag."""
import hashlib
import hmac
import os
import secrets

_MAGIC = b"NDV1"
_ITER = 200_000
_SALT = 16
_NONCE = 16
_TAG = 32


def _derive(password, salt):
    """One PBKDF2 pass -> 64 bytes, split into a 32-byte encryption key and a 32-byte MAC key."""
    dk = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt, _ITER, dklen=64)
    return dk[:32], dk[32:]


def _keystream(key_enc, nonce, n):
    """n bytes of HMAC-SHA256 keystream."""
    out = bytearray()
    counter = 0
    while len(out) < n:
        block = hmac.new(key_enc, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:n])


def make_verifier(password):
    """What the app stores to CHECK the password later: a fresh salt and PBKDF2 hash. Never stores the password.
    Returns {"salt": hex, "check": hex}."""
    salt = secrets.token_bytes(_SALT)
    check = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt, _ITER).hex()
    return {"salt": salt.hex(), "check": check}


def verify(password, verifier):
    """True if `password` matches the stored verifier."""
    try:
        salt = bytes.fromhex(verifier.get("salt", ""))
        want = verifier.get("check", "")
        got = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt, _ITER).hex()
        return hmac.compare_digest(got, want)
    except Exception:  # noqa: BLE001
        return False


def encrypt(plaintext, password):
    """bytes -> encrypted container bytes (magic|salt|nonce|tag|ciphertext)."""
    salt = secrets.token_bytes(_SALT)
    nonce = secrets.token_bytes(_NONCE)
    key_enc, key_mac = _derive(password, salt)
    ct = bytes(a ^ b for a, b in zip(plaintext, _keystream(key_enc, nonce, len(plaintext))))
    tag = hmac.new(key_mac, nonce + ct, hashlib.sha256).digest()
    return _MAGIC + salt + nonce + tag + ct


def decrypt(blob, password):
    """encrypted container bytes -> plaintext, or raise ValueError if the password is wrong or the data is
    tampered/corrupt."""
    if not blob or blob[:4] != _MAGIC:
        raise ValueError("not an encrypted Network Doctor file")
    off = 4
    salt = blob[off:off + _SALT]; off += _SALT
    nonce = blob[off:off + _NONCE]; off += _NONCE
    tag = blob[off:off + _TAG]; off += _TAG
    ct = blob[off:]
    key_enc, key_mac = _derive(password, salt)
    if not hmac.compare_digest(hmac.new(key_mac, nonce + ct, hashlib.sha256).digest(), tag):
        raise ValueError("wrong password or the file has been changed")
    return bytes(a ^ b for a, b in zip(ct, _keystream(key_enc, nonce, len(ct))))


def is_encrypted(path):
    """True if the file on disk is one of our encrypted containers (cheap: read the 4-byte magic)."""
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == _MAGIC
    except OSError:
        return False


def encrypt_file(path, password, remove_plain=True):
    """Encrypt a file in place: writes <path>.enc and (by default) removes the plaintext. Returns the .enc path,
    or None on failure. Skips a file that is already encrypted."""
    try:
        if path.endswith(".enc") or is_encrypted(path):
            return path
        with open(path, "rb") as fh:
            data = fh.read()
        enc = encrypt(data, password)
        out = path + ".enc"
        tmp = out + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(enc)
        os.replace(tmp, out)
        if remove_plain:
            try:
                os.remove(path)
            except OSError:
                pass
        return out
    except OSError:
        return None


def decrypt_to(path, password, dest):
    """Decrypt an encrypted file to `dest` (a plaintext temp file the viewer opens). Returns dest, or raises."""
    with open(path, "rb") as fh:
        data = fh.read()
    plain = decrypt(data, password)
    with open(dest, "wb") as fh:
        fh.write(plain)
    return dest
