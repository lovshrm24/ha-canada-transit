"""Winnipeg service-day model. Coordinates are predictions, never GPS."""
import csv
import io
import math
import re
import zipfile
from hashlib import blake2s
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Winnipeg")
GARAGES = {"Fort Rouge Garage": (49.8679,-97.1390), "Brandon Garage": (49.8674,-97.1430),
           "North Garage": (49.9263,-97.1250)}
DAYS = ("monday","tuesday","wednesday","thursday","friday","saturday","sunday")
KINDS = {"1":"Weekday","2":"Saturday","3":"Sunday"}


def seconds(s):
    h,m,*rest = map(int,s.split(":"))
    return h*3600+m*60+(rest[0] if rest else 0)


def distance(a,b):
    return math.hypot((b[0]-a[0])*111000,(b[1]-a[1])*72000)


def along(points, fraction):
    lengths = [distance(a,b) for a,b in zip(points,points[1:])]
    remaining = sum(lengths)*min(1,max(0,fraction))
    for a,b,length in zip(points,points[1:],lengths):
        if length and remaining <= length:
            return tuple(x+(y-x)*remaining/length for x,y in zip(a,b))
        remaining -= length
    return points[-1]


def motion(parts,clock,horizon=45):
    """Timed route vertices in seconds relative to this snapshot."""
    keys=[]
    for start,end,points in parts:
        if end<=clock or end<=start:
            continue
        if start>=clock+horizon:
            break
        lengths=[distance(p,q) for p,q in zip(points,points[1:])]
        total=sum(lengths)
        if total<0.1:
            continue
        elapsed=start
        for p,q,length in zip(points,points[1:],lengths):
            if length<=0:
                continue
            arrival=elapsed+(end-start)*length/total
            if arrival>clock and elapsed<clock+horizon:
                for time in (max(clock,elapsed),min(clock+horizon,arrival)):
                    f=(time-elapsed)/(arrival-elapsed)
                    key=[round(time-clock,3),round(p[0]+f*(q[0]-p[0]),6),round(p[1]+f*(q[1]-p[1]),6)]
                    if not keys or key[0]>keys[-1][0]:
                        keys.append(key)
            elapsed=arrival
            if elapsed>=clock+horizon:
                break
    return keys


def passenger_parts(path,depart,arrive,j):
    for k in range(j,len(path)-1):
        p,left,line=path[k]
        q,right,_=path[k+1]
        trace=line[left:right+1]
        if len(trace)<2 or distance(p,trace[0])>=120 or distance(q,trace[-1])>=120:
            trace=[p,q]
        yield depart[k],arrive[k+1],trace


def wall(dt):
    return dt.hour*3600+dt.minute*60+dt.second


class Model:
    def __init__(self, raw):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            def rows(name):
                with z.open(name+".txt") as f:
                    yield from csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig"))
            self.calendar={r["service_id"]:r for r in rows("calendar")}
            self.exceptions={(r["service_id"],r["date"]):r["exception_type"] for r in rows("calendar_dates")}
            routes={r["route_id"]:dict(id=r["route_id"],label=r["route_short_name"] or r["route_id"],
                        name=r["route_long_name"],color=r.get("route_color"),text=r.get("route_text_color"),
                        paths=[]) for r in rows("routes")} if "routes.txt" in z.namelist() else {}
            self.directory={"routes":list(routes.values()),"stops":{}}
            self.headsigns={}
            self.extra_calls=defaultdict(list)
            path_counts=defaultdict(int)
            self.names={}
            self.stops={}
            self.crossings=defaultdict(list)
            for r in rows("stops"):
                point=(float(r["stop_lat"]),float(r["stop_lon"]))
                self.stops[r["stop_id"]]=point
                self.directory["stops"][r["stop_id"]]=[r["stop_name"],*point]
                self.names.setdefault(point,r["stop_name"])
                name=re.sub(r"^\w+bound ", "", r["stop_name"].lower()).split(" (")[0]
                if " at " in name:
                    self.crossings[tuple(sorted(name.split(" at ")))].append(point)
            self.shapes=defaultdict(list)
            for r in rows("shapes"):
                self.shapes[r["shape_id"]].append((int(r["shape_pt_sequence"]),float(r["shape_pt_lat"]),float(r["shape_pt_lon"])))
            for k,line in self.shapes.items():
                self.shapes[k]=[p[1:] for p in sorted(line)]
            meta={r["trip_id"]:r for r in rows("trips")}
            self.blocks=defaultdict(lambda:defaultdict(list))
            self.patterns={}
            self.calls=defaultdict(list)
            self.trip_calls={}
            self.history_patterns={}
            stops={s:s for s in self.stops}
            times=defaultdict(list)
            for r in rows("stop_times"):
                times[r["trip_id"]].append((int(r["stop_sequence"]),seconds(r["arrival_time"]),
                                            seconds(r["departure_time"]),stops[r["stop_id"]]))
            while times:
                trip,seq=times.popitem()
                r=meta[trip]
                sid=r["service_id"]
                seq.sort()
                head=self.headsigns[trip]=r.get("trip_headsign","")
                route=r["route_id"]
                ordered=tuple(x[3] for x in seq)
                path_counts[route,head,r.get("direction_id",""),ordered]+=1
                if not re.fullmatch(r"\d+-\d+-\d+",r["block_id"]):
                    for _,_,dep,stop in seq:
                        self.extra_calls[sid,stop].append((dep,route,None,trip))
                    continue
                run=r["block_id"].split("-",1)[1]
                self.trip_calls[trip]=[(stop,dep) for _,_,dep,stop in seq]
                pattern=(r["shape_id"],ordered)
                # Ordered stop IDs keep directions, branches and loops separate.
                fingerprint=blake2s(",".join(pattern[1]).encode(),digest_size=10).hexdigest()
                self.history_patterns[trip]=(sid,r["route_id"]+"/"+fingerprint)
                if pattern not in self.patterns:
                    self.patterns[pattern]=self.trace(*pattern)
                path=self.patterns[pattern]
                departures=[x[2] for x in seq]
                arrivals=[x[1] for x in seq]
                self.blocks[sid][run].append((departures[0],arrivals[-1],trip,r["route_id"],path,departures,arrivals))
                for _,arr,dep,stop in seq:
                    self.calls[sid,stop].append((dep,r["route_id"],run,trip))
            for route,head,direction,ordered in sorted(path_counts,key=path_counts.get,reverse=True):
                if route in routes:
                    routes[route]["paths"].append(dict(head=head,direction=direction,stops=ordered))
            for runs in self.blocks.values():
                for trips in runs.values():
                    trips.sort()
            for calls in self.calls.values():
                calls.sort()
        self.windows={trip:(a,b) for runs in self.blocks.values() for trips in runs.values()
                      for a,b,trip,*_ in trips}
        self.assignments={}
        self.conflicts={}
        self.sample_rank={}
        self.zero_checks={}
        self.trip_keys={}
        self.observed={}
        self.polled={}

    def corridor(self,p,q,detail):
        # Stop names provide approximate waypoints, never road-level navigation.
        if len(detail)>400 or "via " not in detail.lower():
            return [p,q]
        streets=detail.lower().split("via ",1)[1].removesuffix(" to").split(",")
        streets=[re.sub(r"^(?:hard )?[lr] ", "", street.strip()) for street in streets]
        points=[p]
        for pair in zip(streets,streets[1:]):
            options=self.crossings.get(tuple(sorted(pair)))
            if not options or any(distance(options[0],x)>350 for x in options):
                continue
            points.append(tuple(sum(v)/len(v) for v in zip(*options)))
        points.append(q)
        if sum(distance(a,b) for a,b in zip(points,points[1:]))>2.5*distance(p,q)+1200:
            return [p,q]
        return points

    def trace(self,shape,stops):
        line=self.shapes[shape]
        result=[]
        pos=0
        for stop in stops:
            p=self.stops[stop]
            if not line:
                result.append((p,0,[]))
                continue
            # Search forward so loop routes do not jump back to an earlier stop.
            best=pos
            cost=float("inf")
            for j in range(pos,len(line)):
                d=distance(p,line[j])
                if d<cost:
                    best,cost=j,d
                if cost<50 and d>150:
                    break
            pos=best
            result.append((p,pos,line))
        return result

    def services(self,now):
        for offset in (0,1):
            day=now.date()-timedelta(days=offset)
            ds=day.strftime("%Y%m%d")
            for sid,c in self.calendar.items():
                regular=c["start_date"]<=ds<=c["end_date"] and c[DAYS[day.weekday()]]=="1"
                if self.exceptions.get((sid,ds),"1" if regular else "2")=="1":
                    yield day,sid,wall(now)+offset*86400

    def choose(self,now,priority=None):
        return next(iter(self.choose_batch(now,priority,1)),None)

    def nearby_calls(self,now,watch):
        """Sample the next few stops on watched trips, including late movements."""
        groups=[]
        for day,sid,t in self.services(now):
            for ds,run in watch:
                if ds!=str(day):
                    continue
                trips=self.blocks[sid].get(run,())
                best=None
                for start,end,tid,*_ in trips:
                    obs=self.observed.get((day,tid))
                    if obs and now.timestamp()-obs[0]>180:
                        obs=None
                    delay=obs[3] if obs else 0
                    if start<=t-delay<=end:
                        if best is None or (obs and obs[0]>best[0]):
                            best=(obs[0] if obs else 0,tid,delay)
                if not best:
                    continue
                _,tid,delay=best
                candidates=[]
                for stop,sec in self.trip_calls[tid]:
                    ahead=sec+delay-t
                    if -155<=sec-t<=1750 and -30<=ahead<=600:
                        candidates.append((abs(ahead-45),stop))
                if candidates:
                    groups.append(list(dict.fromkeys(s for _,s in sorted(candidates)))[:3])
        return list(dict.fromkeys(g[i] for i in range(3) for g in groups if i<len(g)))

    def choose_batch(self,now,priority,count):
        """Greedily cover different active trips, avoiding repeated corridors."""
        stamp=now.timestamp()
        scores=defaultdict(dict)
        for day,sid,t in self.services(now):
            for stop in self.stops:
                calls=self.calls.get((sid,stop),[])
                i=bisect_right(calls,(t-120,))
                for j in range(i,len(calls)):
                    at,_,run,trip=calls[j]
                    if at>t+1800:
                        break
                    start,end=self.windows[trip]
                    active=start<=t<=end
                    obs=self.observed.get((day,trip))
                    weight=1 if active else 0.08
                    if obs and stamp-obs[0]<120:
                        weight*=0.05 if obs[2] is not None and obs[3] is not None else 0.4
                    if priority==(str(day),run) and active and t<=at<=t+900:
                        weight+=1000
                    recent=min(1,max(0,(stamp-self.polled.get(stop,0))/900))
                    value=recent*weight/(1+abs(at-t)/360)
                    scores[stop][trip]=max(scores[stop].get(trip,0),value)
        selected=[]
        covered=set()
        for _ in range(count):
            def gain(s):
                return sum(v for trip,v in scores[s].items() if trip not in covered)
            best=max(scores,key=gain,default=None)
            if best is None or gain(best)<=0:
                break
            selected.append(best)
            covered.update(scores.pop(best))
        return selected

    def match_call(self,stop,row,dt,services):
        aliases={str(v).strip().upper() for v in (row["route"],row.get("route_number")) if v is not None}
        hits={}
        for day,sid,_ in services:
            at=wall(dt)+(dt.date()-day).days*86400
            for sec,route,run,trip in self.calls.get((sid,stop),[]):
                if route.upper() not in aliases:
                    continue
                error=abs(sec-at)
                if error<=60:
                    key=(day,run,trip)
                    hits[key]=min(error,hits.get(key,61))
        if not hits:
            return []
        best=min(hits.values())
        plausible=[key for key,err in hits.items() if err<=best+30]
        return plausible

    def stop_target(self,stop,row):
        """Match the specific departure, even on a previous service day's overnight run."""
        point=self.stops.get(stop)
        if point is None:
            return {"error":"This stop is missing from the current schedule."}
        target=dict(point=point,name=self.names.get(point))
        dt=datetime.fromisoformat(row["scheduled"]).astimezone(TZ)
        services=list(self.services(dt))
        hits=self.match_call(stop,row,dt,services)
        if len(hits)!=1:
            return target
        day,run,trip=hits[0]
        for service,sid,_ in services:
            if service!=day:
                continue
            for index,(_,_,tid,route,path,*_) in enumerate(self.blocks[sid].get(run,())):
                if tid!=trip:
                    continue
                shape=path[0][2]
                target.update(service_date=str(day),run=run,leg=index,route=route,
                              points=shape or [p[0] for p in path],approximate=not shape,
                              destination=self.names.get(path[-1][0]))
                return target
        return target

    def describe_stop(self,stop,rows,cards):
        for row in rows:
            dt=datetime.fromisoformat(row["scheduled"]).astimezone(TZ)
            services=list(self.services(dt))
            matches=self.match_call(stop,row,dt,services)
            if len(matches)==1:
                day,run,trip=matches[0]
                sid=next(s for d,s,_ in services if d==day and run in self.blocks[s])
                season=date.fromisoformat(self.calendar[sid]["start_date"]).isoformat()
                row.update(run=run,service=KINDS.get(sid),season=season)
                cards.apply(row)

    def observe(self,stop,rows,now):
        stamp=now.timestamp()
        candidates=defaultdict(list)
        services=list(self.services(now))
        matched=0
        for row in rows:
            dt=datetime.fromisoformat(row["scheduled"]).astimezone(TZ)
            delta=abs(dt.timestamp()-stamp)
            if delta>2100:
                continue
            plausible=self.match_call(stop,row,dt,services)
            if len(plausible)!=1:
                continue
            day,run,trip=plausible[0]
            matched+=1
            trip_key=str(row.get("trip",""))
            if re.fullmatch(r"[0-9]{1,18}",trip_key):
                self.trip_keys[day,trip]=trip_key
            if row["bus"] is not None or row["delay_seconds"] is not None:
                candidates[day,run,trip].append((delta,row))
        for (day,run,trip),values in candidates.items():
            buses={str(r["bus"]) for _,r in values if r["bus"] is not None}
            if len(buses)>1:
                continue
            row=min(values,key=lambda v:v[0])[1]
            bus=next(iter(buses),None)
            if bus:
                key=(day,run,trip)
                old=self.assignments.get(key)
                if self.conflicts.get(key)==stamp:
                    continue
                if old and old[1]!=bus:
                    self.observed.pop((day,trip),None)
                    self.sample_rank.pop((day,trip),None)
                    self.zero_checks.pop((day,trip),None)
                    if old[0]==stamp:
                        self.assignments.pop(key,None)
                        self.conflicts[key]=stamp
                        continue
                self.assignments[key]=(stamp,bus,stop)
            timed=[]
            for gap,r in values:
                arrival=r.get("arrival_delay") is not None
                delay=r["arrival_delay"] if arrival else r["delay_seconds"]
                if delay is None or abs(delay)>3600:
                    continue
                eta=datetime.fromisoformat(r["arrival"] if arrival else r.get("due") or r["scheduled"]).timestamp()
                # A prediction at the next stop is more useful than a recovery
                # time at a distant terminal, even if the latter just refreshed.
                kind="arrival" if arrival else "departure"
                timed.append((abs(eta-stamp)+gap*.15,delay,"trip "+kind if r.get("trip_reading") else kind))
            if timed:
                gap,delay,kind=min(timed,key=lambda v:v[0])
                old_stamp,old_gap=self.sample_rank.get((day,trip),(None,None))
                old=self.observed.get((day,trip))
                key=(day,trip)
                if delay==0 and old and abs(old[3])>=60 and stamp-old_stamp<180:
                    # One stop can show schedule recovery before the bus catches up.
                    # Require nearby agreement in two separate polling rounds.
                    prior=self.zero_checks.get(key)
                    near=gap<=240
                    confirmed=(near and prior and prior[2] and prior[0]>old_stamp
                               and 12<=stamp-prior[0]<=90)
                    if not confirmed:
                        if not prior or prior[0]<=old_stamp or stamp-prior[0]>90 or (near and not prior[2]):
                            self.zero_checks[key]=(stamp,stop,near)
                        continue
                if (not old or stamp-old_stamp>=180 or gap<old_gap+2*(stamp-old_stamp)
                        or (old[-1]==stop and stamp>old_stamp)):
                    self.zero_checks.pop(key,None)
                    self.observed[day,trip]=(stamp,trip,bus,delay,kind,stop)
                    self.sample_rank[day,trip]=(stamp,gap)
        return matched

    def dump_assignments(self):
        return [[day.isoformat(),run,trip,*value]
                for (day,run,trip),value in self.assignments.items()]

    def restore_assignments(self,records,now):
        eligible={day:sid for day,sid,_ in self.services(now)}
        for ds,run,trip,stamp,bus,stop in records:
            day=date.fromisoformat(ds)
            if day not in eligible or stamp>now.timestamp():
                continue
            trips=self.blocks[eligible[day]].get(run,())
            if any(t[2]==trip for t in trips):
                self.assignments[day,run,trip]=(stamp,bus,stop)

    def assignment_for(self,day,run,trips,i,phase,stamp):
        # Each trip has its own observation. A future swap cannot replace
        # the bus currently in revenue service before that trip starts.
        key=(day,run)
        direct=self.assignments.get((*key,trips[i][2]))
        prior=next((self.assignments[(*key,t[2])] for t in reversed(trips[:i])
                    if (*key,t[2]) in self.assignments),None)
        if phase=="Pull-out":
            return direct,"First trip" if direct else None
        if phase in ("Possible deadhead","Layover"):
            following=self.assignments.get((*key,trips[i+1][2]))
            if following:
                return following,"Next trip"
        if direct:
            if phase=="In service" and stamp-direct[0]<=900:
                return direct,"Reported"
            return direct,"Remembered"
        return prior,"Remembered" if prior else None

    def positions(self,now,cards):
        stamp=now.timestamp()
        self.observed={k:v for k,v in self.observed.items() if 0<=stamp-v[0]<=180}
        self.sample_rank={k:v for k,v in self.sample_rank.items() if k in self.observed}
        self.zero_checks={k:v for k,v in self.zero_checks.items()
                          if k in self.observed and stamp-v[0]<=90}
        days={day for day,_,_ in self.services(now)}
        self.trip_keys={k:v for k,v in self.trip_keys.items() if k[0] in days}
        self.assignments={k:v for k,v in self.assignments.items() if k[0] in days and v[0]<=stamp}
        self.conflicts={k:v for k,v in self.conflicts.items() if v==stamp}
        result=[]
        for day,sid,t in self.services(now):
            season=date.fromisoformat(self.calendar[sid]["start_date"]).isoformat()
            for run,trips in self.blocks[sid].items():
                card=cards.get((season,KINDS.get(sid),run),{})
                obs=None
                start,end=trips[0][0],trips[-1][1]
                trip=None
                delay=0
                for a,b,tid,*_ in trips:
                    reading=self.observed.get((day,tid))
                    if reading and abs(reading[3])<=3600 and a<=t-reading[3]<=b:
                        if obs is None or reading[0]>obs[0]:
                            obs=reading
                            delay=obs[3]
                clock=t-delay+now.microsecond/1000000
                parts=[]
                nearby=None
                i=0 if clock<start else len(trips)-1
                if clock<start or clock>end:
                    side="pull_out" if clock<start else "pull_in"
                    if not card or card[side+"_garage"] not in GARAGES:
                        continue
                    garage=GARAGES[card[side+"_garage"]]
                    if clock<start:
                        a,b=seconds(card[side]),start
                        p,q=garage,trips[0][4][0][0]
                        phase="Pull-out"
                    else:
                        a,b=end,seconds(card[side])
                        p,q=trips[-1][4][-1][0],garage
                        phase="Pull-in"
                    if not a<=clock<=b or a>=b:
                        continue
                    route=""
                    detail=card[side+"_route"]
                    corridor=self.corridor(p,q,detail)
                    parts=[(a,b,corridor)]
                    point=along(corridor,(clock-a)/(b-a))
                    method="Run-card intersections" if len(corridor)>2 else "Straight line between garage and terminal"
                else:
                    detail=""
                    i=bisect_right(trips,(clock,float("inf")))-1
                    a,b,trip,route,path,depart,arrive=trips[i]
                    if clock>b:
                        nex=trips[i+1]
                        p,q=path[-1][0],nex[4][0][0]
                        moving=distance(p,q)>250
                        if moving:
                            parts=[(b,nex[0],[p,q])]
                        phase="Possible deadhead" if moving else "Layover"
                        point=along([p,q],(clock-b)/(nex[0]-b)) if moving else p
                        method="Between trips, straight line" if moving else "Near same terminal"
                        route+=" → "+nex[3]
                    else:
                        phase="In service"
                        j=min(len(path)-1,max(0,bisect_right(depart,clock)-1))
                        nearby=self.names.get(path[j][0])
                        parts=passenger_parts(path,depart,arrive,j)
                        p,left,line=path[j]
                        point=p
                        method="GTFS stop"
                        if j+1<len(path):
                            q,right,_=path[j+1]
                            frac=(clock-depart[j])/max(1,arrive[j+1]-depart[j])
                            trace=line[left:right+1]
                            if len(trace)>1 and distance(p,trace[0])<120 and distance(q,trace[-1])<120:
                                point=along(trace,frac)
                                method="GTFS shape"
                            else:
                                point=along([p,q],frac)
                                method="Between stops, straight line"
                timed=bool(obs and phase=="In service" and obs[1]==trip and obs[3] is not None
                           and delay==obs[3])
                assignment,bus_source=self.assignment_for(day,run,trips,i,phase,stamp)
                source=obs if timed else assignment
                result.append(dict(nearby=nearby,motion=motion(parts,clock),run=run,sid=sid,leg=i,service_date=str(day),phase=phase,route=route,
                    lat=round(point[0],6),lon=round(point[1],6),method=method,detail=detail,
                    garage=card.get("pull_out_garage"),out=card.get("pull_out_clock"),back=card.get("pull_in_clock"),
                    bus=assignment[1] if assignment else None,delay=delay if timed else None,
                    timing_kind=obs[4] if timed else None,
                    zero_stop=self.zero_checks.get((day,trip),(None,None))[1] if timed else None,
                    bus_source=bus_source,bus_age=int(stamp-assignment[0]) if assignment else None,
                    age=int(stamp-source[0]) if source else None,stop=source[-1] if source else None))
        return result

    def route_detail(self,row,cards):
        """Return geometry for one selected service-day run without another API call."""
        sid,run=row["sid"],row["run"]
        trips=self.blocks[sid][run]
        season=date.fromisoformat(self.calendar[sid]["start_date"]).isoformat()
        card=cards.get((season,KINDS.get(sid),run),{})
        lines=[]
        seen=set()
        links=[]
        active=row["leg"]
        current=None
        for i,(_,_,_,route,path,*_) in enumerate(trips):
            shape=path[0][2]
            coords=shape or [item[0] for item in path]
            token=id(shape) if shape else tuple(coords)
            if token not in seen:
                seen.add(token)
                lines.append(coords)
            if i==active:
                current=dict(points=coords,route=route,approximate=not shape,
                             origin=self.names.get(path[0][0]),destination=self.names.get(path[-1][0]))
            if i+1<len(trips):
                p,q=path[-1][0],trips[i+1][4][0][0]
                if distance(p,q)>250:
                    links.append([p,q])
        garages={}
        for side,terminal in (("pull_out",trips[0][4][0][0]),("pull_in",trips[-1][4][-1][0])):
            garage=GARAGES.get(card.get(side+"_garage"))
            if garage:
                p,q=(garage,terminal) if side=="pull_out" else (terminal,garage)
                garages[side]=self.corridor(p,q,card[side+"_route"])
        movement=[]
        if row["phase"]=="Possible deadhead":
            movement=[trips[active][4][-1][0],trips[active+1][4][0][0]]
        elif row["phase"] in ("Pull-in","Pull-out"):
            movement=garages.get(row["phase"].lower().replace("-","_"),[])
        return dict(current=current,lines=lines,links=links,garages=garages,movement=movement,
                    out_route=card.get("pull_out_route"),in_route=card.get("pull_in_route"),
                    return_garage=card.get("pull_in_garage"),page=card.get("page"))
