"""Local text-based Winnipeg operator schedule import."""
import csv
import logging
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

LOG = logging.getLogger(__name__)
GARAGES = {"FRG": "Fort Rouge Garage", "BG": "Brandon Garage", "NG": "North Garage"}
DAY = re.compile(r"(?m)^(Weekday|Saturday|Sunday) *$")
RUN = re.compile(r"(?m)^ *(\d+) *- *(\d+) *$")
MOVE = re.compile(r"\s*(\d{1,2}):([0-5]\d)\s+(FRG|BG|NG)\b(.*)", re.S)


def clean(value):
    return " ".join(value.split())


def parse(text, source, page, book):
    day = DAY.search(text)[1]
    (group, number), = RUN.findall(text)
    effective = re.search(r"Effective:\s*(\d{4}/\d\d/\d\d)", text)[1]
    row = dict(effective=date.fromisoformat(effective.replace("/", "-")).isoformat(),
               service=day, run=f"{group}-{number}", source=source, page=page,
               book=book, last_trip="", return_trip_note="", layout="standard" if RUN.search(text).start() < text.index("PULL-OUT:") else "on request")
    out, rest = text.split("PULL-OUT:", 1)[1].split("PULL-IN:", 1)
    inbound, table = rest.split("Trp route", 1)
    for key, section in (("pull_out", out), ("pull_in", inbound)):
        h, m, garage, route = MOVE.fullmatch(section).groups()
        hour = int(h)
        row[key] = f"{hour:02d}:{m}"
        row[key+"_clock"] = f"{hour%24:02d}:{m}" + (f" (+{hour//24}d)" if hour >= 24 else "")
        row[key+"_garage"] = GARAGES[garage]
        row[key+"_route"] = clean(route)
        row[key+"_source"] = "header" if clean(route) else "missing"
    # Only use a first trip note when its W route matches the first trip.
    if not row["pull_out_route"] and (w := re.match(r"\s*(W\d+)\b", table)):
        note = re.search(r"Notes:\s*a\s+("+w[1]+r"\b.*?)(?=\n-\s*[a-zA-Z]\s|HASTUS|\Z)", table, re.S)
        if note:
            row["pull_out_route"] = clean(note[1])
            row["pull_out_source"] = "first trip note"
    return row


def last_trip(row, text):
    trips = re.findall(r"Trp route(?:\(s\))?\s+([A-Z0-9/]+)", text)
    if not trips:
        return
    route = trips[-1]
    row["last_trip"] = route
    if row["pull_in_route"] or not re.fullmatch(r"W\d+", route):
        return
    tail = text.rsplit("Trp route", 1)[1]
    if row["pull_in"] not in tail or row["pull_in_garage"] not in tail:
        return
    note = re.search(r"(?m)^("+route+r"\b[^\n]*)", tail)
    row["return_trip_note"] = clean(note[1]) if note else route


def normalize(text):
    text = re.sub(r"(?m)^(Weekday|Saturday|Sunday) +(\d+ *- *\d+ +)?Effective:", 
                  lambda m: m[1]+"\n"+(m[2]+"\n" if m[2] else "")+"Effective:", text)
    # The PDF text layer occasionally inserts a space within a street name.
    for word in ("Castlebrook", "Donald", "Glass", "McLeod", "River", "outer", "standby"):
        text = re.sub(r"\b"+" *".join(word)+r"\b", word, text)
    return text.replace(" ,", ",")


def read_pdf(path):
    from pypdf import PdfReader
    rows = []
    with path.open("rb") as file:
        pdf = PdfReader(file).pages
        book = None
        active = None
        for page, obj in enumerate(pdf, 1):
            text = normalize(obj.extract_text())
            if "PULL-OUT:" not in text:
                if active and RUN.findall(text) == [tuple(active["run"].split("-"))]:
                    last_trip(active, text)
                continue
            active = None
            try:
                book = book or DAY.search(text)[1]
                rows.append(parse(text, path.name, page, book))
                active = rows[-1]
                last_trip(active, text)
            except (AttributeError, IndexError, TypeError, ValueError):
                LOG.warning("Unrecognized run card in %s page %s", path.name, page)
    if not rows:
        raise ValueError("No text-based run cards found")
    return rows


def key(row):
    return row["effective"], row["service"], row["run"]


def catalogue(rows):
    groups = defaultdict(list)
    for r in rows:
        if r["service"] == r["book"]:
            groups[key(r)].append(r)
    lookup = {}
    for k, choices in groups.items():
        if len(choices) == 1:
            lookup[k] = choices[0]
        elif len({(r["pull_out"], r["pull_in"], r["pull_out_garage"], r["pull_in_garage"]) for r in choices}) == 1:
            standard = [r for r in choices if r["layout"] == "standard"]
            if len(standard) == 1:
                lookup[k] = standard[0]
    for r in rows:
        warnings = []
        if r["service"] != r["book"]:
            warnings.append("day conflicts with book")
        elif len(groups[key(r)]) > 1:
            warnings.append("duplicate")
        for side in ("pull_out", "pull_in"):
            if not r[side+"_route"]:
                warnings.append(side+" route missing")
        r["review"] = ", ".join(warnings)
        r["selected"] = lookup.get(key(r)) is r
    return lookup


def export(path, rows):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


class Cards:
    def __init__(self):
        self.files = {}
        self.lookup = {}

    def scan(self, directory):
        root = Path(directory)
        root.mkdir(exist_ok=True)
        current = {}
        for path in sorted(root.iterdir()):
            if path.suffix.lower() != ".pdf" or not path.is_file():
                continue
            stat = path.stat()
            signature = (path, stat.st_mtime_ns, stat.st_size)
            try:
                current[signature] = self.files.get(signature) or read_pdf(path)
            except Exception as exc:
                LOG.warning("Cannot import %s (%s)", path.name, type(exc).__name__)
        if current.keys() == self.files.keys():
            return
        rows = [r for batch in current.values() for r in batch]
        self.lookup = catalogue(rows)
        dest = root / "run_cards.csv"
        if rows:
            export(dest, rows)
        elif dest.exists():
            dest.write_text("")
        self.files = current
        LOG.info("Imported %d cards, %d selected", len(rows), len(self.lookup))

    def apply(self, row):
        card = self.lookup.get((row.get("season"), row.get("service"), row.get("run")))
        if not card:
            return
        row.update(scheduled_garage=card["pull_out_garage"], return_garage=card["pull_in_garage"],
                   card_page=card["page"], return_trip_note=card["return_trip_note"], card_review=card["review"])
        for side in ("pull_out", "pull_in"):
            row[side] = card[side+"_clock"]
            row[side+"_route"] = card[side+"_route"]
            row[side+"_source"] = card[side+"_source"]
