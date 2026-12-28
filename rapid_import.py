"""Import a user-downloaded published RAPID transport series, preserving its cadence."""
import argparse, re
from common import *
import numpy as np
def groups(path):
    import netCDF4
    def recurse(g,p):
        yield p or '/'
        for name,x in g.groups.items(): yield from recurse(x,p+'/'+name)
    with netCDF4.Dataset(path) as ds: return list(recurse(ds,''))
def inspect(path):
    import xarray as xr
    for g in groups(path):
        print('\nGROUP',g)
        with xr.open_dataset(path,group=None if g=='/' else g) as ds:
            for k,v in ds.variables.items():
                print(k,tuple(v.dims),v.shape,v.attrs.get('units',''),v.attrs.get('long_name',v.attrs.get('standard_name','')))
def rows_from(path,var,time,group,cadence,release,units):
    import xarray as xr, pandas as pd
    with xr.open_dataset(path,group=group) as ds:
        a=ds[var].squeeze(drop=True); t=ds[time]
        if a.ndim!=1 or t.ndim!=1 or a.dims!=t.dims:
            raise ValueError('Select the one-dimensional depth-coordinate AMOC transport and matching time coordinate')
        dates=pd.to_datetime(t.values,utc=True)
        if dates.isna().any() or not dates.is_unique or not dates.is_monotonic_increasing: raise ValueError('Nonunique or unsorted dates')
        v=np.array(a.values,dtype=float,copy=True)
        u=re.sub(r'[\s_^*]','',str(units or a.attrs.get('units','')).lower())
        if u in ('sv','sverdrup','sverdrups','106m3s-1','106m3/s'): factor=1
        elif u in ('m3s-1','m3/s'): factor=1e-6
        else: raise ValueError('Unknown units; check metadata and use --units Sv or --units "m3 s-1"')
        v*=factor
        periods=np.array([str(d.year) if cadence=='annual' else f'{d.year}-{d.month:02}' for d in dates])
        if cadence in ('annual','monthly') and len(set(periods))!=len(periods): raise ValueError('More than one sample per claimed period')
        if len(dates)<2: raise ValueError('Need a time series')
        spacing=np.median(np.diff(dates.to_numpy(dtype="datetime64[ns]"))/np.timedelta64(1,"D"))
        ranges={'annual':(300,400),'monthly':(25,35),'5day':(4,6),'10day':(9,11),'daily':(.9,1.1)}
        low,high=ranges[cadence]
        if not low<=spacing<=high: raise ValueError(f'Median spacing {spacing:g} days inconsistent with {cadence}')
        if min(dates).year<2004 or max(dates).date()>today(): raise ValueError('RAPID dates outside expected period')
        key={'monthly':'rapid_amoc_sv','annual':'rapid_amoc_annual_sv','5day':'rapid_amoc_5day_sv','10day':'rapid_amoc_10day_sv','daily':'rapid_amoc_daily_sv'}[cadence]
        source=f'RAPID {release}; {path.name}; group {group or "/"}; {var}; {cadence}; original timestamps'
        rows=[(key,d.to_pydatetime(),float(x),'released',source) for d,x in zip(dates,v) if np.isfinite(x) and abs(x)<100]
        if len(rows)<2: raise ValueError('No valid transport series')
    return rows,key
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('file',type=pathlib.Path); p.add_argument('--inspect',action='store_true')
    p.add_argument('--var'); p.add_argument('--time',default='time'); p.add_argument('--group')
    p.add_argument('--cadence',choices=['annual','monthly','5day','10day','daily'])
    p.add_argument('--release'); p.add_argument('--units'); p.add_argument('--dry-run',action='store_true')
    a=p.parse_args()
    if a.inspect: inspect(a.file); return
    if not (a.var and a.cadence and a.release): p.error('--var, --cadence and --release required; inspect source metadata first')
    rows,key=rows_from(a.file,a.var,a.time,a.group,a.cadence,a.release,a.units)
    print(f'{key}: {len(rows)} points from {rows[0][1].date()} to {rows[-1][1].date()}')
    if a.dry_run: return
    store_rows(rows,replace=True)
    status('rapid_'+a.cadence,True,rows[-1][4]+f'; through {rows[-1][1].date()}')
if __name__=='__main__': main()
