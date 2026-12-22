"""Trust one exact self-signed certificate for Home Assistant (TOFU with a visible fingerprint).

The user confirms the SHA-256 fingerprint shown in the setup; the DER certificate is then
stored as HA_TLS_CERT (base64, one line) and becomes the *only* trust anchor for that
connection. Hostname checking is off because the exact certificate is pinned, which is
stricter than a name check against a self-signed certificate."""
import base64, binascii, hashlib, socket, ssl
from urllib.parse import urlsplit

MAX_B64=12000

def decode(b64):
    try: der=base64.b64decode(b64.encode(),validate=True)
    except (binascii.Error,ValueError): raise ValueError("Invalid certificate") from None
    if not 100<=len(der)<=9000: raise ValueError("Invalid certificate")
    try: ssl.DER_cert_to_PEM_cert(der)
    except (ValueError,TypeError): raise ValueError("Invalid certificate") from None
    return der

def context(b64):
    """SSL context that accepts only the pinned certificate; None when nothing is pinned."""
    if not b64: return None
    ctx=ssl.create_default_context(cadata=decode(b64))
    ctx.check_hostname=False
    return ctx

def fingerprint(der):
    h=hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i+2] for i in range(0,len(h),2))

def _endpoint(url):
    u=urlsplit(url)
    return u.hostname,u.port or 443

def untrusted(url,timeout=5):
    """Return the server certificate (base64 DER) when normal verification fails, else None.

    Network errors return None: the regular request reports them in its own words."""
    if urlsplit(url).scheme!="https": return None
    host,port=_endpoint(url)
    try:
        with socket.create_connection((host,port),timeout=timeout) as s:
            with ssl.create_default_context().wrap_socket(s,server_hostname=host): return None
    except ssl.SSLCertVerificationError: pass
    except (OSError,ValueError): return None
    try:
        raw=ssl.create_default_context(); raw.check_hostname=False; raw.verify_mode=ssl.CERT_NONE
        with socket.create_connection((host,port),timeout=timeout) as s:
            with raw.wrap_socket(s,server_hostname=host) as t: der=t.getpeercert(binary_form=True)
    except (OSError,ValueError): return None
    return base64.b64encode(der).decode() if der else None
