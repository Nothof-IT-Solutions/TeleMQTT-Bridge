"""Shared configuration validation for the monitor and administration."""

import re


APP_NAME = "TeleMQTT-Bridge"
VERSION = "1.0.0"
TRANSPORT_NAMES = ("udp", "tcp", "tls")


def validate(options, *, allow_empty=False):
    accounts = options["accounts"]
    if not isinstance(accounts, list):
        raise ValueError("SIP-Konten müssen als Liste angegeben werden.")
    if not accounts and not allow_empty:
        raise ValueError("Mindestens ein SIP-Konto muss konfiguriert sein")
    ids, uris = set(), set()
    for account in accounts:
        line = account["id"]
        if not re.fullmatch(r"[a-z0-9_]+", line) or line in ids:
            raise ValueError("Jede Leitung benötigt eine eindeutige ID (a-z, 0-9, _).")
        ids.add(line)
        if not account["name"].strip():
            raise ValueError(f"Leitungsname fehlt für {line}")
        uri = account["uri"]
        if not uri.startswith(("sip:", "sips:")) or "@" not in uri or uri in uris:
            raise ValueError(f"Ungültige oder doppelte SIP-URI für {line}")
        uris.add(uri)
        if not account["registrar"].startswith(("sip:", "sips:")):
            raise ValueError(f"Ungültiger Registrar für {line}")
        if account["transport"] not in TRANSPORT_NAMES:
            raise ValueError(f"Unbekannter SIP-Transport für {line}")
        if account.get("proxy") and not account["proxy"].startswith(("sip:", "sips:")):
            raise ValueError(f"Ungültiger SIP-Proxy für {line}")
        if not isinstance(account["username"], str) or not isinstance(account["password"], str):
            raise ValueError(f"SIP-Zugangsdaten sind für {line} erforderlich.")
    for key in ("mqtt_topic", "discovery_prefix"):
        value = options[key]
        if not value or value.startswith("/") or value.endswith("/") or any(c in value for c in "#+\0"):
            raise ValueError(f"Ungültiger MQTT-Präfix: {key}")
    for key, limit in (("mqtt_port", 65535), ("sip_port", 65534)):
        if type(options[key]) is not int or not 1 <= options[key] <= limit:
            raise ValueError(f"{key} muss zwischen 1 und {limit} liegen.")
    if type(options["ring_timeout"]) is not int or not 10 <= options["ring_timeout"] <= 3600:
        raise ValueError("Klingeldauer muss zwischen 10 und 3600 Sekunden liegen.")
    if type(options["mqtt_tls"]) is not bool:
        raise ValueError("Ungültige MQTT-TLS-Einstellung.")
    for key in ("mqtt_host", "mqtt_username", "mqtt_password"):
        if not isinstance(options[key], str):
            raise ValueError(f"Ungültige Einstellung: {key}")
