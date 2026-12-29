"""Preserve published archive coverage and last trustworthy maps during routine updates."""
import datetime as dt
import hashlib
import math
import re
from pathlib import Path
from common import atomic
from catalog import MAPS


def date_key(value):
    d=dt.datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if d.tzinfo is None:d=d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def observations(series):
    dates=[]
    for row in series.get('points',[]):
        if len(row)!=2 or not isinstance(row[1],(int,float)) or not math.isfinite(row[1]):
            raise ValueError('Invalid observation in '+series['id'])
        dates.append(date_key(row[0]))
    if not dates or any(a>=b for a,b in zip(dates,dates[1:])):
        raise ValueError('Empty, duplicate or unordered observations: '+series['id'])
    if dates[-1]>dt.datetime.now(dt.timezone.utc):raise ValueError('Future observations: '+series['id'])
    return set(dates)


def protect_series(old,fresh):
    """Fail closed on archive regression; compatible with the explicit CO2 transition."""
    raw=fresh.get('series',[])
    new={s['id']:s for s in raw}
    if len(new)!=len(raw):raise ValueError('Duplicate series IDs in new snapshot')
    newdates={k:observations(s) for k,s in new.items()}
    for s in old.get('series',[]):
        key=s['id']
        if key=='co2_global_ppm' and key not in new:
            mlo=newdates.get('co2_mlo_daily_ppm',set())
            if len(mlo)>=12000 and min(mlo).date()<=dt.date(1975,1,1) and 0<=(dt.datetime.now(dt.timezone.utc).date()-max(mlo).date()).days<=60:
                continue
        if key not in new:raise ValueError('Previously published series disappeared: '+key)
        missing=observations(s)-newdates[key]
        if missing:raise ValueError(f'{key}: {len(missing)} published timestamps missing; refusing regression')


def map_key(m): return (m['section'],m['title'],m['source'])


def retain_maps(old,fresh,previous_site,site,approved):
    """Copy an allowlisted previously published image only when missing or newer.
    A prior successful map need not be rerendered when its source is unavailable.
    """
    allowed={(section,title,source) for _,section,title,source,provider in MAPS.values() if provider in approved}
    new={map_key(m):m for m in fresh.get('maps',[])}
    retained=[]
    for m in old.get('maps',[]):
        key=map_key(m)
        if key not in allowed:continue
        current=new.get(key)
        if current and (not m.get('observation_date') or (current.get('observation_date') or '')>=m['observation_date']):continue
        rel=m['file']; match=re.fullmatch(r'maps/[A-Za-z0-9_-]+-([a-f0-9]{12})\.png',rel)
        if not match:raise ValueError('Unexpected previous map path: '+rel)
        p=Path(previous_site)/rel
        if not p.is_file() or p.is_symlink() or p.stat().st_size>20_000_000:
            raise ValueError('Previous map unavailable: '+rel)
        b=p.read_bytes()
        if not b.startswith(b'\x89PNG\r\n\x1a\n') or hashlib.sha256(b).hexdigest()[:12]!=match[1]:
            raise ValueError('Previous map checksum failed: '+rel)
        atomic(Path(site)/rel,b)
        obj=dict(m,retained=True)
        if rel.startswith('maps/sla-'):
            obj.update(reference_period='1993-2012',caption='Native DUACS 1993–2012 sea level reference; not a 1991–2020 climate anomaly.')
        if rel.startswith('maps/op-') and '-departure-' in rel:
            obj.update(reference_period='1993-2020',caption='Unadjusted cross-product departure from GLORYS 1993–2020 monthly climatology; not a 1991–2020 climate anomaly.')
        new[key]=obj
        retained.append(m['title'])
    fresh['maps']=list(new.values())
    return retained
