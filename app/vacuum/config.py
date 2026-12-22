"""Literal .env settings shared by the launcher and the in-app setup. Standard library only."""
import logging
import os
import re
import secrets
import tempfile
from pathlib import Path

KEY=re.compile(r"(?:VACUUM|ECOVACS|HA)_[A-Z0-9_]+")
# Optional OS keychain (#30): with VACUUM_SECRET_STORE="keyring" and the `keyring` package
# installed (python install_optional.py keyring), these values live in Windows Credential
# Manager / macOS Keychain / Secret Service and .env only holds "keyring:<id>". Without the
# package or a working backend the values stay in .env (mode 0600), and that is reported.
SECRET_KEYS=("VACUUM_TOKEN","ECOVACS_AK","HA_TOKEN","HA_LOCAL_PASSWORD","VACUUM_GITHUB_TOKEN","VACUUM_WEBHOOK_URL","VACUUM_MQTT","VACUUM_TELEGRAM")
PLACEHOLDER="keyring:"
log=logging.getLogger("vacuum")


def _keyring():
    try:
        import keyring
        return keyring
    except Exception:   # not installed, or no usable backend on this system
        return None


def secret_store(config):
    """Where secrets of this config are kept: "keyring" or "file"."""
    return "keyring" if any(str(config.get(k,"")).startswith(PLACEHOLDER) for k in SECRET_KEYS) else "file"


def load_config(path, env, *, resolve_secrets=True):
    """Read literal project settings, never execute shell syntax."""
    if not path.exists():
        return
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not KEY.fullmatch(key):
            raise ValueError(f"Неверная настройка в .env, строка {n}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if resolve_secrets and key in SECRET_KEYS and value.startswith(PLACEHOLDER):
            kr = _keyring()
            try:
                found = kr.get_password("vacuum-" + value[len(PLACEHOLDER):], key) if kr else None
            except Exception:
                found = None
            if found is None:
                log.warning("%s is stored in the OS keychain, which is not available now", key)
            value = found or ""
        env.setdefault(key, value)



def save_config(path, config, *, require_keyring=False):
    """Write secrets atomically; on POSIX the new file is mode 0600.
    Returns where the secrets ended up: "keyring" or "file"."""
    if any(not KEY.fullmatch(k) or
           "\n" in v or "\r" in v for k, v in config.items()):
        raise ValueError("Недопустимое значение настройки")
    original = config
    config = dict(config)
    store = "file"
    if config.get("VACUUM_SECRET_STORE") == "keyring":
        kr = _keyring()
        if kr is None:
            log.warning("VACUUM_SECRET_STORE=keyring, but the keyring package is not installed; secrets stay in .env")
        else:
            ns = config.get("VACUUM_KEYRING_ID") or secrets.token_hex(6)
            config["VACUUM_KEYRING_ID"] = ns
            try:
                for k in SECRET_KEYS:
                    v = config.get(k, "")
                    if v and not v.startswith(PLACEHOLDER):
                        kr.set_password("vacuum-" + ns, k, v)
                        config[k] = PLACEHOLDER + ns
                store = "keyring"
            except Exception:
                log.warning("The OS keychain refused to store a secret; secrets stay in .env")
                config = dict(original)
                store = "file"
    if require_keyring and store != "keyring":
        raise ValueError("Хранилище недоступно")
    fd, name = tempfile.mkstemp(prefix=".vacuum-config-", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            for k, v in sorted(config.items()):
                out.write(f'{k}="{v}"\n')
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return store
