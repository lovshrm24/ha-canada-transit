"""Learn from existing Winnipeg predictions. No network access or polling here."""
import asyncio
from bisect import bisect_left
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import blake2s
import logging
from pathlib import Path
import sqlite3
from statistics import median

from .data import WINNIPEG

_LOGGER = logging.getLogger(__name__)
DAYS = 42
LIMIT = 250000
MIN_TRIPS = 5
NEAR = 75

# The two stored endpoint times determine travel time. A view avoids duplicating
# every pair and automatically reflects a better endpoint observation.
SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    day INTEGER, journey BLOB, vehicle BLOB, pattern TEXT, slot INTEGER,
    place TEXT, planned INTEGER, eta INTEGER, seen INTEGER, kind TEXT,
    PRIMARY KEY(day,journey,place)
);
CREATE INDEX IF NOT EXISTS by_stop ON calls(pattern,place,slot,day DESC);
CREATE VIEW IF NOT EXISTS travel_times AS
 SELECT b.day, b.journey, b.pattern, b.slot, a.place origin, b.place destination,
        b.kind, a.kind origin_kind, b.eta-a.eta seconds, b.planned-a.planned scheduled
 FROM calls a JOIN calls b ON a.day=b.day AND a.journey=b.journey
 AND a.vehicle=b.vehicle AND a.pattern=b.pattern
 WHERE b.seen-a.seen>=30 AND b.planned-a.planned BETWEEN 60 AND 1800
 AND b.eta-a.eta BETWEEN 30 AND 2700;
"""
INSERT = """
INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(day,journey,place) DO UPDATE SET
 vehicle=excluded.vehicle, planned=excluded.planned, eta=excluded.eta,
 seen=excluded.seen, kind=excluded.kind
WHERE abs(excluded.seen-excluded.eta)<abs(calls.seen-calls.eta)
 OR (abs(excluded.seen-excluded.eta)=abs(calls.seen-calls.eta) AND excluded.seen>calls.seen)
"""


def token(*parts):
    return blake2s(repr(parts).encode(),digest_size=12).digest()


@dataclass(frozen=True)
class Call:
    day: int
    journey: bytes
    vehicle: bytes | None
    pattern: str
    slot: int
    place: str
    planned: int
    kind: str


def identify(model,stop,row):
    """Use the scheduled call, never a predicted time, for matching."""
    dt=datetime.fromisoformat(row["scheduled"]).astimezone(WINNIPEG)
    bus=row.get("bus")
    arrival=bool(row.get("arrival_scheduled") and
                 (row.get("arrival_estimated") or row.get("delay_seconds") is None))
    planned=int(datetime.fromisoformat(row["arrival_scheduled"] if arrival else row["scheduled"]).timestamp())
    if model:
        hits=model.match_call(stop,row,dt,list(model.services(dt)))
        if len(hits)!=1:
            return None
        day,_,tid=hits[0]
        sid,pattern=model.history_patterns[tid]
        second=(dt.date()-day).days*86400+dt.hour*3600+dt.minute*60+dt.second
        choices=[(abs(dep-second),i) for i,(code,dep) in enumerate(model.trip_calls[tid])
                 if code==stop and abs(dep-second)<=60]
        if len(choices)!=1:
            return None
        place=stop+"."+str(choices[0][1])
        pattern=sid+"/"+pattern
        journey=token(day,pattern,tid)
    elif row.get("variant_key") and row.get("trip") is not None:
        # The map may not have loaded GTFS yet. Keep this distinct from GTFS
        # profiles and separate the hours after midnight on the service day.
        day=(dt-timedelta(hours=3)).date()
        kind="weekday" if day.weekday()<5 else str(day.weekday())
        pattern=f"api/{row['route']}/{row['variant_key']}/{kind}"
        journey=token(day,pattern,row["trip"])
        place=stop
    else:
        return None
    return Call(day.toordinal(),journey,token(journey,str(bus)) if bus else None,
                pattern,dt.hour//2,place,planned,"arrival" if arrival else "departure")


def robust(rows):
    """Require multiple dates and consistent readings, counting each trip once."""
    if len(rows)<MIN_TRIPS or len({day for day,_ in rows})<2:
        return None
    values=[v for _,v in rows]
    center=median(values)
    mad=median(abs(v-center) for v in values)
    if mad>120:
        return None
    kept=[(d,v) for d,v in rows if abs(v-center)<=max(90,3*mad)]
    if len(kept)<MIN_TRIPS or len({d for d,_ in kept})<2:
        return None
    return round(median(v for _,v in kept)),len(kept)


def forecast(db,c,now,live=None):
    """Prefer a matched upstream estimate plus historical elapsed travel time."""
    anchor=None
    if c.vehicle and 0<c.planned-now<=1800:
        anchors=db.execute("""
            SELECT place,planned,eta,kind FROM calls WHERE day=? AND journey=? AND vehicle=?
            AND planned BETWEEN ? AND ? AND eta BETWEEN ? AND ? AND place!=?
            ORDER BY planned DESC LIMIT 4
            """,(c.day,c.journey,c.vehicle,c.planned-1800,c.planned-60,now-600,now,c.place))
        for origin,scheduled,eta,kind in anchors:
            duration=c.planned-scheduled
            historical=db.execute("""
                SELECT day,seconds FROM travel_times
                WHERE pattern=? AND slot=? AND origin=? AND destination=?
                AND kind=? AND origin_kind=? AND day>=? AND day<?
                AND abs(scheduled-?)<=? ORDER BY day DESC LIMIT 60
                """,(c.pattern,c.slot,origin,c.place,c.kind,kind,c.day-DAYS,c.day,
                     duration,max(45,round(duration*.2)))).fetchall()
            profile=robust(historical)
            if profile:
                seconds,n=profile
                if not duration*.4<=seconds<=duration*2.5:
                    continue
                anchor=origin.split(".")[0]
                proposed=eta+seconds
                break
    if not anchor:
        profile=robust(db.execute("""
            SELECT day,eta-planned FROM calls WHERE pattern=? AND slot=? AND place=?
            AND kind=? AND day>=? AND day<? ORDER BY day DESC LIMIT 60
            """,(c.pattern,c.slot,c.place,c.kind,c.day-DAYS,c.day)).fetchall())
        if not profile:
            return None
        delay,n=profile
        proposed=c.planned+delay
    if not -300<=proposed-c.planned<=1200:
        return None
    method="travel time" if anchor else "typical delay"
    used=live is None
    result=dict(samples=n,method=method,kind=c.kind,stop=c.place.split(".")[0])
    if anchor:
        result.update(origin=anchor,seconds=seconds)
    if live is not None and anchor and live-now>120 and proposed>now and abs(proposed-live)<=300:
        # Keep the agency estimate dominant. Never delay a phone alert.
        correction=max(-90,min(90,round((proposed-live)*.35)))
        if abs(correction)>=15:
            proposed=live+correction
            used=True
            result["method"]="blended"
    stamp=datetime.fromtimestamp(proposed,WINNIPEG)
    result.update(eta=stamp.isoformat(),local=stamp.strftime("%H:%M"),
                  delay=proposed-c.planned,used=used)
    return result


class TravelHistory:
    def __init__(self,path):
        self.path=Path(path)
        self.lock=asyncio.Lock()
        self.prune_at=0
        self.stats={"samples":0}
        self.failed=False

    async def process(self,hass,model,now,readings,positions=None,learn_only=False):
        async with self.lock:
            try:
                stats=await hass.async_add_executor_job(
                    self._process,model,now,readings,positions,learn_only)
                self.stats=stats
                self.failed=False
            except Exception as exc:
                if not self.failed:
                    _LOGGER.warning("Local transit history unavailable (%s). Continuing with Winnipeg estimates.",type(exc).__name__)
                self.stats={"unavailable":True}
                self.failed=True

    def _process(self,model,now,readings,positions=None,learn_only=False):
        if not readings and not positions and not self.path.exists():
            return {"samples":0}
        stamp=int(now.timestamp())
        pending=[]
        insert=[]
        for stop,row in readings:
            row.pop("history",None)
            call=identify(model,str(stop),row)
            if not call:
                continue
            live=None
            if row.get("delay_seconds") is not None:
                live=int(datetime.fromisoformat(row["arrival"] if call.kind=="arrival" else row["due"]).timestamp())
            seen=int(row.get("checked",stamp))
            if live is not None and call.vehicle and abs(seen-stamp)<=60 and abs(live-seen)<=NEAR and -300<=live-call.planned<=1200:
                insert.append((call.day,call.journey,call.vehicle,call.pattern,call.slot,call.place,
                               call.planned,live,seen,call.kind))
            if not learn_only and 0<(live or call.planned)-stamp<=3600:
                pending.append((row,call,live))
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path,timeout=2)) as db, db:
            if self.prune_at==0 or not db.execute("PRAGMA user_version").fetchone()[0]:
                db.executescript(SCHEMA+"PRAGMA user_version=1;")
                self.path.chmod(0o600)
            if insert:
                db.executemany(INSERT,insert)
            if stamp>=self.prune_at:
                cutoff=now.astimezone(WINNIPEG).date().toordinal()-DAYS
                db.execute("DELETE FROM calls WHERE day<?",(cutoff,))
                self.prune_at=stamp+3600
            count=db.execute("SELECT count(*) FROM calls").fetchone()[0]
            if count>LIMIT:
                # Trim in chunks rather than sorting the table on every new row.
                db.execute("""DELETE FROM calls WHERE rowid IN
                            (SELECT rowid FROM calls ORDER BY day,rowid LIMIT ?)""",(count-LIMIT+5000,))
                count=db.execute("SELECT count(*) FROM calls").fetchone()[0]
            for row,c,live in pending:
                estimate=forecast(db,c,stamp,live)
                if estimate and datetime.fromisoformat(estimate["eta"]).timestamp()>stamp:
                    row["history"]=estimate
            if positions:
                self._map(db,model,now,positions)
            return {"samples":count}

    def _map(self,db,model,now,positions):
        """Add a separate prediction at the next GTFS call. Keep live data intact."""
        for r in positions:
            if r["phase"]!="In service":
                continue
            day=datetime.fromisoformat(r["service_date"]).date()
            _,_,tid,route,_,deps,arrs=model.blocks[r["sid"]][r["run"]][r["leg"]]
            sec=(now.date()-day).days*86400+now.hour*3600+now.minute*60+now.second
            idx=bisect_left(arrs,sec-(r["delay"] or 0))
            if idx>=len(deps):
                continue
            stop=model.trip_calls[tid][idx][0]
            sid,pattern=model.history_patterns[tid]
            pattern=sid+"/"+pattern
            journey=token(day,pattern,tid)
            vehicle=token(journey,str(r["bus"])) if r["bus_source"]=="Reported" else None
            midnight=datetime(day.year,day.month,day.day,tzinfo=WINNIPEG)
            for kind,at in (("arrival",arrs[idx]),("departure",deps[idx])):
                c=Call(day.toordinal(),journey,vehicle,pattern,(deps[idx]%86400)//7200,
                       stop+"."+str(idx),int((midnight+timedelta(seconds=at)).timestamp()),kind)
                estimate=forecast(db,c,int(now.timestamp()))
                if estimate:
                    estimate["used"]=r["delay"] is None
                    r["history"]=estimate
                    break
