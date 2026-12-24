"""SIP message metadata and per-line call state."""

import re
from datetime import datetime, timezone
from uuid import uuid4

from history import CallHistory


COMPACT_HEADERS = {
    "f": "from", "t": "to", "i": "call-id", "v": "via", "m": "contact",
    "l": "content-length", "c": "content-type", "e": "content-encoding",
    "s": "subject", "k": "supported", "o": "event", "r": "refer-to",
}


def now():
    return datetime.now(timezone.utc).isoformat()


def parse_invite(raw):
    head, separator, body = raw.partition("\r\n\r\n")
    if not separator:
        head, _, body = raw.partition("\n\n")
    lines = head.replace("\r\n", "\n").split("\n")
    headers = {}
    name = None
    for line in lines[1:]:
        if line.startswith((" ", "\t")) and name:
            headers[name][-1] += " " + line.strip()
            continue
        key, separator, value = line.partition(":")
        if separator:
            key = key.strip().lower()
            name = COMPACT_HEADERS.get(key, key)
            headers.setdefault(name, []).append(value.strip())
        else:
            name = None
    request_parts = lines[0].split()
    return {
        "request_line": lines[0],
        "request_uri": request_parts[1] if len(request_parts) > 1 else "",
        "headers": headers,
        "body": body,
        "raw_invite": raw,
    }


def caller_label(uri):
    display = uri.split("<", 1)[0].strip().strip('"') if "<" in uri else ""
    match = re.search(r"sips?:([^@;>\s]+)", uri, re.IGNORECASE)
    return display or (match.group(1) if match else uri) or "Unbekannt"


class CallState:
    def __init__(self, accounts, path):
        self.lines = {account["id"]: account for account in accounts}
        self.active = {line: {} for line in self.lines}
        self.history = CallHistory(path)
        self.history.recover_interrupted(now())
        self.deleted_revision = self.history.deletion_revision()
        self.last = self.history.latest(self.lines)

    def sync_deleted(self):
        revision = self.history.deletion_revision()
        if revision == self.deleted_revision:
            return set()
        latest = self.history.latest(self.lines)
        changed = {line for line in self.lines if self.last.get(line) != latest.get(line)}
        self.last = latest
        self.deleted_revision = revision
        return changed

    def start(self, line, raw, source, remote_uri, local_uri, call_id, contact, *, event_id=None):
        account = self.lines[line]
        call = {
            **parse_invite(raw),
            "event_id": event_id or uuid4().hex,
            "line_id": line,
            "line_name": account["name"],
            "account_uri": account["uri"],
            "transport": account["transport"],
            "source_address": source,
            "from_uri": remote_uri,
            "to_uri": local_uri,
            "remote_contact": contact,
            "call_id": call_id,
            "caller": caller_label(remote_uri),
            "started_at": now(),
            "status": "ringing",
        }
        self.history.save(call)
        self.active[line][call["event_id"]] = call
        self.last[line] = call
        return call.copy()

    def end(self, line, event_id, reason, code=None, sip_reason=None, end_message=None):
        current = self.active[line].get(event_id)
        if current is None:
            return None
        call = current.copy()
        call.update(status="ended", ended_at=now(), end_reason=reason,
                    sip_status_code=code, sip_reason=sip_reason)
        if end_message:
            call["raw_end_message"] = end_message
        saved = self.history.finish(call)
        self.active[line].pop(event_id)
        if saved and self.last.get(line, {}).get("event_id") == event_id:
            self.last[line] = call
        elif not saved and self.last.get(line, {}).get("event_id") == event_id:
            latest = self.history.latest([line])
            self.last.pop(line)
            self.last.update(latest)
        return call.copy()

    def payload(self, line, kind):
        calls = list(self.active[line].values())
        call = (calls[-1] if calls else None) if kind == "current" else self.last.get(line)
        attributes = dict(call) if call else {}
        attributes.update(line_id=line, line_name=self.lines[line]["name"])
        if kind == "current":
            attributes.update(active_calls=calls, active_count=len(calls))
        return {"state": call["caller"][:255] if call else "Keiner", "attributes": attributes}
