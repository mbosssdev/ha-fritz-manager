# FRITZ! Manager für Home Assistant

Netzwerkgeräte der FRITZ!Box in Home Assistant sehen, **umbenennen** und ihren
**Internetzugang sperren oder freigeben**. Läuft neben der offiziellen
Integration „FRITZ!Box Tools“ und ersetzt sie nicht.

> Getestet mit einer simulierten FRITZ!Box; Geräteliste und Umbenennen auch mit
> einer FRITZ!Box 6660 Cable (FRITZ!OS 8.51). Probiere Sperren zuerst mit einem
> unwichtigen Gerät aus.

## Funktionen

Für jedes Gerät, das online ist oder es seit der Einrichtung einmal war:

- **Internetzugang** (Schalter): ein = erlaubt, aus = gesperrt
- **Zugangsprofil** (Auswahl), auch eigene Profile aus der FRITZ!Box
- **Priorisiert** (anfangs deaktiviert): Gerät bei voller Leitung bevorzugen
- **Online** mit IP, MAC, Verbindungsart, WLAN-Name und Mesh-Zugangspunkt
- **Verbindungsgeschwindigkeit** (anfangs deaktiviert)
- **Aufwecken** (Wake on LAN) bei Geräten am Kabel

Für die FRITZ!Box:

- **Neues Gerät**: Ereignis, sobald ein unbekanntes Gerät auftaucht
- Geräte online, Geräte ohne Internet (mit Namen), WLAN-Kanäle
- Wecker der FRITZ!Box ein- und ausschalten
- FTP-Server und Netzlaufwerk (SMB) im Heimnetz ein- und ausschalten
- Verpasste Anrufe heute, wenn der Benutzer die Anrufliste sehen darf

Aktionen, nur für Administratoren:

| Aktion | Wirkung |
|---|---|
| `fritz_manager.rename_device` | Gerät direkt in der FRITZ!Box umbenennen |
| `fritz_manager.set_internet_access` | Ein oder mehrere Geräte sperren oder freigeben |
| `fritz_manager.get_devices` | Liste aller bekannten Geräte, auch offline |
| `fritz_manager.get_calls` | Anrufliste |
| `fritz_manager.get_capabilities` | Alles, was diese FRITZ!Box per TR-064 anbietet |
| `fritz_manager.read_web` | Geräteliste oder Geräteformular aus der Weboberfläche lesen |
| `fritz_manager.read` | Beliebigen Wert auslesen, Geheimes wird verdeckt |

WLAN schalten, Neustart, Durchsatz und Portfreigaben bietet schon die
offizielle Integration „FRITZ!Box Tools“.

## Installation

1. Im Marketplace (früher HACS) dieses Repository als eigenes Repository vom
   Typ „Integration“ hinzufügen und herunterladen. Alternativ den Ordner
   `custom_components/fritz_manager` nach `/config/custom_components/` kopieren.
2. Home Assistant neu starten.
3. In der FRITZ!Box unter **System > FRITZ!Box-Benutzer** einen eigenen Benutzer
   mit der Berechtigung **FRITZ!Box Einstellungen** anlegen. Zugang aus dem
   Internet braucht er nicht.
4. Unter **Heimnetz > Netzwerk > Netzwerkeinstellungen** muss der Zugriff für
   Anwendungen erlaubt sein.
5. **Einstellungen > Geräte & Dienste > Integration hinzufügen > FRITZ! Manager**.

## Sicherheit

- Alle Schalter, Profile und Aktionen sind Administratoren vorbehalten.
  Automationen dürfen sie auch bedienen.
- Home Assistant selbst lässt sich nicht sperren, sonst wäre der Fernzugriff weg.
- Vor jeder Sperre wird die aktuelle IP-Adresse des Geräts neu abgefragt, damit
  nicht das falsche Gerät getroffen wird.
- Danach wird geprüft, ob die Änderung wirkt. Wenn nicht, erscheint ein Fehler.
- Portfreigaben, Passwörter und das Zurücksetzen der FRITZ!Box sind absichtlich
  nicht enthalten.

## Grenzen

- `read_web` nutzt die nicht dokumentierte Weboberfläche. Nach einem Update von
  FRITZ!OS kann es ausfallen.
- Meldet die FRITZ!Box keinen Zugangsstatus, zeigt der Schalter „Unbekannt“.
- Ein Zugangsprofil kann ein Gerät weiter sperren, obwohl der Schalter es
  freigeben soll. Das wird als Fehler gemeldet.
- Verlangt die FRITZ!Box eine Bestätigung am Gerät, muss die Änderung in ihrer
  Oberfläche gemacht werden.
- Die Verbindung ist verschlüsselt, das selbst erstellte Zertifikat der
  FRITZ!Box wird aber nicht geprüft.

## Tests

```
pip install pytest-homeassistant-custom-component fritzconnection
pytest
```
