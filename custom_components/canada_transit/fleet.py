"""Background, permission-controlled fleet view with one shared API polling budget."""
import asyncio
import logging
import math
from datetime import date, datetime, timedelta
from typing import NamedTuple
import time
from aiohttp import web
from homeassistant.components.http import HomeAssistantView, KEY_HASS_USER
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from .estimates import Model, TZ
from .runs import GTFS
from .budget import get_budget, settings, WINDOWS, Paused
from .data import departures


class TripRequest(NamedTuple):
    key: str
    day: date
    run: str
    trip: str
    route: str


def trip_readings(payload,job,now,model):
    """Only use calls that independently match the selected GTFS trip."""
    trip=payload.get("trip",payload.get("trip-schedule",payload.get("tripSchedule",payload)))
    if not isinstance(trip,dict) or str(trip.get("key",job.key))!=job.key:
        return []
    readings=[]
    services=list(model.services(now))
    for call in trip.get("scheduled-stops",trip.get("scheduledStops",[])):
        stop=str((call.get("stop") or {}).get("key",""))
        if stop not in model.stops or "times" not in call:
            continue
        item={**call,"trip-key":job.key,"bus":call.get("bus") or trip.get("bus")}
        group={"route":{"key":job.route},"scheduled-stops":[item]}
        row=departures({"route-schedules":[group]},now-timedelta(minutes=3))["next"]
        if not row or row["delay_seconds"] is None:
            continue
        planned=datetime.fromisoformat(row["scheduled"]).astimezone(TZ)
        predicted=datetime.fromisoformat(row["arrival"] if row["arrival_estimated"] else row["due"])
        delta=(predicted-now).total_seconds()
        if not -90<=delta<=300:
            continue
        if model.match_call(stop,row,planned,services)!=[(job.day,job.run,job.trip)]:
            continue
        row["trip_reading"]=True
        readings.append((stop,row))
    return readings


def permitted(hass,user):
    if user.is_admin:
        return True
    return any(e.data.get("source")=="winnipeg_fleet" and getattr(user,"id",None) in e.options.get("viewers",[])
               for e in hass.config_entries.async_entries("canada_transit"))


class EstimateView(HomeAssistantView):
    name = "api:canada_transit:estimates"
    url = "/api/canada_transit/estimates"
    requires_auth = True

    def __init__(self,hass):
        self.hass=hass

    async def get(self,request):
        if not permitted(self.hass,request[KEY_HASS_USER]):
            raise web.HTTPForbidden()
        hass=self.hass
        for entry in hass.config_entries.async_entries("canada_transit"):
            if entry.data["source"]=="winnipeg_fleet" and entry.state.value=="loaded":
                fleet=entry.runtime_data
                query=getattr(request,"query",{})
                if "watch" in query:
                    fleet.watch(query.get("day"),query["watch"])
                if "run" in query:
                    async with fleet.lock:
                        for row in fleet.cache.get("rows",[]):
                            if row["run"]==query["run"] and row["service_date"]==query.get("day"):
                                detail=fleet.model.route_detail(row,fleet.cards.lookup)
                                fleet.priority=(row["service_date"],row["run"])
                                fleet.watch(*fleet.priority)
                                return self.json(detail)
                    raise web.HTTPNotFound()
                snapshot=fleet.latest() if entry.options.get("background",False) else await fleet.snapshot()
                if "stop" in query and "rows" in snapshot:
                    try:
                        target=fleet.target(query)
                    except (KeyError,ValueError,OverflowError):
                        raise web.HTTPBadRequest() from None
                    return self.json({**snapshot,"target":target})
                return self.json(snapshot)
        return self.json({"error":"Add Canada Transit and select winnipeg_fleet to enable estimates."})


class Fleet:
    def __init__(self,hass,config,cards):
        self.hass=hass
        self.cfg=config
        self.budget=get_budget(hass)
        self.cards=cards
        self.lock=asyncio.Lock()
        self.model=None
        self.assignment_store=None
        self.saved_assignments=[]
        self.priority=None
        self.watching={}
        self.focus_stop=None
        self.stop_samples={}
        self.history=hass.data.get("canada_transit_history")
        self.readings=[]
        self.reload_at=self.poll_at=self.refresh_at=0
        self.message="Waiting for a scheduled stop"
        self.cache={}
        self.gtfs_warning=""
        self.updated_at=None

    def watch(self,day,run):
        if any(r["service_date"]==day and r["run"]==run for r in self.cache.get("rows",())):
            self.watching[day,run]=time.monotonic()+40

    def target(self,query):
        stop=query["stop"]
        target=self.model.stop_target(stop,query)
        if target.get("point"):
            # Use one slot of the next regular batch, never an extra API request.
            self.focus_stop=stop
            rows=self.stop_samples.get(stop,[])
            matches=[r for r in rows if str(r["route"])==query["route"]
                     and datetime.fromisoformat(r["scheduled"])==datetime.fromisoformat(query["scheduled"])
                     and (not query.get("trip") or str(r["trip"])==query["trip"])]
            if len(matches)==1:
                target["update"]=matches[0]
        return target

    def latest(self):
        if self.updated_at is None:
            return self.cache or {"error":"Starting Winnipeg background updates. Waiting for the first sample…"}
        if time.monotonic()-self.updated_at>90:
            return {"error":"Background updates delayed. Waiting for a fresh snapshot…"}
        return self.cache

    async def run(self,entry):
        """One entry-owned producer. Readers never wait for a batch in progress."""
        while True:
            delay=10
            if entry.options.get("background",False):
                try:
                    result=await self.snapshot()
                    if "error" in result:
                        self.cache=result
                        self.updated_at=None
                    now=time.monotonic()
                    delay=max(1,min(15,self.poll_at-now))
                    if self.model is None:
                        delay=15
                except Exception as exc:
                    logging.getLogger(__name__).warning(
                        "Background update failed (%s), retrying",type(exc).__name__)
                    delay=30
            await asyncio.sleep(delay)

    async def sample(self,session,stop,now):
        if isinstance(stop,TripRequest):
            url=f"https://api.winnipegtransit.com/v4/trips/{stop.key}.json"
            params={"api-key":self.cfg["api_key"],"json-camel-case":"false"}
            async with session.get(url,params=params,timeout=12,allow_redirects=False) as response:
                await self.budget.cooldown(response)
                response.raise_for_status()
                payload=await response.json(content_type=None)
            return trip_readings(payload,stop,now,self.model)
        params={"api-key":self.cfg["api_key"],"json-camel-case":"false",
                "start":(now-timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%S"),
                "end":(now+timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S")}
        self.model.polled[stop]=now.timestamp()
        url=f"https://api.winnipegtransit.com/v4/stops/{stop}/schedule.json"
        async with session.get(url,params=params,timeout=12,allow_redirects=False) as response:
            await self.budget.cooldown(response)
            response.raise_for_status()
            payload=await response.json(content_type=None)
        return departures(payload,now-timedelta(minutes=3),limit=None)["departures"]

    async def poll(self,session,now,tick,limits):
        self.readings=[]
        count=min(limits["batch"],limits["minute"],limits["hourly"],limits["daily"])
        alerts=self.hass.data.get("canada_transit_alerts")
        if alerts and (active:=len(alerts.active_stops())):
            # Leave room in the shared rolling budget for two checks per stop per minute.
            batches=math.ceil(60/limits["period"])
            count=min(count,max(0,(limits["minute"]-2*active)//batches))
        if not count:
            self.poll_at=tick+limits["period"]
            return
        stops=await self.hass.async_add_executor_job(self.model.choose_batch,now,self.priority,count)
        focus=self.focus_stop
        self.focus_stop=None
        if focus and focus not in stops and count and now.timestamp()-self.model.polled.get(focus,0)>=55:
            stops=([focus]+stops)[:count]
        self.watching={k:v for k,v in self.watching.items() if v>tick}
        if self.watching:
            near=self.model.nearby_calls(now,self.watching)
            jobs=[]
            for row in self.cache.get("rows",()):
                if row["phase"]!="In service" or (row["service_date"],row["run"]) not in self.watching:
                    continue
                legs=self.model.blocks.get(row["sid"],{}).get(row["run"],())
                if row["leg"]>=len(legs):
                    continue
                _,_,tid,route,*_=legs[row["leg"]]
                day=date.fromisoformat(row["service_date"])
                key=self.model.trip_keys.get((day,tid))
                if key:
                    jobs.append(TripRequest(key,day,row["run"],tid,route))
            stops=list(dict.fromkeys(jobs[:count//2]+near+stops))[:count]
        self.stop_samples={s:r for s,r in self.stop_samples.items() if now.timestamp()-self.model.polled.get(s,0)<300}
        if not stops:
            self.poll_at=tick+60
            return
        self.priority=None
        self.poll_at=tick+max(limits["period"],*(period*count/limits[k] for period,k in WINDOWS))
        failures=[]
        matched=total=successful=trips=0
        pause=""
        for start in range(0,len(stops),5):
            group=stops[start:start+5]
            try:
                allowed=await self.budget.reserve(limits,len(group))
            except Paused as exc:
                pause=str(exc)
                break
            except Exception:
                pause="Request counter unavailable. Sampling paused."
                break
            group=group[:allowed]
            results=await asyncio.gather(*(self.sample(session,s,now) for s in group),return_exceptions=True)
            for stop,rows in zip(group,results):
                if isinstance(rows,BaseException):
                    failures.append(str(getattr(rows,"status",None) or type(rows).__name__))
                    continue
                if isinstance(stop,TripRequest):
                    if rows:
                        trips+=1
                    for code,reading in rows:
                        self.model.observe(code,[reading],now)
                        self.readings.append((code,reading))
                    continue
                self.stop_samples[stop]=rows
                self.readings.extend((stop,r) for r in rows)
                successful+=1
                matched+=self.model.observe(stop,rows,now)
                total+=len(rows)
            if self.budget.until>time.time():
                pause="Provider cooldown active"
                break
            if "401" in failures or "403" in failures or time.monotonic()-tick>14:
                break
        self.message=(f"{successful} stops at {now:%H:%M} · {matched}/{total} departures matched")
        if trips:
            self.message+=f" · {trips} trip schedules matched"
        if failures:
            self.message+=" · Failed: "+", ".join(sorted(set(failures)))
        if pause:
            self.message+=" · "+pause

    async def ensure_model(self,session,tick):
        """Refresh GTFS under self.lock without initiating fleet sampling."""
        if tick>=self.reload_at:
            try:
                async with session.get(GTFS,timeout=25) as response:
                    response.raise_for_status()
                    raw=await response.read()
                model=await self.hass.async_add_executor_job(Model,raw)
                if self.model is None and self.assignment_store is not None:
                    try:
                        self.saved_assignments=await self.assignment_store.async_load() or []
                    except Exception:
                        logging.getLogger(__name__).warning("Could not load saved fleet assignments")
                model.restore_assignments(self.model.dump_assignments() if self.model else self.saved_assignments,datetime.now(TZ))
                self.model=model
                self.stop_samples.clear()
                self.reload_at=tick+86400
                self.gtfs_warning=""
            except Exception:
                self.reload_at=tick+300
                self.gtfs_warning="GTFS unavailable. Retrying in five minutes."

    async def snapshot(self):
        async with self.lock:
            tick=time.monotonic()
            if tick<self.refresh_at and tick<self.poll_at:
                return self.cache
            session=async_get_clientsession(self.hass)
            await self.ensure_model(session,tick)
            if self.model is None:
                return {"error":self.gtfs_warning}
            now=datetime.now(TZ)
            limits=settings(self.hass)
            if tick>=self.poll_at:
                await self.poll(session,now,tick,limits)
            now=datetime.now(TZ)
            rows=await self.hass.async_add_executor_job(self.model.positions,now,self.cards.lookup)
            if self.history:
                readings,self.readings=self.readings,[]
                await self.history.process(self.hass,self.model,now,readings,rows)
            warnings=[self.gtfs_warning]
            if self.assignment_store is not None:
                records=self.model.dump_assignments()
                if records!=self.saved_assignments:
                    try:
                        await self.assignment_store.async_save(records)
                        self.saved_assignments=records
                    except Exception:
                        warnings.append("Fleet memory available for this session only.")
            if not self.cards.lookup:
                warnings.append("No run cards loaded yet.")
            if not list(self.model.services(now)):
                warnings.append("No GTFS service for this date.")
            usage=sum(t>time.time()-60 for t in self.budget.history or [])
            status=self.message+f" · {usage}/{limits['minute']} local calls in 60s"
            self.cache=dict(rows=rows,generated=now.timestamp(),next_poll=max(0,self.poll_at-time.monotonic()),time=now.strftime("%H:%M:%S"),status=status,
                            history=self.history.stats if self.history else None,warning=" ".join(warnings).strip())
            self.updated_at=time.monotonic()
            self.refresh_at=tick+12
            return self.cache
