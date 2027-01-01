# TeleMQTT-Bridge

TeleMQTT-Bridge ist eine App für Home Assistant, die eingehende Telefonanrufe über SIP erkennt und über MQTT bereitstellt. Damit lassen sich Anrufe in Home Assistant anzeigen oder als Auslöser für Automatisierungen verwenden.

Die App registriert sich an einer Telefonanlage oder bei einem SIP-Anbieter als zusätzliches Endgerät. Sie signalisiert eingehende Anrufe mit SIP 180 Ringing und nimmt keine Gespräche an. Sobald die Klingeltransaktion beendet ist, wird der aktuelle Anruf zurückgesetzt. Die Anrufdaten bleiben in der Historie erhalten.

## Installation

Vorausgesetzt werden Home Assistant mit Supervisor und App-Unterstützung, ein MQTT-Broker sowie mindestens ein SIP-Konto. Die App unterstützt amd64 und aarch64.

[![Repository in Home Assistant hinzufügen](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FNothof-IT-Solutions%2FTeleMQTT-Bridge)

Alternativ lässt sich das Repository manuell im App-Store hinzufügen.

1. In Home Assistant **Einstellungen → Apps → App installieren** öffnen.
2. Im Menü oben rechts **Repositories** wählen und `https://github.com/Nothof-IT-Solutions/TeleMQTT-Bridge` hinzufügen.
3. **TeleMQTT-Bridge** installieren und starten. Home Assistant baut das benötigte Image bei der Installation.
4. **Weboberfläche öffnen** wählen und die SIP-Konten sowie die MQTT-Verbindung einrichten.
5. In Home Assistant die MQTT-Integration mit demselben Broker verbinden und die automatische Erkennung (MQTT Discovery) aktivieren.

Über **In Seitenleiste anzeigen** lässt sich die Administration unter dem Eintrag **Telefonie** direkt aus der Home-Assistant-Navigation öffnen. Der Zugriff erfolgt über die Home-Assistant-Anmeldung für Administratoren.

## Einrichtung

### Telefonanlage und SIP-Konten

Die Telefonanlage muss Anrufe an das von TeleMQTT-Bridge registrierte Endgerät zustellen. Je nach Anlage kann dafür ein zusätzliches IP-Telefon eingerichtet oder eine Nebenstelle in eine Rufgruppe aufgenommen werden. Soll ein bestehendes SIP-Konto gleichzeitig mit einem anderen Telefon genutzt werden, muss der Registrar parallele Registrierungen und die Zustellung an mehrere Kontakte unterstützen.

Unter **SIP-Konten → Konto hinzufügen** wird für jede zu überwachende Leitung ein Konto angelegt. Die SIP-Überwachung verteilt die Konten automatisch auf mehrere Prozesse. Die Kapazität hängt von den verfügbaren Systemressourcen und dem SIP-Anbieter ab.

| Einstellung | Bedeutung |
|---|---|
| Leitungsname | Anzeigename, der in der Oberfläche und den Home-Assistant-Entitäten erscheint. |
| Leitungs-ID | Eindeutige technische Kennung aus Kleinbuchstaben, Zahlen und Unterstrichen. |
| SIP-Adresse | Vollständige SIP-Adresse des Kontos (Address of Record), beispielsweise `sip:monitor@fritz.box`. |
| Registrar | Adresse des Registrierungsservers, beispielsweise `sip:fritz.box`. |
| Benutzername und Passwort | Anmeldedaten für die SIP-Authentifizierung. Der Benutzername kann von der SIP-Adresse abweichen. |
| Transport | UDP, TCP oder TLS. |
| Ausgehender Proxy | Optionaler SIP-Proxy, beispielsweise `sip:pbx.example.org;transport=tls;lr`. |

Die Leitungs-ID sollte dauerhaft beibehalten werden, da sie in den MQTT-Topics und der Anrufhistorie verwendet wird.

### MQTT

Ist ein MQTT-Dienst in Home Assistant verfügbar, kann die Broker-Adresse leer bleiben. Die Verbindungsdaten werden dann über den Supervisor bezogen. Für einen externen Broker lassen sich Host, Port, Zugangsdaten und TLS in der Administration hinterlegen.

| Einstellung | Bedeutung |
|---|---|
| Broker-Adresse | Hostname oder IP-Adresse des MQTT-Brokers. Leer für die automatische Ermittlung. |
| Port | MQTT-Port des Brokers, üblicherweise 1883 oder 8883 bei TLS. |
| Benutzername und Passwort | Zugangsdaten zum externen MQTT-Broker. |
| TLS-Verschlüsselung | Aktiviert eine verschlüsselte MQTT-Verbindung mit Zertifikatsprüfung. |
| MQTT-Topic-Präfix | Gemeinsamer Präfix für die Anruf- und Status-Topics. |
| Discovery-Präfix | Präfix für MQTT Discovery in Home Assistant, üblicherweise `homeassistant`. |

Der MQTT-Topic-Präfix sollte nach Einrichtung der Entitäten beibehalten werden.

### Netzwerk

TeleMQTT-Bridge verwendet das Hostnetzwerk, damit die SIP-Kontaktadresse für die Telefonanlage erreichbar ist.

UDP und TCP verwenden standardmäßig Port **5068**, SIP über TLS Port **5069**. Der lokale SIP-Port lässt sich in der Oberfläche ändern. Der erste SIP-Prozess verwendet für TLS den darauffolgenden Port. Weitere SIP-Prozesse verwenden automatisch freie lokale Ports, die sie in ihrer SIP-Registrierung bekannt geben. Diese Ports müssen für die Telefonanlage erreichbar sein. Bei SIP-TLS werden Serverzertifikate gegen die System-CAs geprüft.

Die maximale Klingeldauer beträgt standardmäßig 180 Sekunden. Nach Ablauf beendet die App eine offene Klingeltransaktion lokal mit SIP 480. Bei einem regulären Abbruch durch die Telefonanlage wird der Anruf sofort beendet.

Mit **Speichern & anwenden** werden die Einstellungen in der App-Konfiguration gespeichert und vom Überwachungsprozess übernommen. Dabei werden die SIP-Überwachungsprozesse kurz neu gestartet.

### Beispielkonfiguration (YAML)

Die Einstellungen können auch direkt in der Home-Assistant-App-Konfiguration gepflegt werden. Das folgende Beispiel zeigt zwei Leitungen an unterschiedlichen Telefonanlagen sowie die automatische MQTT-Ermittlung. Für das Beispiel wurde der MQTT-Präfix `telemqtt-bridge` gewählt.

```yaml
accounts:
  - id: privat
    name: Privat
    uri: sip:monitor@fritz.box
    registrar: sip:fritz.box
    username: monitor
    password: "SIP-PASSWORT"
    transport: udp
  - id: buero
    name: Büro
    uri: sip:234567@pbx.example.org
    registrar: sip:pbx.example.org:5061;transport=tls
    username: "234567"
    password: "SIP-PASSWORT"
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

Nach Änderungen an der YAML-Konfiguration muss die App neu gestartet werden.

## Administration

### Statusübersicht

Die Übersicht zeigt die SIP-Registrierung jeder Leitung und den Verbindungsstatus des MQTT-Brokers. Zu fehlerhaften Registrierungen sind der SIP-Antwortcode und die Statusmeldung einsehbar.

Pro Leitung werden alle aktuell klingelnden Anrufe und der zuletzt eingegangene Anruf angezeigt. Die Seite aktualisiert sich alle zwei Sekunden.

Durch Anklicken eines Anrufs öffnet sich die Detailansicht mit Anrufer, Ziel, Call-ID, Zeitstempeln, sämtlichen empfangenen SIP-Headern und dem Nachrichteninhalt. Die vollständige INVITE-Nachricht und eine gegebenenfalls empfangene Abschlussnachricht können kopiert werden.

### Anrufhistorie

Unter **Historie** werden die gespeicherten Anrufe in absteigender Reihenfolge angezeigt. Die Liste lässt sich nach Leitung, Anrufername, Rufnummer und Datum filtern. Die Datumsangaben beziehen sich auf den Anrufbeginn in der lokalen Zeitzone des Browsers. Beide ausgewählten Tage sind im Suchbereich enthalten.

Die Rufnummernsuche akzeptiert Leerzeichen und gängige Trennzeichen. Der Zugriff auf die vollständigen SIP-Informationen erfolgt wie in der Statusübersicht durch Anklicken eines Eintrags.

Das Papierkorb-Symbol löscht nach Bestätigung einen einzelnen Anruf. Über **Leitungshistorie löschen** werden sämtliche gespeicherten Anrufe der ausgewählten Leitung gelöscht, einschließlich der Einträge außerhalb des aktuellen Such- und Datumsfilters.

Die Anrufdaten liegen in der SQLite-Datenbank `/data/call_history.sqlite3` und bleiben bei App-Neustarts erhalten. Auch die Historie entfernter Leitungen bleibt verfügbar.

## Entitäten in Home Assistant

MQTT Discovery legt für jede Leitung zwei Sensoren an. Für eine Leitung mit dem Namen Privat sind dies beispielsweise:

| Entität | Während des Klingelns | Nach Anrufende |
|---|---|---|
| Aktueller Anruf an Privat | Name oder Rufnummer des Anrufers | `Keiner` |
| Letzter Anruf an Privat | Name oder Rufnummer des letzten Anrufers | Name oder Rufnummer des letzten Anrufers |

Die Anrufinformationen sind als JSON-Attribute der Sensoren verfügbar. Bei parallelen Anrufen zeigt der aktuelle Sensor den zuletzt eingegangenen, noch klingelnden Anruf. Das Attribut `active_calls` enthält alle laufenden Klingeltransaktionen.

Der letzte Anruf bleibt nach Anrufende und App-Neustart verfügbar. Wird er aus der Historie gelöscht, rückt der nächste verbliebene Anruf nach. Ist die Historie leer, zeigt der Sensor `Keiner`. Bei einem Ausfall der MQTT-Verbindung aktualisiert sich der Zustand nach der nächsten Verbindung.

## MQTT-Schnittstelle

Im Folgenden wird der Beispielpräfix `telemqtt-bridge` und die Leitungs-ID `privat` verwendet. Bei einem anderen konfigurierten Präfix ändern sich die Topics entsprechend.

| Topic | QoS | Retain | Inhalt |
|---|---:|---|---|
| `telemqtt-bridge/privat/current` | 1 | Ja | Aktueller Anruf als JSON mit Zustand und Attributen. |
| `telemqtt-bridge/privat/last` | 1 | Ja | Letzter gespeicherter Anruf als JSON mit Zustand und Attributen. |
| `telemqtt-bridge/privat/event` | 1 | Nein | Ereignis `call_started` oder `call_ended` mit Anrufinformationen. |
| `telemqtt-bridge/status` | 1 | Ja | Verfügbarkeit der MQTT-Anbindung (`online` oder `offline`). |

Die Discovery-Konfiguration wird ebenfalls mit Retain unter dem eingestellten Discovery-Präfix veröffentlicht. Bei einem vorübergehenden Verbindungsabbruch puffert der laufende Prozess Ereignisse im Arbeitsspeicher und sendet nach Wiederverbindung die aktuellen Sensorzustände.

### Anrufattribute

| Feld | Inhalt |
|---|---|
| `line_id`, `line_name`, `account_uri` | Überwachte Leitung und SIP-Konto. |
| `caller`, `from_uri`, `to_uri` | Anrufer und SIP-Absender bzw. Zieladresse. |
| `request_line`, `request_uri`, `source_address`, `remote_contact`, `transport` | SIP-Anfrage und Verbindungsdaten. |
| `call_id`, `event_id` | SIP-Call-ID und eindeutige Kennung des Anrufereignisses. |
| `started_at`, `ended_at`, `status`, `end_reason` | Zeitstempel und Zustand der Klingeltransaktion. |
| `sip_status_code`, `sip_reason` | SIP-Status beim Abschluss, sofern verfügbar. |
| `headers`, `body` | Sämtliche empfangenen SIP-Header mit ihren Werten und Nachrichteninhalt (zum Beispiel SDP). |
| `raw_invite`, `raw_end_message` | Vollständige empfangene INVITE- und gegebenenfalls Abschlussnachricht. |

Header wie `p-asserted-identity`, `diversion`, `history-info` oder `p-called-party-id` können zusätzliche Angaben zum Anrufer, zur angerufenen Rufnummer oder zu Weiterleitungen enthalten. Die verfügbaren Daten hängen von der Telefonanlage und dem SIP-Anbieter ab.

### Automatisierung für eingehende Anrufe

Das folgende Beispiel erzeugt beim Beginn eines eingehenden Anrufs auf der Leitung Privat eine Benachrichtigung in Home Assistant.

```yaml
alias: Telefon klingelt
triggers:
  - trigger: mqtt
    topic: telemqtt-bridge/privat/event
    payload: call_started
    value_template: "{{ value_json.event }}"
actions:
  - action: persistent_notification.create
    data:
      title: Eingehender Anruf
      message: "{{ trigger.payload_json.caller }} ruft an."
```

## Betrieb und Fehlersuche

| Beobachtung | Prüfen |
|---|---|
| SIP-Registrierungsfehler | Benutzername, Passwort, SIP-Adresse, Registrar, Transport und gegebenenfalls Proxy. Bei Erfolg wird SIP-Status 200 angezeigt. |
| Registrierung erfolgreich, aber keine Anrufe | Prüfen, ob die Telefonanlage Anrufe an das registrierte Endgerät oder die zugehörige Rufgruppe weiterleitet. |
| MQTT-Verbindungsfehler | Erreichbarkeit, Broker-Adresse, Port, Zugangsdaten und TLS-Einstellung kontrollieren. |
| Keine Entitäten in Home Assistant | MQTT-Integration und Discovery-Präfix prüfen. Der Broker muss mit TeleMQTT-Bridge übereinstimmen. |
| Keine Live-Daten in der Übersicht | Den App-Log auf Start- oder Verbindungsfehler prüfen. Die gespeicherten Anrufe bleiben weiterhin einsehbar. |

SIP und MQTT versuchen nach vorübergehenden Verbindungsfehlern automatisch erneut, eine Verbindung herzustellen. SIP-Header und rohe Nachrichten können personenbezogene Daten und Authentifizierungsinformationen enthalten. Der Zugriff auf die Administration und die MQTT-Topics sollte auf die vorgesehenen Benutzer beschränkt werden.

Ein Abbruch der lokalen Klingeltransaktion lässt allein noch keinen Schluss zu, ob der Anruf an einem anderen Telefon angenommen oder vom Anrufer beendet wurde. Diese Unterscheidung ist nur möglich, wenn die Telefonanlage entsprechende SIP-Informationen liefert.
