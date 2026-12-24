"""Distribute SIP accounts across isolated PJSUA instances."""

import logging
import multiprocessing
import signal
import time
from multiprocessing.connection import wait
from uuid import uuid4

from runtime_status import registration_state


LOG = logging.getLogger(__name__)
# These capacities match the PJSUA library build, not an application-wide limit.
ACCOUNTS_PER_WORKER = 32
CALLS_PER_WORKER = 32


def worker_configurations(options):
    accounts = options["accounts"]
    for offset in range(0, len(accounts), ACCOUNTS_PER_WORKER):
        # Preserve the configured ports for the first instance. Additional
        # instances let the OS allocate free ports, advertised in SIP contacts.
        yield ({**options, "accounts": accounts[offset:offset + ACCOUNTS_PER_WORKER]},
               options["sip_port"] if offset == 0 else 0)


class WorkerCalls:
    """Forward call events without opening a second history or MQTT connection."""

    def __init__(self, connection):
        self.connection = connection

    def start(self, line, raw, source, remote_uri, local_uri, call_id, contact):
        event_id = uuid4().hex
        self.connection.send(("start", event_id, (line, raw, source, remote_uri,
                                                  local_uri, call_id, contact)))
        return {"event_id": event_id}

    def end(self, line, event_id, reason, code=None, sip_reason=None, end_message=None):
        self.connection.send(("end", (line, event_id, reason, code, sip_reason, end_message)))
        return True


def run_worker(options, port, connection, stop_event):
    # Import PJSUA only inside its own process. Each instance has one main
    # thread for native SIP callbacks and its own transport sockets.
    from sip_monitor import SIPMonitor

    running = True

    def stop(signum, frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    monitor = SIPMonitor(options, WorkerCalls(connection), port)
    parent = multiprocessing.parent_process()
    previous = None
    try:
        monitor.start()
        while running and not stop_event.is_set() and parent.is_alive():
            if monitor.registrations != previous:
                previous = monitor.registrations.copy()
                connection.send(("registrations", previous))
            monitor.poll()
    finally:
        try:
            monitor.stop()
        finally:
            connection.close()


class SIPWorkers:
    """Keep the shared history, MQTT and registration state in the coordinator."""

    def __init__(self, options, state, mqtt):
        self.options = options
        self.state = state
        self.mqtt = mqtt
        self.context = multiprocessing.get_context("spawn")
        self.stop_event = self.context.Event()
        self.processes = []
        self.connections = []
        self.registrations = {account["id"]: registration_state("registering")
                              for account in options["accounts"]}

    def start(self):
        for options, port in worker_configurations(self.options):
            receiver, sender = self.context.Pipe(duplex=False)
            process = self.context.Process(target=run_worker,
                                           args=(options, port, sender, self.stop_event),
                                           daemon=True)
            try:
                process.start()
            except BaseException:
                receiver.close()
                raise
            finally:
                sender.close()
            self.processes.append(process)
            self.connections.append(receiver)
        LOG.info("SIP-Überwachung: %d Konten in %d Prozessen.",
                 len(self.registrations), len(self.processes))

    def handle(self, message):
        kind, *data = message
        if kind == "registrations":
            self.registrations.update(data[0])
        elif kind == "start":
            event_id, arguments = data
            call = self.state.start(*arguments, event_id=event_id)
            self.mqtt.event("call_started", call)
        elif kind == "end":
            call = self.state.end(*data[0])
            if call:
                self.mqtt.event("call_ended", call)

    def drain(self, timeout=0.1):
        if not self.connections:
            time.sleep(timeout)
            return
        ready = wait(self.connections, timeout)
        # Read a bounded batch so broker and status processing cannot be
        # starved by a busy SIP instance.
        for _ in range(256):
            if not ready:
                break
            for connection in ready:
                try:
                    message = connection.recv()
                except (EOFError, OSError):
                    self.connections.remove(connection)
                    connection.close()
                else:
                    self.handle(message)
            ready = wait(self.connections, 0) if self.connections else []

    def poll(self):
        self.drain()
        if any(process.exitcode is not None for process in self.processes):
            # The existing monitor supervisor will restart the coordinator
            # after it has shut down the remaining instances cleanly.
            raise RuntimeError("Ein SIP-Überwachungsprozess wurde beendet.")

    def stop(self):
        self.stop_event.set()
        deadline = time.monotonic() + 10
        try:
            while self.connections and time.monotonic() < deadline:
                self.drain()
                self.mqtt.flush()
        finally:
            for process in self.processes:
                process.join(timeout=max(0, deadline - time.monotonic()))
                if process.is_alive():
                    process.kill()
            for process in self.processes:
                process.join()
                process.close()
            self.processes.clear()
            for connection in self.connections:
                connection.close()
            self.connections.clear()
        # A failed or killed instance may not have reported its final calls.
        for line, active in self.state.active.items():
            for event_id in list(active):
                call = self.state.end(line, event_id, "app_stopped")
                if call:
                    self.mqtt.event("call_ended", call)
