![TeleMQTT-Bridge](assets/TeleMQTT-Bridge.png)

# TeleMQTT-Bridge

TeleMQTT-Bridge is a Home Assistant app that monitors incoming SIP calls and publishes call information over MQTT. It lets you display incoming calls on your Home Assistant dashboards and use them as triggers for automations.

The screenshots in this guide use fictional SIP accounts and example call records.

The app registers with a phone system or SIP provider as an additional endpoint. It signals incoming calls with SIP `180 Ringing` without answering them. When ringing ends, the current-call sensor is cleared, while the call remains available in the call history.

## Installation

You need a Home Assistant installation with Supervisor and app support, an MQTT broker, and at least one SIP account. Both `amd64` and `aarch64` architectures are supported.

[![Add repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FNothof-IT-Solutions%2FTeleMQTT-Bridge)

To add the repository manually:

1. Open **Settings → Apps → Install app** in Home Assistant.
2. Open the menu in the upper-right corner, select **Repositories**, and add `https://github.com/Nothof-IT-Solutions/TeleMQTT-Bridge`.
3. Install and start **TeleMQTT-Bridge**. Home Assistant builds the required container image during installation.
4. Select **Open web UI** and configure your SIP accounts and MQTT connection.
5. Connect the Home Assistant MQTT integration to the same broker and enable MQTT discovery.

Enable **Show in sidebar** to access the administration interface under **Telefonie** directly from Home Assistant. Access is restricted to authenticated Home Assistant administrators.

## Configuration

### SIP accounts and phone system

Your phone system must deliver incoming calls to the endpoint registered by TeleMQTT-Bridge. Depending on the system, you can configure an additional IP phone or add an extension to a ring group. To use an existing SIP account alongside a separate telephone, the registrar must support multiple simultaneous registrations and delivery to multiple contacts.

Open **SIP accounts → Add account** to configure each line you want to monitor. SIP monitoring automatically scales across processes as the number of accounts increases. Capacity depends on available system resources and the SIP provider.

![SIP account configuration](assets/screenshots/sip-accounts.png)

| Setting | Description |
|---|---|
| Line name | Display name used in the administration interface and Home Assistant entities. |
| Line ID | Unique identifier consisting of lowercase letters, digits and underscores. |
| SIP address | Full SIP address of the account (Address of Record), such as `sip:monitor@fritz.box`. |
| Registrar | Address of the registration server, such as `sip:fritz.box`. |
| Username and password | SIP authentication credentials. The username may differ from the SIP address. |
| Transport | UDP, TCP or TLS. |
| Outbound proxy | Optional SIP proxy, for example `sip:pbx.example.org;transport=tls;lr`. |

Keep the line ID consistent after configuration, as it identifies the line in MQTT topics and stored call records.

### MQTT

If a Home Assistant MQTT service is available, leave the broker address blank to obtain the connection details automatically through Supervisor. For an external broker, enter its connection details in the administration interface.

![MQTT broker and discovery settings](assets/screenshots/mqtt-settings.png)

| Setting | Description |
|---|---|
| Broker address | Hostname or IP address of the MQTT broker. Leave blank for automatic discovery. |
| Port | MQTT broker port, typically 1883 for MQTT or 8883 for MQTT over TLS. |
| Username and password | Credentials for the external broker. |
| TLS encryption | Enables an encrypted MQTT connection with certificate verification. |
| MQTT topic prefix | Common prefix for call and status topics. |
| Discovery prefix | Home Assistant MQTT discovery prefix, usually `homeassistant`. |

Keep the configured MQTT topic prefix consistent once Home Assistant has discovered your entities.

### Network

TeleMQTT-Bridge uses host networking so that its SIP contact address is reachable by the phone system.

![SIP network settings](assets/screenshots/network-settings.png)

The default local SIP port is **5068** for UDP and TCP. SIP over TLS uses **5069**. You can change the local SIP port in the administration interface; the first SIP process uses the next port for TLS. Additional SIP processes use automatically assigned free local ports and advertise them in their SIP registrations. The phone system must be able to reach those ports. SIP-TLS server certificates are verified against the system's trusted certificate authorities.

The default maximum ringing duration is 180 seconds. If this limit is reached, the app ends the pending ringing transaction locally with SIP `480`. A cancellation received from the phone system ends the transaction immediately.

Select **Save & apply** to save the settings and apply them to the monitoring process. The SIP monitoring processes restart briefly while the configuration is applied.

### Example configuration (YAML)

You can also configure the app directly in Home Assistant using YAML. This example monitors two lines on different phone systems and uses the MQTT service provided by Supervisor. It sets the MQTT topic prefix to `telemqtt-bridge`.

```yaml
accounts:
  - id: home
    name: Home
    uri: sip:monitor@fritz.box
    registrar: sip:fritz.box
    username: monitor
    password: "SIP-PASSWORD"
    transport: udp
  - id: office
    name: Office
    uri: sip:234567@pbx.example.org
    registrar: sip:pbx.example.org:5061;transport=tls
    username: "234567"
    password: "SIP-PASSWORD"
    transport: tls
    proxy: sip:pbx.example.org:5061;transport=tls;lr
mqtt_host: ""
mqtt_port: 1883
mqtt_username: ""
mqtt_password: ""
mqtt_tls: false
mqtt_topic: telemqtt-bridge
discovery_prefix: homeassistant
sip_port: 5068
ring_timeout: 180
```

Restart the app after editing its YAML configuration.

## Administration

The web interface initially uses your browser's preferred language. You can change it in the sidebar. English, German, Spanish and French are available, and your preference is stored in the browser.

### Status overview

The overview shows the SIP registration status of each line and the MQTT broker connection status. SIP response codes and reason phrases are displayed when registration fails.

Each line shows all currently ringing calls and the most recent incoming call. The overview refreshes every two seconds.

![Status overview showing SIP registration, MQTT connection and calls](assets/screenshots/status-overview.png)

Select a call to inspect its caller and destination, Call-ID, timestamps, received SIP headers and message body. You can copy the full SIP INVITE message and the termination message when available.

![Call information and SIP metadata](assets/screenshots/call-details.png)

![Received SIP headers](assets/screenshots/sip-headers.png)

![Full SIP INVITE message and body](assets/screenshots/sip-message.png)

### Call history

Open **History** to browse the recorded calls, newest first. Filter by line, caller name, phone number or date range. The date filter uses the call's start time in the browser's local time zone and includes both selected dates.

![Call history with caller search, date filters and deletion controls](assets/screenshots/call-history.png)

Phone number searches accept spaces and common separators. Select any call to view the same SIP details available in the status overview.

Use the trash icon to delete an individual call after confirmation. **Delete line history** removes all recorded calls for the selected line, including records outside the current search and date filters.

Call records are stored in the SQLite database at `/data/call_history.sqlite3` and survive app restarts. Records for removed lines remain available in the history.

## Home Assistant devices and entities

MQTT discovery creates a device for each monitored line, with two sensors per device. Open **Settings → Devices & services → MQTT → Devices** to find them.

For a line called Home, the published sensor names and states are as follows. The MQTT sensor labels and idle state use the German text shown below.

| Sensor | While ringing | After the call ends |
|---|---|---|
| `Aktueller Anruf an Home` (current call) | Caller name or phone number | `Keiner` (none) |
| `Letzter Anruf an Home` (last call) | Most recent caller name or phone number | Most recent caller name or phone number |

Call information is available in the sensors' JSON attributes. If multiple calls ring simultaneously, the current-call sensor displays the most recent call that is still ringing. The `active_calls` attribute contains all pending ringing transactions.

The last-call sensor retains its value after the call ends and after an app restart. Deleting the latest record from the history moves the sensor to the next most recent stored call. An empty history results in `Keiner`. Sensor states are republished when MQTT reconnects.

## MQTT interface

The following topics use the example prefix `telemqtt-bridge` and line ID `home`. Replace these values with the prefix and line ID from your configuration.

| Topic | QoS | Retained | Payload |
|---|---:|---|---|
| `telemqtt-bridge/home/current` | 1 | Yes | Current call as JSON containing state and attributes. |
| `telemqtt-bridge/home/last` | 1 | Yes | Most recent stored call as JSON containing state and attributes. |
| `telemqtt-bridge/home/event` | 1 | No | `call_started` or `call_ended` event with call information. |
| `telemqtt-bridge/status` | 1 | Yes | MQTT connection availability (`online` or `offline`). |

The app also publishes retained discovery configuration under the configured discovery prefix. During a temporary MQTT outage, the running process buffers call events in memory and republishes current sensor states upon reconnection.

### Call attributes

| Field | Description |
|---|---|
| `line_id`, `line_name`, `account_uri` | Monitored line and SIP account. |
| `caller`, `from_uri`, `to_uri` | Caller and SIP sender and destination addresses. |
| `request_line`, `request_uri`, `source_address`, `remote_contact`, `transport` | SIP request and connection details. |
| `call_id`, `event_id` | SIP Call-ID and unique call event identifier. |
| `started_at`, `ended_at`, `status`, `end_reason` | Timestamps and ringing transaction status. |
| `sip_status_code`, `sip_reason` | SIP status at termination, when available. |
| `headers`, `body` | All received SIP headers and their values, and the message body (such as SDP). |
| `raw_invite`, `raw_end_message` | Full received INVITE message and termination message, when available. |

Headers such as `p-asserted-identity`, `diversion`, `history-info` and `p-called-party-id` may contain additional caller information, the originally dialed number or forwarding details. The information available depends on the phone system and SIP provider.

### Example automation

This automation creates a persistent Home Assistant notification when an incoming call starts on the Home line.

```yaml
alias: Phone ringing
triggers:
  - trigger: mqtt
    topic: telemqtt-bridge/home/event
    payload: call_started
    value_template: "{{ value_json.event }}"
actions:
  - action: persistent_notification.create
    data:
      title: Incoming call
      message: "{{ trigger.payload_json.caller }} is calling."
```

## Troubleshooting

| Symptom | What to check |
|---|---|
| SIP registration fails | Verify the username, password, SIP address, registrar, transport and optional proxy. Successful registration shows SIP status `200`. |
| Registered successfully, but no incoming calls | Check whether the phone system delivers calls to the registered endpoint or its ring group. |
| MQTT connection fails | Check broker connectivity, address, port, credentials and TLS settings. |
| No devices or entities in Home Assistant | Verify that MQTT discovery is enabled and that Home Assistant and the app use the same broker and discovery prefix. |
| No live data in the overview | Inspect the app logs for startup or connection errors. Stored call records remain accessible. |

SIP and MQTT automatically retry their connections after temporary failures. SIP headers and raw messages may contain personal data and authentication information. Restrict access to the administration interface and MQTT topics to authorized users.

Ending a local ringing transaction only indicates that ringing has stopped at the monitored endpoint. Determining whether the call was answered elsewhere or abandoned by the caller requires corresponding SIP information from the phone system.

## Translations and icons

Administration interface translations are maintained in the language catalog at [`sip2mqtt/sip2mqtt/web/locales.js`](sip2mqtt/sip2mqtt/web/locales.js). To add a language, register its language code and display name, then provide translations for the existing keys. The German source phrases serve as keys and fallback values. Preserve placeholders in curly braces when translating. Home Assistant configuration field translations are maintained in separate YAML files under [`sip2mqtt/translations/`](sip2mqtt/translations/).

The administration interface uses [Microsoft Fluent UI System Icons](https://github.com/microsoft/fluentui-system-icons), distributed with `@fluentui/svg-icons` version 1.1.348 and bundled locally under the [MIT license](sip2mqtt/sip2mqtt/web/FLUENT-ICONS-LICENSE.txt).
