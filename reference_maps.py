"""One-time repair of cached SST maps without changing observation dates."""
import datetime as dt
import json
import xarray as xr
from common import DATA,MAPS
from reference_period import PERIOD
from spatial import map_sst,render,fingerprint,remember_input
from plotting import map_field
import numpy as np
def rebuild():
    meta=MAPS/'sst.json'
    if not meta.is_file():return
    old=json.loads(meta.read_text())
    spil=MAPS/'sst-spilhaus.png.json'
    spmeta=json.loads(spil.read_text()) if spil.exists() else {}
    if old.get('reference_period')==PERIOD and (not spmeta or spmeta.get('reference_period')==PERIOD):return
    path=DATA/'oisst-latest.nc'
    day=dt.date.fromisoformat(old['date'])
    candidates=[path]+[DATA/'oisst-daily'/f'{day}-{q}.nc' for q in ('final','preliminary')]
    for p in candidates:
        if not p.is_file():continue
        with xr.open_dataset(p) as ds:
            if str(ds.time.values.ravel()[0])[:10]==str(day):
                path=p;break
    else:raise ValueError('No cached original SST grid for last published date; run SST collector on a reviewed checkpoint')
    z=map_sst(path,day)
    provenance='cached source analysis; may be preliminary'
    subtitle=old.get('subtitle','')
    if 'final' in subtitle.lower():provenance='final'
    elif 'preliminary' in subtitle.lower():provenance='preliminary'
    render('sst',z,day,'Daily SST anomaly vs 1991–2020 · '+provenance,'NOAA/NCEI OISST v2.1 · NOAA PSL daily climatology · 0.25° analysis; displayed at 0.5°')
    remember_input('sst',fingerprint(path))
    if spmeta:
        prev=spmeta.get('observation_date')
        if prev and prev>str(day):raise ValueError('Spilhaus cached reference is newer than primary SST map')
        map_field(z,'sst-spilhaus.png','Sea surface temperature anomaly | ocean perspective',
                  f'NOAA OISST v2.1 · data {day} · 1991–2020 reference · {provenance}',
                  np.linspace(-4,4,33),'RdBu_r','°C','spilhaus',reference_period=PERIOD,source='NOAA / NCEI OISST v2.1',observation_date=day)
    print('Rebuilt SST maps against 1991–2020 at',day,flush=True)
if __name__=='__main__':rebuild()
