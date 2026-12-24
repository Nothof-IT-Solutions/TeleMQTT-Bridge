import copy
import json
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import Mock

from test_calls import ACCOUNTS
from admin import AdminServer, MonitorController


OPTIONS = {
    "accounts": [],
    "mqtt_host": "",
    "mqtt_port": 1883,
    "mqtt_username": "",
    "mqtt_password": "",
    "mqtt_tls": False,
    "mqtt_topic": "sip2mqtt",
    "discovery_prefix": "homeassistant",
    "sip_port": 5068,
    "ring_timeout": 180,
}


class FakeSupervisor:
    def __init__(self):
        self.options = copy.deepcopy(OPTIONS)
        self.saved = 0

    def info(self):
        return {"options": copy.deepcopy(self.options)}

    def save(self, options):
        self.saved += 1
        self.options = copy.deepcopy(options)
        return copy.deepcopy(options)


class AdminTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.history_path = Path(self.directory.name) / "last_calls.json"
        self.supervisor = FakeSupervisor()
        self.monitor = Mock()
        self.monitor.status.return_value = "unconfigured"
        self.monitor.dashboard.return_value = MonitorController(
            OPTIONS, history_path=self.history_path).dashboard()
        self.server = AdminServer(("127.0.0.1", 0), self.supervisor, self.monitor,
                                  allowed_peer="127.0.0.1")
        self.thread = Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def get(self, path):
        with urlopen(self.url + path, timeout=5) as response:
            return json.load(response)

    def post(self, options, revision, csrf=None):
        request = Request(self.url + "/api/config",
                          data=json.dumps({"options": options, "revision": revision}).encode(),
                          headers={"Content-Type": "application/json",
                                   "X-TeleMQTT-Bridge-CSRF": csrf or ""})
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_complete_config_save_and_reload_with_new_sip_account(self):
        config = self.get("/api/config")
        self.assertEqual(config["options"], OPTIONS)
        updated = copy.deepcopy(OPTIONS)
        updated["accounts"] = [{**ACCOUNTS[0], "registrar": "sip:pbx",
                                "username": "100", "password": "test-only"}]
        updated["mqtt_tls"] = True
        updated["mqtt_host"] = "mqtt.example"
        updated["mqtt_port"] = 8883
        updated["sip_port"] = 5070
        status, response = self.post(updated, config["revision"], config["csrf"])
        self.assertEqual(status, 200)
        self.assertEqual(response["options"], updated)
        self.assertEqual(self.get("/api/config")["options"], updated)
        self.monitor.configure.assert_called_once_with(updated)
        self.assertEqual(self.supervisor.saved, 1)

    def test_invalid_and_stale_changes_are_not_saved(self):
        config = self.get("/api/config")
        invalid = {**OPTIONS, "sip_port": 65535}
        status, _ = self.post(invalid, config["revision"], config["csrf"])
        self.assertEqual(status, 400)
        self.supervisor.options["ring_timeout"] = 60
        status, _ = self.post(OPTIONS, config["revision"], config["csrf"])
        self.assertEqual(status, 409)
        status, _ = self.post(OPTIONS, config["revision"])
        self.assertEqual(status, 403)
        self.assertEqual(self.supervisor.saved, 0)
        self.monitor.configure.assert_not_called()

    def test_save_more_than_one_sip_worker_of_accounts(self):
        config = self.get("/api/config")
        updated = {**OPTIONS, "accounts": [
            {**ACCOUNTS[0], "id": f"line_{index}", "name": f"Line {index}",
             "uri": f"sip:{index}@pbx", "registrar": "sip:pbx",
             "username": str(index), "password": "test-only"}
            for index in range(2000)
        ]}
        self.assertGreater(len(json.dumps(updated).encode()), 256 * 1024)
        status, response = self.post(updated, config["revision"], config["csrf"])
        self.assertEqual(status, 200)
        self.assertEqual(response["options"], updated)
        self.monitor.configure.assert_called_once_with(updated)

    def test_dashboard_available_without_sip_accounts(self):
        controller = MonitorController(OPTIONS, history_path=self.history_path)
        controller.poll()
        self.assertEqual(controller.status(), "unconfigured")
        self.assertIsNone(controller.process)
        with urlopen(self.url + "/", timeout=5) as response:
            self.assertIn(b"TeleMQTT-Bridge", response.read())
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(self.get("/api/status")["monitor"], "unconfigured")
        with urlopen(self.url + "/icon.png", timeout=5) as response:
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertEqual(response.read(8), b"\x89PNG\r\n\x1a\n")

    def test_call_details_endpoint_returns_selected_record_and_404(self):
        call = {"line_id": "privat", "event_id": "test-event", "raw_invite": "INVITE test\r\n"}
        self.monitor.call_details.return_value = {"call": call, "live": True}
        self.assertEqual(self.get("/api/calls/privat/test-event")["call"], call)
        self.monitor.call_details.assert_called_once_with("privat", "test-event")
        self.monitor.call_details.return_value = None
        with self.assertRaises(HTTPError) as error:
            self.get("/api/calls/privat/unknown")
        with error.exception as response:
            self.assertEqual(response.code, 404)
            self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_history_endpoint_supports_line_filter_and_page(self):
        self.monitor.call_history.return_value = {"calls": [], "total": 0, "page": 2}
        self.assertEqual(self.get("/api/history?line=privat&page=2")["page"], 2)
        self.monitor.call_history.assert_called_once_with("privat", 2, "", None, None)
        with self.assertRaises(HTTPError) as error:
            self.get("/api/history?page=0")
        with error.exception as response:
            self.assertEqual(response.code, 400)

    def test_history_search_and_deletion_requires_explicit_scope_and_csrf(self):
        self.monitor.call_history.return_value = {"calls": [], "total": 0, "page": 1}
        result = self.get("/api/history?line=privat&search=Alice&from=2026-12-01T00:00:00Z&to=2026-12-02T00:00:00Z")
        self.monitor.call_history.assert_called_once_with("privat", 1, "Alice", 1796083200.0, 1796169600.0)
        self.assertIn("csrf", result)

        def delete(payload, token):
            request = Request(self.url + "/api/history/delete", data=json.dumps(payload).encode(),
                              headers={"Content-Type": "application/json", "X-TeleMQTT-Bridge-CSRF": token})
            try:
                with urlopen(request, timeout=5) as response:
                    return response.status, json.load(response)
            except HTTPError as error:
                with error:
                    return error.code, json.load(error)

        self.assertEqual(delete({"line": "privat", "all": True}, "")[0], 403)
        self.assertEqual(delete({"line": "privat"}, result["csrf"])[0], 400)
        self.assertEqual(delete({"all": True}, result["csrf"])[0], 400)
        self.monitor.delete_history.assert_not_called()
        self.monitor.delete_history.return_value = 1
        self.assertEqual(delete({"line": "privat", "event_id": "test"}, result["csrf"]),
                         (200, {"deleted": 1}))
        self.monitor.delete_history.assert_called_once_with("privat", "test")
        self.monitor.delete_history.reset_mock()
        self.assertEqual(delete({"line": "privat", "all": True}, result["csrf"])[0], 200)
        self.monitor.delete_history.assert_called_once_with("privat", None)


if __name__ == "__main__":
    unittest.main()
