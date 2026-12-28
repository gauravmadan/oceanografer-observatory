"""Download source grids and render true geographic projections. No synthetic data."""
import argparse, datetime as dt, json, pathlib, tempfile, zipfile, urllib.error, hashlib, shutil
import numpy as np
from common import *
from figure_style import STYLE,BG,FG,MUTED,LAND,COAST,MISSING,OCEAN,GOLD,setup,thermal,ice_cmap,standard_map,polar_extent
OISST='https://www.ncei.noaa.gov/data/sea-surface-temperature-optimum-interpolation/v2.1/access/avhrr'
NSIDC='https://noaadata.apps.nsidc.org/NOAA/G10016_V4'
PROJECTIONS=('robinson','atlantic','pacific','arctic','antarctic')
LABELS={'robinson':'Robinson','atlantic':'Orthographic · Atlantic','pacific':'Orthographic · Pacific','arctic':'North polar stereographic','antarctic':'South polar stereographic'}
ICE_PROJECTIONS=('arctic','antarctic')
def oisst_url(day, preliminary):
    return f'{OISST}/{day:%Y%m}/oisst-avhrr-v02r01.{day:%Y%m%d}{"_preliminary" if preliminary else ""}.nc'
def ice_url(day, hemi):
    return f'{NSIDC}/{hemi}/daily/{day:%Y}/sic_ps{hemi[0]}25_{day:%Y%m%d}_am2_icdr_v04r00.nc'
def find_latest(downloads,start,lookback=12):
    for i in range(lookback):
        day=start-dt.timedelta(days=i)
        try:
            paths=downloads(day)
            return day,paths
        except urllib.error.HTTPError as e:
            if e.code not in (404,410): raise
    raise ValueError('No published file found in search window')
def cache_download(url,path,validate=None):
    from http_fresh import check,commit
    body,meta=check(url,path,50_000_000)
    if body is None:
        if validate:validate(path)
        return path
    # Validate content before recording the HTTP validators.
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as d:
        tmp=pathlib.Path(d)/'grid.nc';tmp.write_bytes(body)
        if validate:validate(tmp)
    commit(path,body,meta)
    return path

def fingerprint(*paths):
    h=hashlib.sha256()
    for p in paths:
        with pathlib.Path(p).open('rb') as f:
            while block:=f.read(1024*1024):h.update(block)
    return h.hexdigest()

def map_current(kind,day,digest):
    try:
        meta=json.loads((MAPS/f'{kind}.json').read_text())
        names=ICE_PROJECTIONS if kind=='ice' else PROJECTIONS
        return meta['date']==str(day) and meta['style']==STYLE and meta.get('input_sha256')==digest and all(
            fingerprint(MAPS/f'{kind}-{name}.png')==meta['sha256'][f'{kind}-{name}.png'] for name in names)
    except (OSError,KeyError,ValueError):return False

def remember_input(kind,digest):
    p=MAPS/f'{kind}.json';meta=json.loads(p.read_text());meta['input_sha256']=digest;atomic(p,json.dumps(meta).encode())

def no_regression(kind,day):
    try:old=dt.date.fromisoformat(json.loads((MAPS/f'{kind}.json').read_text())['date'])
    except (OSError,KeyError,ValueError):return
    if day<old:raise ValueError(f'{kind}: source date {day} older than existing map {old}; retaining archive')

def date_from_time(values):
    if np.size(values)!=1: raise ValueError('Expected a single timestamp')
    return dt.date.fromisoformat(str(np.asarray(values).ravel()[0])[:10])
def normal_grid(da):
    import xarray as xr
    ren={k:v for k,v in [('latitude','lat'),('longitude','lon')] if k in da.dims}
    da=da.rename(ren).squeeze(drop=True)
    if set(da.dims)!={'lat','lon'}: raise ValueError(f'Expected lat/lon grid, got {da.dims}')
    da=da.assign_coords(lon=((da.lon+180)%360)-180).sortby('lon').sortby('lat')
    if np.unique(da.lon).size!=da.sizes['lon'] or np.unique(da.lat).size!=da.sizes['lat']:
        raise ValueError('Duplicate coordinates')
    return da.transpose('lat','lon')
def map_sst(path, day):
    import xarray as xr
    with xr.open_dataset(path) as ds:
        if date_from_time(ds.time.values)!=day: raise ValueError('OISST date mismatch')
        a=normal_grid(ds['anom']).load()
        u=str(a.attrs.get('units','')).lower().replace(' ','').replace('_','')
        if u not in ('degreecelsius','degreescelsius','degreec','degreesc','degc','celsius','c','°c'): raise ValueError('Unexpected OISST anomaly units: '+u)
    return a.where(abs(a)<30)
def map_ice(path,day,hemi):
    import xarray as xr
    with xr.open_dataset(path) as ds:
        if date_from_time(ds.time.values)!=day: raise ValueError('NSIDC date mismatch')
        a=ds['cdr_seaice_conc'].squeeze(drop=True).transpose('y','x').load()
        for key in ('x','y'):
            if str(a[key].attrs.get('units','')).lower() not in ('m','meter','meters','metre','metres'): raise ValueError('Unexpected ice grid units')
        if a.sizes['x'] not in (304,316): raise ValueError('Unexpected NSIDC grid')
    # CF scaling yields fractions; remove flagged coast/land/weather/missing values.
    a=a.where((a>=0)&(a<=1))*100
    if not np.isfinite(a).any(): raise ValueError('No valid sea ice cells')
    return a
def projection(name):
    import cartopy.crs as ccrs
    return {'robinson':lambda:ccrs.Robinson(central_longitude=0),
            'atlantic':lambda:ccrs.Orthographic(-35,25),
            'pacific':lambda:ccrs.Orthographic(170,10),
            'arctic':lambda:ccrs.NorthPolarStereo(central_longitude=-45,true_scale_latitude=70),
            'antarctic':lambda:ccrs.SouthPolarStereo(central_longitude=0,true_scale_latitude=-70)}[name]()
def setup_ax(fig,name,kind=None):
    ax=fig.add_axes([.07,.18,.86,.68],projection=projection(name),facecolor=OCEAN if kind=="ice" else MISSING)
    if name in ICE_PROJECTIONS:polar_extent(ax,'north' if name=='arctic' else 'south',45)
    else:ax.set_global()
    return ax
def atomic_figure(fig,path):
    import matplotlib.pyplot as plt
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix='.png',dir=path.parent,delete=False) as f: tmp=pathlib.Path(f.name)
    try:
        fig.savefig(tmp,dpi=150,facecolor=BG)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True); plt.close(fig)
def render(kind,fields,day,subtitle,source):
    plt=setup()
    from matplotlib.colors import LinearSegmentedColormap, Normalize, BoundaryNorm
    from matplotlib.cm import ScalarMappable
    import cartopy.crs as ccrs, cartopy.feature as cf
    from cartopy.util import add_cyclic_point
    if kind=='ice':
        title='Sea ice concentration'; units='%'; bounds=None
        cmap=ice_cmap()
        norm=Normalize(0,100)
    else:
        title='2 m air temperature anomaly' if kind=='air' else 'Sea surface temperature anomaly'
        units='°C'; lim=8 if kind=='air' else 4
        bounds=np.linspace(-lim,lim,33)
        cmap=thermal()
        norm=BoundaryNorm(bounds,cmap.N,extend='both')
    cmap.set_bad((0,0,0,0))
    MAPS.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=MAPS) as staging:
        stage=pathlib.Path(staging)
        _render_projections(kind,fields,day,subtitle,source,title,units,bounds,cmap,norm,stage)
        for png in stage.glob('*.png'): png.replace(MAPS/png.name)
    import hashlib
    checksums={f'{kind}-{name}.png':hashlib.sha256((MAPS/f'{kind}-{name}.png').read_bytes()).hexdigest() for name in (ICE_PROJECTIONS if kind=='ice' else PROJECTIONS)}
    meta={'sha256':checksums,'date':str(day),'title':title,'subtitle':subtitle,'source':source,'generated_utc':dt.datetime.now(UTC).isoformat(),'style':STYLE,'ice_blue_background':kind=='ice'}
    atomic(MAPS/f'{kind}.json',json.dumps(meta,indent=2).encode())

def _render_projections(kind,fields,day,subtitle,source,title,units,bounds,cmap,norm,stage):
    import matplotlib.pyplot as plt
    from matplotlib.cm import ScalarMappable
    import cartopy.crs as ccrs, cartopy.feature as cf
    from cartopy.util import add_cyclic_point
    names=ICE_PROJECTIONS if kind=='ice' else PROJECTIONS
    for name in names:
        polar=name in ICE_PROJECTIONS
        fig=plt.figure(figsize=(8,8.5) if polar else (11,7),facecolor=BG)
        ax=setup_ax(fig,name,kind)
        if kind=='ice':
            hemi='north' if name=='arctic' else 'south'
            a=next(a for h,a in fields if h==hemi)
            crs=ccrs.epsg(3411 if hemi=='north' else 3412)
            ax.pcolormesh(a.x.values,a.y.values,a.values,transform=crs,cmap=cmap,norm=norm,shading='auto',zorder=2)
            good=np.isfinite(a.values)
            if good.any() and np.nanmin(a.values)<15<np.nanmax(a.values):
                ax.contour(a.x.values,a.y.values,a.values,levels=[15],colors=[GOLD],linewidths=.8,transform=crs,zorder=4.5)
        else:
            a=fields.coarsen(lat=2,lon=2,boundary='trim').mean(skipna=False)
            vals,lons=add_cyclic_point(a.values,coord=a.lon.values)
            ax.contourf(lons,a.lat.values,vals,levels=bounds,transform=ccrs.PlateCarree(),cmap=cmap,norm=norm,extend='both',zorder=2)
        standard_map(ax,ocean=kind!='air',scale='110m')
        head=('Arctic' if name=='arctic' else 'Antarctic')+' sea ice concentration' if kind=='ice' else title
        fig.text(.055,.955,head,color=FG,fontsize=20,weight='bold',va='top')
        fig.text(.055,.908,f'{day}  |  {LABELS[name]}',color=MUTED,fontsize=12,va='top')
        cax=fig.add_axes([.19,.115,.62,.022])
        cb=fig.colorbar(ScalarMappable(norm=norm,cmap=cmap),cax=cax,orientation='horizontal',extend='both' if kind!='ice' else 'neither')
        if kind=='ice':cb.set_ticks([0,20,40,60,80,100])
        cb.ax.tick_params(colors=FG,labelsize=10,length=3);cb.outline.set_edgecolor('#8d9397')
        cb.set_label(units,color=FG,labelpad=2)
        fig.text(.055,.055,subtitle,color=MUTED,fontsize=9,va='top',wrap=True)
        if kind=='ice':fig.text(.055,.036,'Grey land  ·  blue = open water or unobserved ocean  ·  gold = 15% contour',color=MUTED,fontsize=8,va='top')
        fig.text(.055,.014,source,color=MUTED,fontsize=8,va='bottom')
        atomic_figure(fig,stage/f'{kind}-{name}.png')
def current_sst():
    def dl(day):
        for prelim in (False,True):
            url=oisst_url(day,prelim)
            try:
                # Share the time-series collector's dated NetCDF; immutable final fields need no repeat GET.
                cache=DATA/'oisst-daily'/(str(day)+('-preliminary' if prelim else '-final')+'.nc')
                if cache.is_file() and (not prelim or dt.datetime.now().timestamp()-cache.stat().st_mtime<2*86400):
                    try:map_sst(cache,day);path=cache
                    except (OSError,ValueError):path=cache_download(url,cache,lambda p:map_sst(p,day))
                else:path=cache_download(url,cache,lambda p:map_sst(p,day))
                return path,prelim,url
            except urllib.error.HTTPError as e:
                if e.code not in (404,410): raise
        raise urllib.error.HTTPError(url,404,'No OISST',None,None)
    day,(path,prelim,url)=find_latest(dl,today()-dt.timedelta(days=1))
    no_regression('sst',day)
    digest=fingerprint(path)
    latest=DATA/'oisst-latest.nc'
    if not latest.is_file() or fingerprint(latest)!=digest:atomic(latest,path.read_bytes())
    if map_current('sst',day,digest):
        print('SST map input unchanged',flush=True);return day
    render('sst',map_sst(path,day),day,'Daily SST anomaly vs 1971–2000 · '+('preliminary' if prelim else 'final'),'NOAA/NCEI OISST v2.1 · 0.25° analysis; displayed at 0.5°')
    remember_input('sst',digest)
    return day
def current_ice():
    def dl(day):
        return [(h,cache_download(ice_url(day,h),DATA/f'ice-{h}-latest.nc',lambda p,h=h:map_ice(p,day,h))) for h in ('north','south')]
    day,paths=find_latest(dl,today()-dt.timedelta(days=1))
    no_regression('ice',day)
    digest=fingerprint(*(p for h,p in paths))
    if map_current('ice',day,digest):
        print('Sea ice map input unchanged',flush=True);return day
    render('ice',[(h,map_ice(p,day,h)) for h,p in paths],day,'AMSR2 · NRT preliminary · yellow = 15% ice concentration','NOAA/NSIDC G10016 v4 · 25 km polar grid · both hemispheres same date')
    remember_input('ice',digest)
    return day
def retrieve_cds(dataset,request,path):
    import cdsapi
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as t:
        target=pathlib.Path(t)/'download'
        cdsapi.Client().retrieve(dataset,request).download(str(target))
        if zipfile.is_zipfile(target):
            with zipfile.ZipFile(target) as z:
                names=[n for n in z.namelist() if n.endswith('.nc')]
                if not names:raise ValueError('No NetCDF in CDS archive')
                if len(names)==1:
                    with z.open(names[0]) as f:atomic(path,f.read())
                else:
                    # CDS can deliver one NetCDF per requested year. Open safely, merge
                    # along time coordinates, and validate all requested days downstream.
                    import xarray as xr
                    parts=[]
                    for i,name in enumerate(names):
                        extracted=pathlib.Path(t)/f'part-{i}.nc'
                        with z.open(name) as src,extracted.open('wb') as dst:
                            import shutil
                            shutil.copyfileobj(src,dst)
                        with xr.open_dataset(extracted) as ds:parts.append(ds.load())
                    combined=xr.combine_by_coords(parts,join='exact',combine_attrs='drop_conflicts')
                    merged=pathlib.Path(t)/'merged.nc'
                    combined.to_netcdf(merged);merged.replace(path)
        else: target.replace(path)
def t2m(ds):
    for name in ('t2m','2m_temperature'):
        if name in ds:
            a=ds[name]
            if str(a.attrs.get('units','')).lower() not in ('k','kelvin'): raise ValueError('Expected Kelvin in ERA5 grid')
            return a
    raise ValueError('2m temperature variable absent')
def time_dim(a):
    for t in ('valid_time','time'):
        if t in a.dims: return t
    raise ValueError('No time dimension')
def monthly_reference(month):
    import xarray as xr
    p=DATA/f'era5-t2m-clim-1991-2020-month-{month:02}.nc'
    if not p.exists():
        monthly=DATA/'era5-clim-source.nc'
        req={'product_type':['monthly_averaged_reanalysis'],'variable':['2m_temperature'],'year':[str(y) for y in range(1991,2021)],'month':[f'{month:02}'],'time':['00:00'],'data_format':'netcdf','download_format':'unarchived'}
        retrieve_cds('reanalysis-era5-single-levels-monthly-means',req,monthly)
        with xr.open_dataset(monthly) as ds:
            a=t2m(ds); t=time_dim(a)
            if set(a[t].dt.year.values)!=set(range(1991,2021)) or a.sizes[t]!=30 or set(a[t].dt.month.values)!={month}:
                raise ValueError('Reference climatology must contain 30 distinct matching months')
            clim=normal_grid(a.mean(t,skipna=False,keep_attrs=True)).load()
            clim.to_dataset(name='t2m').to_netcdf(p.with_suffix('.tmp.nc'))
        p.with_suffix('.tmp.nc').replace(p)
        monthly.unlink(missing_ok=True)
    with xr.open_dataset(p) as ds: return normal_grid(t2m(ds)).load()
def day_reference(path,day):
    import xarray as xr
    with xr.open_dataset(path) as ds:
        a=t2m(ds); t=time_dim(a)
        mask=(a[t].dt.month==day.month)&(a[t].dt.day==day.day)
        selected=a.where(mask,drop=True)
        if selected.sizes[t]!=1: raise ValueError('Daily climatology must have exactly one matching month/day')
        return normal_grid(selected).load()
def daily_request(day,years):
    return {'product_type':'reanalysis','variable':['2m_temperature'],
            'year':[str(y) for y in years],'month':[f'{day.month:02}'],
            'day':[f'{day.day:02}'],'daily_statistic':'daily_mean',
            'time_zone':'utc+00:00','frequency':'1_hourly'}

def validate_day_climatology(a,day):
    import calendar
    t=time_dim(a)
    expected={dt.date(y,day.month,day.day) for y in range(1991,2021)
              if day.day<=calendar.monthrange(y,day.month)[1]}
    actual=[dt.date.fromisoformat(str(x)[:10]) for x in a[t].values]
    if set(actual)!=expected or len(actual)!=len(expected):
        raise ValueError(f'Daily climatology requires exactly {len(expected)} distinct reference dates; got {len(actual)}')
    clim=normal_grid(a.mean(t,skipna=False,keep_attrs=True)).load()
    if not np.isfinite(clim.values).all():raise ValueError('Missing cells in ERA5 day climatology')
    clim.attrs.update(units='K',reference_period='1991-2020',calendar_day=day.strftime('%m-%d'),
                      sample_count=len(expected),method='arithmetic mean of UTC daily means')
    return clim

def cached_day_reference(day):
    # One calendar day per request keeps downloads and memory bounded; leap day
    # uses the eight actual leap days, not a fabricated interpolated value.
    import xarray as xr,calendar
    p=DATA/f'era5-t2m-clim-1991-2020-day-{day:%m-%d}.nc'
    years=[y for y in range(1991,2021) if day.day<=calendar.monthrange(y,day.month)[1]]
    if not p.exists():
        DATA.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=DATA) as t:
            src=pathlib.Path(t)/'ref.nc'
            print(f'ERA5: building {day:%m-%d} 1991–2020 daily reference ({len(years)} years)',flush=True)
            retrieve_cds('derived-era5-single-levels-daily-statistics',daily_request(day,years),src)
            with xr.open_dataset(src) as ds:clim=validate_day_climatology(t2m(ds),day)
            tmp=pathlib.Path(t)/'clim.nc'
            clim.astype('float32').to_dataset(name='t2m').to_netcdf(tmp,encoding={'t2m':{'zlib':True,'complevel':3}})
            tmp.replace(p)
    with xr.open_dataset(p) as ds:
        a=t2m(ds)
        if a.attrs.get('reference_period')!='1991-2020' or a.attrs.get('calendar_day')!=day.strftime('%m-%d') or int(a.attrs.get('sample_count',0))!=len(years):
            raise ValueError('Invalid cached daily reference: '+p.name)
        ref=normal_grid(a).load()
        if not np.isfinite(ref.values).all():raise ValueError('Missing cells in cached daily climatology')
        return ref

def unavailable_day(exc):
    # Do not hide authentication, licence, quota, network, or malformed-request errors.
    response=getattr(exc,'response',None)
    code=getattr(exc,'code',None) or getattr(response,'status_code',None)
    message=str(exc).lower()
    if code in (404,410):return True
    return (code in (None,400,422) and any(phrase in message for phrase in (
        'no data available','no data found','data not available','dates are not available',
        'date is not available','not yet available','no data for the requested','no data in the requested',
        'no data matches','no data is available','requested date is not available','requested time period is not available','request returned no data')))

def load_air_field(day):
    import xarray as xr
    target=DATA/f'era5-daily-{day:%Y%m%d}.nc'
    def read(p):
        with xr.open_dataset(p) as ds:
            a=t2m(ds)
            if date_from_time(a[time_dim(a)].values)!=day:raise ValueError('CDS daily field date mismatch')
            a=normal_grid(a).load()
            if not np.isfinite(a.values).all():raise ValueError('Missing cells in daily ERA5 grid')
        return a
    if target.exists():
        try:return read(target),target
        except (ValueError,OSError) as e:print(f'ERA5: cached field failed validation; refetching {day}: {e}',flush=True)
    print('ERA5: trying gridded daily field',day,flush=True)
    DATA.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA) as t:
        src=pathlib.Path(t)/'daily.nc'
        retrieve_cds('derived-era5-single-levels-daily-statistics',daily_request(day,[day.year]),src)
        a=read(src)
        src.replace(target)
    return a,target

def newest_air_field(day=None,lookback=5):
    if day is not None:
        a,p=load_air_field(day);return day,a,p
    start=today()-dt.timedelta(days=6)
    for i in range(lookback):
        candidate=start-dt.timedelta(days=i)
        try:
            a,p=load_air_field(candidate)
            return candidate,a,p
        except Exception as e:
            if not unavailable_day(e):raise
            print(f'ERA5: {candidate} not published; trying earlier date',flush=True)
    raise ValueError('No recent ERA5 daily field available')

def current_air(daily_climatology=None,day=None):
    import xarray as xr
    day,a,target=newest_air_field(day)
    # Never replace a newer valid map with a fallback date.
    try:existing=dt.date.fromisoformat(json.loads((MAPS/'air.json').read_text())['date'])
    except (OSError,ValueError,KeyError,TypeError):existing=None
    if existing and day<existing:raise ValueError(f'ERA5 fallback {day} older than existing map {existing}; preserving map')
    if daily_climatology:
        ref=day_reference(daily_climatology,day)
        subtitle='Daily mean minus supplied 1991–2020 calendar-day climatology'
    else:
        ref=cached_day_reference(day)
        subtitle='Daily mean minus 1991–2020 calendar-day mean (UTC)'
    a,ref=xr.align(a,ref,join='exact')
    digest=hashlib.sha256(np.ascontiguousarray(a.values).tobytes()+np.ascontiguousarray(ref.values).tobytes()+subtitle.encode()).hexdigest()
    if map_current('air',day,digest):
        print('ERA5 map input unchanged',flush=True);return day
    anomaly=a-ref
    if not np.isfinite(anomaly.values).all():raise ValueError('Missing cells in ERA5 anomaly')
    render('air',anomaly,day,subtitle,'C3S/ECMWF ERA5 daily statistics · ERA5T possible · 0.25°; displayed at 0.5°')
    remember_input('air',digest)
    for p in DATA.glob('era5-daily-*.nc'):
        if p!=target and (today()-dt.date.fromisoformat(p.stem[-8:-4]+'-'+p.stem[-4:-2]+'-'+p.stem[-2:])).days>21:p.unlink()
    return day
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--only',choices=['sst','ice','air','all'],default='all')
    p.add_argument('--era5',action='store_true',help='Enable authenticated CDS air maps')
    p.add_argument('--daily-climatology',type=pathlib.Path,help='Optional user-provided day climatology in K, on ERA5 native grid')
    p.add_argument('--air-date',type=dt.date.fromisoformat)
    p.add_argument('--no-status',action='store_true')
    p.add_argument('--sst-file',type=pathlib.Path,help='Render an original daily OISST NetCDF without downloading')
    p.add_argument('--ice-files',nargs=2,type=pathlib.Path,metavar=('NORTH','SOUTH'),help='Render same-date official north/south daily sea ice NetCDF files')
    a=p.parse_args(); failed=False
    if a.sst_file or a.ice_files:
        import xarray as xr
        if a.sst_file and a.ice_files:p.error('Select one local product per run')
        if a.sst_file:
            with xr.open_dataset(a.sst_file) as ds:day=date_from_time(ds.time.values)
            render('sst',map_sst(a.sst_file,day),day,'Daily SST anomaly vs 1971–2000; local source file','NOAA/NCEI OISST v2.1 · 0.25° analysis; displayed at 0.5°')
        else:
            with xr.open_dataset(a.ice_files[0]) as ds:day=date_from_time(ds.time.values)
            fields=[(h,map_ice(f,day,h)) for h,f in zip(('north','south'),a.ice_files)]
            render('ice',fields,day,'AMSR2 · original source files · gold = 15% concentration','NOAA/NSIDC G10016 v4 · 25 km polar grid')
        print('Rendered local source date',day);return 0
    feeds={'sst':current_sst,'ice':current_ice}
    if a.era5 or a.only=='air': feeds['air']=lambda:current_air(a.daily_climatology,a.air_date)
    if a.only!='all': feeds={a.only:feeds[a.only]}
    for key,fn in feeds.items():
        try:
            day=fn(); print(f'{key}: maps published for {day}',flush=True)
            if not a.no_status: status('maps_'+key,True,f'Map date {day}')
        except Exception as e:
            failed=True; print(f'{key}: FAILED: {e}',flush=True)
            if not a.no_status: status('maps_'+key,False,e)
    return int(failed)
if __name__=='__main__': raise SystemExit(main())
