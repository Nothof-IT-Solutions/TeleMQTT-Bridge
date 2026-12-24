import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from test_admin import OPTIONS
from test_calls import ACCOUNTS, INVITE
from admin import MonitorController
from calls import CallState, parse_invite
from history import CallHistory, PAGE_SIZE, timestamp


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "last_calls.json"
        self.status_path = Path(self.directory.name) / "status.json"

    def start_call(self, state, line, caller):
        return state.start(line, INVITE, "192.0.2.1:5060",
                           f"sip:{caller}@pbx", f"sip:{line}@pbx", caller, "")

    def test_migration_of_legacy_last_calls_is_idempotent(self):
        records = {
            line: {**parse_invite(INVITE), "event_id": f"legacy-{line}",
                   "line_id": line, "line_name": name, "caller": "200",
                   "started_at": timestamp, "status": status}
            for line, name, timestamp, status in (
                ("privat", "Privat", "2026-12-01T10:00:00+00:00", "ringing"),
                ("buero", "Büro", "2026-12-02T10:00:00+00:00", "ended"),
            )
        }
        self.path.write_text(json.dumps(records), encoding="utf-8")
        history = CallHistory(self.path)
        self.assertEqual(history.page()["total"], 2)
        self.assertEqual(history.get("buero", "legacy-buero"), records["buero"])
        state = CallState(ACCOUNTS, self.path)
        self.assertEqual(state.payload("privat", "current")["state"], "Keiner")
        self.assertEqual(state.last["privat"]["end_reason"], "app_restarted")
        new_call = self.start_call(state, "privat", "300")
        state.end("privat", new_call["event_id"], "sip_disconnected")
        restored = CallState(ACCOUNTS, self.path)
        self.assertEqual(restored.history.page()["total"], 3)
        self.assertEqual(restored.last["privat"]["event_id"], new_call["event_id"])
        self.assertEqual(restored.history.get("privat", "legacy-privat")["status"], "ended")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), records)

    def test_all_calls_and_raw_end_messages_survive_restart_and_removed_line(self):
        state = CallState(ACCOUNTS, self.path)
        first = self.start_call(state, "privat", "200")
        second = self.start_call(state, "privat", "201")
        office = self.start_call(state, "buero", "300")
        raw_end = "CANCEL sip:100@pbx SIP/2.0\r\nCall-ID: 200\r\n\r\n"
        state.end("privat", first["event_id"], "sip_disconnected", 487,
                  "Request Terminated", raw_end)
        restored = CallState(ACCOUNTS[:1], self.path)
        self.assertEqual(restored.last["privat"]["event_id"], second["event_id"])
        self.assertEqual(restored.history.get("privat", first["event_id"])["raw_end_message"], raw_end)
        self.assertEqual(restored.history.get("privat", first["event_id"])["raw_invite"], INVITE)
        self.assertEqual(restored.history.get("privat", second["event_id"])["end_reason"], "app_restarted")
        self.assertEqual(restored.history.get("buero", office["event_id"])["end_reason"], "app_restarted")
        controller = MonitorController({**OPTIONS, "accounts": ACCOUNTS[:1]},
                                       self.status_path, self.path)
        data = controller.call_history(None, 1)
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["lines"][0]["id"], "buero")
        self.assertFalse(data["lines"][0]["configured"])
        detail = controller.call_details("buero", office["event_id"])
        self.assertEqual(detail["call"]["raw_invite"], INVITE)
        self.assertIsNone(controller.call_details("privat", office["event_id"]))

    def test_pagination_newest_first_and_line_filter(self):
        state = CallState(ACCOUNTS, self.path)
        private_ids = []
        for index in range(PAGE_SIZE + 3):
            call = self.start_call(state, "privat", str(index))
            private_ids.append(call["event_id"])
            state.end("privat", call["event_id"], "sip_disconnected")
        self.start_call(state, "buero", "999")
        first = state.history.page("privat", 1)
        second = state.history.page("privat", 2)
        self.assertEqual(first["total"], PAGE_SIZE + 3)
        self.assertEqual(first["grand_total"], PAGE_SIZE + 4)
        self.assertEqual(first["page_count"], 2)
        self.assertEqual(len(first["calls"]), PAGE_SIZE)
        self.assertEqual(len(second["calls"]), 3)
        self.assertEqual([call["event_id"] for call in first["calls"] + second["calls"]],
                         list(reversed(private_ids)))
        self.assertNotIn("raw_invite", first["calls"][0])
        self.assertEqual(state.history.page("buero")["total"], 1)
        self.assertEqual(state.history.page("privat", 999)["page"], 2)

    def test_search_name_number_and_inclusive_local_date_boundaries(self):
        state = CallState(ACCOUNTS, self.path)
        entries = [
            ("privat", '"Müller GmbH" <sip:+49681234567@pbx>', "2026-12-01T23:10:00+00:00"),
            ("privat", '"Anna Beispiel" <sip:0681987654@pbx>', "2026-12-02T13:00:00+00:00"),
            ("buero", '"Müller GmbH" <sip:+49681234567@pbx>', "2026-12-02T23:10:00+00:00"),
        ]
        for line, uri, started in entries:
            call = state.start(line, INVITE, "192.0.2.1:5060", uri, "sip:100@pbx", uri, "")
            call["started_at"] = started
            state.history.save(call)
        history = state.history
        self.assertEqual(history.page(search="MÜLLER")["total"], 2)
        self.assertEqual(history.page(search="0049 (681) 234-567")["total"], 2)
        self.assertEqual(history.page(search="0681 987654")["total"], 1)
        self.assertEqual(history.page("privat", search="Müller")["total"], 1)
        filtered = history.page(search="Müller", start=timestamp("2026-12-01T23:00:00Z"),
                                end=timestamp("2026-12-02T23:00:00Z"))
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["grand_total"], 3)
        self.assertEqual(filtered["calls"][0]["line_id"], "privat")
        self.assertEqual(history.page(search="%")["total"], 0)

    def test_deletion_syncs_last_and_does_not_recreate_deleted_active_call(self):
        state = CallState(ACCOUNTS, self.path)
        first = self.start_call(state, "privat", "200")
        state.end("privat", first["event_id"], "sip_disconnected")
        active = self.start_call(state, "privat", "201")
        office = self.start_call(state, "buero", "300")
        admin_history = CallHistory(self.path)
        self.assertEqual(admin_history.delete("buero", active["event_id"]), 0)
        self.assertEqual(admin_history.delete("privat", active["event_id"]), 1)
        self.assertEqual(state.sync_deleted(), {"privat"})
        self.assertEqual(state.payload("privat", "current")["state"], "201")
        self.assertEqual(state.payload("privat", "last")["state"], "200")
        state.end("privat", active["event_id"], "sip_disconnected")
        self.assertIsNone(admin_history.get("privat", active["event_id"]))
        self.assertEqual(admin_history.delete("privat"), 1)
        self.assertEqual(state.sync_deleted(), {"privat"})
        self.assertEqual(state.payload("privat", "last")["state"], "Keiner")
        self.assertEqual(admin_history.page()["total"], 1)
        self.assertIsNotNone(admin_history.get("buero", office["event_id"]))

    def test_upgrade_v05_search_index_and_deletion_does_not_reimport_legacy(self):
        call = {**parse_invite(INVITE), "event_id": "old-call", "line_id": "privat",
                "line_name": "Privat", "caller": "Müller", "from_uri": "sip:+49681123@pbx",
                "status": "ended", "started_at": "2026-12-01T10:00:00+00:00"}
        self.path.write_text(json.dumps({"privat": call}), encoding="utf-8")
        with closing(sqlite3.connect(self.path.with_name("call_history.sqlite3"))) as db:
            with db:
                db.execute("""
                    CREATE TABLE calls (sequence INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                        line_id TEXT NOT NULL, line_name TEXT NOT NULL, status TEXT NOT NULL,
                        summary TEXT NOT NULL, payload TEXT NOT NULL)
                """)
                db.execute("INSERT INTO calls(event_id,line_id,line_name,status,summary,payload) VALUES(?,?,?,?,?,?)",
                           ("old-call", "privat", "Privat", "ended", json.dumps(call), json.dumps(call)))
        history = CallHistory(self.path)
        self.assertEqual(history.page(search="müller")["total"], 1)
        self.assertEqual(history.page(search="+49 681 123")["total"], 1)
        self.assertEqual(history.delete("privat", "old-call"), 1)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {})
        self.path.write_text(json.dumps({"privat": call}), encoding="utf-8")
        self.assertEqual(CallHistory(self.path).page()["total"], 0)


if __name__ == "__main__":
    unittest.main()
