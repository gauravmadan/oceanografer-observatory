"""Bounded, revision-keyed downloads of individual core-Argo profile files.

The GDAC profile index is the authority for selection and revision dates.
Raw NetCDF files are retained only for the current requested window after
successful collection. No profile is silently dropped because a transfer fails.
"""
import concurrent.futures as cf
import datetime as dt
import gzip
import hashlib
import os
import re
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

MIRRORS = (
    ("Ifremer", "https://data-argo.ifremer.fr"),
    ("US GDAC", "https://nrlgodae1.nrlmry.navy.mil/pub/outgoing/argo"),
)
HEADER = "file,date,latitude,longitude,ocean,profiler_type,institution,date_update"
PROFILE = re.compile(r"([A-Za-z0-9_-]+)/([0-9]+)/profiles/[RD]\2_[0-9]+D?\.nc")
OWNED = re.compile(r"profile-[0-9a-f]{64}\.nc")
STAMP = re.compile(r"[0-9]{14}")
MAX_FILES = 2000
MAX_PROFILE_BYTES = 32 * 1024 * 1024
MAX_INDEX_ROWS = 8_000_000
WORKERS = 6
HEADER_BYTES = (b"CDF\x01", b"CDF\x02", b"CDF\x05", b"\x89HDF\r\n\x1a\n")


def select_index(lines, region, *, deadline=None):
    """Read the official core profile index, selecting inclusive x/y, half-open dates."""
    lo, hi, south, north, _, _, start, stop = region
    first = dt.date.fromisoformat(start).strftime("%Y%m%d")
    last = dt.date.fromisoformat(stop).strftime("%Y%m%d")
    header = False
    selected = {}
    seen = 0
    # Missing revision dates are legal, but must never permit indefinite cache reuse.
    unknown = "unknown-" + uuid.uuid4().hex
    for line in lines:
        seen += 1
        if seen > MAX_INDEX_ROWS or len(line) > 4096:
            raise ValueError("GDAC index exceeded expected format/size")
        if deadline is not None and seen % 8192 == 0 and time.monotonic() >= deadline:
            raise TimeoutError("GDAC index deadline exceeded")
        if isinstance(line, bytes):
            line = line.decode("ascii")
        line = line.rstrip("\r\n")
        if not header:
            if line.startswith("#") or not line.strip():
                continue
            if line.strip() != HEADER:
                raise ValueError("Unexpected GDAC core index header")
            header = True
            continue
        if not line.strip():
            continue
        fields = line.split(",")
        if len(fields) != 8:
            raise ValueError("Malformed GDAC index row")
        file, stamp, lat, lon, _, _, _, revision = (x.strip() for x in fields)
        if not STAMP.fullmatch(stamp) or not first <= stamp[:8] < last:
            continue
        try:
            lat, lon = float(lat), float(lon)
        except ValueError:
            continue
        if not -180 <= lon <= 360 or not -90 <= lat <= 90:
            continue
        lon = (lon + 180) % 360 - 180
        if not south <= lat <= north or not lo <= lon <= hi:
            continue
        if not PROFILE.fullmatch(file):
            raise ValueError("Unexpected individual core profile path: " + file)
        if revision and not STAMP.fullmatch(revision):
            raise ValueError("Unexpected GDAC file revision: " + file)
        revision = revision or unknown
        if file in selected and selected[file] != revision:
            raise ValueError("Conflicting revisions in the GDAC index: " + file)
        selected[file] = revision
        if len(selected) > MAX_FILES:
            raise ValueError("GDAC regional index exceeds configured profile safety limit")
    if not header or not selected:
        raise ValueError("No matching individual GDAC profiles")
    # R and D files for the same DAC/WMO/cycle/direction should not both contribute.
    # Prefer the delayed filename if the index happens to list both.
    unique = {}
    for file, revision in sorted(selected.items()):
        name = file.rsplit("/", 1)[1]
        ident = (file.rsplit("/", 1)[0], name[1:])
        current = unique.get(ident)
        if current is None or name.startswith("D"):
            unique[ident] = (file, revision)
    return sorted(unique.values())


def request(url):
    return urllib.request.Request(
        url, headers={"User-Agent": "Oceanografer Observatory (scientific Argo data collection)",
                      "Accept-Encoding": "identity"})


def fetch_index(region, *, timeout=150):
    errors = []
    for name, root in MIRRORS:
        deadline = time.monotonic() + timeout
        try:
            with urllib.request.urlopen(request(root + "/ar_index_global_prof.txt.gz"), timeout=25) as response:
                with gzip.GzipFile(fileobj=response) as compressed:
                    records = select_index(iter(lambda: compressed.readline(4097), b""), region, deadline=deadline)
            print(f"GDAC index via {name}: {len(records)} individual profiles", flush=True)
            return name, root, records
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            print("GDAC index " + errors[-1], flush=True)
    raise RuntimeError("Both GDAC index providers failed: " + "; ".join(errors))


def cache_path(cache, file, revision):
    digest = hashlib.sha256((file + "\n" + revision).encode()).hexdigest()
    return Path(cache) / ("profile-" + digest + ".nc")


def valid_netcdf(path):
    if path.is_symlink() or not path.is_file() or not 8 <= path.stat().st_size <= MAX_PROFILE_BYTES:
        return False
    with path.open("rb") as f:
        h = f.read(8)
    return any(h.startswith(m) for m in HEADER_BYTES)


def fetch_one(root, cache, file, revision, deadline):
    path = cache_path(cache, file, revision)
    if path.is_symlink():
        raise ValueError("Symlink in GDAC cache")
    if valid_netcdf(path):
        return path, False
    if not PROFILE.fullmatch(file):
        raise ValueError("Invalid GDAC file path")
    last_error = None
    for attempt in range(2):
        tmp = None
        try:
            remain = deadline - time.monotonic()
            if remain <= 0:
                raise TimeoutError("GDAC download budget exhausted")
            with urllib.request.urlopen(request(root + "/dac/" + file), timeout=min(25, remain)) as response:
                with tempfile.NamedTemporaryFile(dir=cache, prefix="profile-download-", suffix=".part", delete=False) as f:
                    tmp = Path(f.name)
                    n = 0
                    while True:
                        if time.monotonic() >= deadline:
                            raise TimeoutError("GDAC download budget exhausted")
                        data = response.read(512 * 1024)
                        if not data:
                            break
                        n += len(data)
                        if n > MAX_PROFILE_BYTES:
                            raise ValueError("Individual profile exceeded size limit")
                        f.write(data)
                    declared = response.headers.get("Content-Length")
                    if declared and n != int(declared):
                        raise ValueError("Incomplete HTTP response")
            if not valid_netcdf(tmp):
                raise ValueError("GDAC response is not NetCDF")
            tmp.replace(path)
            return path, True
        except Exception as exc:
            last_error = exc
            if attempt == 0 and time.monotonic() + 1 < deadline:
                time.sleep(1)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
    raise RuntimeError(f"{file}: {type(last_error).__name__}: {last_error}")


def download_profiles(root, cache, records, *, budget=420, workers=WORKERS):
    """Fail closed if *any* expected profile is unavailable; keep completed cache files."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + budget
    paths = {}
    errors = []
    downloaded = 0
    with cf.ThreadPoolExecutor(max_workers=workers) as executor:
        jobs = {executor.submit(fetch_one, root, cache, f, r, deadline): f for f, r in records}
        try:
            for done in cf.as_completed(jobs, timeout=budget):
                try:
                    path, new = done.result()
                except Exception as exc:
                    errors.append(f"{jobs[done]}: {type(exc).__name__}: {exc}")
                else:
                    paths[jobs[done]] = path
                    downloaded += int(new)
        except TimeoutError:
            errors.append("Overall GDAC download deadline exceeded")
            for job in jobs:
                job.cancel()
    print(f"GDAC profiles: {len(paths)}/{len(records)} available; "
          f"{downloaded} downloaded or revised; {len(paths)-downloaded} reused", flush=True)
    if errors or len(paths) != len(records):
        raise RuntimeError("Incomplete GDAC profile window; previous product retained. " + "; ".join(errors[:5]))
    return [paths[f] for f, _ in records]


def cached_window(region, cache):
    name, root, records = fetch_index(region)
    return name, download_profiles(root, cache, records)


def prune_profiles(cache, paths):
    """Remove only superseded managed cache files after a complete successful product."""
    live = {p.name for p in paths}
    for p in Path(cache).glob("profile-*.nc"):
        if OWNED.fullmatch(p.name) and p.name not in live and not p.is_symlink() and p.is_file():
            p.unlink()


def decode_profile(path):
    """Use Argopy's own Argo file decoder/profile-to-point conversion; no QC is merged."""
    import argopy  # registers the xarray engine and accessor
    import xarray as xr
    import numpy as np
    with xr.open_dataset(path, engine="argo") as raw:
        rename = {k: v for k, v in {"JULD": "TIME", "JULD_QC": "TIME_QC",
                                  "JULD_LOCATION": "TIME_LOCATION"}.items() if k in raw}
        ds = raw.rename(rename)
        # Match Argopy GDAC preprocessing's nominal 0.1 dbar pressure resolution.
        for name in ("PRES", "PRES_ADJUSTED"):
            if name in ds:
                ds[name] = np.round(ds[name], 1)
        return ds.argo.profile2point().load()
