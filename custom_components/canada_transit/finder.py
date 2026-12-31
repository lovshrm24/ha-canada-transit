"""Winnipeg stop directory and all-route departure boards."""
from datetime import date, datetime, time, timedelta
from itertools import chain
import re
from time import monotonic

from homeassistant.components.http import HomeAssistantView, KEY_HASS_USER
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .estimates import TZ
from .fleet import Fleet, permitted


def timetable(model, stop, day):
    """Select by civil date, including the previous service day's 24:xx trips."""
    midnight = datetime.combine(day, time.min, TZ)
    for service_day, sid, _ in model.services(midnight):
        key = sid, stop
        for sec, route, run, trip in chain(model.calls.get(key, ()), model.extra_calls.get(key, ())):
            at = sec - (day - service_day).days * 86400
            if 0 <= at < 86400:
                planned = (midnight + timedelta(seconds=at)).isoformat()
                yield dict(route=route, head=model.headsigns[trip], run=run,
                           scheduled=planned, due=planned, delay_seconds=None)


def board(model, stop, now, day=None, live=None):
    """Overlay live rows once, preserving parallel routes and distinct departures."""
    if day:
        return sorted(timetable(model, stop, day), key=lambda r: r["scheduled"])
    start = now.timestamp()
    end = start + 7200
    dates = {now.date(), datetime.fromtimestamp(end, TZ).date()}
    rows = [row for d in dates for row in timetable(model, stop, d)
            if start <= datetime.fromisoformat(row["scheduled"]).timestamp() < end]
    indexed = [(datetime.fromisoformat(r["scheduled"]).timestamp(), r) for r in rows]
    additions = []
    for update in live or ():
        planned = datetime.fromisoformat(update["scheduled"]).timestamp()
        aliases = {str(update.get(k)).upper() for k in ("route", "route_number")}
        matches = [(abs(t-planned), r) for t, r in indexed
                   if abs(t-planned) <= 60 and r["route"].upper() in aliases and not r.get("_used")]
        matches.sort(key=lambda pair: pair[0])
        if matches and (len(matches) == 1 or matches[0][0] < matches[1][0]):
            row = matches[0][1]
            row.update(update, route=row["route"], _used=True)
        else:
            additions.append(dict(update, route=str(update["route"])))
    result = []
    for row in rows + additions:
        row.pop("_used", None)
        if row.get("cancelled") or not start <= datetime.fromisoformat(row["due"]).timestamp() < end:
            continue
        # Use the server's Winnipeg offset even if the phone has different timezone data.
        for field in ("due", "scheduled"):
            row[field] = datetime.fromisoformat(row[field]).astimezone(TZ).isoformat()
        result.append(row)
    return sorted(result, key=lambda r: datetime.fromisoformat(r["due"]).timestamp())


class FindView(HomeAssistantView):
    name = "api:canada_transit:find"
    url = "/api/canada_transit/find"
    requires_auth = True

    def __init__(self, hass, stops):
        self.hass = hass
        self.stops = stops
        self.standalone = None

    async def get(self, request):
        user = request[KEY_HASS_USER]
        if not permitted(self.hass, user):
            return self.json({"error": "Ask an administrator to add you to Transit viewers."})
        entries = [e for e in self.hass.config_entries.async_entries("canada_transit")
                   if e.state.value == "loaded" and e.data["source"] in ("winnipeg_fleet", "winnipeg")]
        if not entries:
            return self.json({"error": "Set up a Winnipeg Transit entry first."})
        entry = next((e for e in entries if e.data["source"] == "winnipeg_fleet"), entries[0])
        if entry.data["source"] == "winnipeg_fleet":
            fleet = entry.runtime_data
            self.standalone = None
        else:
            # Stop-only setups can browse the same GTFS model without any fleet polling.
            if self.standalone is None:
                self.standalone = Fleet(self.hass, {}, None)
            fleet = self.standalone
        if monotonic() >= fleet.reload_at:
            async with fleet.lock:
                await fleet.ensure_model(async_get_clientsession(self.hass), monotonic())
        model = fleet.model
        if model is None:
            return self.json({"error": fleet.gtfs_warning})
        stop = request.query.get("stop")
        if stop is None:
            async with self.stops.lock:
                if self.stops.users is None:
                    self.stops.users = await self.stops.store.async_load() or {}
                favorites = self.stops.users.get(user.id, [])
            return self.json(dict(**model.directory, favorites=favorites, warning=fleet.gtfs_warning,
                                  fleet=entry.data["source"] == "winnipeg_fleet"))
        if not re.fullmatch("[0-9]{5}", stop) or stop not in model.stops:
            return self.json({"error": "Unknown stop. Reopen Find a stop to reload the list."})
        day = None
        live = {}
        if "date" in request.query:
            try:
                day = date.fromisoformat(request.query["date"])
                if day == date.min:
                    raise ValueError
            except ValueError:
                return self.json({"error": "Choose a valid date."})
        else:
            async with self.stops.lock:
                live = await self.stops.lookup(entry, stop)
        now = datetime.now(TZ)
        warnings = [fleet.gtfs_warning, live.get("error")]
        selected = (day or now.date()).strftime("%Y%m%d")
        if not any(c["start_date"] <= selected <= c["end_date"] for c in model.calendar.values()):
            warnings.append("The downloaded timetable does not cover this date.")
        rows = await self.hass.async_add_executor_job(
            board, model, stop, now, day, live.get("departures", []) + live.get("cancelled", []))
        return self.json(dict(rows=rows, today=str(now.date()), now=now.isoformat(),
                              warning=" ".join(w for w in warnings if w)))
