# Changelog

Versions follow [semantic versioning](https://semver.org/). The tag of each release is the `version` of
`custom_components/ezdis/manifest.json`.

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
