"""TeleMQTT-Bridge application entry point."""

import json
import logging
import os
import signal
import sys
import time
from pathlib import Path

from calls import CallState
from mqtt_bridge import MQTTBridge
from runtime_status import HISTORY_PATH, STATUS_PATH, StatusReporter
from settings import validate
from sip_workers import SIPWorkers


def main(options=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if options is None:
        options = json.loads(Path("/data/options.json").read_text(encoding="utf-8"))
    validate(options)
    state = CallState(options["accounts"], HISTORY_PATH)
    mqtt = MQTTBridge(options, state)
    monitor = SIPWorkers(options, state, mqtt)
    reporter = StatusReporter(
        os.environ.get("TELEMQTT_BRIDGE_STATUS_PATH", STATUS_PATH),
        os.environ.get("TELEMQTT_BRIDGE_STATUS_GENERATION", ""),
    )
    running = True

    def stop(signum, frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    mqtt.start()
    try:
        reporter.update(state, monitor.registrations, mqtt.status())
        monitor.start()
        next_history_sync = 0
        while running:
            monitor.poll()
            current_time = time.monotonic()
            if current_time >= next_history_sync:
                mqtt.dirty.update(state.sync_deleted())
                next_history_sync = current_time + 1
            mqtt.flush()
            reporter.update(state, monitor.registrations, mqtt.status())
    finally:
        try:
            monitor.stop()
        finally:
            mqtt.stop()


if __name__ == "__main__":
    main(json.load(sys.stdin) if "--options-stdin" in sys.argv else None)
