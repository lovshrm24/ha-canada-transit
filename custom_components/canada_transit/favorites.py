"""Authenticated, per-user Winnipeg stop lists."""
import asyncio
import re
import time
from aiohttp import web
from homeassistant.components.http import HomeAssistantView, KEY_HASS_USER
from homeassistant.helpers.storage import Store
from .fleet import permitted
from .budget import Paused


class StopsView(HomeAssistantView):
    name="api:canada_transit:stops"
    url="/api/canada_transit/stops"
    requires_auth=True

    def __init__(self,hass,fetch):
        self.hass=hass
        self.fetch=fetch
        self.store=Store(hass,1,"canada_transit.favorites",private=True)
        self.lock=asyncio.Lock()
        self.cache={}
        self.users=None
        self.semaphore=asyncio.Semaphore(3)

    async def get(self,request):
        return await self.handle(request,None)

    async def post(self,request):
        if request.content_type!="application/json":
            raise web.HTTPBadRequest()
        body=await request.json()
        if not isinstance(body,dict) or body.get("action") not in ("add","remove"):
            raise web.HTTPBadRequest()
        return await self.handle(request,body)

    async def handle(self,request,body):
        user=request[KEY_HASS_USER]
        if not permitted(self.hass,user):
            return self.json({"denied":True})
        entries=[e for e in self.hass.config_entries.async_entries("canada_transit")
                 if e.state.value=="loaded" and e.data["source"] in ("winnipeg_fleet","winnipeg")]
        if not entries:
            return self.json({"error":"Set up a Winnipeg entry first."})
        entry=next((e for e in entries if e.data["source"]=="winnipeg_fleet"),entries[0])
        async with self.lock:
            if self.users is None:
                self.users=await self.store.async_load() or {}
            stops=list(self.users.get(user.id,[]))
            if body is not None:
                stop=str(body.get("stop","")).strip()
                if not re.fullmatch("[0-9]{5}",stop):
                    return self.json({"error":"Enter a five-digit Winnipeg stop number."})
                if body["action"]=="add" and stop not in stops:
                    response=await self.lookup(entry,stop)
                    if response.get("error"):
                        return self.json(response)
                    stops.append(stop)
                if body["action"]=="remove" and stop in stops:
                    stops.remove(stop)
                updated={**self.users,user.id:stops}
                await self.store.async_save(updated)
                self.users=updated
                if body.get("ids_only") is True:
                    return self.json({"favorites":stops})
            items=await asyncio.gather(*(self.lookup(entry,s) for s in stops))
        items=[{"stop":item["stop"],"departures":item["departures"][:15]} if "departures" in item else item for item in items]
        history=getattr(self.hass,"data",{}).get("canada_transit_history")
        return self.json({"items":items,"history":history.stats if history else None})

    async def lookup(self,entry,stop):
        key=(entry.entry_id,stop)
        now=time.monotonic()
        if key in self.cache and self.cache[key][0]>now:
            return self.cache[key][1]
        result={"stop":stop}
        try:
            async with self.semaphore:
                data=await self.fetch(self.hass,{"source":"winnipeg","stop":stop,"board":True,
                                                "api_key":entry.data["api_key"]})
            rows=data["departures"]
            if entry.data["source"]=="winnipeg_fleet":
                fleet=entry.runtime_data
                if fleet.model:
                    fleet.model.describe_stop(stop,rows,fleet.cards)
            result["departures"]=rows
            result["cancelled"]=data.get("cancelled",[])
        except Paused:
            result["error"]="Request budget paused. Try again later."
        except Exception as exc:
            result["error"]="Stop not found." if getattr(exc,"status",0)==404 else "Stop lookup failed. Check the number and try again."
        self.cache={k:v for k,v in self.cache.items() if v[0]>now}
        self.cache[key]=(now+(30 if "error" in result else 120),result)
        return result
