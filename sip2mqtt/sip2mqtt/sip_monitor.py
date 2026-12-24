"""One PJSUA SIP monitoring instance."""

import logging
import time

import pjsua2 as pj

from runtime_status import registration_result, registration_state
from settings import APP_NAME, VERSION
from sip_workers import CALLS_PER_WORKER


LOG = logging.getLogger(__name__)
TRANSPORTS = {"udp": pj.PJSIP_TRANSPORT_UDP, "tcp": pj.PJSIP_TRANSPORT_TCP,
              "tls": pj.PJSIP_TRANSPORT_TLS}


class MonitoredCall(pj.Call):
    def __init__(self, account, call_id):
        super().__init__(account, call_id)
        self.account = account
        self.event_id = None
        self.deadline = time.monotonic() + account.monitor.timeout
        self.end_reason = "sip_disconnected"
        self.finished = False

    def onCallState(self, prm):
        info = self.getInfo()
        if info.state == pj.PJSIP_INV_STATE_DISCONNECTED:
            event = prm.e
            message = None
            if event.type == pj.PJSIP_EVENT_RX_MSG:
                message = event.body.rxMsg.rdata.wholeMsg
            elif (event.type == pj.PJSIP_EVENT_TSX_STATE
                  and event.body.tsxState.type == pj.PJSIP_EVENT_RX_MSG):
                message = event.body.tsxState.src.rdata.wholeMsg
            self.finish(info.lastStatusCode, info.lastReason, message)

    def finish(self, code=None, reason=None, message=None):
        if self.finished:
            return
        self.finished = True
        if self.event_id:
            monitor = self.account.monitor
            call = monitor.state.end(self.account.line, self.event_id,
                                     self.end_reason, code, reason, message)
            if call:
                LOG.info("Anruf beendet: %s (%s)", self.account.line, code)

    def stop_ringing(self, reason):
        self.end_reason = reason
        try:
            op = pj.CallOpParam()
            op.statusCode = 480
            self.hangup(op)
        except pj.Error as error:
            LOG.warning("SIP-Anruf konnte nicht beendet werden: %s", error.info())
            self.finish()
        else:
            self.finish(480, "Temporarily Unavailable")


class MonitoredAccount(pj.Account):
    def __init__(self, monitor, line):
        super().__init__()
        self.monitor = monitor
        self.line = line

    def onRegState(self, prm):
        LOG.info("SIP-Registrierung %s: %s %s", self.line, prm.code, prm.reason)
        try:
            active = self.getInfo().regIsActive
        except pj.Error:
            active = False
        self.monitor.registrations[self.line] = registration_result(
            prm.code, prm.status, active and prm.expiration > 0, prm.reason)

    def onRegStarted(self, prm):
        registration = self.monitor.registrations[self.line]
        if not prm.renew:
            self.monitor.registrations[self.line] = registration_state("unregistered")
        elif registration["state"] != "registered":
            self.monitor.registrations[self.line] = registration_state("registering")

    def onIncomingCall(self, prm):
        call = MonitoredCall(self, prm.callId)
        self.monitor.calls.append(call)
        info = call.getInfo()
        data = self.monitor.state.start(
            self.line, prm.rdata.wholeMsg, prm.rdata.srcAddress,
            info.remoteUri, info.localUri, info.callIdString, info.remoteContact)
        call.event_id = data["event_id"]
        LOG.info("Eingehender Anruf: %s", self.line)
        try:
            op = pj.CallOpParam()
            op.statusCode = 180
            call.answer(op)
        except pj.Error as error:
            LOG.warning("SIP Ringing fehlgeschlagen: %s", error.info())
            call.stop_ringing("signaling_error")


class SIPMonitor:
    def __init__(self, options, state, port):
        self.options = options
        self.state = state
        self.port = port
        self.timeout = options["ring_timeout"]
        self.calls = []
        self.accounts = []
        self.registrations = {
            account["id"]: registration_state("registering") for account in options["accounts"]
        }
        self.endpoint = pj.Endpoint()
        self.created = False

    def start(self):
        self.endpoint.libCreate()
        self.created = True
        config = pj.EpConfig()
        config.uaConfig.userAgent = f"{APP_NAME}/{VERSION}"
        config.uaConfig.threadCnt = 0
        config.uaConfig.mainThreadOnly = True
        config.uaConfig.maxCalls = CALLS_PER_WORKER
        config.logConfig.level = 3
        config.logConfig.consoleLevel = 2
        config.logConfig.msgLogging = 0
        self.endpoint.libInit(config)
        transports = {}
        for protocol in {a["transport"] for a in self.options["accounts"]}:
            transport = pj.TransportConfig()
            transport.port = self.port + (1 if self.port and protocol == "tls" else 0)
            if protocol == "tls":
                transport.tlsConfig.verifyServer = True
                transport.tlsConfig.CaListFile = "/etc/ssl/certs/ca-certificates.crt"
            try:
                transports[protocol] = self.endpoint.transportCreate(TRANSPORTS[protocol], transport)
            except pj.Error as error:
                LOG.warning("SIP-Transport %s konnte nicht gestartet werden.", protocol)
                for account in self.options["accounts"]:
                    if account["transport"] == protocol:
                        self.registrations[account["id"]] = registration_state("error", reason=error.info())
        self.endpoint.libStart()
        self.endpoint.audDevManager().setNullDev()
        for settings in self.options["accounts"]:
            if settings["transport"] not in transports:
                continue
            account = MonitoredAccount(self, settings["id"])
            config = pj.AccountConfig()
            config.idUri = settings["uri"]
            config.regConfig.registrarUri = settings["registrar"]
            config.regConfig.registerOnAdd = False
            config.regConfig.retryIntervalSec = 60
            config.regConfig.firstRetryIntervalSec = 5
            config.sipConfig.transportId = transports[settings["transport"]]
            config.sipConfig.authCreds.append(
                pj.AuthCredInfo("digest", "*", settings["username"], 0, settings["password"]))
            if settings.get("proxy"):
                config.sipConfig.proxies.append(settings["proxy"])
            try:
                account.create(config)
                self.accounts.append(account)
            except pj.Error as error:
                self.registrations[account.line] = registration_state("error", reason=error.info())
                LOG.warning("SIP-Konto %s konnte nicht eingerichtet werden.", account.line)
        for account in self.accounts:
            try:
                account.setRegistration(True)
            except pj.Error as error:
                self.registrations[account.line] = registration_state("error", reason=error.info())
                LOG.warning("SIP-Registrierung für %s konnte nicht gestartet werden.", account.line)

    def poll(self):
        self.endpoint.libHandleEvents(100)
        current_time = time.monotonic()
        for call in self.calls:
            if not call.finished and current_time >= call.deadline:
                call.stop_ringing("ring_timeout")
        self.calls = [call for call in self.calls if not call.finished]

    def stop(self):
        if not self.created:
            return
        for call in self.calls:
            if not call.finished:
                call.stop_ringing("app_stopped")
        self.calls.clear()
        for account in self.accounts:
            try:
                account.shutdown()
            except pj.Error:
                LOG.warning("SIP-Konto konnte nicht sauber abgemeldet werden")
        self.accounts.clear()
        self.endpoint.libDestroy()

