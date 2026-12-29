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
import urllib.error
import urllib.request
import uuid
from pathlib import Path

AWS_ROOT = "https://argo-gdac-sandbox.s3.eu-west-3.amazonaws.com/pub"
MIRRORS = (
    ("Ifremer", "https://data-argo.ifremer.fr"),
    ("US GDAC", "https://nrlgodae1.nrlmry.navy.mil/pub/outgoing/argo"),
    ("Euro-Argo AWS", AWS_ROOT),
)
# The AWS public mirror puts index objects under pub/idx and profiles under pub/dac.
WORKER_COUNTS = {AWS_ROOT: 6}
BOOTSTRAP_THRESHOLD = 32
ROUND_BUDGET = 360
TOTAL_DOWNLOAD_BUDGET = 840
CIRCUIT_FAILURES = 6
HEADER = "file,date,latitude,longitude,ocean,profiler_type,institution,date_update"
PROFILE = re.compile(r"([A-Za-z0-9_-]+)/([0-9]+)/profiles/[RD]\2_[0-9]+D?\.nc")
OWNED = re.compile(r"profile-[0-9a-f]{64}\.nc")
STAMP = re.compile(r"[0-9]{14}")
MAX_FILES = 2000
MAX_PROFILE_BYTES = 32 * 1024 * 1024
MAX_INDEX_ROWS = 8_000_000
WORKERS = 4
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


def fetch_index_at(name, root, region, *, timeout=120):
    """Fetch the provider's own index. The AWS mirror can expose plain or gzip."""
    deadline = time.monotonic() + timeout
    index_root = root + "/idx" if root == AWS_ROOT else root
    for suffix in (".gz", ""):
        remain = deadline - time.monotonic()
        if remain <= 0:
            raise TimeoutError("GDAC index deadline exceeded")
        url = index_root + "/ar_index_global_prof.txt" + suffix
        try:
            with urllib.request.urlopen(request(url), timeout=min(20, remain)) as response:
                if suffix:
                    with gzip.GzipFile(fileobj=response) as compressed:
                        records = select_index(iter(lambda: compressed.readline(4097), b""), region, deadline=deadline)
                else:
                    records = select_index(iter(lambda: response.readline(4097), b""), region, deadline=deadline)
            print(f"GDAC index via {name}: {len(records)} individual profiles", flush=True)
            return records
        except urllib.error.HTTPError as exc:
            if suffix and exc.code in (403, 404):
                # Public S3 objects may be distributed uncompressed.
                continue
            raise
    raise RuntimeError(f"No core profile index at {name}")


def fetch_index(region, *, timeout=120):
    errors = []
    for name, root in MIRRORS:
        try:
            return name, root, fetch_index_at(name, root, region, timeout=timeout)
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            print("GDAC index " + errors[-1], flush=True)
    raise RuntimeError("All GDAC index providers failed: " + "; ".join(errors))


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
    tmp = None
    try:
        remain = deadline - time.monotonic()
        if remain <= 0:
            raise TimeoutError("GDAC download budget exhausted")
        with urllib.request.urlopen(request(root + "/dac/" + file), timeout=min(15, remain)) as response:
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
        raise RuntimeError(f"{file}: {type(exc).__name__}: {exc}") from exc
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def cached_paths(cache, records):
    """Recheck every expected revision; do not queue already cached files."""
    paths = {}
    for file, revision in records:
        path = cache_path(cache, file, revision)
        if path.is_symlink():
            raise ValueError("Symlink in GDAC cache")
        if valid_netcdf(path):
            paths[file] = path
    return paths


def matching_records(records, mirror_records):
    """Only an exact, known revision in both indices is eligible for a mirror."""
    mirror = dict(mirror_records)
    return [(file, rev) for file, rev in records
            if STAMP.fullmatch(rev) and mirror.get(file) == rev]


def download_round(root, cache, records, *, budget=ROUND_BUDGET, workers=WORKERS):
    """A bounded round. Stop submitting on persistent errors or server throttling.

    Already completed files remain in the cache, including files completed by
    an in-flight worker after the circuit opens. No incomplete window is used.
    """
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    ready = cached_paths(cache, records)
    missing = [(f, r) for f, r in records if f not in ready]
    if not missing:
        return []
    deadline = time.monotonic() + max(0, budget)
    errors = []
    streak = 0
    stopped = False
    remaining = iter(missing)
    active = {}
    with cf.ThreadPoolExecutor(max_workers=workers) as executor:
        def submit():
            if stopped or time.monotonic() >= deadline:
                return
            try:
                f, r = next(remaining)
            except StopIteration:
                return
            active[executor.submit(fetch_one, root, cache, f, r, deadline)] = f

        for _ in range(workers):
            submit()
        while active:
            left = deadline - time.monotonic()
            if left <= 0:
                errors.append("Round download deadline exceeded")
                break
            done, _ = cf.wait(active, timeout=left, return_when=cf.FIRST_COMPLETED)
            if not done:
                errors.append("Round download deadline exceeded")
                break
            for future in done:
                f = active.pop(future)
                try:
                    future.result()
                except Exception as exc:
                    errors.append(f"{f}: {type(exc).__name__}: {exc}")
                    streak += 1
                    cause = exc.__cause__
                    if streak >= CIRCUIT_FAILURES or getattr(cause, "code", None) in (429, 503):
                        stopped = True
                else:
                    streak = 0
            if stopped:
                # Never submit more requests to a failing or throttling provider.
                for future in active:
                    future.cancel()
                break
            for _ in range(len(done)):
                submit()
        for future in active:
            future.cancel()
    if stopped:
        errors.append("Provider circuit opened; remaining files deferred to verified mirror or next run")
    after = cached_paths(cache, records)
    print(f"GDAC transfer via {root}: {len(after)-len(ready)} new/revised, "
          f"{len(records)-len(after)} remaining in this round", flush=True)
    for error in errors[:3]:
        print("GDAC transfer: " + error, flush=True)
    return errors


def completed_paths(cache, records, initial, errors):
    paths = cached_paths(cache, records)
    print(f"GDAC profiles: {len(paths)}/{len(records)} available; "
          f"{len(paths)-initial} downloaded or revised; {initial} reused", flush=True)
    if len(paths) != len(records):
        missing = [f for f, _ in records if f not in paths]
        raise RuntimeError("Incomplete GDAC profile window; previous product retained. "
                           f"{len(missing)} missing; examples: " + ", ".join(missing[:5])
                           + "; " + "; ".join(errors[:5]))
    return [paths[f] for f, _ in records]


def download_profiles(root, cache, records, *, budget=420, workers=WORKERS):
    """Single-provider download; retained for offline tests and direct callers."""
    cache = Path(cache)
    initial = len(cached_paths(cache, records))
    errors = download_round(root, cache, records, budget=budget, workers=workers)
    return completed_paths(cache, records, initial, errors)


def cached_window(region, cache):
    # One authoritative index selects the entire window. Never substitute a
    # smaller/different mirror window simply to make a failing request succeed.
    name, root, records = fetch_index(region)
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    initial = len(cached_paths(cache, records))
    print(f"GDAC selected {len(records)}; {initial} already cached; "
          f"{len(records)-initial} missing/new/revised", flush=True)
    if initial == len(records):
        return name, completed_paths(cache, records, initial, [])
    deadline = time.monotonic() + TOTAL_DOWNLOAD_BUDGET
    mirrors = [(n, r) for n, r in MIRRORS if r != root]
    # For a large backlog, prefer matching copies from the official daily AWS
    # mirror instead of making hundreds of requests to a live GDAC server.
    ordered = [(name, root)] + sorted(mirrors, key=lambda pair: pair[1] != AWS_ROOT)
    if root != AWS_ROOT and len(records)-initial >= BOOTSTRAP_THRESHOLD:
        ordered.sort(key=lambda pair: pair[1] != AWS_ROOT)
    errors = []
    sources = []
    for provider, host in ordered:
        current = cached_paths(cache, records)
        missing = [(f, r) for f, r in records if f not in current]
        if not missing or time.monotonic() >= deadline:
            break
        if host == root:
            eligible = missing
        else:
            try:
                mirror = fetch_index_at(provider, host, region,
                                        timeout=min(120, max(1, deadline-time.monotonic())))
                eligible = matching_records(missing, mirror)
                print(f"GDAC {provider}: {len(eligible)}/{len(missing)} missing "
                      "profiles have matching revisions", flush=True)
            except Exception as exc:
                errors.append(f"{provider} index: {type(exc).__name__}: {exc}")
                print(errors[-1], flush=True)
                continue
        left = deadline - time.monotonic()
        if eligible and left > 0:
            errors.extend(download_round(host, cache, eligible,
                                         budget=min(ROUND_BUDGET, left),
                                         workers=WORKER_COUNTS.get(host, WORKERS)))
            if len(cached_paths(cache, records)) > len(current):
                sources.append(provider)
    paths = completed_paths(cache, records, initial, errors)
    source = name + " index"
    if sources:
        source += "; revision-keyed downloads via " + ", ".join(sources)
    return source, paths


def prune_profiles(cache, paths):
    """Remove only superseded managed cache files after a complete successful product."""
    live = {p.name for p in paths}
    for p in Path(cache).glob("profile-*.nc"):
        if OWNED.fullmatch(p.name) and p.name not in live and not p.is_symlink() and p.is_file():
            p.unlink()


# Explicit core measurements and profile metadata used by argo.point_frame.
# PARAMETER_DATA_MODE and STATION_PARAMETERS retain parameter-specific modes
# when present. Do not decode elapsed-time, engineering or history variables.
CORE_PARAMETERS = ("PRES", "TEMP", "PSAL")
REQUIRED_CORE = {
    "PLATFORM_NUMBER", "CYCLE_NUMBER", "JULD", "LATITUDE", "LONGITUDE",
    "DATA_MODE", *(p for p in CORE_PARAMETERS), *(p+"_QC" for p in CORE_PARAMETERS),
}
OPTIONAL_CORE = {
    "DIRECTION", "POSITION_QC", "JULD_QC", "PARAMETER_DATA_MODE", "STATION_PARAMETERS",
    *(p+suffix for p in CORE_PARAMETERS for suffix in
      ("_ADJUSTED", "_ADJUSTED_QC", "_DATA_MODE")),
}



def core_parameter_modes(station_parameters, parameter_modes):
    """Extract per-profile core modes from NetCDF's fixed-width byte strings.

    A mode table is authoritative when present. Unknown or absent modes remain
    blank (ineligible for our raw/adjusted QC), never guessed from another
    parameter or from the file-wide mode. Conflicting duplicate entries fail.
    """
    import numpy as np
    def strings(values):
        return np.char.strip(np.asarray(values).astype("U"), " \t\r\n\x00")
    names, modes = strings(station_parameters), strings(parameter_modes)
    if names.ndim != 2 or modes.shape != names.shape:
        raise ValueError("Invalid Argo parameter-mode table shape")
    result = {}
    for param in CORE_PARAMETERS:
        out = np.full(names.shape[0], "", dtype="U1")
        for i in range(names.shape[0]):
            matches = modes[i, names[i] == param]
            normalized = {v if v in ("R", "A", "D") else "" for v in matches}
            if len(normalized) > 1:
                raise ValueError(f"Conflicting {param} modes in profile {i}")
            if normalized:
                out[i] = normalized.pop()
        result[param + "_DATA_MODE"] = out
    return result


def expand_core_modes(ds):
    """Avoid Argopy's bytes-versus-str bug when it splits a GDAC mode table."""
    if "PARAMETER_DATA_MODE" not in ds:
        return ds
    names = ds["STATION_PARAMETERS"].transpose("N_PROF", "N_PARAM")
    modes = ds["PARAMETER_DATA_MODE"].transpose("N_PROF", "N_PARAM")
    for name, values in core_parameter_modes(names.values, modes.values).items():
        ds[name] = ("N_PROF", values)
    # Argopy's profile2point calls datamode.split internally. Since we already
    # resolved the relevant parameters, remove the original table before that.
    ds = ds.drop_vars(["STATION_PARAMETERS", "PARAMETER_DATA_MODE"])
    if "N_PARAM" in ds.dims:
        ds = ds.drop_dims("N_PARAM")
    return ds


def decode_profile(path):
    """Decode only the core-Argo fields, preserving CF dates, masks and modes.

    Argopy's file backend eagerly enables CF timedelta decoding for unrelated
    variables. Real profiles can contain extreme elapsed-time values outside
    pandas' nanosecond range. Select core fields before any CF decoding instead.
    Continue to use Argopy's type casting and profile-to-point conversion.
    """
    import argopy  # registers the xarray accessor
    import xarray as xr
    import numpy as np
    with xr.open_dataset(path, engine="netcdf4", decode_cf=False) as raw:
        missing = REQUIRED_CORE - set(raw.variables)
        if missing:
            raise ValueError("Core Argo fields missing: " + ", ".join(sorted(missing)))
        if "PARAMETER_DATA_MODE" in raw and "STATION_PARAMETERS" not in raw:
            raise ValueError("Parameter-specific modes have no station parameter names")
        keep = (REQUIRED_CORE | OPTIONAL_CORE) & set(raw.variables)
        selected = raw[sorted(keep)]
        # Also remove incidental coordinate variables, if attached by xarray.
        selected = selected.drop_vars(sorted(set(selected.variables) - keep))
        # Match the normal Argopy backend's CF date coder and mask/scale behavior,
        # but never interpret standalone durations as timedeltas.
        ds = xr.decode_cf(selected, decode_times=xr.coders.CFDatetimeCoder(use_cftime=False),
                          mask_and_scale=True, concat_characters=True,
                          decode_timedelta=False, decode_coords=False)
        # Match the original backend: cast standard Argo types before stacking.
        ds = ds.argo.cast_types()
        ds = expand_core_modes(ds)
        ds = ds.rename({k: v for k, v in {"JULD": "TIME", "JULD_QC": "TIME_QC"}.items() if k in ds})
        # Match Argopy GDAC preprocessing's nominal 0.1 dbar pressure resolution.
        for name in ("PRES", "PRES_ADJUSTED"):
            if name in ds:
                ds[name] = np.round(ds[name], 1)
        return ds.argo.profile2point().load()
