import hashlib
import hmac


def sign(secret: str, raw_body: bytes) -> str:
    return hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()


def verify(secret: str, raw_body: bytes, signature: str) -> bool:
    """HMAC-SHA256 hex atas raw body, dibandingkan constant-time. Secret kosong selalu gagal."""
    if not secret or not signature:
        return False
    return hmac.compare_digest(sign(secret, raw_body), signature.strip().lower())
