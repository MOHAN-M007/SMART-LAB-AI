"""One-use enrollment and per-device authenticated messages for Windows agents."""
import base64
import hashlib
from ipaddress import IPv4Address
import json
import secrets
from urllib.parse import urlparse

from cryptography.fernet import Fernet


def normalize_origin(address):
    value = (address or "").strip().rstrip("/")
    if not value:
        raise ValueError("Empty server address")
    if value.startswith(("http://", "https://")):
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.query or parsed.fragment:
            raise ValueError("Enter a valid http:// or https:// server URL")
        if parsed.username or parsed.password:
            raise ValueError("Server URL must not contain credentials")
        return value
    # Plain IPv4 address uses legacy port 5000 HTTP format.
    return str(IPv4Address(value))


def server_url(host):
    value = (host or "").strip().rstrip("/")
    if value.startswith(("http://", "https://")):
        return value
    return f"http://{value}:5000"


def new_code(address):
    normalized = normalize_origin(address)
    if normalized.startswith(("http://", "https://")):
        raw = normalized.encode("utf-8") + b"\x00" + secrets.token_bytes(16)
        return "SL2-" + base64.urlsafe_b64encode(raw).decode().rstrip("=")
    raw = IPv4Address(normalized).packed + secrets.token_bytes(16)
    return base64.b32encode(raw).decode()


def parse(code):
    cleaned = code.strip()
    if cleaned.upper().startswith("SL2-"):
        payload = cleaned[4:]
        padded = payload + "=" * (-len(payload) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        sep = raw.rfind(b"\x00")
        if sep <= 0 or len(raw) - sep - 1 != 16:
            raise ValueError("Invalid pairing code")
        url = normalize_origin(raw[:sep].decode("utf-8"))
        if not url.startswith(("http://", "https://")):
            raise ValueError("Invalid pairing URL")
        key = base64.urlsafe_b64encode(hashlib.sha256(raw).digest())
        return url, hashlib.sha256(key).hexdigest(), key.decode()
    raw = base64.b32decode(cleaned.upper())
    if len(raw) != 20:
        raise ValueError("Invalid pairing code")
    address = str(IPv4Address(raw[:4]))
    key = base64.urlsafe_b64encode(hashlib.sha256(raw).digest())
    return address, hashlib.sha256(key).hexdigest(), key.decode()


def pack(key, data):
    return Fernet(key.encode()).encrypt(json.dumps(data, separators=(",", ":")).encode()).decode()


def unpack(key, token):
    return json.loads(Fernet(key.encode()).decrypt(token.encode(), ttl=120))
