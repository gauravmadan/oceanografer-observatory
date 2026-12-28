"""Private, validated NOAA monthly archive cache. Never promote partial downloads."""
import datetime as dt
import os
from pathlib import Path
import tempfile
import urllib.request
import urllib.error
from common import DATA, atomic
import json

MONTHLY_URLS = (
    'https://www.psl.noaa.gov/thredds/fileServer/Datasets/noaa.oisst.v2.highres/sst.mon.mean.nc',
    'https://downloads.psl.noaa.gov/Datasets/noaa.oisst.v2.highres/sst.mon.mean.nc',
)
MONTHLY_CACHE = DATA / 'sst.mon.mean.nc'
MAX_BYTES = 4_000_000_000


def download(url, path, conditional=None):
    """Stream to a caller-owned temp file; check advertised size, never read 2 GB into RAM."""
    headers = {'User-Agent': 'Oceanografer Observatory (scientific research)'}
    if conditional:
        if conditional.get('etag'): headers['If-None-Match'] = conditional['etag']
        if conditional.get('last_modified'): headers['If-Modified-Since'] = conditional['last_modified']
    try:
        response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90)
    except urllib.error.HTTPError as e:
        if e.code == 304 and conditional: return None
        raise
    with response as r, path.open('wb') as out:
        expected = r.headers.get('Content-Length')
        expected = int(expected) if expected else None
        if expected is not None and not 0 < expected <= MAX_BYTES:
            raise ValueError('Unexpected NOAA archive size')
        first = r.read(8)
        if not (first.startswith(b'CDF') or first == b'\x89HDF\r\n\x1a\n'):
            raise ValueError('NOAA returned non-NetCDF content')
        out.write(first); n = len(first); next_log=250_000_000
        while block := r.read(4*1024*1024):
            n += len(block)
            if n > MAX_BYTES: raise ValueError('NOAA archive exceeded size limit')
            out.write(block)
            if n >= next_log:
                print(f'OISST archive: {n/1e9:.2f} GB transferred',flush=True); next_log+=250_000_000
        if expected is not None and n != expected:
            raise ValueError(f'Incomplete NOAA archive: {n} of {expected} bytes')
        out.flush(); os.fsync(out.fileno())
        return {'url':url,'etag':r.headers.get('ETag'),'last_modified':r.headers.get('Last-Modified')}


def use_monthly_archive(process, manual=None, cache=MONTHLY_CACHE, downloader=download):
    """Process and validate a complete candidate *before* replacing the cached original.
    Return (result, upstream_errors). A successfully read fallback does not imply a successful refresh.
    The callback must be side-effect free; it returns scientifically validated rows.
    """
    if manual is not None:
        return process(Path(manual)), []
    cache=Path(cache); cache.parent.mkdir(parents=True,exist_ok=True)
    meta=cache.with_suffix('.nc.http.json')
    try: old=json.loads(meta.read_text())
    except (OSError,ValueError): old={}
    # A manually downloaded cache is useful immediately; avoid a duplicate 2 GB transfer.
    # Validate it first, then let the next monthly scheduled run refresh it.
    if cache.is_file() and not old and 0 <= dt.datetime.now().timestamp()-cache.stat().st_mtime < 86400:
        try: return process(cache), []
        except Exception as e: print('Existing NOAA archive invalid:',e,flush=True)
    errors=[]
    for url in MONTHLY_URLS:
        with tempfile.NamedTemporaryFile(dir=cache.parent,suffix='.nc.part',delete=False) as handle:
            tmp=Path(handle.name)
        try:
            result=downloader(url,tmp,old if cache.is_file() and old.get('url')==url else None)
            if result is None:
                try: return process(cache), []
                except Exception:
                    # HTTP 304 is not proof the local copy is intact: retry unconditionally.
                    result=downloader(url,tmp,None)
                    if result is None: raise ValueError('Unexpected HTTP 304 without conditional request')
            rows=process(tmp)
            tmp.replace(cache)
            atomic(meta,json.dumps(result).encode())
            return rows, []
        except Exception as e:
            errors.append(f'{url}: {type(e).__name__}: {e}')
            print('Monthly SST download/validation failed:',errors[-1],flush=True)
        finally: tmp.unlink(missing_ok=True)
    if cache.is_file():
        print('Using last validated local NOAA monthly archive; refresh failed.',flush=True)
        return process(cache), errors
    raise RuntimeError('No usable NOAA monthly archive; '+'; '.join(errors))
