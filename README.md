# Canada Transit

Canada Transit for Home Assistant with Winnipeg bus estimates, stops and arrival alerts.

## Install with HACS

1. In Home Assistant, go to **HACS → ⋮ → Custom repositories**.
2. Enter `https://github.com/lovshrm24/ha-canada-transit`, choose **Integration**, then **Add**.
3. Search HACS for **Canada Transit**, open it and choose **Download**. Restart Home Assistant Core.
4. For a new installation, open **Settings → Devices & services → Add integration** and select **Canada Transit**. If upgrading a manual installation, keep the existing config entry.

Back up before the first HACS install and keep edits in GitHub. HACS replaces integration files when updating. If an update is missing, choose **Update information** on the HACS repository, install the available update, then restart Core. With no tags or releases, HACS tracks the default branch. If using versioned releases, update the manifest version and publish the matching GitHub Release. A tag alone is insufficient.

## Set up

- Select **winnipeg_fleet** for the Transit sidebar and enter a [Winnipeg Transit API key](https://api.winnipegtransit.com/home/users/new) privately during setup. Wait for the GTFS download. Open Transit → My stops to add a five-digit stop. Select a departure to view the map. Reload the browser after upgrades.
- Select **winnipeg** for an individual stop with Home Assistant sensors. The delay sensor is in seconds. Positive values indicate a late departure.
- Calgary and generic GTFS Realtime modes are also available. GPS coordinates require a supported vehicle feed. Winnipeg map positions and local travel times are estimates. They cannot confirm vehicle locations or replace official operational tools.
- Enable Companion App notifications for five-minute alerts. These require a live stop estimate. Background fleet polling is off by default. Alerts still check their own stops and share the Winnipeg request budget. The default cap is 90 attempts per rolling minute across this installation. Account for other apps sharing the same IP.
- For authorized Winnipeg run cards, place your own applicable text PDFs directly in `/config/canada_transit_cards/` outside the integration folder. The importer scans at startup and every five minutes. Never publish these files, CSV exports, logs, private URLs, API keys or Home Assistant storage. Use the fleet options to restrict access to detailed data to authorized viewers. Admins have access by default.
- The local history database stays outside the component folder. It learns from existing predictions, with no additional requests. The active service date, route and time of day affect coverage. Personal stops and alert preferences are stored locally.
- External WTLive views and optional timetable links use third-party services. This project is independent of Winnipeg Transit and WTLive.

## Credits

The map bundles [Leaflet](custom_components/canada_transit/map/LICENSE). Includes simplified information from the [City of Winnipeg Road Network](https://data.winnipeg.ca/d/ngsx-caav), licensed under the [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada). Schedule information comes from [Winnipeg Transit](https://api.winnipegtransit.com/home/api/v4/services/stop-schedules).
