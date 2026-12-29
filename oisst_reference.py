"""NOAA PSL official 1991–2020 daily OISST climatology, cached once.
Regional departures are differences of cosine-weighted regional means.
Maps subtract the native 0.25-degree climatology before plotting.
"""
import datetime as dt
import json, pathlib, tempfile, shutil, urllib.request
import numpy as np
import xarray as xr
from common import DATA, atomic
from reference_period import PERIOD
REGIONS={'global60':(-60,60,None,None),'spna':(45,65,-60,-10)}
URLS=(
 'https://downloads.psl.noaa.gov/Datasets/noaa.oisst.v2.highres/sst.day.mean.ltm.1991-2020.nc',
 'https://psl.noaa.gov/thredds/fileServer/Datasets/noaa.oisst.v2.highres/sst.day.mean.ltm.1991-2020.nc',
)
def normalized(a):
    a=a.squeeze(drop=True)
    if set(a.dims)!={'lat','lon'}:raise ValueError(f'Expected lat/lon field: {a.dims}')
    u=str(a.attrs.get('units','')).lower().replace(' ','').replace('_','')
    if u not in {'degreecelsius','degreescelsius','degreec','degreesc','degc','celsius','c','°c'}:raise ValueError('Unexpected SST units '+u)
    a=a.assign_coords(lon=((a.lon+180)%360)-180).sortby('lon').sortby('lat').transpose('lat','lon')
    return a.where((a>=-3)&(a<=45))
def regional(a):
    result={}
    for k,(south,north,west,east) in REGIONS.items():
        box=a.sel(lat=slice(south,north))
        if west is not None:box=box.sel(lon=slice(west,east))
        v=float(box.weighted(np.cos(np.deg2rad(box.lat))).mean(('lat','lon'),skipna=True))
        if not np.isfinite(v) or not -5<v<45:raise ValueError('Invalid regional SST '+k)
        result[k]=v
    return result
def indices(day):
    if (day.month,day.day)==(2,29):return (58,59)
    return ((dt.date(2001,day.month,day.day)-dt.date(2001,1,1)).days,)
def paths():
    root=DATA/'oisst-reference-1991-2020'
    return root/'sst.nc',root/'regional.json'
def download(dest):
    errors=[]
    for url in URLS:
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Oceanografer Observatory'}),timeout=120) as response,dest.open('wb') as out:
                total=0
                while chunk:=response.read(1024*1024):
                    total+=len(chunk)
                    if total>2_000_000_000:raise ValueError('Climatology exceeds download budget')
                    out.write(chunk)
            if total<100_000_000:raise ValueError('Incomplete reference file')
            return url
        except Exception as e:
            errors.append(f'{url}: {e}');dest.unlink(missing_ok=True)
    raise RuntimeError('; '.join(errors))
def build_reference(raw,grid,table):
    import netCDF4
    with xr.open_dataset(raw,decode_times=False) as ds:
        time=ds.time
        if str(time.attrs.get('climo_period','')).strip()!='1991/01/01 - 2020/12/31':raise ValueError('Unexpected NOAA reference period')
        if ds.sst.shape!=(365,720,1440) or ds.sst.dims!=('time','lat','lon') or not np.allclose(np.diff(time.values),1):raise ValueError('Unexpected NOAA daily climatology grid/calendar')
        if not np.allclose(np.sort(ds.lat.values),np.arange(-89.875,90,.25)) or not np.allclose(np.sort(ds.lon.values),np.arange(.125,360,.25)):raise ValueError('Unexpected NOAA grid coordinates')
        vals={k:[] for k in REGIONS}
        with netCDF4.Dataset(grid,'w',format='NETCDF4') as out:
            out.reference_period=PERIOD;out.source=URLS[0];out.leap_day='arithmetic mean of Feb 28 and Mar 1'
            for dim,n in [('day',365),('lat',720),('lon',1440)]:out.createDimension(dim,n)
            out.createVariable('day','i2',('day',))[:]=np.arange(365)
            out.createVariable('lat','f4',('lat',))[:]=np.arange(-89.875,90,.25)
            out.createVariable('lon','f4',('lon',))[:]=np.arange(-179.875,180,.25)
            v=out.createVariable('sst','f4',('day','lat','lon'),zlib=True,complevel=3,shuffle=True,chunksizes=(1,720,1440),fill_value=np.float32(-9999))
            v.units='degC'
            for i in range(365):
                a=normalized(ds.sst.isel(time=i)).load()
                means=regional(a)
                for k in vals:vals[k].append(means[k])
                v[i]=np.ma.masked_invalid(a.values.astype('float32'))
    table.write_text(json.dumps({'period':PERIOD,'source':URLS[0],'means':vals},allow_nan=False))
def ensure():
    grid,table=paths()
    if grid.is_file() and table.is_file():
        try:
            with xr.open_dataset(grid,decode_times=False) as ds:
                if ds.attrs.get('reference_period')!=PERIOD or ds.sst.shape!=(365,720,1440):raise ValueError('Invalid cached grid')
            read_table(table)
            return grid,table
        except (OSError,ValueError,KeyError):pass
    grid.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=grid.parent) as d:
        d=pathlib.Path(d); raw=d/'raw.nc'; new=d/'sst.nc'; tb=d/'regional.json'
        print('Fetching official NOAA 1991–2020 daily SST climatology once',flush=True)
        download(raw)
        build_reference(raw,new,tb)
        new.replace(grid);tb.replace(table)
    return grid,table
def read_table(path):
    r=json.loads(path.read_text())
    if r['period']!=PERIOD or set(r['means'])!=set(REGIONS) or any(len(a)!=365 or not np.isfinite(a).all() for a in r['means'].values()):
        raise ValueError('Invalid cached regional climatology')
    return r['means']
def table():
    return read_table(ensure()[1])
def baseline(means,k,day):
    return float(np.mean([means[k][i] for i in indices(day)]))
def field(day):
    p,_=ensure()
    with xr.open_dataset(p,decode_times=False) as ds:
        a=ds.sst.isel(day=list(indices(day))).mean('day',skipna=False).load()
        a.attrs['units']='degC'
        return normalized(a)
def departure(a,day):
    a,b=xr.align(normalized(a),field(day),join='exact')
    z=a-b;z.attrs.update(units='degC',reference_period=PERIOD)
    return z
