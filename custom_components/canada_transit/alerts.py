"""One-shot Winnipeg stop alerts, independent of the fleet and panel."""
import asyncio
from collections import Counter
from datetime import datetime
import logging
import math
import time
from uuid import uuid4

from aiohttp import web
from homeassistant.components.http import HomeAssistantView, KEY_HASS_USER
from homeassistant.helpers.storage import Store
from homeassistant.util import slugify

from .budget import Paused
from .data import WINNIPEG
from .fleet import permitted

_LOGGER = logging.getLogger(__name__)


def phones(hass, uid):
    """Never accept a service name or a target supplied by the browser."""
    entries = hass.config_entries.async_entries("mobile_app")
    names = {e.entry_id: slugify("mobile_app_" + e.data["device_name"])
             for e in entries if e.data.get("device_name")}
    counts = Counter(names.values())
    return {e.entry_id: (e.data["device_name"], names[e.entry_id]) for e in entries
            if e.entry_id in names and e.state.value == "loaded"
            and e.data.get("user_id") == uid and counts[names[e.entry_id]] == 1
            and hass.services.has_service("notify", names[e.entry_id])}


def same_call(row, alert):
    return (str(row["route"]) == str(alert["route"]) and row["scheduled"] == alert["scheduled"]
            and (alert.get("trip") is None or str(row.get("trip")) == str(alert["trip"])))


def prediction(row):
    if row.get("arrival_estimated") and row.get("arrival"):
        return row["arrival"], "arrival"
    if row.get("delay_seconds") is not None:
        return row["due"], "departure"
    return None, None


class Alerts(HomeAssistantView):
    name = "api:canada_transit:alerts"
    url = "/api/canada_transit/alerts"
    requires_auth = True

    def __init__(self, hass, stops):
        self.hass = hass
        self.stops = stops
        self.store = Store(hass, 1, "canada_transit.alerts", private=True)
        self.lock = asyncio.Lock()
        self.records = {}
        self.next_check = {}
        self.samples = {}
        self.status = {}
        self.running = False

    async def load(self):
        self.records = await self.store.async_load() or {}

    def active_stops(self):
        return {a["stop"] for a in self.records.values() if "done" not in a}

    def response(self, uid, error=None):
        devices = phones(self.hass, uid)
        items = [dict(id=k, stop=a["stop"], route=a["route"], scheduled=a["scheduled"],
                      trip=a["trip"], time=a["time"], device=devices.get(a["device"], ("Phone unavailable",))[0],
                      status=a.get("done", self.status.get(k, "Watching")), active="done" not in a)
                 for k, a in self.records.items() if a["uid"] == uid]
        return self.json(dict(phones=[dict(id=k, name=v[0]) for k,v in devices.items()],
                              alerts=items, error=error))

    async def get(self, request):
        user = request[KEY_HASS_USER]
        if not permitted(self.hass, user):
            raise web.HTTPForbidden()
        return self.response(user.id)

    def entries(self):
        return [e for e in self.hass.config_entries.async_entries("canada_transit")
                if e.state.value == "loaded" and e.data["source"] in ("winnipeg", "winnipeg_fleet")]

    def listed(self, uid, stop):
        for entry in self.entries():
            if entry.data.get("stop") == stop and entry.data["source"] == "winnipeg":
                yield from (entry.runtime_data.data or {}).get("departures", [])
            if stop in (self.stops.users or {}).get(uid, []):
                cached = self.stops.cache.get((entry.entry_id, stop))
                if cached:
                    yield from cached[1].get("departures", [])

    async def post(self, request):
        user = request[KEY_HASS_USER]
        if not permitted(self.hass, user):
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPBadRequest()
        body = await request.json()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        uid = user.id
        async with self.lock:
            if body.get("action") == "remove":
                key = str(body.get("id"))
                if self.records.get(key, {}).get("uid") == uid:
                    await self.replace(key, None)
            elif body.get("action") == "add":
                device = str(body.get("device"))
                if device not in phones(self.hass, uid):
                    return self.response(uid, "Choose a Companion App phone registered to your account.")
                stop = str(body.get("stop"))
                if not all(k in body for k in ("route", "scheduled", "trip")):
                    raise web.HTTPBadRequest()
                row = next((r for r in self.listed(uid, stop)
                            if same_call(r, body) and str(r.get("trip")) == str(body["trip"])), None)
                if row is None:
                    return self.response(uid, "Departure changed. Refresh My stops and try again.")
                stamp = datetime.fromisoformat(row["scheduled"]).timestamp()
                due = datetime.fromisoformat(prediction(row)[0] or row["due"]).timestamp()
                if due <= time.time():
                    return self.response(uid, "This departure has passed. Refresh My stops.")
                if any(a["uid"] == uid and a["stop"] == stop and same_call(row, a)
                       for a in self.records.values()):
                    return self.response(uid, "An alert already exists for this departure.")
                record = dict(uid=uid, device=device, stop=stop, route=row["route"],
                              trip=row.get("trip"), scheduled=row["scheduled"],
                              time=datetime.fromtimestamp(stamp, WINNIPEG).strftime("%H:%M"),
                              expires=max(stamp,due)+3600)
                await self.replace(uuid4().hex, record)
            else:
                raise web.HTTPBadRequest()
        return self.response(uid)

    async def replace(self, key, value):
        updated = dict(self.records)
        if value is None:
            updated.pop(key, None)
        else:
            updated[key] = value
        await self.store.async_save(updated)
        self.records = updated
        self.status.pop(key, None)

    async def tick(self, _now=None):
        if self.running or not self.records:
            return
        self.running = True
        try:
            await self.check()
        except Exception as exc:
            _LOGGER.warning("Transit alert check failed (%s)", type(exc).__name__)
        finally:
            self.running = False

    async def check(self):
        now = time.time()
        groups = {}
        for key, a in list(self.records.items()):
            if a["expires"] <= now:
                async with self.lock:
                    if self.records.get(key) is a:
                        await self.replace(key, None)
                continue
            if "done" in a:
                continue
            user = await self.hass.auth.async_get_user(a["uid"])
            if not user or not user.is_active or not permitted(self.hass, user):
                async with self.lock:
                    if self.records.get(key) is a:
                        await self.replace(key, None)
                continue
            groups.setdefault(a["stop"], []).append((key, a))
        entries = self.entries()
        if not entries:
            return
        entry = next((e for e in entries if e.data["source"] == "winnipeg_fleet"), entries[0])
        self.next_check = {s:t for s,t in self.next_check.items() if s in groups}
        self.samples = {s:rows for s,rows in self.samples.items() if s in groups}
        for stop in sorted(groups, key=lambda s: self.next_check.get(s,0)):
            if self.next_check.get(stop,0) <= time.time():
                self.next_check[stop] = time.time()+30
                self.samples.pop(stop,None)
                try:
                    data = await self.stops.fetch(self.hass, {"source":"winnipeg", "stop":stop,
                                                            "api_key":entry.data["api_key"], "alert":True})
                    self.samples[stop] = data["departures"]
                except Exception as exc:
                    for key, _ in groups[stop]:
                        self.status[key] = "Waiting for API budget" if isinstance(exc, Paused) else "Stop unavailable, retrying"
            # Count down locally between requests. Discard failed or outdated samples.
            if stop not in self.samples:
                continue
            for key, a in groups[stop]:
                if self.records.get(key) is not a:
                    continue
                rows = [r for r in self.samples[stop] if same_call(r,a)]
                if len(rows) != 1:
                    self.status[key] = "Waiting for matching trip"
                    continue
                row = rows[0]
                eta, kind = prediction(row)
                if not eta:
                    self.status[key] = "Waiting for an estimate"
                    continue
                due = datetime.fromisoformat(eta)
                remaining = due.timestamp()-time.time()
                self.status[key] = f"Estimated {kind} {due.astimezone(WINNIPEG):%H:%M}"
                if 0 < remaining <= 300:
                    await self.send(key,a,row,kind,due)

    async def send(self,key,a,row,kind,due):
        async with self.lock:
            if self.records.get(key) is not a:
                return
            user = await self.hass.auth.async_get_user(a["uid"])
            if not user or not user.is_active or not permitted(self.hass,user):
                await self.replace(key,None)
                return
            phone = phones(self.hass,a["uid"]).get(a["device"])
            if not phone:
                self.status[key] = "Phone unavailable, retrying"
                return
            seconds = due.timestamp()-time.time()
            if not 0 < seconds <= 300:
                return
            label = f"Bus {row['bus']} · " if row.get("bus") else ""
            payload = {"title":f"{label}Route {a['route']} · {math.ceil(seconds/60)} min away",
                       "message":f"Stop {a['stop']} · Estimated {kind} {due.astimezone(WINNIPEG):%H:%M} Winnipeg",
                       "data":{"tag":"canada-transit-"+key, "url":"/canada-transit", "clickAction":"/canada-transit"}}
            # Claim before dispatch so a Core restart cannot repeat a push.
            claimed = dict(a, done="Delivery unconfirmed")
            await self.replace(key, claimed)
        try:
            await self.hass.services.async_call("notify",phone[1],payload,blocking=True)
        except Exception as exc:
            _LOGGER.warning("Transit phone notification failed (%s)", type(exc).__name__)
            return
        async with self.lock:
            if self.records.get(key) is claimed:
                await self.replace(key,dict(a,done="Sent to Companion App"))
