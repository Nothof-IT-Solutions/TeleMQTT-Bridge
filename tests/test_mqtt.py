import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_calls import ACCOUNTS, INVITE
from calls import CallState


class MQTTTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = CallState(ACCOUNTS, Path(self.directory.name) / "last.json")
        # A fake transport verifies MQTT topics, flags and messages without a broker.
        self.client = Mock()
        self.client.publish.return_value = SimpleNamespace(rc=0)
        fake_mqtt = SimpleNamespace(
            Client=Mock(return_value=self.client),
            CallbackAPIVersion=SimpleNamespace(VERSION2=2),
            MQTT_ERR_SUCCESS=0,
        )
        modules = {
            "paho": SimpleNamespace(mqtt=SimpleNamespace(client=fake_mqtt)),
            "paho.mqtt": SimpleNamespace(client=fake_mqtt),
            "paho.mqtt.client": fake_mqtt,
        }
        with patch.dict(sys.modules, modules):
            bridge_module = importlib.import_module("mqtt_bridge")
        self.bridge_module = bridge_module
        mqtt_patch = patch.object(bridge_module, "mqtt", fake_mqtt)
        mqtt_patch.start()
        self.addCleanup(mqtt_patch.stop)
        self.bridge = bridge_module.MQTTBridge({
            "mqtt_topic": "sip2mqtt", "discovery_prefix": "homeassistant",
            "mqtt_host": "mqtt.example", "mqtt_port": 1883,
            "mqtt_username": "", "mqtt_password": "", "mqtt_tls": False,
        }, self.state)

    def publications(self, topic):
        return [
            (json.loads(item.args[1]), item.kwargs)
            for item in self.client.publish.call_args_list
            if item.args[0] == topic
        ]

    def test_discovery_active_and_last_after_call(self):
        self.bridge.on_connect(None, None, None, SimpleNamespace(is_failure=False), None)
        self.bridge.flush()
        discovery = [
            json.loads(item.args[1])
            for item in self.client.publish.call_args_list
            if item.args[0].endswith("privat_current/config")
        ]
        self.assertEqual(discovery[0]["name"], "Aktueller Anruf an Privat")
        self.assertEqual(discovery[0]["state_topic"], "sip2mqtt/privat/current")
        self.assertEqual(discovery[0]["availability_topic"], "sip2mqtt/status")
        configs = [json.loads(item.args[1]) for item in self.client.publish.call_args_list
                   if item.args[0].endswith("/config")]
        devices = {cfg["unique_id"]: cfg["device"] for cfg in configs}
        self.assertEqual(devices["sip2mqtt/privat/current"], devices["sip2mqtt/privat/last"])
        self.assertNotEqual(devices["sip2mqtt/privat/current"]["identifiers"],
                            devices["sip2mqtt/buero/current"]["identifiers"])
        call = self.state.start("privat", INVITE, "192.0.2.1:5060",
                                "sip:200@pbx", "sip:100@pbx", "abc", "")
        self.bridge.event("call_started", call)
        self.bridge.flush()
        ended = self.state.end("privat", call["event_id"], "sip_disconnected", 487)
        self.bridge.event("call_ended", ended)
        self.bridge.flush()
        current = self.publications("sip2mqtt/privat/current")
        self.assertEqual([msg["state"] for msg, _ in current], ["Keiner", "200", "Keiner"])
        last = self.publications("sip2mqtt/privat/last")[-1][0]
        self.assertEqual(last["state"], "200")
        self.assertEqual(last["attributes"]["raw_invite"], INVITE)
        self.assertEqual(last["attributes"]["status"], "ended")
        events = self.publications("sip2mqtt/privat/event")
        self.assertEqual([msg["event"] for msg, _ in events], ["call_started", "call_ended"])
        self.assertTrue(all(flags == {"qos": 1, "retain": False} for _, flags in events))

    def test_broker_reconnect_republishes_latest_state_and_pending_events(self):
        call = self.state.start("buero", INVITE, "192.0.2.1:5060",
                                "sip:300@pbx", "sip:101@pbx", "def", "")
        self.bridge.event("call_started", call)
        self.bridge.flush()
        self.client.publish.assert_not_called()
        self.bridge.on_connect(None, None, None, SimpleNamespace(is_failure=False), None)
        self.bridge.flush()
        self.assertEqual(self.publications("sip2mqtt/buero/current")[-1][0]["state"], "300")
        self.assertEqual(self.publications("sip2mqtt/buero/event")[0][0]["event"], "call_started")
        self.assertEqual(len(self.bridge.events), 0)

    def test_connection_status_reflects_callbacks_without_credentials(self):
        self.assertEqual(self.bridge.status()["state"], "connecting")
        self.assertEqual(self.bridge.status()["host"], "mqtt.example")
        self.bridge.on_connect_fail(None, None)
        self.assertEqual(self.bridge.status()["state"], "error")
        self.bridge.on_connect(None, None, None, SimpleNamespace(is_failure=False), None)
        self.assertEqual(self.bridge.status()["state"], "connected")
        self.bridge.on_disconnect(None, None, None, "Connection lost", None)
        self.assertEqual(self.bridge.status()["state"], "disconnected")
        self.assertEqual(self.bridge.status()["reason"], "Connection lost")
        self.assertNotIn("password", self.bridge.status())
        self.assertNotIn("username", self.bridge.status())

    def test_history_deletion_republishes_last_call_without_affecting_current(self):
        self.bridge.on_connect(None, None, None, SimpleNamespace(is_failure=False), None)
        call = self.state.start("privat", INVITE, "192.0.2.1:5060",
                                "sip:200@pbx", "sip:100@pbx", "abc", "")
        self.bridge.event("call_started", call)
        self.bridge.flush()
        self.state.history.delete("privat", call["event_id"])
        self.bridge.dirty.update(self.state.sync_deleted())
        self.bridge.flush()
        self.assertEqual(self.publications("sip2mqtt/privat/last")[-1][0]["state"], "Keiner")
        self.assertEqual(self.publications("sip2mqtt/privat/current")[-1][0]["state"], "200")

    def test_missing_broker_does_not_prevent_call_monitor_state(self):
        module = self.bridge_module
        with patch.object(module, "broker_options", side_effect=OSError("unavailable")):
            bridge = module.MQTTBridge(self.bridge.options, self.state)
        self.assertIsNone(bridge.client)
        self.assertEqual(bridge.status()["state"], "error")
        call = self.state.start("privat", INVITE, "192.0.2.1:5060",
                                "sip:200@pbx", "sip:100@pbx", "abc", "")
        bridge.event("call_started", call)
        bridge.flush()
        self.assertEqual(len(bridge.events), 1)


if __name__ == "__main__":
    unittest.main()
