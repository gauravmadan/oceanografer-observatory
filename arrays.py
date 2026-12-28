"""Import a provider release, preserving native samples and stated definitions."""
import argparse, pathlib, re
import numpy as np
import pandas as pd
from common import conn,timestamp
def load(path,var,time):
    if path.suffix.lower()=='.csv':
        f=pd.read_csv(path); t=pd.to_datetime(f[time],utc=True,errors='raise'); v=pd.to_numeric(f[var],errors='raise')
    else:
        import xarray as xr
        with xr.open_dataset(path) as ds:
            z=ds[var]
            if z.ndim!=1 or time not in z.coords or z[time].ndim!=1: raise ValueError('Select a one-dimensional time series first')
            t=pd.to_datetime(z[time].values,utc=True,errors='raise'); v=z.values
    f=pd.DataFrame({'time':t,'value':v}).dropna()
    if f.empty or not np.isfinite(f.value).all() or f.time.duplicated().any(): raise ValueError('Empty, duplicate, or non-finite times/values')
    return f.sort_values('time')
def main():
    p=argparse.ArgumentParser(); p.add_argument('file',type=pathlib.Path)
    for k in ['series','label','source','definition','cadence','units','var']: p.add_argument('--'+k,required=True)
    p.add_argument('--time',default='time'); a=p.parse_args()
    if not re.fullmatch('[a-z0-9_]+',a.series): p.error('series: lower case letters, numbers, underscores')
    f=load(a.file,a.var,a.time)
    with conn() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT label,source,definition,cadence,units FROM array_series WHERE series=?',(a.series,)).fetchone()
        new=(a.label,a.source,a.definition,a.cadence,a.units)
        if old and old!=new:raise ValueError('Existing series metadata differs; use a separate series identifier')
        c.execute('INSERT INTO array_series VALUES (?,?,?,?,?,?) ON CONFLICT(series) DO NOTHING',(a.series,*new))
        c.executemany('INSERT INTO array_sample VALUES (?,?,?) ON CONFLICT(series,observed_at) DO UPDATE SET value=excluded.value',[(a.series,timestamp(t.to_pydatetime()),float(v)) for t,v in f.itertuples(index=False,name=None)])
    print(f'Imported {len(f)} samples {f.time.min()} to {f.time.max()} (source units unchanged)')
if __name__=='__main__': main()
