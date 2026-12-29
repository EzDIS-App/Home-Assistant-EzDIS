# EzDIS EV chargers for Home Assistant

[![Validate](https://github.com/EzDIS-App/Home-Assistant-EzDIS/actions/workflows/validate.yml/badge.svg)](https://github.com/EzDIS-App/Home-Assistant-EzDIS/actions/workflows/validate.yml)
[![CI](https://github.com/EzDIS-App/Home-Assistant-EzDIS/actions/workflows/ci.yml/badge.svg)](https://github.com/EzDIS-App/Home-Assistant-EzDIS/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/EzDIS-App/Home-Assistant-EzDIS)](https://github.com/EzDIS-App/Home-Assistant-EzDIS/releases)
[![License: MIT](https://img.shields.io/github/license/EzDIS-App/Home-Assistant-EzDIS)](LICENSE)

[![Open your Home Assistant instance and open a repository inside HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=EzDIS-App&repository=Home-Assistant-EzDIS&category=integration)

Live data of the EV chargers of an EzDIS or EzGYM account in Home Assistant. One request brings every charger of the
account. Optionally, Home Assistant also sends the readings of the home meter (grid power, solar) for the real cost of
the energy of each charge.

[Deutsch weiter unten](#deutsch)

## What you get

One device per charger, with:

| Entity | Type | Notes |
| --- | --- | --- |
| Status | sensor (enum) | available, charging, paused, fault, offline… |
| Total energy | sensor, kWh, `total_increasing` | Sum of every charge of the charger. Always grows. Use it in the Energy dashboard. |
| Energy this month | sensor, kWh | Current month in the account's time zone (for the German THG quota). |
| Energy last month | sensor, kWh, `total` | The previous calendar month in the account's time zone, for the THG quota declared early in the month. Attribute `month` (`YYYY-MM`). A charge that crosses the change of month counts in the month it started. |
| Meter reading | sensor, kWh, diagnostic | The charger's own meter register, when it reports one. Not for statistics. |
| Cost this month | sensor, monetary, `total` | What the paid charges that started this month cost, with VAT, invoiced or not, in the account's currency (QR orders and paying customers' cards). Back to 0 on the 1st (`last_reset`). |
| Cost this month (net) | sensor, monetary, `total` | The same without VAT (the rate of each invoice, or the account's energy tax). |
| Collected this month | sensor, monetary, `total` | What already came in from those charges: the QR payment and the paid part of each invoice (partial payments prorated). |
| Collected this month (net) | sensor, monetary, `total` | The same without VAT. |
| Cost last month, Collected last month (and their net versions) | sensor, monetary, `total` | The same four amounts for the previous month. |

And per connector:

| Entity | Type | Notes |
| --- | --- | --- |
| Plugged in | binary_sensor (plug) | Unknown while the charger is offline. |
| Connector status | sensor (enum) | OCPP status of the connector. |
| Charge energy | sensor, kWh | Charge in progress; 0 between charges. |
| Charge cost | sensor, monetary | Provisional cost of the charge in progress, in its currency. |
| Charging power | sensor, kW | |
| Charging by | sensor | Customer or staff name, or the vehicle make and model; «QR» or «Unknown». Plates and card numbers are never sent. If the token was created without «Show who is charging», it only says «Occupied». |

With the energy cost switched on in the app (**EV Chargers › General settings**), each charger also has:

| Entity | Type | Notes |
| --- | --- | --- |
| Energy cost of last charge | sensor, monetary | What the electricity of the last finished charge cost you, not what the customer pays. |
| Solar energy of last charge | sensor, kWh | How much of it came from your panels. |
| Energy cost this month (and net) | sensor, monetary, `total` | The electricity of this month's charges, with and without VAT. |
| Solar energy this month | sensor, kWh | |

And there is one device for the account:

| Entity | Type | Notes |
| --- | --- | --- |
| Energy price now | sensor, currency/kWh | Attributes `next_prices` and `cheapest_window`. |
| Spot price now | sensor, currency/kWh | Market price; unknown with a fixed price contract. |
| Cheapest window | sensor (timestamp) | When it starts; the end and the average price are attributes. |
| Cheap hour now | binary_sensor | On inside the cheapest window. |
| Home meter: last reading | sensor (timestamp), diagnostic | When EzDIS got the last reading of the home meter. |

Free charges, «Card only, no charge», staff charges and what was paid with prepaid balance are not counted in the
money entities; roaming (OCPI) charges are left out for now. An amount in a currency without an exchange rate is not
added: its currency is listed in the `left_out_currencies` attribute. Disable the version (gross or net) you do not
need. Every entity has its own icon, and the status icons change with the state (charging, paused, fault, offline…).
Colours belong to each dashboard card.

There are no switches or commands: the integration cannot start, stop or change anything on the chargers. The only
thing it sends is the home meter, if you set it up (**Configure › Home meter**): every minute the last value of the grid
power sensor (with sign, or import and export, or energy counters) and optionally the solar production.

### Home meter

Under **Configure › Home meter**. Choose one of these for the grid:

- **Grid power (with sign)**: one sensor in W or kW, positive while the house takes energy from the grid and negative
  while it feeds in. If yours works the other way round, tick **Invert sign**.
- **Grid import power** and **Grid export power**: when the meter has one sensor for each.
- **Grid import energy** and **Grid export energy**: counters in kWh or Wh, only if there is no power sensor.

**Solar production** is optional. **Chargers** are the ones behind this meter; leave it empty for all of them.

### Automation examples

Entity ids depend on the name of your charger and on the language: pick yours in the editor.

```yaml
# Tell me when a charger reports a fault
triggers:
  - trigger: state
    entity_id: sensor.garage_status
    to: fault
actions:
  - action: notify.notify
    data:
      message: The garage charger reports a fault.
```

```yaml
# Remind me to plug in when the cheap hours start
triggers:
  - trigger: state
    entity_id: binary_sensor.company_ezdis_net_cheap_hour_now
    to: "on"
conditions:
  - condition: state
    entity_id: binary_sensor.garage_plugged_in
    state: "off"
actions:
  - action: notify.notify
    data:
      message: Cheap energy now, and the car is not plugged in.
```

## Install

Needs Home Assistant 2025.12 or later.

1. In the EzDIS app open **EV Chargers › General settings › Home Assistant** and create a token. Copy it: it is shown
   only once.
2. Install the integration, one of these ways, and restart Home Assistant:
   - **Marketplace (Home Assistant 2026.11 or later):** **Settings › Marketplace**, search for **«EzDIS EV chargers»**
     and install it.
   - **HACS (earlier versions):** search for **«EzDIS EV chargers»** in HACS, or press the button at the top of this page.
     No custom repository is needed.
   - **By hand:** in the app, on the same screen, **Download the integration (.zip)** and copy the `ezdis` folder
     (inside `custom_components` in the zip) into the `config/custom_components` folder of your Home Assistant. On
     Home Assistant OS the File editor, Studio Code Server and SSH add-ons show that folder as `homeassistant`: it is
     the one with `configuration.yaml`. New versions are not announced this way; installing it later from the
     Marketplace or HACS keeps the entities and their history.
3. **Settings › Devices & services › Add integration › EzDIS EV chargers**. Enter the account address (the one you use to open
   the app, for example `company.ezdis.net`) and the token.

## How often it updates

With **Adjust the interval automatically** (on by default, under **Configure**) the integration asks every 15 seconds
while a vehicle is plugged in or charging on a connected charger, and every 2 minutes when everything is free, offline
or faulted. While there is activity, a change of state shows up in Home Assistant within 15 seconds; when everything is
idle, a newly plugged-in vehicle can take up to 2 minutes to appear.

The interval you choose (5 to 1800 seconds, default 15) is always the minimum: choose 60 and it asks every 60 seconds
even while charging; choose 5 and the server's 15 seconds apply while charging. **Interval when nothing is plugged
in** (120 to 1800 seconds, default 120) is the one used when everything is free: with 15 and 900 it asks every 15
seconds while charging and every 15 minutes when idle. With automatic adjustment off, your interval is used all the
time. When nothing changed since the last answer the server replies `304 Not Modified` and
nothing is downloaded again.

The kWh of a charge move as often as the charger sends readings (its sending interval, usually 10 to 60 seconds, is in
the charger's configuration in the app). Polling faster than that does not make the data fresher.

If the service is busy or paused it answers with `Retry-After` and the integration waits that long (never more than
30 minutes); if it is down, it waits twice your interval each time (up to 5 minutes, and never sooner than the current
interval) and the entities become unavailable until it answers again. If the token is revoked, or its user can no
longer see the chargers, Home Assistant asks for a new token. A suspended account makes the entities unavailable
without asking for a token, and is asked again every 15 minutes.

A custom **API URL** (in the collapsed **Advanced: own server** section of the setup form) must use `https://`. Plain `http://` is accepted only for `localhost` or a
literal private IP address (a test server at home); for any other name tick **Accept unencrypted http**.

## Change the token or the server

**Settings › Devices & services › EzDIS EV chargers › ⋮ › Reconfigure** takes a new token (leave it empty to keep the
current one) or a different server, without removing the integration or losing the entity history. The account
address cannot change: for another account, add the integration again. The polling intervals are under **Configure**.

## Troubleshooting

- **«The token is invalid»**: create a new token in the app (**EV Chargers › General settings › Home Assistant**). A revoked
  token, or a user that can no longer view the chargers, makes Home Assistant ask for a new one by itself.
- **«No account with that address»**: enter the address you open the app with, for example `company.ezdis.net`, not
  `www.ezdis.net`.
- **Entities unavailable**: the charger is not in the last answer, the service could not be reached, or the account is
  suspended. The reason is on the integration card.
- **Debug log**: on the integration page, **Enable debug logging**, reproduce the problem, then disable it to download
  the log.
- **Diagnostics**: on the integration page, **⋮ › Download diagnostics**. The file leaves out the token, the account
  address and the names of customers, vehicles and chargers, so it can be attached to an issue.
- A charger removed from the account stays as a device until you delete it (**device page › ⋮ › Delete**). A charger
  that is still in the account cannot be deleted: it would come back at the next poll.

## Remove

**Settings › Devices & services › EzDIS EV chargers › ⋮ › Delete**. Then revoke the token in the app. If you installed
it from the Marketplace or HACS, uninstall it there too; if you copied the folder, delete `custom_components/ezdis`
and restart Home Assistant.

## Development

The integration is in `custom_components/ezdis`. Supported: Home Assistant 2025.12 or later (`hacs.json`); CI runs
against that minimum (`requirements_test_minimum.txt`) and the version that
[pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) pins in
`requirements_test.txt`.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_dev.txt
pre-commit install          # ruff check and ruff format on every commit
ruff check . && ruff format --check .
mypy                        # strict
python -m pytest --cov      # fails under 95 % coverage
```

Or without installing anything, in Docker:

```sh
docker run --rm -v "$PWD":/w -w /w python:3.14-slim sh -c \
  "pip install -q -r requirements_dev.txt && ruff check . && ruff format --check . && mypy && python -m pytest --cov"
```

Every push runs the `Validate` workflow (HACS action and hassfest) and `CI` (ruff, mypy, pytest). Releases are tagged
with the `version` of `manifest.json` (no `v` prefix) and list the changes in `CHANGELOG.md`.

Issues and suggestions: [GitHub issues](https://github.com/EzDIS-App/Home-Assistant-EzDIS/issues).

---

## Deutsch

Live-Daten der Ladestationen eines EzDIS- oder EzGYM-Kontos in Home Assistant. Eine Abfrage liefert alle
Ladestationen des Kontos. Auf Wunsch schickt Home Assistant auch die Messwerte des Hauszählers (Netzleistung, Solar)
für die echten Stromkosten jedes Ladevorgangs.

### Was du bekommst

Ein Gerät pro Ladestation mit Status, **Gesamtenergie** (kWh, Summe aller Ladevorgänge, `total_increasing`, passend
für das Energie-Dashboard), **Energie diesen Monat** (laufender Monat in der Zeitzone des Kontos, für die THG-Quote),
**Energie letzten Monat** (der vorige Kalendermonat, für die THG-Quote, die man am Monatsanfang einträgt; Attribut
`month`; ein Ladevorgang über den Monatswechsel zählt im Monat, in dem er begonnen hat) und **Zählerstand** (der eigene Zähler der Ladestation, als Diagnose, nicht für Statistiken). Dazu vier Geldbeträge in
der Währung des Kontos, die am 1. wieder bei 0 beginnen: **Kosten diesen Monat** (was die bezahlten Ladevorgänge, die
in diesem Monat begonnen haben, mit MwSt. kosten, abgerechnet oder nicht), **Kosten diesen Monat (netto)**, **Davon
kassiert diesen Monat** (die QR-Zahlung und der bezahlte Teil jeder Rechnung) und **Davon kassiert diesen Monat (netto)**, und dieselben vier
für den Vormonat (**Kosten letzten Monat**, **Davon kassiert letzten Monat**, jeweils auch netto). Kostenlose
Ladevorgänge, „Nur mit Karte, ohne Abrechnung“, Mitarbeiter und mit Guthaben Bezahltes zählen nicht; Roaming (OCPI)
vorerst auch nicht. Pro Ladepunkt:
**Eingesteckt**, Status des Ladepunkts, **Energie Ladevorgang**, **Kosten Ladevorgang** (vorläufig, in der Währung des
Ladevorgangs), Ladeleistung und **Lädt gerade** (Kunde oder Mitarbeiter, oder Marke und Modell des Fahrzeugs, sonst
„QR“ oder „Unbekannt“; Kennzeichen und Kartennummern werden nie übertragen; wurde der Token ohne „Anzeigen, wer lädt“
erstellt, steht dort nur „Belegt“).

Sind die Stromkosten in der App eingeschaltet (**Ladestationen › Allgemeine Einstellungen**), kommen pro Ladestation
**Stromkosten letzter Ladevorgang** (was dich der Strom gekostet hat, nicht was der Kunde zahlt), **Solarenergie
letzter Ladevorgang**, **Stromkosten diesen Monat** (auch netto) und **Solarenergie diesen Monat** dazu. Ein Gerät für
das Konto zeigt **Strompreis jetzt** (Attribute `next_prices` und `cheapest_window`), **Spotpreis jetzt** (bei
Festpreis unbekannt), **Günstigstes Zeitfenster**, **Günstige Stunde jetzt** (an, solange das günstigste Zeitfenster
läuft, praktisch für Automatisierungen) und **Hauszähler: letzte Messung**.

Es gibt keine Schalter und keine Befehle: Die Integration kann an den Ladestationen nichts starten, stoppen oder
ändern. Sie schickt nur den Hauszähler, wenn du ihn einrichtest (**Konfigurieren › Hauszähler**): jede Minute den
letzten Wert des Netzleistungssensors (mit Vorzeichen, Bezug und Einspeisung oder Zählerstände) und auf Wunsch die
Solarproduktion. Ist der Sensor bei Netzbezug negativ, kreuze **Vorzeichen umkehren** an; Zählerstände nur, wenn es
keinen Leistungssensor gibt. **Ladestationen** leer lassen heißt: alle hängen hinter diesem Zähler.

### Installation

Benötigt Home Assistant 2025.12 oder neuer.

1. Öffne in der EzDIS-App **Ladestationen › Allgemeine Einstellungen › Home Assistant** und erstelle einen Token.
   Kopiere ihn sofort: Er wird nur einmal angezeigt.
2. Installiere die Integration auf einem dieser Wege und starte Home Assistant neu:
   - **Marketplace (ab Home Assistant 2026.11):** Suche unter **Einstellungen › Marketplace** nach **„EzDIS EV
     chargers“** und installiere sie.
   - **HACS (ältere Versionen):** Suche in HACS nach **„EzDIS EV chargers“** oder drücke den Button oben auf dieser
     Seite. Ein benutzerdefiniertes Repository ist nicht nötig.
   - **Von Hand:** Lade in der App auf demselben Bildschirm die **Integration herunter (.zip)** und kopiere den Ordner
     `ezdis` (im ZIP unter `custom_components`) in den Ordner `config/custom_components` deines Home Assistant. Bei
     Home Assistant OS zeigen die Add-ons File editor, Studio Code Server und SSH diesen Ordner als `homeassistant`:
     Es ist der mit der `configuration.yaml`. Neue Versionen werden so nicht gemeldet; installierst du sie später über
     Marketplace oder HACS, bleiben Entitäten und Verlauf erhalten.
3. **Einstellungen › Geräte & Dienste › Integration hinzufügen › EzDIS EV chargers**. Gib die Kontoadresse ein (die Adresse, mit
   der du die App öffnest, zum Beispiel `firma.ezdis.net`) und den Token.

### Wie oft aktualisiert wird

Mit **Intervall automatisch anpassen** (standardmäßig an, unter **Konfigurieren**) fragt die Integration alle
15 Sekunden, solange an einer verbundenen Ladestation ein Fahrzeug eingesteckt ist oder lädt, und alle 2 Minuten,
wenn alles frei, offline oder gestört ist. Bei Aktivität siehst du eine Statusänderung in Home Assistant nach
höchstens 15 Sekunden; ist alles frei, kann ein neu eingestecktes Fahrzeug bis zu 2 Minuten brauchen.

Das Intervall, das du wählst (5 bis 1800 Sekunden, Standard 15), ist immer das Minimum: Wählst du 60, wird auch beim
Laden alle 60 Sekunden gefragt; wählst du 5, gelten beim Laden die 15 Sekunden des Servers. **Intervall, wenn nichts
eingesteckt ist** (120 bis 1800 Sekunden, Standard 120) gilt, wenn alles frei ist: Mit 15 und 900 wird beim Laden alle
15 Sekunden und ohne Aktivität alle 15 Minuten gefragt. Ohne automatische Anpassung gilt dein Intervall immer. Hat sich seit der letzten Antwort nichts geändert, antwortet der Server mit
`304 Not Modified` und es wird nichts erneut heruntergeladen.

Die kWh eines Ladevorgangs steigen so oft, wie die Ladestation Messwerte sendet (das Sendeintervall, meist 10 bis
60 Sekunden, stellst du in der Konfiguration der Ladestation in der App ein); schneller abfragen macht die Daten
nicht aktueller.

Ist der Dienst ausgelastet oder pausiert, antwortet er mit `Retry-After` und die Integration wartet so lange (nie
länger als 30 Minuten); ist er nicht erreichbar, wartet sie jedes Mal das Doppelte deines Intervalls (bis zu
5 Minuten, nie kürzer als das aktuelle Intervall) und die Entitäten sind nicht verfügbar, bis er wieder antwortet.
Wird der Token widerrufen oder darf sein Benutzer die Ladestationen nicht mehr sehen, fragt Home Assistant nach einem
neuen Token. Ein gesperrtes Konto macht die Entitäten nicht verfügbar, ohne nach einem Token zu fragen; es wird alle
15 Minuten erneut abgefragt.

Eine eigene **API-URL** (im eingeklappten Abschnitt **Erweitert: eigener Server** des Einrichtungsformulars) muss `https://` verwenden. Einfaches `http://` geht nur mit `localhost`
oder einer privaten IP-Adresse (ein Testserver zu Hause); für jeden anderen Namen kreuze **Unverschlüsseltes http
akzeptieren** an.

### Token oder Server ändern

**Einstellungen › Geräte & Dienste › EzDIS EV chargers › ⋮ › Neu konfigurieren** nimmt einen neuen Token (leer
lassen, um den aktuellen zu behalten) oder einen anderen Server, ohne die Integration zu entfernen oder den Verlauf der
Entitäten zu verlieren. Die Kontoadresse lässt sich nicht ändern: Für ein anderes Konto füge die Integration erneut
hinzu. Die Abfrageintervalle stehen unter **Konfigurieren**.

### Fehlerbehebung

- **„Der Token ist ungültig“**: Erstelle in der App einen neuen Token (**Ladestationen › Allgemeine Einstellungen ›
  Home Assistant**). Bei einem widerrufenen Token oder einem Benutzer, der die Ladestationen nicht mehr sehen darf, fragt
  Home Assistant von selbst nach einem neuen.
- **„Es gibt kein Konto mit dieser Adresse“**: Gib die Adresse ein, mit der du die App öffnest, zum Beispiel `firma.ezdis.net`,
  nicht `www.ezdis.net`.
- **Entitäten nicht verfügbar**: Die Ladestation fehlt in der letzten Antwort, der Dienst war nicht erreichbar oder das
  Konto ist gesperrt. Der Grund steht auf der Karte der Integration.
- **Debug-Protokoll**: Auf der Seite der Integration **Debug-Protokollierung aktivieren**, den Fehler nachstellen und
  wieder deaktivieren, um das Protokoll herunterzuladen.
- **Diagnose**: Auf der Seite der Integration **⋮ › Diagnose herunterladen**. Die Datei enthält weder den Token noch
  die Kontoadresse oder Namen von Kunden, Fahrzeugen und Ladestationen und kann an ein Issue angehängt werden.
- Eine aus dem Konto entfernte Ladestation bleibt als Gerät, bis du sie löschst (**Geräteseite › ⋮ › Löschen**). Eine
  Ladestation, die noch im Konto ist, lässt sich nicht löschen: Sie käme bei der nächsten Abfrage zurück.

### Entfernen

**Einstellungen › Geräte & Dienste › EzDIS EV chargers › ⋮ › Löschen**. Danach den Token in der App widerrufen. Bei
Installation über Marketplace oder HACS dort auch deinstallieren; bei kopiertem Ordner `custom_components/ezdis`
löschen und Home Assistant neu starten.
