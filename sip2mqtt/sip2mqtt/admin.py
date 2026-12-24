"""Home Assistant ingress administration and SIP monitor supervision."""

import json
import logging
import os
import secrets
import signal
import subprocess
import sys
import time
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, Thread
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from calls import now
from history import CallHistory, call_summary, timestamp
from runtime_status import (
    HISTORY_PATH, STATUS_PATH, historical_call, offline_status, read_live_status, read_snapshot,
)
from settings import APP_NAME, VERSION, validate


LOG = logging.getLogger(__name__)
APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/locales.js": ("locales.js", "text/javascript; charset=utf-8"),
    "/i18n.js": ("i18n.js", "text/javascript; charset=utf-8"),
    "/icons.svg": ("icons.svg", "image/svg+xml"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icon.png": ("icon.png", "image/png"),
}
SUPERVISOR_IP = "172.30.32.2"


class APIError(Exception):
    pass


class Supervisor:
    def __init__(self, token):
        self.token = token
        self.base = "http://supervisor/addons/self"

    def request(self, path, payload=None):
        request = Request(
            self.base + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=15) as response:
                body = json.load(response)
        except HTTPError as error:
            raise APIError(f"Supervisor hat die Anfrage abgelehnt (HTTP {error.code}).") from None
        except (URLError, TimeoutError, ValueError):
            raise APIError("Der Home-Assistant-Supervisor ist momentan nicht erreichbar.") from None
        if body.get("result") != "ok":
            raise APIError("Der Supervisor konnte die Einstellungen nicht verarbeiten.")
        return body.get("data")

    def info(self):
        return self.request("/info")

    def save(self, options):
        self.request("/options", {"options": options})
        return self.request("/options/config")


class MonitorController:
    """Keep the administration available even if SIP or MQTT cannot start."""

    def __init__(self, options, status_path=STATUS_PATH, history_path=HISTORY_PATH):
        self.lock = Lock()
        self.options = options
        self.pending = True
        self.process = None
        self.retry_at = 0
        self.state = "starting" if options.get("accounts") else "unconfigured"
        self.status_path = Path(status_path)
        self.history_path = Path(history_path)
        self.history = CallHistory(self.history_path)
        self.generation = None

    def configure(self, options):
        with self.lock:
            self.options = options
            self.pending = True
            self.state = "starting" if options.get("accounts") else "unconfigured"
            self.generation = None

    def status(self):
        with self.lock:
            return self.state

    def live_status(self):
        if self.state == "running" and self.generation and not self.pending:
            return read_live_status(self.status_path, self.generation)
        return None

    def dashboard(self):
        with self.lock:
            data = self.live_status()
            if data is None:
                data = offline_status(self.options, self.history, self.state)
            else:
                latest = self.history.latest(line["id"] for line in data["lines"])
                for line in data["lines"]:
                    line["last"] = call_summary(latest.get(line["id"]))
            return {"monitor": self.state, "version": VERSION, **data}

    def call_details(self, line_id, event_id):
        with self.lock:
            call = self.history.get(line_id, event_id)
            if call is None:
                if self.state == "running" and self.generation and not self.pending:
                    snapshot = read_snapshot(self.status_path, self.generation)
                    if snapshot:
                        active = snapshot.get("active_details", {}).get(line_id, {}).get(event_id)
                        if active:
                            return {"call": active, "live": True}
                return None
            snapshot = self.live_status()
            live = False
            if snapshot:
                for line in snapshot["lines"]:
                    if line["id"] == line_id:
                        displayed = [*(line["current"] or []), line["last"]]
                        live = call["status"] == "ringing" or any(
                            item and item["event_id"] == event_id for item in displayed)
                        break
            return {"call": call if live else historical_call(call), "live": live}

    def call_history(self, line_id, page, search="", start=None, end=None):
        with self.lock:
            result = self.history.page(line_id, page, search, start, end)
            snapshot = self.live_status()
            live_lines = {line["id"] for line in snapshot["lines"]} if snapshot else set()
            result["calls"] = [
                call if call["line_id"] in live_lines else historical_call(call)
                for call in result["calls"]
            ]
            configured = {account["id"]: account["name"] for account in self.options["accounts"]}
            lines = {line["id"]: line for line in result["lines"]}
            for line_id, name in configured.items():
                lines.setdefault(line_id, {"id": line_id, "count": 0})["name"] = name
            result["lines"] = [
                {**line, "configured": line["id"] in configured} for line in lines.values()
            ]
            result["lines"].sort(key=lambda line: (line["name"].casefold(), line["id"]))
            return result

    def delete_history(self, line_id, event_id=None):
        with self.lock:
            return self.history.delete(line_id, event_id)

    def poll(self):
        with self.lock:
            pending = self.pending
            options = self.options
            self.pending = False
        if pending:
            self.stop_process()
            self.retry_at = 0
        if self.process is not None and self.process.poll() is not None:
            LOG.warning("SIP-Überwachung beendet; erneuter Start in 30 Sekunden.")
            self.process = None
            self.retry_at = time.monotonic() + 30
        if not options.get("accounts"):
            state = "unconfigured"
        elif self.process is not None:
            state = "running"
        elif time.monotonic() < self.retry_at:
            state = "retrying"
        else:
            try:
                generation = uuid4().hex
                self.process = subprocess.Popen(
                    [sys.executable, "-u", str(APP_DIR / "main.py"), "--options-stdin"],
                    stdin=subprocess.PIPE, text=True, encoding="utf-8",
                    env={**os.environ, "TELEMQTT_BRIDGE_STATUS_PATH": str(self.status_path),
                         "TELEMQTT_BRIDGE_STATUS_GENERATION": generation},
                )
                with self.process.stdin as pipe:
                    json.dump(options, pipe, ensure_ascii=False)
                with self.lock:
                    if not self.pending:
                        self.generation = generation
                state = "running"
            except OSError:
                LOG.warning("SIP-Überwachung konnte nicht gestartet werden.")
                self.stop_process()
                self.retry_at = time.monotonic() + 30
                state = "retrying"
        with self.lock:
            if not self.pending:
                self.state = state

    def stop_process(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None


def revision(options):
    return sha256(json.dumps(options, sort_keys=True).encode()).hexdigest()


class AdminServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, supervisor, monitor, allowed_peer=SUPERVISOR_IP):
        self.supervisor = supervisor
        self.monitor = monitor
        self.allowed_peer = allowed_peer
        self.csrf = secrets.token_urlsafe(32)
        self.save_lock = Lock()
        super().__init__(address, AdminHandler)

    def verify_request(self, request, client_address):
        return client_address[0] == self.allowed_peer


class AdminHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Do not log paths, request headers, configuration values or credentials.
        return

    def reply(self, status, content, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(content)

    def json_reply(self, status, data):
        self.reply(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        url = urlsplit(self.path)
        path = url.path
        if path in ASSETS:
            filename, content_type = ASSETS[path]
            try:
                asset = WEB_DIR / filename
                if filename == "icon.png" and not asset.exists():
                    asset = APP_DIR.parent / filename
                content = asset.read_bytes()
            except OSError:
                self.send_error(404)
                return
            self.reply(200, content, content_type)
        elif path == "/api/status":
            self.json_reply(200, self.server.monitor.dashboard())
        elif path == "/api/history":
            query = parse_qs(url.query)
            line_id = query.get("line", [None])[0]
            try:
                page = int(query.get("page", ["1"])[0])
                if page < 1:
                    raise ValueError()
            except ValueError:
                self.json_reply(400, {"error": "Ungültige Seitennummer."})
                return
            search = query.get("search", [""])[0]
            try:
                start = timestamp(query["from"][0]) if "from" in query else None
                end = timestamp(query["to"][0]) if "to" in query else None
                if len(search) > 250 or (start is not None and end is not None and start >= end):
                    raise ValueError()
            except (ValueError, OverflowError):
                self.json_reply(400, {"error": "Ungültiger Suchbegriff oder Datumsbereich."})
                return
            result = self.server.monitor.call_history(line_id, page, search, start, end)
            self.json_reply(200, {**result, "csrf": self.server.csrf})
        elif path.startswith("/api/calls/"):
            parts = path.split("/")
            details = self.server.monitor.call_details(parts[3], parts[4]) if len(parts) == 5 else None
            if details is None:
                self.json_reply(404, {"error": "Dieser Anruf ist in der Historie nicht verfügbar."})
            else:
                self.json_reply(200, details)
        elif path == "/api/config":
            try:
                options = self.server.supervisor.info()["options"]
                self.json_reply(200, {"options": options, "revision": revision(options),
                                      "csrf": self.server.csrf})
            except (APIError, KeyError) as error:
                self.json_reply(502, {"error": str(error) if isinstance(error, APIError)
                                      else "Einstellungen konnten nicht gelesen werden."})
        else:
            self.send_error(404)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/config", "/api/history/delete"):
            self.send_error(404)
            return
        csrf = self.headers.get("X-TeleMQTT-Bridge-CSRF", self.headers.get("X-SIP2MQTT-CSRF", ""))
        if not secrets.compare_digest(csrf, self.server.csrf):
            self.json_reply(403, {"error": "Sitzung ungültig. Bitte Seite neu laden."})
            return
        if self.headers.get_content_type() != "application/json":
            self.json_reply(415, {"error": "JSON-Daten erforderlich."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or (path == "/api/history/delete" and length > 256 * 1024):
                raise ValueError("Ungültige Anfragegröße.")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Ungültige Anfrage.")
            if path == "/api/history/delete":
                self.delete_history(data)
                return
            options = data["options"]
            validate(options, allow_empty=True)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            message = str(error) if type(error) is ValueError else "Ungültige Konfiguration."
            self.json_reply(400, {"error": message})
            return
        try:
            with self.server.save_lock:
                current = self.server.supervisor.info()["options"]
                if data.get("revision") != revision(current):
                    self.json_reply(409, {"error": "Die Einstellungen wurden geändert. Bitte neu laden."})
                    return
                effective = self.server.supervisor.save(options)
                self.server.monitor.configure(effective)
                saved = self.server.supervisor.info()["options"]
                self.json_reply(200, {"options": saved, "revision": revision(saved)})
        except (APIError, KeyError) as error:
            self.json_reply(502, {"error": str(error) if isinstance(error, APIError)
                                  else "Supervisor-Einstellungen konnten nicht verarbeitet werden."})

    def delete_history(self, data):
        line_id = data.get("line")
        event_id = data.get("event_id")
        all_calls = data.get("all") is True
        if (not isinstance(line_id, str) or not line_id or
                (all_calls and event_id is not None) or
                (not all_calls and (not isinstance(event_id, str) or not event_id))):
            self.json_reply(400, {"error": "Bitte einen Anruf oder eine konkrete Leitung auswählen."})
            return
        deleted = self.server.monitor.delete_history(line_id, event_id)
        self.json_reply(200, {"deleted": deleted})


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    supervisor = Supervisor(os.environ["SUPERVISOR_TOKEN"])
    info = supervisor.info()
    options = json.loads(Path("/data/options.json").read_text(encoding="utf-8"))
    monitor = MonitorController(options)
    monitor.history.recover_interrupted(now())
    server = AdminServer(("0.0.0.0", int(info["ingress_port"])), supervisor, monitor)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    LOG.info("%s: Administration über Home Assistant Ingress gestartet.", APP_NAME)
    try:
        while not stop.is_set():
            monitor.poll()
            stop.wait(0.25)
    finally:
        server.shutdown()
        server.server_close()
        monitor.stop_process()


if __name__ == "__main__":
    main()
