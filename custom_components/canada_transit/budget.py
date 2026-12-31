"""Persistent rolling request limits for all local Winnipeg schedule calls."""
import asyncio
from collections import Counter
from datetime import timezone
from email.utils import parsedate_to_datetime
import time

from homeassistant.helpers.storage import Store

DEFAULTS={"daily":129600,"hourly":5400,"minute":90,"batch":30,"period":20}
WINDOWS=((86400,"daily"),(3600,"hourly"),(60,"minute"))


class Paused(Exception):
    """Request was not issued."""


def settings(hass):
    for entry in hass.config_entries.async_entries("canada_transit"):
        if entry.data.get("source")=="winnipeg_fleet":
            chosen={k:int(entry.options.get(k,v)) for k,v in DEFAULTS.items()}
            chosen["minute"]=min(90,chosen["minute"])
            return chosen
    return DEFAULTS.copy()


def get_budget(hass):
    key="canada_transit_requests"
    if key not in hass.data:
        hass.data[key]=Budget(Store(hass,1,key))
    return hass.data[key]


class Budget:
    def __init__(self,store):
        self.store=store
        self.lock=asyncio.Lock()
        self.history=None
        self.older=Counter()
        self.until=0

    async def reserve(self,limits,count):
        async with self.lock:
            if self.history is None:
                data=await self.store.async_load() or {}
                self.history=data.get("calls",[])
                self.older.update(dict(data.get("older",[])))
                self.until=data.get("until",0)
            now=time.time()
            # Store exact timestamps for the rolling minute. Group earlier
            # calls by minute end, conservatively retaining up to 60 s extra.
            for t in self.history:
                if now-86400<t<=now-60:
                    self.older[int(t//60)*60+60]+=1
            self.history=[t for t in self.history if t>now-60]
            self.older=Counter({t:n for t,n in self.older.items() if t>now-86400})
            if self.until>now:
                raise Paused("Provider cooldown active")
            for period,name in WINDOWS:
                available=limits[name]-sum(t>now-period for t in self.history)
                if period>60:
                    available-=sum(n for t,n in self.older.items() if t>now-period)
                if available<=0:
                    raise Paused("Local "+name+" budget reached")
                count=min(count,available)
            # Persist before sending, including failed requests and validation probes.
            self.history.extend([now]*count)
            await self.save()
            return count

    async def save(self):
        await self.store.async_save({"calls":list(self.history),"older":list(self.older.items()),"until":self.until})

    async def cooldown(self,response):
        if response.status!=429:
            return
        value=response.headers.get("Retry-After","")
        now=time.time()
        try:
            until=now+int(value)
        except ValueError:
            try:
                dt=parsedate_to_datetime(value)
                until=(dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
            except (ValueError,TypeError,OverflowError):
                until=now+120
        async with self.lock:
            self.until=max(self.until,until,now+65)
            await self.save()
