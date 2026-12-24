"""MQTT connection, Home Assistant discovery and state publishing."""

import hashlib
import json
import logging
import os
from collections import deque
from threading import Event, Lock, Thread
from urllib.request import Request, urlopen

import paho.mqtt.client as mqtt

from calls import now
from settings import APP_NAME, VERSION

LOG = logging.getLogger(__name__)


def broker_options(options):
    if options["mqtt_host"]:
        return {
            "host": options["mqtt_host"], "port": options["mqtt_port"],
            "username": options["mqtt_username"], "password": options["mqtt_password"],
            "ssl": options["mqtt_tls"],
        }
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise ValueError("mqtt_host fehlt und der Supervisor ist nicht verfügbar")
    request = Request("http://supervisor/services/mqtt",
                      headers={"Authorization": f"Bearer {token}"})
    with urlopen(request, timeout=10) as response:
        broker = json.load(response)["data"]
    if not broker.get("host"):
        raise ValueError("Kein MQTT-Dienst gefunden. Bitte mqtt_host konfigurieren.")
    return broker


class MQTTBridge:
    def __init__(self, options, state):
        self.options = options
        self.state = state
        self.prefix = options["mqtt_topic"]
        self.discovery_prefix = options["discovery_prefix"]
        self.connected = Event()
        self.refresh = Event()
        self.dirty = set(state.lines)
        self.events = deque()
        self.broker = {}
        self.client = None
        self.stop_event = Event()
        self.retry_thread = None
        self.status_lock = Lock()
        self.connection_status = {
            "state": "connecting",
            "host": options["mqtt_host"] or None,
            "port": options["mqtt_port"] if options["mqtt_host"] else None,
            "tls": options["mqtt_tls"] if options["mqtt_host"] else None,
            "reason": None,
            "changed_at": now(),
        }
        self.setup_client()

    def set_status(self, state, reason=None, **details):
        with self.status_lock:
            changes = {"state": state, "reason": reason, **details}
            if any(self.connection_status.get(key) != value for key, value in changes.items()):
                self.connection_status.update(changes, changed_at=now())

    def status(self):
        with self.status_lock:
            return self.connection_status.copy()

    def setup_client(self):
        try:
            broker = broker_options(self.options)
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
            if broker.get("username"):
                client.username_pw_set(broker["username"], broker.get("password"))
            if broker.get("ssl"):
                client.tls_set()
            client.will_set(self.status_topic, "offline", qos=1, retain=True)
            client.on_connect = self.on_connect
            client.on_disconnect = self.on_disconnect
            client.on_connect_fail = self.on_connect_fail
            client.reconnect_delay_set(1, 60)
            self.broker = broker
            self.client = client
            self.set_status("connecting", host=broker["host"], port=int(broker["port"]),
                            tls=bool(broker.get("ssl")))
            return True
        except (OSError, ValueError, KeyError, TypeError):
            self.client = None
            reason = ("MQTT-Dienst konnte nicht ermittelt werden" if not self.options["mqtt_host"]
                      else "MQTT-Client konnte nicht initialisiert werden")
            self.set_status("error", reason)
            LOG.warning("%s; erneuter Versuch in 30 Sekunden.", reason)
            return False

    @property
    def status_topic(self):
        return f"{self.prefix}/status"

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            self.connected.clear()
            self.set_status("error", str(reason_code))
            LOG.error("MQTT-Verbindung abgelehnt: %s", reason_code)
            return
        LOG.info("MQTT verbunden")
        self.set_status("connected")
        self.refresh.set()
        self.connected.set()

    def on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.connected.clear()
        self.set_status("disconnected", str(reason_code))
        LOG.info("MQTT getrennt: %s", reason_code)

    def on_connect_fail(self, client, userdata):
        self.connected.clear()
        self.set_status("error", "Broker nicht erreichbar; erneuter Verbindungsversuch folgt")

    def start(self):
        if self.client is None or not self.start_client():
            self.retry_thread = Thread(target=self.retry_setup, daemon=True)
            self.retry_thread.start()

    def start_client(self):
        try:
            self.client.connect_async(self.broker["host"], int(self.broker["port"]), 60)
            self.client.loop_start()
            return True
        except (OSError, ValueError):
            self.client = None
            self.set_status("error", "MQTT-Client konnte nicht gestartet werden")
            return False

    def retry_setup(self):
        while not self.stop_event.wait(30):
            if self.setup_client():
                if self.stop_event.is_set() or self.start_client():
                    return

    def publish(self, topic, payload, retain=True):
        data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        result = self.client.publish(topic, data, qos=1, retain=retain)
        return result.rc == mqtt.MQTT_ERR_SUCCESS

    def event(self, event_type, call):
        self.dirty.add(call["line_id"])
        self.events.append((f'{self.prefix}/{call["line_id"]}/event',
                            {"event": event_type, **call}))

    def discovery(self, line, kind):
        account = self.state.lines[line]
        # A configurable MQTT prefix identifies the installation on a shared broker.
        # Keep discovery topics and entity IDs stable for installed Home Assistant systems.
        unique_id = f"{self.prefix}/{line}/{kind}"
        node = hashlib.sha256(self.prefix.encode()).hexdigest()[:16]
        object_id = f"{line}_{kind}"
        topic = f"{self.prefix}/{line}/{kind}"
        name = "Aktueller" if kind == "current" else "Letzter"
        config = {
            "name": f'{name} Anruf an {account["name"]}',
            "unique_id": unique_id,
            "device": {"identifiers": [f"telemqtt-bridge:{node}:{line}"],
                       "name": f"{APP_NAME} · {account['name']}",
                       "model": APP_NAME, "sw_version": VERSION},
            "default_entity_id": f"sensor.sip2mqtt_{line}_{kind}",
            "state_topic": topic,
            "value_template": "{{ value_json.state }}",
            "json_attributes_topic": topic,
            "json_attributes_template": "{{ value_json.attributes | tojson }}",
            "icon": "mdi:phone-ring" if kind == "current" else "mdi:phone-log",
        }
        if kind == "current":
            config["availability_topic"] = self.status_topic
        return self.publish(
            f"{self.discovery_prefix}/sensor/sip2mqtt_{node}/{object_id}/config", config)

    def flush(self):
        if not self.connected.is_set():
            return
        if self.refresh.is_set():
            self.refresh.clear()
            self.dirty.update(self.state.lines)
            for line in self.state.lines:
                for kind in ("last", "current"):
                    if not self.discovery(line, kind):
                        self.refresh.set()
                        return
            for line in list(self.dirty):
                if not self.publish_line(line):
                    self.refresh.set()
                    return
            if not self.publish(self.status_topic, "online"):
                self.refresh.set()
                return
        while self.events:
            topic, payload = self.events[0]
            if not self.publish(topic, payload, retain=False):
                return
            self.events.popleft()
        for line in list(self.dirty):
            if not self.publish_line(line):
                return

    def publish_line(self, line):
        for kind in ("current", "last"):
            if not self.publish(f"{self.prefix}/{line}/{kind}", self.state.payload(line, kind)):
                return False
        self.dirty.discard(line)
        return True

    def stop(self):
        self.stop_event.set()
        if self.retry_thread is not None:
            self.retry_thread.join(timeout=12)
        if self.client is None:
            return
        if self.connected.is_set():
            self.flush()
            message = self.client.publish(self.status_topic, "offline", qos=1, retain=True)
            try:
                message.wait_for_publish(timeout=3)
            except RuntimeError:
                LOG.warning("MQTT-Status konnte nicht bestätigt werden")
        self.client.disconnect()
        self.client.loop_stop()
