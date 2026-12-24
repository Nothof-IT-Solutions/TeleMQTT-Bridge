import json
import tempfile
import time
import unittest
from pathlib import Path

from test_admin import OPTIONS
from test_calls import ACCOUNTS, INVITE
from admin import MonitorController
from calls import CallState
from runtime_status import StatusReporter, read_live_status, registration_result, registration_state


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.history = Path(self.directory.name) / "last.json"
        self.status_file = Path(self.directory.name) / "status.json"
        self.calls = CallState(ACCOUNTS, self.history)
        self.registrations = {
            "privat": registration_state("registered", 200, "OK"),
            "buero": registration_state("error", 403, "Forbidden"),
        }
        self.mqtt = {"state": "connected", "host": "mqtt.example", "port": 1883,
                     "tls": False, "reason": None, "changed_at": None}
        self.reporter = StatusReporter(self.status_file, "first")
        self.controller = MonitorController({**OPTIONS, "accounts": ACCOUNTS},
                                            self.status_file, self.history)
        self.controller.pending = False
        self.controller.state = "running"
        self.controller.generation = "first"

    def start_call(self, line, caller):
        return self.calls.start(line, INVITE, "192.0.2.1:5060",
                                f"sip:{caller}@pbx", "sip:100@pbx", caller, "")

    def publish(self):
        self.reporter.update(self.calls, self.registrations, self.mqtt)
        return self.controller.dashboard()

    def test_live_status_includes_all_current_calls_and_last_per_line(self):
        first = self.start_call("privat", "200")
        second = self.start_call("privat", "201")
        self.start_call("buero", "300")
        data = self.publish()
        self.assertTrue(data["live"])
        self.assertEqual(data["mqtt"]["state"], "connected")
        private, office = data["lines"]
        self.assertEqual(private["registration"]["state"], "registered")
        self.assertEqual(office["registration"]["code"], 403)
        self.assertEqual([call["caller"] for call in private["current"]], ["200", "201"])
        self.assertEqual(private["last"]["event_id"], second["event_id"])
        self.assertEqual(office["current"][0]["caller"], "300")
        self.assertNotIn("raw_invite", private["last"])
        self.assertNotIn("password", private)
        self.calls.end("privat", second["event_id"], "sip_disconnected", 487)
        data = self.publish()
        self.assertEqual(data["lines"][0]["current"][0]["event_id"], first["event_id"])
        self.calls.end("privat", first["event_id"], "sip_disconnected", 487)
        data = self.publish()
        self.assertEqual(data["lines"][0]["current"], [])
        self.assertEqual(data["lines"][0]["last"]["caller"], "201")
        self.assertEqual(data["lines"][0]["last"]["status"], "ended")

    def test_old_or_stale_snapshot_does_not_show_stale_registrations_or_ringing(self):
        self.start_call("privat", "200")
        self.publish()
        payload = json.loads(self.status_file.read_text(encoding="utf-8"))
        payload["monotonic"] = time.monotonic() - 60
        self.status_file.write_text(json.dumps(payload), encoding="utf-8")
        self.assertIsNone(read_live_status(self.status_file, "first"))
        stale = self.controller.dashboard()
        self.assertFalse(stale["live"])
        self.assertIsNone(stale["lines"][0]["current"])
        self.assertEqual(stale["lines"][0]["registration"]["state"], "unavailable")
        self.assertEqual(stale["lines"][0]["last"]["status"], "unknown")
        self.assertEqual(stale["lines"][0]["last"]["caller"], "200")
        self.assertEqual(stale["mqtt"]["state"], "unavailable")

        payload["monotonic"] = time.monotonic()
        self.status_file.write_text(json.dumps(payload), encoding="utf-8")
        self.controller.configure({**OPTIONS, "accounts": ACCOUNTS})
        self.assertFalse(self.controller.dashboard()["live"])
        self.controller.state = "running"
        self.controller.pending = False
        self.controller.generation = "second"
        self.assertFalse(self.controller.dashboard()["live"])

    def test_registration_result_classifies_errors_and_unregister(self):
        self.assertEqual(registration_result(200, 0, True, "OK")["state"], "registered")
        self.assertEqual(registration_result(200, 0, False, "OK")["state"], "unregistered")
        self.assertEqual(registration_result(401, 0, False, "Unauthorized")["state"], "error")
        self.assertEqual(registration_result(0, 70006, False, "")["state"], "error")
        self.assertEqual(registration_result(100, 0, False, "Trying")["state"], "registering")

    def test_details_preserve_complete_sip_message_and_distinguish_parallel_calls(self):
        first = self.start_call("privat", "200")
        second = self.start_call("privat", "201")
        self.start_call("buero", "300")
        dashboard = self.publish()
        self.assertNotIn("details", dashboard)
        self.assertNotIn("raw_invite", dashboard["lines"][0]["current"][0])
        first_detail = self.controller.call_details("privat", first["event_id"])
        self.assertEqual(first_detail["call"], first)
        self.assertTrue(first_detail["live"])
        self.assertEqual(first_detail["call"]["raw_invite"], INVITE)
        self.assertEqual(first_detail["call"]["headers"]["via"],
                         ["SIP/2.0/UDP proxy1", "SIP/2.0/UDP proxy2"])
        self.assertEqual(first_detail["call"]["body"], "v=0\r\no=- 1 1 IN IP4 192.0.2.1\r\n")
        self.assertIsNone(self.controller.call_details("buero", first["event_id"]))
        self.assertEqual(self.controller.call_details("privat", second["event_id"])["call"], second)
        raw_end = "CANCEL sip:100@pbx SIP/2.0\r\nCall-ID: test-call\r\n\r\n"
        self.calls.end("privat", second["event_id"], "sip_disconnected", 487,
                       "Request Terminated", raw_end)
        self.publish()
        ended = self.controller.call_details("privat", second["event_id"])
        self.assertEqual(ended["call"]["status"], "ended")
        self.assertEqual(ended["call"]["raw_end_message"], raw_end)
        self.assertEqual(ended["call"]["raw_invite"], INVITE)
        self.controller.generation = "restarted"
        interrupted = self.controller.call_details("privat", first["event_id"])
        self.assertFalse(interrupted["live"])
        self.assertEqual(interrupted["call"]["status"], "unknown")
        historical = self.controller.call_details("privat", second["event_id"])
        self.assertFalse(historical["live"])
        self.assertEqual(historical["call"], ended["call"])

    def test_deletion_updates_dashboard_but_keeps_live_details_until_call_ends(self):
        call = self.start_call("privat", "200")
        self.publish()
        self.assertEqual(self.controller.delete_history("privat", call["event_id"]), 1)
        self.assertIsNone(self.controller.dashboard()["lines"][0]["last"])
        self.assertEqual(self.controller.call_history("privat", 1)["total"], 0)
        details = self.controller.call_details("privat", call["event_id"])
        self.assertEqual(details["call"]["raw_invite"], INVITE)
        self.assertTrue(details["live"])
        self.calls.sync_deleted()
        self.calls.end("privat", call["event_id"], "sip_disconnected")
        self.publish()
        self.assertIsNone(self.controller.call_details("privat", call["event_id"]))
        self.assertEqual(self.controller.call_history("privat", 1)["total"], 0)


if __name__ == "__main__":
    unittest.main()
