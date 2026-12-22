# VATSIM Radar

A Home Assistant integration for your authenticated VATSIM Radar account. It
creates a device for each favorite list and sensors for the pilots and
controllers in those lists, with live status from the public VATSIM data feed.

## Features

- Discovers favorite lists and their members directly from your VATSIM Radar
  account; list names and CIDs are not built into the integration.
- Creates one Home Assistant device for your VATSIM account and one named
  device for each favorite list.
- Creates a list count sensor and an online/offline sensor for every pilot or
  controller in that list.
- Adds account sensors for total, online, and offline favorites and online
  pilots and controllers.
- Includes list metadata, member comments, and live activity details as sensor
  attributes.
- Updates lists and memberships dynamically. A favorite present in multiple
  lists has a sensor on each list's device.
- Polls live activity independently from favorite lists, and provides a button
  to refresh lists immediately.
- Names the account entry and device from the authenticated VATSIM name and CID
  when available.

## Requirements

- Home Assistant 2026.6.0 or newer.
- A VATSIM Radar account with an access token from a logged-in browser session.
- Internet access to `vatsim-radar.com` and `data.vatsim.net`.

## Installation

### HACS

1. In Home Assistant, open **HACS > Integrations > menu > Custom repositories**.
2. Add `https://github.com/RHGDEV/ha-vatsim-radar` and select **Integration**.
3. Install **VATSIM Radar**.
4. Restart Home Assistant so it loads the integration files.

### Manual installation

Copy `custom_components/vatsim_radar` into the `custom_components` directory of
your Home Assistant configuration, then restart Home Assistant.

## Configuration

### Add the integration

After installing and restarting Home Assistant, use this button to open the
integration setup form:

[![Open your Home Assistant instance and start setting up VATSIM Radar](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=vatsim_radar)

You can also open **Settings > Devices & services > Add integration**, search
for **VATSIM Radar**, and follow the prompts.

### Get an access token

1. Sign in to [VATSIM Radar](https://vatsim-radar.com) through VATSIM Connect.
2. Open your browser's developer tools and find the `access-token` cookie for
   `vatsim-radar.com`.
3. Copy and paste the cookie's **value** into Home Assistant. Do not include
   `access-token=` or any other cookies.

Keep this token private. Home Assistant stores it in the integration config
entry and sends it to VATSIM Radar as an `access-token` cookie. If the token is
rejected or expires, Home Assistant will ask you to enter a replacement.

### Integration options

- **Update interval:** how often the integration refreshes data, from 30 to
  3600 seconds. This controls live pilot/controller status; the default is 60
  seconds.
- **Favorite-list refresh interval:** how often favorite lists are fetched,
  from 300 to 86400 seconds. The default is 86400 seconds (once daily). You can also press
  **Refresh favorite lists** on the account device to fetch the latest lists
  immediately.
- **Access token:** optionally replace the saved token. Leave this field blank
  to keep the existing token. A replacement is checked before it is saved.

## Devices and entities

Home Assistant creates one account device, named with the VATSIM profile name
and CID when available. Each favorite list becomes its own device named after
that list.

The account device contains sensors for:

- Total favorites
- Online favorites
- Offline favorites
- Online pilots
- Online controllers
- Whether the authenticated account owner is online

Each list device contains a **Favorites** count sensor and one status sensor
for each pilot or controller in that list. The owner status and member status
sensors report `online` or `offline`; an offline favorite remains present as
an entity. Owner status uses the CID from the authenticated VATSIM profile and
is unavailable if the profile does not provide a CID.

Sensors expose additional data through their attributes. List attributes
include the list ID, color, type, visibility setting, and members' CIDs, names,
and comments. Online activity attributes can include callsign, aircraft,
flight-plan route, altitude, groundspeed, frequency, facility, and position.

List additions, removals, renames, and membership changes are picked up on the
next favorite-list refresh or when you press **Refresh favorite lists**.
Removed entities are removed from Home Assistant's entity registry, and empty
list devices are cleaned up.

## Troubleshooting

- **The access token is rejected:** sign in to VATSIM Radar again, copy the
  current `access-token` cookie value, and submit it in the reauthentication
  flow.
- **Home Assistant cannot connect:** check that Home Assistant can reach
  `vatsim-radar.com` and `data.vatsim.net`.
- **Requests are rate limited:** increase the update interval in the
  integration options.
- **Lists or members are missing:** confirm they appear in the authenticated
  VATSIM Radar account, then wait for a refresh or reload the integration.
- **Sensors are unavailable:** a failed refresh temporarily marks coordinator
  entities unavailable. They update again after the next successful refresh.
- **A HACS update does not appear after reloading the entry:** restart Home
  Assistant after installing updated integration code. Reloading an entry
  reuses the Python modules already loaded in memory.

## Privacy

The access token is not logged, exposed as a sensor attribute, or included in
diagnostics. Favorite-list names, member names, CIDs, and comments are exposed
in local Home Assistant entity states and attributes. Protect Home Assistant
access and backups accordingly.

## Removing the integration

In Home Assistant, open **Settings > Devices & services**, select **VATSIM
Radar**, open the menu, and choose **Delete**. This removes the config entry,
its entities, and the access token stored by Home Assistant. No separate device
or network cleanup is needed.

## Development

Install the test dependencies with `python -m pip install -r requirements_test.txt`,
then run:

```text
python -m ruff check .
python -m ruff format --check .
python -m pytest
```

Tests use mocked API responses and do not require a VATSIM Radar access token.

## License

MIT. See [LICENSE](LICENSE).
