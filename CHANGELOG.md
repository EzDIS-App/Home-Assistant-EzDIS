# Changelog

Versions follow [semantic versioning](https://semver.org/). The tag of each release is the `version` of
`custom_components/ezdis/manifest.json`.

## 0.7.1

### Fixed

- Own server: a rejected address keeps the section open, with what was typed and the error in sight. A malformed
  address (`https://[::1`, a port out of range) shows that error instead of «Unknown error».
- Diagnostics show the account block of the answer (time zone, month, energy cost); only its domain is hidden.
- The time zone of the account is read outside the event loop.
- A setup form left open no longer blocks adding the same account again, and a token pasted with a line break works.
- A charger deleted and later restored in the account gets its entities back without restarting Home Assistant.
- «Try again in 0 seconds» from the server no longer makes the integration ask without a pause: it always waits at
  least the chosen interval. A suspended or missing account is asked every 15 minutes, not every few seconds.
- Renaming the grid or solar sensor in Home Assistant no longer stops the home meter: the options follow the new name.
  If you renamed it before this version, choose it again under **Configure › Home meter**.
- Removing the chosen sensor leaves a warning in the log, and choosing only an export sensor is no longer accepted: the
  cost needs what the house takes from the grid.
- An old device can be deleted while the account cannot be read, and the account device comes back if the energy cost is
  switched off and on again.
- **Charging power** is unknown, not 0, while the charger is offline.
- An empty address or token shows its error without asking the server.
- Every field of the setup form explains what to enter.
- The app menu in the setup texts has its current name: **EV Chargers › General settings › Home Assistant**.

Fixed on the EzDIS server, for every version of the integration: **Cheap hour now** stays on until the window ends (it
went off after 15 minutes) and is unknown when every hour costs the same, and a deleted charger that is still chosen for
the home meter no longer stops its readings. **Charging power** is unknown, not the last value, when the charger goes offline
during a charge.

### Changed

- Minimum Home Assistant version raised to 2025.12.0: `UpdateFailed(retry_after=...)` does not exist before it.
- The integration is in the default HACS store: no custom repository needed.

## 0.7.0

Needs the EzDIS server with the energy cost of the charges. With an older one, or with the energy cost switched off,
the new entities are not created and the home meter just waits (one warning in the log).

### Added

- **Home meter** (Configure › «Home meter», optional): choose the grid power sensor of the house (with sign, + import
  / − export, like the P1 meter of HomeWizard or DSMR; or one for import and one for export; or energy counters in kWh)
  and optionally the solar production. Home Assistant sends the last value to EzDIS every minute (a big change at once,
  never more often than every 30 s), in W and kWh whatever the sensor's unit, with «Invert sign» for meters that count
  the other way and a choice of chargers (all by default). An unavailable sensor sends nothing; network errors back off
  (30 s up to 15 minutes) without slowing down the chargers' data. The chosen chargers go to the server only in the
  first reading after they change.
- With the energy cost on, a device of the account with **Energy price now** (`EUR/kWh`, attributes `next_prices` and
  `cheapest_window`), **Spot price now**, **Cheapest window** (start, with the end and the average price),
  **Cheap hour now** (on inside the cheapest window) and **Home meter: last reading** (diagnostic).
- Per charger: **Energy cost of last charge**, **Solar energy of last charge**, **Energy cost this month**, **Energy
  cost this month (net)** and **Solar energy this month** (`total`, `last_reset` at the 1st of the month).
- Diagnostics show which home meter sensors were chosen (not their entity ids) and the state of the sender.

### Changed

- The token is no longer called «read-only»: it reads the chargers and, with the home meter set up, also sends its
  readings. It still cannot start, stop or change anything.

## 0.6.0

Needs the EzDIS server of 2026-12-20 or later. With an older one the new entities are simply not created (they appear
by themselves once the server sends the data).

### Added

- **Energy last month** per charger (kWh, `total` with `last_reset` at the 1st of that month, attribute `month`): the
  previous calendar month in the account's time zone, for the German THG quota, which is declared early in the month.
  A charge that crosses the change of month counts in the month it started, as in «Energy this month».
- **Cost last month**, **Cost last month (net)**, **Collected last month** and **Collected last month (net)**: the money
  of the previous month with the same rules as this month's entities.

### Changed

- In German, Spanish, French, Polish and Portuguese the «collected» entities of the current month now name the month
  (for example «Davon kassiert diesen Monat»), like those of last month. Only the display name changes: entity ids,
  history and automations stay the same.

## 0.5.0

### Added

- **Reconfigure** (Settings › Devices & services › EzDIS EV chargers › ⋮ › Reconfigure): a new token or another server
  without removing the integration. Leave the token empty to keep the current one.
- **Diagnostics** (⋮ › Download diagnostics), without the token, the account address or the names of customers,
  vehicles and chargers.
- A charger removed from the account can now be deleted as a device; one that is still in the account cannot.
- Error messages of the integration card (token revoked, account suspended or not found, service not reachable) are
  translated into the six languages.

### Changed

- Ready for Home Assistant 2026.9 and later, which replaced `voluptuous` with `probatio`: the config flow uses
  `probatio` when it is there and `voluptuous` on older versions.
- Saving the polling options reloads the integration through Home Assistant's own options flow with reload.

### Development

- Ruff (lint and format, the rule families of Home Assistant core), mypy `--strict`, pre-commit, coverage of at least
  95 % in CI, pinned GitHub Actions and Dependabot for actions and Python packages.

## 0.4.0

- Money per charger and month: cost and collected amounts, with and without VAT, back to 0 on the 1st.
- Interval when nothing is plugged in (120 to 1800 seconds); the normal interval now goes up to 1800 seconds.
- Icons for every entity and the EzDIS brand icon (Home Assistant 2026.3 and later).
- French, Polish and Portuguese translations.

## 0.3.0

- First public version: status, energy, power, cost and who is charging per charger and connector, config flow,
  reauth and adaptive polling.
