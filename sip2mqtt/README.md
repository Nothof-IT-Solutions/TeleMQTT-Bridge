# TeleMQTT-Bridge

TeleMQTT-Bridge verbindet eingehende SIP-Anrufe mit Home Assistant über MQTT. Die App registriert SIP-Konten ohne feste Kontenbegrenzung und erkennt Anrufe, während die Telefonanlage weiterhin für die Gesprächsvermittlung zuständig ist.

Für jede Leitung werden automatisch zwei Sensoren erstellt:

- **Aktueller Anruf an <Leitungsname>**
- **Letzter Anruf an <Leitungsname>**

Das integrierte Webinterface zeigt die SIP-Registrierungen, den MQTT-Verbindungsstatus und die aktuelle Anrufsituation. Die durchsuchbare Anrufhistorie enthält alle gespeicherten Anrufe einschließlich der vollständigen verfügbaren SIP-Nachrichten.

Nach der Installation die App starten, **Weboberfläche öffnen** wählen und die SIP-Konten sowie die MQTT-Verbindung einrichten.

Die vollständige Anleitung zur Einrichtung und MQTT-Schnittstelle befindet sich im Reiter **Dokumentation**.
