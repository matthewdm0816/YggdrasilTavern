"""Read the same machine-local KEY=value file used by the gateway's systemd units."""

from pathlib import Path
import re


def load_settings():
    path = Path.home() / ".config/YggdrasilTavern/gateway.env"
    values = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key in values:
            raise ValueError(f"{path}:{number}: expected a unique KEY=value")
        values[key] = value

    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    for key in ("YGGDRASIL_HOST", "SILLYTAVERN_HOST"):
        host = values.get(key, "")
        if len(host) > 253 or not re.fullmatch(rf"{label}(?:\.{label})*", host):
            raise ValueError(f"{path}: set {key} to a DNS hostname")
    for key in ("YGGDRASIL_PUBLIC_PORT", "YGGDRASIL_GATEWAY_PORT", "YGGDRASIL_BACKEND_PORT",
                "SILLYTAVERN_UPSTREAM_PORT", "YGGDRASIL_CADDY_ADMIN_PORT"):
        value = values.get(key, "")
        if not re.fullmatch(r"[1-9][0-9]{0,4}", value) or int(value) > 65535:
            raise ValueError(f"{path}: set {key} to a port between 1 and 65535")
    return values
