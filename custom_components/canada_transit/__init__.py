from pathlib import Path
from homeassistant.helpers.storage import Store
from homeassistant.components import panel_custom
from homeassistant.components.http import StaticPathConfig
from .runs import RunLookup
from .cards import Cards
from .fleet import Fleet, EstimateView
from .favorites import StopsView
from .finder import FindView
from .alerts import Alerts
from .history import TravelHistory
from .budget import get_budget, settings, DEFAULTS
from homeassistant.helpers.event import async_track_time_interval
import asyncio
import csv
from datetime import datetime, timedelta, timezone
from aiohttp import ClientError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
import logging
from .data import departures, vehicles, CALGARY, WINNIPEG

DOMAIN = "canada_transit"
PLATFORMS = ["sensor", "device_tracker"]
LOGGER = logging.getLogger(__name__)


def ids(config):
    return {s.strip() for s in config.get("vehicles", "").split(",") if s.strip()}


def enrich(path, data):
    try:
        with open(path, encoding="utf-8-sig", newline="") as file:
            lookup = {(row["agency"], row["bus"], row["trip"]): row for row in csv.DictReader(file)}
    except FileNotFoundError:
        return data
    for agency, rows in data.items():
        for row in rows["departures"] if agency == "winnipeg" else rows.values():
            if row["bus"] is None or row["trip"] is None:
                continue
            match = lookup.get((agency, str(row["bus"]), str(row["trip"])))
            if match:
                for field in ("run", "garage", "pull_out", "pull_in", "pull_out_route", "pull_in_route"):
                    row[field] = match.get(field)
    return data


async def fetch(hass, config):
    session = async_get_clientsession(hass)
    async def get(url, params=None):
        if params:
            budget=get_budget(hass)
            await budget.reserve(settings(hass),1)
        async with session.get(url, params=params, timeout=20, allow_redirects=not params) as response:
            if params:
                await budget.cooldown(response)
            response.raise_for_status()
            if params:
                return await response.json(content_type=None)
            return await response.read()

    if config["source"] == "winnipeg":
        params = {"api-key": config["api_key"], "json-camel-case": "false"}
        if config.get("route"):
            params["route"] = config["route"]
        if config.get("alert") or config.get("board"):
            # Include late services whose scheduled stop time has already passed.
            now = datetime.now(WINNIPEG)
            params.update(start=(now-timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"),
                          end=(now+timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S"))
        payload = await get(f"https://api.winnipegtransit.com/v4/stops/{config['stop']}/schedule.json", params)
        now = datetime.now(WINNIPEG)
        result = departures(payload, now, limit=None if config.get("alert") or config.get("board") else 15,
                            board=bool(config.get("board")))
        history = hass.data.get("canada_transit_history")
        if history and result["departures"]:
            model = next((e.runtime_data.model for e in hass.config_entries.async_entries(DOMAIN)
                          if e.data["source"]=="winnipeg_fleet" and e.state.value=="loaded"),None)
            await history.process(hass,model,now,[(config["stop"],r) for r in result["departures"]],
                                  learn_only=bool(config.get("alert")))
        if config.get("alert"):
            return result
    else:
        raw = await get(config.get("positions") or CALGARY)
        updates = None
        if config.get("updates"):
            try:
                updates = await get(config["updates"])
            except (ClientError, TimeoutError):
                LOGGER.warning("Trip updates unavailable")
        result = await hass.async_add_executor_job(
            vehicles, raw, updates, ids(config), datetime.now(timezone.utc).timestamp())
    agency = config.get("agency") or config["source"]
    if agency == "winnipeg" and config["source"] != "winnipeg":
        agency = "Winnipeg"
    await hass.async_add_executor_job(enrich, hass.config.path("canada_transit.csv"), {agency: result})
    return result


async def async_setup(hass, config):
    cards = Cards()
    hass.data[DOMAIN] = RunLookup(cards)
    hass.data["canada_transit_history"] = TravelHistory(hass.config.path(".storage","canada_transit_travel.sqlite3"))
    await hass.data["canada_transit_history"].process(hass,None,datetime.now(WINNIPEG),[])
    lock = asyncio.Lock()

    async def scan_cards(now=None):
        if lock.locked():
            return
        async with lock:
            try:
                await hass.async_add_executor_job(cards.scan, hass.config.path("canada_transit_cards"))
            except OSError as err:
                LOGGER.warning("Unable to scan local run cards: %s", err)

    hass.async_create_background_task(scan_cards(), "Canada Transit PDF import")
    async_track_time_interval(hass, scan_cards, timedelta(minutes=5))
    # Browsers keep custom elements registered for a document's lifetime.
    # Each panel build needs its own element name as well as a fresh module URL.
    build = "0.16.2"
    assets = f"/canada_transit_assets/v{build}"
    element = "canada-transit-panel-v" + build.replace(".", "-")
    url = f"{assets}/panel.js"
    hass.http.register_view(EstimateView(hass))
    stops = StopsView(hass,fetch)
    hass.http.register_view(stops)
    hass.http.register_view(FindView(hass,stops))
    alerts = Alerts(hass, stops)
    await alerts.load()
    hass.data["canada_transit_alerts"] = alerts
    hass.http.register_view(alerts)
    async_track_time_interval(hass, alerts.tick, timedelta(seconds=10))
    await hass.http.async_register_static_paths([
        StaticPathConfig(f"{assets}/map", str(Path(__file__).with_name("map")), False),
        StaticPathConfig(url, str(Path(__file__).with_name("panel.js")), False)
    ])
    await panel_custom.async_register_panel(
        hass, frontend_url_path="canada-transit", webcomponent_name=element,
        sidebar_title="Transit", sidebar_icon="mdi:bus", module_url=url, embed_iframe=False,
        require_admin=False)
    return True


async def async_migrate_entry(hass,entry):
    """Apply the requested visible-map profile once, keeping custom long limits."""
    if entry.version != 1:
        return False
    if entry.minor_version < 2:
        options=dict(entry.options)
        if entry.data.get("source")=="winnipeg_fleet":
            options.update(background=False,minute=90,batch=30,period=20)
            for key,previous in (("daily",86400),("hourly",3600)):
                if options.get(key,previous)==previous:
                    options[key]=DEFAULTS[key]
        hass.config_entries.async_update_entry(entry,options=options,minor_version=2)
    return True


async def async_setup_entry(hass, entry):
    if entry.data["source"] == "winnipeg_fleet":
        entry.runtime_data = Fleet(hass, entry.data, hass.data[DOMAIN].cards)
        entry.runtime_data.assignment_store=Store(hass,1,f"{DOMAIN}.runs.{entry.entry_id}",private=True)
        entry.async_create_background_task(
            hass, entry.runtime_data.run(entry), "Winnipeg fleet background updates"
        )
        return True

    async def refresh():
        try:
            data = await fetch(hass, entry.data)
            if entry.data["source"] == "winnipeg":
                await hass.data[DOMAIN].update(hass, async_get_clientsession(hass),
                                               entry.data["stop"], data["departures"])
                data["winnipeg_stop"] = entry.data["stop"]
            return data
        except Exception as err:
            raise UpdateFailed(f"Transit refresh failed ({type(err).__name__})") from None

    coordinator = DataUpdateCoordinator(hass, LOGGER, name=DOMAIN, update_method=refresh,
                                        update_interval=timedelta(seconds=entry.data["interval"]))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    if entry.data["source"] == "winnipeg_fleet":
        return True
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    if entry.data["source"]=="winnipeg_fleet":
        await Store(hass,1,f"{DOMAIN}.runs.{entry.entry_id}",private=True).async_remove()
