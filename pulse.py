"""Import the official C3S Climate Pulse daily global air temperature archive."""
import argparse, csv, datetime as dt, math
from pathlib import Path
from common import *
URL='https://sites.ecmwf.int/data/climatepulse/data/series/era5_daily_series_2t_global.csv'
SERIES={'2t':'era5_pulse_global_t2m_c','clim_91-20':'era5_pulse_global_climatology_c','ano_91-20':'era5_pulse_global_anomaly_c'}
SOURCE='C3S/ECMWF Climate Pulse ERA5 daily 2m air temperature; global; 1991-2020 day climatology'
def parse(body):
    text=body.decode('utf-8-sig') if isinstance(body,bytes) else body
    if '1991-2020' not in text or 'deg. C' not in text:
        raise ValueError('Unexpected source reference period or units')
    rows=[]; days=set()
    for row in csv.DictReader(s for s in text.splitlines() if s.strip() and not s.lstrip().startswith('#')):
        day=dt.date.fromisoformat(row['date'])
        if day in days or day>=today(): raise ValueError(f'Invalid/duplicate day: {day}')
        days.add(day)
        quality=row['status'].strip().lower()
        if quality not in ('preliminary','final'): raise ValueError('Unknown release status')
        v=[float(row[key]) for key in SERIES]
        if not all(math.isfinite(x) for x in v) or not (0<v[0]<35 and 0<v[1]<35 and abs(v[2])<10 and abs(v[0]-v[1]-v[2])<0.005):
            raise ValueError(f'Invalid value or inconsistency: {day}')
        rows.extend((s,stamp(day),x,quality,SOURCE) for s,x in zip(SERIES.values(),v))
    return rows,days
def validate(days):
    if not days or min(days)!=dt.date(1940,1,1) or len(days)<30000:
        raise ValueError('Archive incomplete or start date changed')
    if (max(days)-min(days)).days+1!=len(days):
        raise ValueError('Archive has gaps; existing database preserved')
    if (today()-max(days)).days>30: raise ValueError('Archive unexpectedly stale')
def import_rows(rows,days):
    store_rows(rows,guard=True)
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path); p.add_argument('--dry-run',action='store_true'); a=p.parse_args()
    try:
        from http_fresh import check,commit,coverage,db_signature
        path=DATA/'climate-archives'/'era5-climate-pulse.csv'
        if a.input or a.dry_run:
            body=a.input.read_bytes() if a.input else fetch(URL,10_000_000)
            meta=None
        else:
            body,meta=check(URL,path,10_000_000,coverage(SERIES.values(),dict.fromkeys(SERIES.values(),30000)),series=SERIES.values())
            if body is None:
                detail='HTTP/cache unchanged; retained validated archive'
                status('climate_pulse',True,detail);print(detail,flush=True);return
        rows,days=parse(body); validate(days)
        if not a.dry_run:
            import_rows(rows,days)
            if a.input is None:
                meta['db_signature']=db_signature(SERIES.values());commit(path,body,meta)
        detail=f'{len(days):,} daily records; latest {max(days)}'
        print(detail,flush=True)
        if not a.dry_run: status('climate_pulse',True,detail)
    except Exception as e:
        if not a.dry_run: status('climate_pulse',False,e)
        raise
if __name__=='__main__': main()
