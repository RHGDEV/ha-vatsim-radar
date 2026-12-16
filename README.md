# VATSIM Radar for Home Assistant

This custom integration reads the authenticated favorite lists in your VATSIM
Radar account and matches their CIDs against the official public VATSIM data
feed. Lists and favorites are discovered from the API; no CIDs or list names
are built into the integration.

## Features

- Favorite-list and distinct-favorite totals, including online/offline and
  online pilot/controller counts.
- One Home Assistant device per favorite list, with a list count sensor and an
  online/offline sensor for each pilot or controller in that list.
- Favorite-list IDs, names, colors, types, menu visibility, CIDs, names,
  comments, and user IDs are retained.
- Online favorite attributes include callsign and applicable flight-plan,
  aircraft, frequency, altitude, groundspeed, facility, and position details.
- List additions, removals, renames, and membership changes are picked up on
  the next refresh. Removed list/favorite entities become unavailable; offline
  favorites remain available and report `offline`.
- A configurable polling interval (30–3600 seconds; 60 seconds by default),
  concurrent upstream requests, and Home Assistant reauthentication when the
  Radar token is rejected.

## Requirements

- Home Assistant 2026.6.0 or newer.
- A VATSIM Radar account and an access token copied from its authenticated
  browser session.
- Internet access to `vatsim-radar.com` and `data.vatsim.net`.

## Install with HACS

1. In Home Assistant, open **HACS → Integrations → ⋮ → Custom repositories**.
2. Add `https://github.com/RHGDEV/ha-vatsim-radar` and choose
   **Integration** as the category.
3. Install **VATSIM Radar** and restart Home Assistant. After a HACS update to
   this integration's Python code, restart Home Assistant again so it loads the
   new code. Reloading the integration entry only reruns the code already loaded
   in memory.
4. Open **Settings → Devices & services → Add integration**, search for
   **VATSIM Radar**, and paste only the value of your `access-token` cookie.
5. In **Configure**, set the polling interval. To replace your token, paste
   only the new `access-token` cookie value; leave that field blank to keep the
   currently saved token. A replacement is validated before it is saved.

## Getting a token

Sign in to VATSIM Radar through its normal VATSIM Connect login. Copy the
value of the `access-token` cookie from your browser's site-storage/cookie tools
and paste only that value into the integration's config flow. Do not include
`access-token=` or other cookies from the browser's Cookie header. Do not share
or publish the token.
The form trims surrounding whitespace and removes one matching pair of pasted
quotation marks before validating and storing the token.
The integration sends it as `Cookie: access-token=<value>` with
`Accept: application/json` to `https://vatsim-radar.com/api/user/lists`.

This initial release uses a manually supplied token. The Radar API's supported
public OAuth client, redirect, token-exchange, and refresh details are not
established here, so the integration does not invent an OAuth or refresh
endpoint. If a token is rejected or expires, Home Assistant asks you to enter
a replacement.

## Entities

The integration creates overview sensors for total, online, and offline
favorites and online pilots/controllers on the account device. Each favorite
list has its own device, a count sensor, and an online/offline status sensor
for each pilot or controller in that list. Detailed activity and list metadata
are available as entity attributes. A favorite in more than one list has one
status sensor on each corresponding list device.

## Troubleshooting

- **Invalid access token / reauthentication requested:** copy a fresh
  value of the `access-token` cookie from a logged-in VATSIM Radar session and
  submit only that value in the reauthentication flow.
- **Cannot connect:** check Home Assistant's internet access and verify that
  `vatsim-radar.com` and `data.vatsim.net` are reachable.
- **Rate limited:** increase the update interval in the integration options.
- **No favorite sensors:** confirm the account has favorite lists and wait for
  a successful refresh. The list API is expected to return a top-level JSON
  array; unexpected response formats are reported as update errors.
- **Stale/unavailable sensors:** a failed refresh marks coordinator-backed
  sensors unavailable until the next successful update. An offline favorite
  is not treated as missing.

The integration does not log the token, attach it to entities, or include it
in diagnostics. Home Assistant stores it in the config entry and manages that
storage using its normal configuration/backup mechanisms. Favorite-list names,
comments, and CIDs are account data and are exposed only as local entity
states/attributes; treat Home Assistant access and backups accordingly.

## Development

Run `ruff check .`, `ruff format --check .`, and `pytest`. Tests use mocked
responses and do not require a real token. The repository's GitHub Actions
workflow runs these checks and HACS validation.

## Known limitations

- Browser-based OAuth and token refresh are not implemented because no
  supported Radar OAuth client/refresh contract has been verified.
- The list parser expects the endpoint's top-level response to be a JSON
  array, as described by the currently known response shape.
- Polling interval changes take effect after Home Assistant reloads the
  integration.
- HACS updates that change this integration's Python files require a Home
  Assistant restart; reloading the integration entry does not load changed
  Python modules.

## License

MIT; see [LICENSE](LICENSE).
