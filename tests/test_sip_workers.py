import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_admin import OPTIONS
from test_calls import INVITE
from calls import CallState
from runtime_status import registration_state
from settings import validate
from sip_workers import SIPWorkers, WorkerCalls, worker_configurations


def fake_sip_worker(options, port, connection, stop_event):
    """Use actual process IPC with synthetic SIP callbacks."""
    calls = WorkerCalls(connection)
    account = options["accounts"][-1]
    connection.send(("registrations", {item["id"]: registration_state("registered", 200)
                                       for item in options["accounts"]}))
    event = calls.start(account["id"], INVITE, "192.0.2.1:5060", "sip:200@pbx",
                        account["uri"], f"call-{account['id']}", "")
    stop_event.wait(60)
    calls.end(account["id"], event["event_id"], "app_stopped", 480)
    connection.close()


class SIPWorkersTest(unittest.TestCase):
    def setUp(self):
        self.options = {**OPTIONS, "accounts": [
            {"id": f"line_{index}", "name": f"Line {index}", "uri": f"sip:{index}@pbx",
             "registrar": "sip:pbx", "username": str(index), "password": "test-only",
             "transport": ("udp", "tcp", "tls")[index % 3]}
            for index in range(65)
        ]}

    def test_partition_has_no_application_account_limit(self):
        validate(self.options)
        groups = list(worker_configurations(self.options))
        self.assertEqual([len(options["accounts"]) for options, _ in groups], [32, 32, 1])
        self.assertEqual([port for _, port in groups], [5068, 0, 0])
        self.assertEqual([account for options, _ in groups for account in options["accounts"]],
                         self.options["accounts"])
        larger = {**self.options, "accounts": self.options["accounts"] * 20}
        self.assertEqual(sum(len(options["accounts"]) for options, _ in worker_configurations(larger)), 1300)

    def test_three_processes_share_history_and_mqtt(self):
        with tempfile.TemporaryDirectory() as directory:
            state = CallState(self.options["accounts"], Path(directory) / "last_calls.json")
            mqtt = Mock()
            workers = SIPWorkers(self.options, state, mqtt)
            try:
                with patch("sip_workers.run_worker", fake_sip_worker):
                    workers.start()
                deadline = time.monotonic() + 30
                while mqtt.event.call_count < 3 and time.monotonic() < deadline:
                    workers.poll()
                self.assertEqual(mqtt.event.call_count, 3)
                self.assertEqual(len(workers.processes), 3)
                self.assertTrue(all(reg["state"] == "registered" for reg in workers.registrations.values()))
                for line in ("line_31", "line_63", "line_64"):
                    self.assertEqual(state.payload(line, "current")["state"], "200")
                    event_id = state.last[line]["event_id"]
                    self.assertEqual(state.history.get(line, event_id)["status"], "ringing")
            finally:
                workers.stop()
            self.assertEqual(mqtt.event.call_count, 6)
            for line in ("line_31", "line_63", "line_64"):
                self.assertEqual(state.payload(line, "current")["state"], "Keiner")
                self.assertEqual(state.payload(line, "last")["state"], "200")
                self.assertEqual(state.last[line]["status"], "ended")


if __name__ == "__main__":
    unittest.main()
