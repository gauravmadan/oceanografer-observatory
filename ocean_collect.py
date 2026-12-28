"""OISST regional averages and NSIDC daily extent, including historical climatology."""
import argparse,csv,io,datetime as dt,tempfile,pathlib,re
from datetime import date
import numpy as np
import pandas as pd
from common import *
BASE='https://www.ncei.noaa.gov/data/sea-surface-temperature-optimum-interpolation/v2.1/access/avhrr'
ICE='https://noaadata.apps.nsidc.org/NOAA/G02135'
REGIONS={'global60':(-60,60,None,None),'spna':(45,65,-60,-10)}
def regional_sst(ds,day,quality,source):
    rows=[]
    # One verified daily field; no silent level or time selection.
    for variable,suffix in [('sst','sst_c'),('anom','sst_anomaly_c')]:
        da=ds[variable]
        if 'time' not in da.dims or da.sizes['time']!=1:
            raise ValueError(f'{variable}: expected one daily time record')
        if pd.Timestamp(da.time.values[0]).date()!=day:
            raise ValueError(f'{variable}: file date differs from requested {day}')
        da=da.squeeze(drop=True)
        if set(da.dims)!={'lat','lon'}: raise ValueError(f'Unexpected dimensions {da.dims}')
        units=str(da.attrs.get('units','')).lower().replace(' ','').replace('_','')
        if units not in {'degrees celsius'.replace(' ',''),'degreecelsius','degreesc','degreec','celsius','degc','c','°c'}:
            raise ValueError(f'Unexpected SST units {da.attrs.get("units")}')
        lon=((da.lon+180)%360)-180
        da=da.assign_coords(lon=lon).sortby('lon').sortby('lat')
        for region,(south,north,west,east) in REGIONS.items():
            box=da.sel(lat=slice(south,north))
            if west is not None: box=box.sel(lon=slice(west,east))
            box=box.where(np.isfinite(box))
            w=np.cos(np.deg2rad(box.lat))
            value=float(box.weighted(w).mean(('lat','lon'),skipna=True).values)
            if not np.isfinite(value) or not (-5 < value < 45 if variable=='sst' else -20 < value < 20):
                raise ValueError(f'Unphysical or missing {region} {variable}: {value}')
            rows.append((f'{region}_{suffix}',stamp(day),value,quality,source))
    return rows

def parse_ice(text,hemi,source):
    parsed={}
    for r in csv.reader(io.StringIO(text)):
        try:
            d=date(int(r[0].strip()),int(r[1].strip()),int(r[2].strip()))
            v=float(r[3])
            try: m=float(r[4])
            except (ValueError,IndexError): m=float("nan")
        except (ValueError,IndexError): continue
        if d>today() or not np.isfinite(v) or not 0<=v<=35: continue
        if d in parsed: raise ValueError(f'Duplicate ice date {d}')
        parsed[d]=(v,m)
    if len(parsed)<10000 or min(parsed).year>1981: raise ValueError('Unexpectedly incomplete ice history')
    baseline={}
    for d,(v,m) in parsed.items():
        if 1981<=d.year<=2010: baseline.setdefault((d.month,d.day),[]).append(v)
    rows=[]
    for d,(v,m) in sorted(parsed.items()):
        rows.append((f'{hemi}_ice_extent_mkm2',stamp(d),v,'as_published',source))
        if np.isfinite(m) and 0<=m<=35: rows.append((f'{hemi}_ice_missing_mkm2',stamp(d),m,'as_published',source))
        b=baseline.get((d.month,d.day),[])
        if len(b)>=(5 if (d.month,d.day)==(2,29) else 20):
            clim=float(np.mean(b))
            rows.append((f'{hemi}_ice_climatology_mkm2',stamp(d),clim,'derived_1981_2010',source))
            rows.append((f'{hemi}_ice_anomaly_mkm2',stamp(d),v-clim,'derived_1981_2010',source))
    return rows,max(parsed)


def sst_url(day,preliminary):
    return f'{BASE}/{day:%Y%m}/oisst-avhrr-v02r01.{day:%Y%m%d}{"_preliminary" if preliminary else ""}.nc'
def update_sst(days):
    import xarray as xr
    end=today()-dt.timedelta(days=1)
    daily_keys=('global60_sst_c','spna_sst_c','global60_sst_anomaly_c','spna_sst_anomaly_c')
    with conn() as c:
        all_final=set.intersection(*[{d[:10] for d, in c.execute("SELECT observed_at FROM observation WHERE series=? AND quality='final'",(k,))} for k in daily_keys])
    # Keep source grids for recent days only; final regional records remain indefinitely.
    # Dated, separate preliminary/final files cannot overwrite each other.
    cache=DATA/'oisst-daily';cache.mkdir(parents=True,exist_ok=True)
    cutoff=end-dt.timedelta(days=59)
    n=errors=missing=0
    for offset in range(days):
        day=end-dt.timedelta(days=offset)
        if str(day) in all_final:continue
        try:
            for preliminary in (False,True):
                url=sst_url(day,preliminary)
                target=cache/(f'{day.isoformat()}'+('-preliminary' if preliminary else '-final')+'.nc')
                quality='preliminary' if preliminary else 'final'
                if target.is_file() and (not preliminary or dt.datetime.now().timestamp()-target.stat().st_mtime<2*86400):
                    try:
                        with xr.open_dataset(target) as ds: rows=regional_sst(ds,day,quality,url)
                    except Exception as e:print('Invalid cached OISST:',day,e,flush=True)
                    else:
                        store_rows(rows);n+=1;print('OISST',day,quality,'cached',flush=True);break
                try:
                    from http_fresh import check,commit
                    body,meta=check(url,target,50_000_000,day>=cutoff)
                    if body is None:
                        with xr.open_dataset(target) as ds:rows=regional_sst(ds,day,quality,url)
                        store_rows(rows);n+=1;print('OISST',day,quality,'unchanged',flush=True);break
                except urllib.error.HTTPError as e:
                    if e.code in (404,410):continue
                    raise
                # Validate decoded fields before committing observations or promoting the grid.
                with tempfile.TemporaryDirectory() as tmp:
                    p=pathlib.Path(tmp)/'day.nc';p.write_bytes(body)
                    with xr.open_dataset(p) as ds:rows=regional_sst(ds,day,quality,url)
                if day>=cutoff:commit(target,body,meta)
                store_rows(rows);n+=1;print('OISST',day,quality,flush=True);break
            else:missing+=1
        except Exception as e:
            errors+=1;print(day,e,flush=True)
            if errors>=3:break
    for p in cache.iterdir():
        match=re.fullmatch(r'(\d{4}-\d{2}-\d{2})-(final|preliminary)\.nc',p.name)
        if match and not p.is_symlink() and dt.date.fromisoformat(match[1])<cutoff:
            p.unlink();PathMeta=pathlib.Path(str(p)+'.http.json');PathMeta.unlink(missing_ok=True)
    with conn() as c:latest=c.execute("SELECT max(observed_at) FROM observation WHERE series='global60_sst_c'").fetchone()[0]
    ok=bool(latest) and (today()-dt.date.fromisoformat(latest[:10])).days<=5 and not errors
    status('oisst',ok,f'{n} updated; {missing} not released; {errors} errors; latest {latest}')
    return ok
def update_ice(hemisphere,input_file=None):
    h,folder=('N','north') if hemisphere=='arctic' else ('S','south')
    url=f'{ICE}/{folder}/daily/data/{h}_seaice_extent_daily_v4.0.csv'
    from http_fresh import check,commit,coverage,db_signature
    cache=DATA/f'{hemisphere}-ice-extent.csv'
    keys=[f'{hemisphere}_ice_{k}_mkm2' for k in ('extent','anomaly','climatology')]
    if input_file:
        body=input_file.read_text();raw=meta=None
    else:
        raw,meta=check(url,cache,50_000_000,coverage(keys,dict.fromkeys(keys,10000)),series=keys)
        if raw is None:
            status(hemisphere+'_ice',True,'HTTP/cache unchanged; retained validated archive')
            print(hemisphere,'extent unchanged',flush=True);return True
        body=raw.decode('utf-8-sig')
    rows,latest=parse_ice(body,hemisphere,url)
    store_rows(rows,replace=True)
    if input_file is None:
        meta['db_signature']=db_signature(keys);commit(cache,raw,meta)
    status(hemisphere+'_ice',True,f'{len(rows)} rows; latest {latest}')
    return True
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--only',choices=['all','sst','ice','arctic','antarctic'],default='all')
    p.add_argument('--sst-days',type=int,default=14);p.add_argument('--input',type=pathlib.Path)
    a=p.parse_args()
    if not 1<=a.sst_days<=3660:p.error('sst-days must be 1..3660')
    if a.input and a.only not in ('arctic','antarctic'):p.error('--input requires one hemisphere')
    jobs=[]
    if a.only in ('all','sst'):jobs.append(('oisst',lambda:update_sst(a.sst_days)))
    for h in ('arctic','antarctic'):
        if a.only in ('all','ice',h):jobs.append((h+'_ice',lambda h=h:update_ice(h,a.input)))
    failed=False
    for name,fn in jobs:
        try:failed=not fn() or failed
        except Exception as e:failed=True;status(name,False,e);print(name,'FAILED:',e,flush=True)
    return int(failed)
if __name__=='__main__':raise SystemExit(main())
