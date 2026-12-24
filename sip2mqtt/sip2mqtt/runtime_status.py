"""Small, atomic status snapshots shared by the SIP worker and administration."""

import json
import logging
import os
import time
from pathlib import Path

from calls import now
from history import call_summary


LOG = logging.getLogger(__name__)
STATUS_PATH = Path("/run/telemqtt-bridge/status.json")
HISTORY_PATH = Path("/data/last_calls.json")
HEARTBEAT_SECONDS = 2
STALE_SECONDS = 12


def registration_state(state, code=None, reason=None):
    return {"state": state, "code": code, "reason": reason, "changed_at": now()}


def registration_result(code, library_status, active, reason):
    if library_status or code >= 300:
        state = "error"
    elif 200 <= code < 300 and active:
        state = "registered"
    elif 100 <= code < 200:
        state = "registering"
    else:
        state = "unregistered"
    return registration_state(state, code or None, reason or (
        f"SIP-Fehler {library_status}" if library_status else None))


def line_status(account, registration, current, last):
    return {
        "id": account["id"],
        "name": account["name"],
        "uri": account["uri"],
        "transport": account["transport"],
        "registration": registration,
        "current": [call_summary(call) for call in current] if current is not None else None,
        "last": call_summary(last),
    }


class StatusReporter:
    def __init__(self, path, generation):
        self.path = Path(path)
        self.generation = generation
        self.previous = None
        self.last_written = 0

    def update(self, calls, registrations, mqtt):
        data = {
            "mqtt": mqtt,
            "lines": [
                line_status(account, registrations[line], calls.active[line].values(),
                            calls.last.get(line))
                for line, account in calls.lines.items()
            ],
            # Active signalling remains available even if its historical entry is deleted.
            "active_details": {
                line: {event_id: call.copy() for event_id, call in active.items()}
                for line, active in calls.active.items()
            },
        }
        timestamp = time.monotonic()
        if data == self.previous and timestamp - self.last_written < HEARTBEAT_SECONDS:
            return
        payload = {**data, "generation": self.generation, "monotonic": timestamp,
                   "updated_at": now()}
        temporary = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError:
            LOG.warning("Live-Status konnte nicht geschrieben werden.")
            # Status reporting must not interrupt call monitoring.
            self.last_written = timestamp
            self.previous = data
            return
        self.previous = data
        self.last_written = timestamp


def read_snapshot(path, generation):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        age = time.monotonic() - data["monotonic"]
        if data["generation"] == generation and 0 <= age < STALE_SECONDS:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def read_live_status(path, generation):
    data = read_snapshot(path, generation)
    if data is not None and all(key in data for key in ("updated_at", "mqtt", "lines")):
        return {"live": True, "updated_at": data["updated_at"],
                "mqtt": data["mqtt"], "lines": data["lines"]}
    return None


def historical_call(call):
    if call is not None and call.get("status") == "ringing":
        # A persisted INVITE cannot establish that the call is still ringing.
        return {**call, "status": "unknown"}
    return call


def offline_status(options, history, monitor_state):
    latest = history.latest(account["id"] for account in options["accounts"])
    lines = []
    for account in options["accounts"]:
        last = historical_call(latest.get(account["id"]))
        reg = registration_state("registering" if monitor_state == "starting" else "unavailable")
        reg["changed_at"] = None
        lines.append(line_status(account, reg, None, last))
    return {
        "live": False,
        "updated_at": None,
        "lines": lines,
        "mqtt": {
            "state": "not_started" if monitor_state == "unconfigured" else "unavailable",
            "host": options.get("mqtt_host") or None,
            "port": options.get("mqtt_port") if options.get("mqtt_host") else None,
            "tls": options.get("mqtt_tls") if options.get("mqtt_host") else None,
            "reason": None,
            "changed_at": None,
        },
    }
