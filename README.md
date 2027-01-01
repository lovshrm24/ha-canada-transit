# Canada Transit

Canada Transit for Home Assistant with Winnipeg bus estimates, stops and arrival alerts.

## Install with HACS

1. In Home Assistant, go to **HACS → ⋮ → Custom repositories**.
2. Enter `https://github.com/lovshrm24/ha-canada-transit`, choose **Integration**, then **Add**.
3. Search HACS for **Canada Transit**, open it and choose **Download**. Restart Home Assistant Core.
4. For a new installation, open **Settings → Devices & services → Add integration** and select **Canada Transit**. If upgrading a manual installation, keep the existing config entry.

Back up before the first HACS install and keep edits in GitHub. HACS replaces integration files when updating. If an update is missing, choose **Update information** on the HACS repository, install the available update, then restart Core. With no tags or releases, HACS tracks the default branch. If using versioned releases, update the manifest version and publish the matching GitHub Release. A tag alone is insufficient.

## Confirm an update

Version 0.16.3 uses a separate browser component name and asset path for each release so an earlier session cannot register the old tabs under the new name. Look for v0.16.3 beside Winnipeg Transit. You can also open the finder from **My stops → Browse routes and nearby stops**. Open **Transit → Find a stop** after restarting Home Assistant Core and refreshing the browser. If the old panel stays visible, check the version in `/config/custom_components/canada_transit/manifest.json`. If the installed file is old, use HACS **Update information** and **Redownload** for the latest release, then restart Core. If the version is current, try a fresh browser window or reset the Companion App frontend cache.

## Set up

- Select **winnipeg_fleet** for the Transit sidebar and enter a [Winnipeg Transit API key](https://api.winnipegtransit.com/home/users/new) privately during setup. Wait for the GTFS download. Open Transit → My stops to add a five-digit stop. Select a departure to view the map. Reload the browser after upgrades.
- Select **winnipeg** for an individual stop with Home Assistant sensors. The delay sensor is in seconds. Positive values indicate a late departure.
- Calgary and generic GTFS Realtime modes are also available. GPS coordinates require a supported vehicle feed. Winnipeg map positions and local travel times are estimates. They cannot confirm vehicle locations or replace official operational tools.
- Enable Companion App notifications for five-minute alerts. These require a live stop estimate. Background fleet polling is off by default. Alerts still check their own stops and share the Winnipeg request budget. The default cap is 90 attempts per rolling minute across this installation. Account for other apps sharing the same IP.
- For authorized Winnipeg run cards, place your own applicable text PDFs directly in `/config/canada_transit_cards/` outside the integration folder. The importer scans at startup and every five minutes. Never publish these files, CSV exports, logs, private URLs, API keys or Home Assistant storage. Use the fleet options to restrict access to detailed data to authorized viewers. Admins have access by default.
- The local history database stays outside the component folder. It learns from existing predictions, with no additional requests. The active service date, route and time of day affect coverage. Personal stops and alert preferences are stored locally.
- External WTLive views and optional timetable links use third-party services. This project is independent of Winnipeg Transit and WTLive.

## Find a stop in 0.16.3

Open **Transit → Find a stop** from an administrator account or an account listed in the Winnipeg fleet's Transit viewers.

- **By Route** lists all routes in the downloaded Winnipeg GTFS schedule. Search by number or name, then pick a route. The initial list combines all stops from both directions and all branches. Choose a destination and starting point in the dropdown to see stops in travel order for a particular trip pattern.
- **By Location** lists stops within a straight-line radius of 1 km, nearest first. Choose **Locate again** to request a fresh location from this device. Direct GPS needs a secure connection, web location support and permission. Even with remote access enabled, the Companion App can load a local HTTP address while on home Wi-Fi.
- If direct GPS is unavailable, choose **Use [phone name]** to search around a linked GPS tracker's last known position. Check the update timestamp first. This reads the existing Home Assistant state once and does not request a new GPS fix. If multiple phones are linked, select the one you are carrying. If direct GPS works, these choices are under **Other location options**.
- To make a phone available, enable location for the Companion App, check its location sensors and select its GPS device tracker for your own profile under **Settings → People**. Your tracker needs GPS coordinates and a link to the signed-in person. A home/away status alone is insufficient.
- **Pick on map** works without GPS. Move the map or tap to position the centre marker, then choose **Show stops within 1 km**. The finder calculates distances locally. It sends no coordinates to Winnipeg Transit, requests no extra transit API calls for location, and does not enable background tracking.
- Choose the heart to add or remove a personal stop under **My stops**. Adding a stop may check it against the API.
- Open any stop to see **All routes** together. Tap a route to filter. **Next 2 hours** checks for Winnipeg Transit estimates every two minutes while visible. It shares the cache and API budget with My stops. Scheduled trips can still appear without a live estimate. Select a departure to open the Estimates map when the fleet is configured.
- **Full day** shows the published timetable for the selected Winnipeg date, including overnight trips from the previous service day. This view does not reflect live cancellations or delays. Coverage depends on the dates and routes in the current feed.

Browsing and full-day timetables use the public GTFS data. A configured Winnipeg entry with its own key is still needed. Run cards are optional for the finder. Neither browsing nor opening a timetable enables background fleet tracking.

## Credits

The map bundles [Leaflet](custom_components/canada_transit/map/LICENSE). Includes simplified information from the [City of Winnipeg Road Network](https://data.winnipeg.ca/d/ngsx-caav), licensed under the [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada). Schedule information comes from [Winnipeg Transit](https://api.winnipegtransit.com/home/api/v4/services/stop-schedules).
