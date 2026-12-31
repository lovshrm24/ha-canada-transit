"""Conservative Winnipeg schedule joins. No vehicle locations inferred."""
import asyncio
import csv
import io
import logging
import re
import time
import zipfile
from datetime import date, datetime, timedelta
from html import unescape
from zoneinfo import ZoneInfo

GTFS = "https://gtfs.winnipegtransit.com/google_transit.zip"
BASE = "https://www.wtlivewpg.com/php/timetables/"
LOG = logging.getLogger(__name__)


def index(raw, stop):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        def records(name):
            with archive.open(name + ".txt") as file:
                yield from csv.DictReader(io.TextIOWrapper(file, encoding="utf-8-sig"))

        calendar = {r["service_id"]: r for r in records("calendar")}
        exceptions = {(r["service_id"], r["date"]): r["exception_type"]
                      for r in records("calendar_dates")}
        trips = {r["trip_id"]: r for r in records("trips")}
        slots = {}
        for r in records("stop_times"):
            if r["stop_id"] != stop:
                continue
            trip = trips[r["trip_id"]]
            key = (trip["route_id"], r["departure_time"])
            slots.setdefault(key, []).append(trip)
        return calendar, exceptions, slots


def match(schedule, row):
    calendar, exceptions, slots = schedule
    local = datetime.fromisoformat(row["scheduled"]).astimezone(ZoneInfo("America/Winnipeg"))
    matches = []
    for offset in (0, 1):
        day = local.date() - timedelta(days=offset)
        d = day.strftime("%Y%m%d")
        clock = f"{local.hour + offset*24:02d}:{local.minute:02d}:{local.second:02d}"
        for trip in slots.get((str(row["route"]), clock), []):
            sid = trip["service_id"]
            cal = calendar[sid]
            regular = (cal["start_date"] <= d <= cal["end_date"] and
                       cal[("monday","tuesday","wednesday","thursday","friday","saturday","sunday")[day.weekday()]] == "1")
            if exceptions.get((sid, d), "1" if regular else "2") == "1":
                matches.append((trip, cal))
    if len(matches) != 1:
        return {}
    trip, cal = matches[0]
    sid = trip["service_id"]
    kind = {"1":"Weekday", "2":"Saturday", "3":"Sunday"}.get(sid)
    block = trip["block_id"]
    if not kind or not re.fullmatch(sid + r"-\d+-\d+", block):
        return {}
    run = block.split("-", 1)[1]
    season = date.fromisoformat(cal["start_date"])
    return dict(season=str(season), run=run, block=block, service=kind, run_source="GTFS schedule match",
                timetable=f"{BASE}{season}/Runs/{kind}/{run}/Run.php")


def details(page, run):
    cells = [" ".join(unescape(re.sub("<[^>]+>", " ", cell)).split())
             for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", page, re.I | re.S)]
    if not re.search(r"Run\s+" + re.escape(run) + r"(?![\d-])", page):
        return {}
    result = {}
    for label, field in (("Garage:", "garage"), ("Pull-Out:", "pull_out"), ("Pull-In:", "pull_in")):
        if label not in cells or cells.index(label)+1 >= len(cells):
            continue
        value = cells[cells.index(label)+1]
        if field == "garage":
            result["scheduled_garage"] = value[:100]
        elif m := re.fullmatch(r"(\d{1,2}:\d\d)(?: via (.+))?", value):
            result[field] = m[1]
            if m[2]:
                result[field+"_route"] = m[2][:500]
    return result


class RunLookup:
    def __init__(self, cards):
        self.cards = cards
        self.expires = 0
        self.pages = {}
        self.lock = asyncio.Lock()

    async def update(self, hass, session, stop, rows):
        if not rows:
            return
        async with self.lock:
            try:
                now = time.monotonic()
                if now >= self.expires:
                    self.expires = now + 900
                    self.raw = None
                    self.stops = {}
                    async with session.get(GTFS, timeout=15) as response:
                        response.raise_for_status()
                        self.raw = await response.read()
                    self.expires = now + 86400
                    self.pages.clear()
                if not self.raw:
                    return
                if stop not in self.stops:
                    self.stops[stop] = await hass.async_add_executor_job(index, self.raw, stop)
                for row in rows:
                    if not row.get("run"):
                        row.update(match(self.stops[stop], row))
                        self.cards.apply(row)
                # At most one new public timetable per refresh. Cache failures too.
                url = rows[0].get("timetable")
                if url and not rows[0].get("card_page") and url not in self.pages:
                    self.pages[url] = {}
                    async with session.get(url, timeout=8) as response:
                        response.raise_for_status()
                        self.pages[url] = details(await response.text(), rows[0]["run"])
                for row in rows:
                    if row.get("card_page"):
                        continue
                    row.update(self.pages.get(row.get("timetable"), {}))
            except Exception as err:
                LOG.debug("Optional run lookup unavailable (%s)", type(err).__name__)
