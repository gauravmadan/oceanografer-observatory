#!/usr/bin/env python3
"""Import independent official climate archives into standalone SQLite."""
import argparse
import csv
import datetime as dt
import fcntl
import http.client
import io
import math
import os
from pathlib import Path
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime

ROOT = Path(__file__).resolve().parent
UTC = dt.timezone.utc
from reference_period import monthly_rebase
OHC_BASE = "https://www.ncei.noaa.gov/data/oceans/woa/DATA_ANALYSIS/3M_HEAT_CONTENT/DATA/basin/yearly/"
URLS = {
    "gistemp": "https://data.giss.nasa.gov/gistemp/tabledata_v4/GLB.Ts+dSST.csv",
    "co2": "https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_daily_mlo.csv",
    "nino": "https://psl.noaa.gov/data/correlation/nina34.anom.data",
    "ohc-global": OHC_BASE + "h22-w0-2000m.dat",
    "ohc-atlantic": OHC_BASE + "h22-a0-2000m.dat",
}

def date(y, m=1):
    return dt.datetime(int(y), int(m), 1, tzinfo=UTC)

def number(raw):
    try:
        v = float(raw.strip())
        return v if math.isfinite(v) else None
    except (ValueError, AttributeError, TypeError):
        return None

def add(rows, series, t, v, source, quality="published"):
    if v is not None:
        rows.append((series, t, v, quality, source))

def gistemp(body):
    rows = []
    lines = body.splitlines()
    start = next(i for i, s in enumerate(lines) if s.strip().startswith("Year,"))
    for r in csv.DictReader(lines[start:]):
        if not re.fullmatch(r"\d{4}", r.get("Year", "").strip()):
            continue
        y = int(r["Year"])
        months = [number(r.get(m)) for m in ("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())]
        for m, value in enumerate(months, 1):
            if value is not None and abs(value) < 10:
                add(rows, "gistemp_monthly_c", date(y, m), value, "NASA GISTEMP v4; 1951-1980")
        annual = number(r.get("J-D"))
        if y < dt.datetime.now(UTC).year and all(v is not None and abs(v) < 10 for v in months) and annual is not None and abs(annual) < 10:
            add(rows, "gistemp_annual_c", date(y, 7), annual, "NASA GISTEMP v4; 1951-1980; J-D annual")
    return monthly_rebase(rows)

def co2(body):
    """NOAA GML daily Mauna Loa trends archive (headerless or labelled CSV)."""
    rows = []
    lines = [s for s in body.splitlines() if s.strip() and not s.lstrip().startswith("#")]
    reader = csv.reader(lines, skipinitialspace=True)
    first = next(reader, None)
    if not first:
        raise ValueError("Empty Mauna Loa archive.")
    names = [v.strip().lower() for v in first]
    if names[:3] == ["year", "month", "day"]:
        cols = [i for i, n in enumerate(names) if n in
                ("average", "co2", "co2_mol_frac", "co2_mole_fraction", "ppm")]
        if len(cols) != 1:
            raise ValueError("Unrecognized Mauna Loa CO2 column.")
        value_index = cols[0]
        records = reader
    elif len(first) == 5 and re.fullmatch(r"\d{4}", first[0].strip()):
        from itertools import chain
        value_index = 4
        records = chain([first], reader)
    else:
        raise ValueError("Unexpected Mauna Loa CSV format.")
    now = dt.datetime.now(UTC)
    for raw in records:
        if len(raw) <= max(2, value_index):
            raise ValueError("Incomplete Mauna Loa CSV row.")
        t = dt.datetime(int(raw[0]), int(raw[1]), int(raw[2]), tzinfo=UTC)
        if t.year < 1974 or t > now:
            raise ValueError(f"Unexpected Mauna Loa observation date: {t:%Y-%m-%d}")
        value = number(raw[value_index])
        if value is None or value <= 0:
            continue  # Missing/sentinel: never create a daily observation.
        if not 200 < value < 1000:
            raise ValueError(f"Unexpected CO2 concentration: {value}")
        quality = "preliminary" if now - t < dt.timedelta(days=366) else "published"
        source = "NOAA GML Mauna Loa daily dry-air CO2 mole fraction; ppm"
        if dt.datetime(2022, 12, 1, tzinfo=UTC) <= t <= dt.datetime(2023, 7, 4, tzinfo=UTC):
            source += "; Maunakea replacement observations per NOAA"
        add(rows, "co2_mlo_daily_ppm", t, value, source, quality)
    return rows

def nino(body):
    rows = []
    # Fail closed if NOAA changes the dataset or climatology.
    if not re.search(r"ERSST\s*V\s*6\b", body, re.I) or not re.search(r"1981\s*[-–]\s*2010", body):
        raise ValueError("Niño source metadata changed: expected ERSST v6, 1981-2010.")
    for line in body.splitlines():
        cells = line.split()
        if len(cells) != 13 or not re.fullmatch(r"\d{4}", cells[0]):
            continue
        y = int(cells[0])
        for m, raw in enumerate(cells[1:], 1):
            v = number(raw)
            if v is not None and abs(v) < 10:
                add(rows, "nino34_ersstv6_c", date(y, m), v, "NOAA PSL ERSST v6 Niño 3.4; 1981-2010")
    return monthly_rebase(rows)

def ohc(body, basin):
    prefix = f"ohc_{basin}_2000"
    source = f"NOAA NCEI 0-2000 m {basin} annual OHC; published units 10^22 J"
    expected = "WO" if basin == "global" else "AO"
    found = False
    vals = {}
    for line in body.splitlines():
        cells = line.split()
        if not cells:
            continue
        if cells[0].upper() == "YEAR":
            if cells[1].upper() != expected:
                raise ValueError("Unexpected ocean basin header.")
            found = True
            continue
        if not found or len(cells) < 3:
            continue
        y = number(cells[0])
        v, se = number(cells[1]), number(cells[2])
        if y is None or not 2005 <= y < dt.datetime.now(UTC).year or v is None or abs(v) > 1000:
            continue
        vals[int(y)] = (v * 10, se * 10 if se is not None and 0 <= se < 1000 else None)
    if 2005 not in vals:
        raise ValueError("Missing 2005 OHC reference year.")
    rows = []
    for y, (v, se) in sorted(vals.items()):
        t = date(y, 7)
        add(rows, prefix + "_zj", t, v, source)
        add(rows, prefix + "_change_2005_zj", t, v - vals[2005][0], source + "; difference from 2005")
        add(rows, prefix + "_se_zj", t, se, source + "; reported standard error")
    return rows

PARSERS = {"gistemp": gistemp, "co2": co2, "nino": nino,
           "ohc-global": lambda s: ohc(s, "global"), "ohc-atlantic": lambda s: ohc(s, "atlantic")}
EXPECTED = {
    "gistemp": {"gistemp_monthly_c": 1500, "gistemp_annual_c": 120},
    "co2": {"co2_mlo_daily_ppm": 12000},
    "nino": {"nino34_ersstv6_c": 600},
    "ohc-global": {"ohc_global_2000_zj": 15, "ohc_global_2000_change_2005_zj": 15, "ohc_global_2000_se_zj": 15},
    "ohc-atlantic": {"ohc_atlantic_2000_zj": 15, "ohc_atlantic_2000_change_2005_zj": 15, "ohc_atlantic_2000_se_zj": 15},
}

def validate(feed, rows):
    keys = {(r[0], r[1]) for r in rows}
    if len(keys) != len(rows):
        raise ValueError("Duplicate periods in archive.")
    if {r[0] for r in rows} != set(EXPECTED[feed]):
        raise ValueError("Unexpected/missing series.")
    for key, minimum in EXPECTED[feed].items():
        dates = [r[1] for r in rows if r[0] == key]
        if len(dates) < minimum:
            raise ValueError(f"{key}: only {len(dates)} observations; refusing incomplete archive.")
        # Accept delayed releases, but not wildly outdated archives or future periods.
        now = dt.datetime.now(UTC)
        maximum_age = 60 if key == "co2_mlo_daily_ppm" else (3 * 366 if key.startswith("ohc_") or key.endswith("_annual_c") else 366)
        if key == "co2_mlo_daily_ppm" and min(dates).date() > dt.date(1975, 1, 1):
            raise ValueError("Mauna Loa archive is missing its early history.")
        if max(dates) > now or (now-max(dates)).days > maximum_age:
            raise ValueError(f"{key}: newest period {max(dates):%Y-%m-%d} outside expected range.")
    return rows

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent":"ClimateObservatory/2.0 (scientific personal dashboard)"})
    with urllib.request.urlopen(req, timeout=60) as response:
        body = response.read(4_000_001)
    if len(body) > 4_000_000:
        raise ValueError("Unexpectedly large file.")
    return body.decode("utf-8-sig")

def failure_category(error):
    """A safe, bounded classification for workflow logs (no exception text)."""
    if isinstance(error, urllib.error.HTTPError):
        return f"http-{error.code}" if 100 <= error.code <= 599 else "http-error"
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "certificate-error"
    if isinstance(reason, TimeoutError):
        return "timeout"
    if isinstance(error, (urllib.error.URLError, ConnectionError, http.client.IncompleteRead)):
        return "network-error"
    if isinstance(error, ValueError):
        return "archive-validation"
    return "collector-error"

def transient(error):
    if isinstance(error, urllib.error.HTTPError):
        return error.code in (408, 425, 429) or 500 <= error.code <= 599
    return failure_category(error) in ("timeout", "network-error")

def retry_delay(error, backoff):
    """Respect Retry-After; do not retry in this run if asked to wait >60s."""
    if isinstance(error, urllib.error.HTTPError) and error.headers:
        retry = error.headers.get("Retry-After")
        if retry:
            try:
                seconds = int(retry)
            except ValueError:
                try:
                    when = parsedate_to_datetime(retry)
                    seconds = math.ceil((when - dt.datetime.now(UTC)).total_seconds())
                except (ValueError, TypeError, OverflowError):
                    seconds = 0
            return max(backoff, seconds)
    return backoff

def download_with_retry(feed, operation):
    """Retry transient transport failures, never parser or database failures."""
    delays = (10, 30)
    for attempt in range(len(delays) + 1):
        try:
            return operation()
        except Exception as error:
            if attempt == len(delays) or not transient(error):
                raise
            delay = retry_delay(error, delays[attempt])
            if delay > 60:
                raise
            print(f"{feed}: {failure_category(error)}; retry in {delay}s", flush=True)
            time.sleep(delay)

def main():
    from common import store_rows,status,atomic,DATA
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--only',choices=list(URLS));p.add_argument('--input',type=Path);p.add_argument('--dry-run',action='store_true');a=p.parse_args()
    if a.input and not a.only:p.error('--input requires --only')
    failed=[]
    for feed in ([a.only] if a.only else URLS):
        try:
            from http_fresh import check,commit,coverage,db_signature
            path=DATA/'climate-archives'/f'{feed}.txt'
            if a.input or a.dry_run:
                body=a.input.read_text() if a.input else download_with_retry(feed, lambda: fetch(URLS[feed]))
                raw=meta=None
            else:
                ready=coverage(EXPECTED[feed],EXPECTED[feed])
                raw,meta=download_with_retry(feed, lambda: check(URLS[feed],path,4_000_000,ready,series=EXPECTED[feed]))
                if raw is None:
                    detail='HTTP/cache unchanged; retained validated archive'
                    status(feed,True,detail);print(feed,detail,flush=True);continue
                body=raw.decode('utf-8-sig')
            rows=validate(feed,PARSERS[feed](body))
            detail=f'{len(rows):,} observations; latest {max(r[1] for r in rows):%Y-%m-%d}'
            if not a.dry_run:
                store_rows(rows,replace=True)
                if a.input is None:
                    meta['db_signature']=db_signature(EXPECTED[feed]);commit(path,raw,meta)
                status(feed,True,detail)
            print(feed,detail,flush=True)
        except Exception as e:
            failed.append(feed);print(feed,'FAILED:',e,flush=True)
            print(f"CLIMATE_FAILURE {feed} {failure_category(e)}", flush=True)
            if not a.dry_run:status(feed,False,e)
    return int(bool(failed))
if __name__=='__main__':sys.exit(main())
