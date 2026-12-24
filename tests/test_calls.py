import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sip2mqtt" / "sip2mqtt"))
from calls import CallState, parse_invite


INVITE = (
    "INVITE sip:100@pbx SIP/2.0\r\n"
    "f: \"Alice\" <sip:200@pbx>;tag=abc\r\n"
    "To: <sip:100@pbx>\r\n"
    "i: test-call\r\n"
    "Via: SIP/2.0/UDP proxy1\r\n"
    "v: SIP/2.0/UDP proxy2\r\n"
    "History-Info: <sip:123@pbx>;index=1,\r\n"
    " <sip:100@pbx>;index=1.1\r\n"
    "X-Custom: arbitrary value\r\n"
    "Content-Type: application/sdp\r\n\r\n"
    "v=0\r\no=- 1 1 IN IP4 192.0.2.1\r\n"
)

ACCOUNTS = [
    {"id": "privat", "name": "Privat", "uri": "sip:100@pbx", "transport": "udp"},
    {"id": "buero", "name": "Büro", "uri": "sip:101@pbx", "transport": "tcp"},
]


class CallStateTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "last_calls.json"
        self.state = CallState(ACCOUNTS, self.path)

    def start_call(self, line="privat", caller="Alice", call_id="abc"):
        return self.state.start(line, INVITE, "192.0.2.1:5060",
                                f'"{caller}" <sip:200@pbx>', "sip:100@pbx",
                                call_id, "sip:200@192.0.2.1")

    def test_sip_parser_preserves_full_message_and_all_headers(self):
        parsed = parse_invite(INVITE)
        self.assertEqual(parsed["raw_invite"], INVITE)
        self.assertEqual(parsed["request_uri"], "sip:100@pbx")
        self.assertEqual(parsed["headers"]["via"],
                         ["SIP/2.0/UDP proxy1", "SIP/2.0/UDP proxy2"])
        self.assertEqual(parsed["headers"]["call-id"], ["test-call"])
        self.assertEqual(parsed["headers"]["history-info"],
                         ["<sip:123@pbx>;index=1, <sip:100@pbx>;index=1.1"])
        self.assertEqual(parsed["headers"]["x-custom"], ["arbitrary value"])
        self.assertEqual(parsed["body"], "v=0\r\no=- 1 1 IN IP4 192.0.2.1\r\n")

    def test_current_clears_and_last_survives_end_and_restart(self):
        self.assertEqual(self.state.payload("privat", "current")["state"], "Keiner")
        call = self.start_call()
        self.assertEqual(self.state.payload("privat", "current")["state"], "Alice")
        self.assertEqual(self.state.payload("privat", "last")["state"], "Alice")
        self.assertEqual(self.state.payload("buero", "current")["state"], "Keiner")
        self.state.end("privat", call["event_id"], "sip_disconnected", 487,
                       "Request Terminated", "CANCEL sip:100@pbx SIP/2.0")
        current = self.state.payload("privat", "current")
        self.assertEqual(current["state"], "Keiner")
        self.assertEqual(current["attributes"]["active_calls"], [])
        self.assertNotIn("raw_invite", current["attributes"])
        last = self.state.payload("privat", "last")
        self.assertEqual(last["state"], "Alice")
        self.assertEqual(last["attributes"]["status"], "ended")
        self.assertEqual(last["attributes"]["sip_status_code"], 487)
        restored = CallState(ACCOUNTS, self.path)
        self.assertEqual(restored.payload("privat", "last"), last)
        self.assertEqual(restored.payload("privat", "current")["state"], "Keiner")

    def test_simultaneous_calls_do_not_overwrite_newer_last_call(self):
        first = self.start_call(caller="Alice", call_id="one")
        second = self.start_call(caller="Bob", call_id="two")
        office = self.start_call(line="buero", caller="Charlie", call_id="three")
        self.assertEqual(self.state.payload("privat", "current")["attributes"]["active_count"], 2)
        self.state.end("privat", second["event_id"], "sip_disconnected")
        self.assertEqual(self.state.payload("privat", "current")["state"], "Alice")
        self.state.end("privat", first["event_id"], "sip_disconnected")
        self.assertEqual(self.state.payload("privat", "last")["state"], "Bob")
        self.assertEqual(self.state.payload("buero", "current")["attributes"]["event_id"],
                         office["event_id"])
        self.assertEqual(self.state.payload("privat", "current")["state"], "Keiner")

    def test_interrupted_call_is_restored_as_ended(self):
        self.start_call()
        restored = CallState(ACCOUNTS, self.path)
        self.assertEqual(restored.payload("privat", "current")["state"], "Keiner")
        last = restored.payload("privat", "last")["attributes"]
        self.assertEqual(last["status"], "ended")
        self.assertEqual(last["end_reason"], "app_restarted")


if __name__ == "__main__":
    unittest.main()
