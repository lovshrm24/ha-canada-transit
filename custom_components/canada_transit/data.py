from datetime import datetime, timezone
from zoneinfo import ZoneInfo


MAP = "https://www.wtlivewpg.com/php/tracker/routes/map/?Route=AllC"
CALGARY = "https://data.calgary.ca/download/am7c-qe3u/application%2Foctet-stream"
WINNIPEG = ZoneInfo("America/Winnipeg")


def instant(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=WINNIPEG)
    return dt.astimezone(timezone.utc)


def departures(payload, now, limit=15, board=False):
    schedule = payload.get("stop-schedule", payload.get("stopSchedule",payload))
    if "route-schedules" not in schedule and "routeSchedules" not in schedule:
        raise ValueError("Missing route schedules")
    rows = []
    cancelled = []
    for group in schedule.get("route-schedules",schedule.get("routeSchedules",[])):
        for item in group.get("scheduled-stops",group.get("scheduledStops",[])):
            removed = str(item.get("cancelled")).lower() in ("true","1")
            if removed and not board:
                continue
            times = item["times"]
            events=[times.get(k) for k in ("departure","arrival") if (times.get(k) or {}).get("scheduled")]
            if not events:
                continue
            event = next((ev for ev in events if ev.get("estimated")),events[0])
            planned = instant(event["scheduled"])
            arrival=times.get("arrival") or {}
            variant=item.get("variant") or {}
            eta=arrival.get("estimated") or arrival.get("scheduled")
            arrival_time=instant(eta) if eta else None
            estimate = event.get("estimated")
            due = instant(estimate) if estimate else planned
            if removed or due < now:
                if board:
                    route=group["route"]
                    cancelled.append(dict(route=route.get("key",route.get("number")),
                                          route_number=route.get("number"),
                                          scheduled=instant(events[0]["scheduled"]).isoformat(),cancelled=True))
                continue
            bus=item.get("bus")
            if isinstance(bus,dict):
                bus=bus.get("key") or bus.get("number")
            route=group["route"]
            rows.append(dict(route=route.get("key",route.get("number")),route_number=route.get("number"),
                             bus=bus if bus and str(bus)!="0" else None,
                             trip=item.get("trip-key",item.get("tripKey")),
                             variant_key=variant.get("key") if isinstance(variant,dict) else None,
                             scheduled=instant(events[0]["scheduled"]).isoformat(), due=due.isoformat(),
                             arrival_scheduled=instant(arrival["scheduled"]).isoformat() if arrival.get("scheduled") else None,
                             arrival_delay=int((arrival_time-instant(arrival["scheduled"])).total_seconds())
                             if arrival.get("estimated") and arrival.get("scheduled") else None,
                             arrival=arrival_time.isoformat() if arrival_time else None,
                             due_local=due.astimezone(WINNIPEG).strftime("%H:%M"),
                             arrival_local=arrival_time.astimezone(WINNIPEG).strftime("%H:%M") if arrival_time else None,
                             arrival_estimated=bool(arrival.get("estimated")),
                             checked=datetime.now(timezone.utc).timestamp(),
                             delay_seconds=int((due-planned).total_seconds()) if estimate else None))
    rows.sort(key=lambda row: row["due"])
    return {**({"cancelled": cancelled} if board else {}), "next": rows[0] if rows else {}, "departures": rows[:limit], "fleet_map": MAP}


def vehicles(raw, updates, wanted, now):
    from google.transit.gtfs_realtime_pb2 import FeedMessage

    def parse(blob):
        feed = FeedMessage.FromString(blob)
        if not feed.IsInitialized() or feed.header.incrementality != 0:
            raise ValueError("Expected full GTFS Realtime feed")
        return feed

    def fresh(stamp):
        return not stamp or -120 <= now - stamp <= 600

    delays = {}
    if updates:
        trips = parse(updates)
        for entity in trips.entity:
            u = entity.trip_update
            if not u.trip.trip_id or not fresh(u.timestamp or trips.header.timestamp):
                continue
            if u.HasField("delay"):
                delays[u.trip.trip_id] = (u.delay, None)
                continue
            for stop in u.stop_time_update:
                for event in (stop.arrival, stop.departure):
                    if event.HasField("delay") and event.time >= now:
                        delays[u.trip.trip_id] = (event.delay, stop.stop_id)
                        break
                else:
                    continue
                break
    feed = parse(raw)
    if not fresh(feed.header.timestamp):
        raise ValueError("Stale vehicle feed")
    result = {}
    count = 0
    for entity in feed.entity:
        v = entity.vehicle
        if not entity.HasField("vehicle"):
            continue
        count += 1
        stamp = v.timestamp or feed.header.timestamp
        if not fresh(stamp) or not v.HasField("position"):
            continue
        lat, lon = v.position.latitude, v.position.longitude
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        keys = {v.vehicle.id, v.vehicle.label} & wanted
        if wanted == {"*"}:
            if not stamp or not (v.vehicle.id or v.vehicle.label) or (lat == 0 and lon == 0):
                continue
            keys = {v.vehicle.id or v.vehicle.label}
        for key in keys:
            delay, stop = delays.get(v.trip.trip_id, (None, None))
            result[key] = dict(latitude=lat, longitude=lon, bus=v.vehicle.label or v.vehicle.id,
                               vehicle_id=v.vehicle.id, route=v.trip.route_id or None,
                               trip=v.trip.trip_id or None, delay_seconds=delay, delay_stop=stop,
                               observed=datetime.fromtimestamp(stamp, timezone.utc).isoformat() if stamp else None)
    if feed.entity and not count:
        raise ValueError("Missing vehicle positions")
    return result
