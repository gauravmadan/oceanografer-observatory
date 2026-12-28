"""NOAA GFS initial-time analyses: four synoptic fields, no forecasts, small GRIB byte ranges."""
import argparse,datetime as dt, hashlib,json,re,tempfile,urllib.request,urllib.error
from pathlib import Path
import numpy as np
from common import DATA,MAPS,UTC,atomic,conn,status,store_rows,today
from figure_style import setup,BG,FG,MUTED,thermal,standard_map
from operational_catalog import GFS_URL
from spatial import normal_grid,setup_ax,PROJECTIONS,LABELS,atomic_figure,validate_day_climatology,daily_request,retrieve_cds,t2m
BASE='https://noaa-gfs-bdp-pds.s3.amazonaws.com'
CACHE=DATA/'gfs'
CYCLES=(0,6,12,18)
def field_range(index,day,hour):
    lines=[l.split(':') for l in index.decode().splitlines() if l.strip()]
    hits=[i for i,l in enumerate(lines) if len(l)>5 and l[2]==f'd={day:%Y%m%d}{hour:02}' and l[3:6]==['TMP','2 m above ground','anl']]
    if len(hits)!=1:raise ValueError('Expected one analysed TMP at 2 m in GFS index')
    i=hits[0]
    if i+1>=len(lines):raise ValueError('No next GRIB message offset')
    start,stop=int(lines[i][1]),int(lines[i+1][1])-1
    if not 0<=start<=stop or stop-start>20_000_000:raise ValueError('Invalid GRIB byte range')
    return start,stop
def url(day,hour):
    return f'{BASE}/gfs.{day:%Y%m%d}/{hour:02}/atmos/gfs.t{hour:02}z.pgrb2.0p25.f000'
def read_http(url,limit,headers=None):
    q=urllib.request.Request(url,headers={'User-Agent':'Oceanografer scientific observatory',**(headers or {})})
    with urllib.request.urlopen(q,timeout=60) as r:
        if headers and 'Range' in headers:
            if r.status!=206 or not r.headers.get('Content-Range','').startswith('bytes '+headers['Range'].removeprefix('bytes=')+'/'):
                raise ValueError('Server did not return exact GRIB byte range')
        b=r.read(limit+1)
    if not b or len(b)>limit:raise ValueError('Unexpected response size')
    return b
def validate_grid(a,day,hour):
    expected=np.datetime64(f'{day}T{hour:02}:00:00')
    if np.size(a.valid_time)!=1 or np.datetime64(a.valid_time.values)!=expected:raise ValueError('GFS time mismatch')
    if np.size(a.step)!=1 or a.step.values!=np.timedelta64(0,'h'):raise ValueError('Expected analysis/zero lead')
    if 'heightAboveGround' not in a.coords or float(a.heightAboveGround.values)!=2.:raise ValueError('Expected 2 m temperature')
    if str(a.attrs.get('units','')).lower() not in ('k','kelvin'):raise ValueError('Expected Kelvin')
    z=normal_grid(a).load()
    if z.shape!=(721,1440) or not np.allclose(z.lat,np.linspace(-90,90,721)) or not np.allclose(z.lon,np.arange(-180,180,.25)):
        raise ValueError('Unexpected GFS grid')
    if not np.isfinite(z).all() or float(z.min())<160 or float(z.max())>340:raise ValueError('Invalid GFS temperature')
    return z.reset_coords(drop=True)
def cycle(day,hour):
    import xarray as xr
    p=CACHE/f'{day}-{hour:02}.grib2'
    def read(path):
        with xr.open_dataset(path,engine='cfgrib',backend_kwargs={'indexpath':''}) as ds:
            return validate_grid(ds['t2m'],day,hour)
    if p.exists():
        try:return read(p)
        except Exception:pass
    u=url(day,hour)
    start,stop=field_range(read_http(u+'.idx',1_000_000),day,hour)
    body=read_http(u,stop-start+1,{'Range':f'bytes={start}-{stop}'})
    if not body.startswith(b'GRIB') or not body.endswith(b'7777') or len(body)!=stop-start+1:
        raise ValueError('Invalid complete GRIB message')
    CACHE.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as d:
        tmp=Path(d)/'field.grib2';tmp.write_bytes(body);a=read(tmp);tmp.replace(p)
    return a
def nc_write(a,path,name):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as td:
        tmp=Path(td)/'field.nc'
        a.astype('float32').to_dataset(name=name).to_netcdf(tmp,engine='netcdf4',encoding={name:{'zlib':True,'complevel':2}})
        tmp.replace(path)
def daily(day):
    import xarray as xr
    path=CACHE/f'gfs-daily-{day}.nc'
    if path.exists():
        try:
            with xr.open_dataset(path) as ds:
                a=ds.t2m.load()
                if a.attrs.get('date')==str(day) and a.attrs.get('cycles')=='00,06,12,18' and a.shape==(721,1440) and bool(np.isfinite(a).all()):return a
        except (OSError,ValueError,KeyError):pass
    fields=[cycle(day,h) for h in CYCLES]
    a=xr.concat(fields,dim='cycle',join='exact').mean('cycle',skipna=False)
    a.attrs.update(units='K',date=str(day),cycles='00,06,12,18',source='NOAA GFS analysis f000')
    nc_write(a,path,'t2m');return a
def reference(day):
    import xarray as xr,calendar
    path=CACHE/f'era5-six-hour-clim-{day:%m-%d}.nc'
    years=[y for y in range(1991,2021) if day.day<=calendar.monthrange(y,day.month)[1]]
    if not path.exists():
        CACHE.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as d:
            src=Path(d)/'ref.nc'
            req=daily_request(day,years);req['frequency']='6_hourly'
            retrieve_cds('derived-era5-single-levels-daily-statistics',req,src)
            with xr.open_dataset(src) as ds:a=validate_day_climatology(t2m(ds),day)
            a.attrs.update(sampling='00,06,12,18 UTC',reference_period='1991-2020')
            nc_write(a,path,'t2m')
    with xr.open_dataset(path) as ds:
        a=ds.t2m.load()
        if a.attrs.get('sampling')!='00,06,12,18 UTC' or a.attrs.get('calendar_day')!=day.strftime('%m-%d') or int(a.attrs.get('sample_count',0))!=len(years) or not np.isfinite(a).all():raise ValueError('Invalid six-hour ERA5 reference')
    return a
def globalmean(a):
    return float(a.weighted(np.cos(np.deg2rad(a.lat))).mean(('lat','lon'),skipna=False))
def rendered(kind,day,digest):
    for proj in PROJECTIONS:
        p=MAPS/f'{kind}-{proj}.png'
        try:
            meta=json.loads(p.with_suffix('.png.json').read_text())
            if meta['date']!=str(day) or meta.get('input_sha256')!=digest or meta['sha256']!=hashlib.sha256(p.read_bytes()).hexdigest():return False
        except (OSError,ValueError,KeyError):return False
    return True
def draw(a,kind,day):
    import cartopy.crs as ccrs
    from cartopy.util import add_cyclic_point
    from matplotlib.colors import BoundaryNorm
    from matplotlib.cm import ScalarMappable
    from figure_style import STYLE
    digest=hashlib.sha256(b'layout-2'+np.ascontiguousarray(a.values).tobytes()).hexdigest()
    if rendered(kind,day,digest):return
    departure=kind=='gfs-departure'
    title='2 m temperature departure · GFS / ERA5' if departure else '2 m temperature · GFS analysis'
    caption='Four initial-time analyses at 00, 06, 12 and 18 UTC. '+('Unadjusted cross-product departure from 1991–2020 six-hour ERA5 calendar-day climatology.' if departure else 'Arithmetic mean of four snapshots; not a 24-hour ERA5 mean.')
    plt=setup();lev=np.arange(-16,17,1) if departure else np.arange(-60,51,5);cmap=thermal();norm=BoundaryNorm(lev,cmap.N,extend='both')
    MAPS.mkdir(parents=True,exist_ok=True)
    for proj in PROJECTIONS:
        p=MAPS/f'{kind}-{proj}.png'
        try:
            old=json.loads(p.with_suffix('.png.json').read_text())
            if old.get('date','')>str(day):continue
        except (OSError,ValueError):pass
        f=plt.figure(figsize=(8,8.5) if proj in ('arctic','antarctic') else (11,7),facecolor=BG)
        ax=setup_ax(f,proj,'air')
        z=a.isel(lat=slice(None,None,2),lon=slice(None,None,2));v,x=add_cyclic_point(z.values,coord=z.lon)
        ax.contourf(x,z.lat,v,levels=lev,norm=norm,cmap=cmap,extend='both',transform=ccrs.PlateCarree())
        standard_map(ax,ocean=False)
        f.text(.055,.965,title,fontsize=20,weight='bold',va='top');f.text(.055,.905,f'{day} | {LABELS[proj]}',color=MUTED,fontsize=11,va='top')
        cb=f.colorbar(ScalarMappable(norm=norm,cmap=cmap),cax=f.add_axes([.19,.125,.62,.020]),orientation='horizontal',extend='both');cb.ax.tick_params(labelsize=9);f.text(.83,.133,'°C',fontsize=10,va='center')
        from textwrap import fill
        f.text(.055,.065,fill(caption,105 if proj not in ('arctic','antarctic') else 77),fontsize=8.2,color=MUTED,va='top');f.text(.055,.015,'NOAA NCEP GFS · C3S ERA5 reference where indicated',fontsize=8,color=MUTED)
        atomic_figure(f,p)
        atomic(p.with_suffix('.png.json'),json.dumps({'style':STYLE,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'date':str(day),'caption':caption,'input_sha256':digest}).encode())
def departure(day,z):
    try:
        import xarray as xr
        z,ref=xr.align(z,reference(day),join='exact')
        an=z-ref
        if not np.isfinite(an).all():raise ValueError('Incomplete GFS departure')
        draw(an,'gfs-departure',day)
        store_rows([('gfs_global_departure_c',day,globalmean(an),'cross-product departure',GFS_URL+'; ERA5 1991–2020, same 4 UTC times')])
        status('gfs-departure',True,str(day))
    except Exception as e:
        status('gfs-departure',False,str(e));raise

def departure_latest():
    with conn() as c:
        r=c.execute("SELECT max(observed_at) FROM observation WHERE series='gfs_global_t2m_c'").fetchone()
    if not r or not r[0]:
        status('gfs-departure',False,'No GFS daily analysis');raise ValueError('Run GFS first')
    day=dt.date.fromisoformat(r[0][:10])
    try:departure(day,daily(day))
    except Exception as e:status('gfs-departure',False,str(e));raise
    return 0

def main():
    p=argparse.ArgumentParser();p.add_argument('--days',type=int,default=3);p.add_argument('--no-departure',action='store_true');p.add_argument('--departure-only',action='store_true');a=p.parse_args()
    if a.departure_only:return departure_latest()
    if not 1<=a.days<=14:p.error('--days must be 1..14')
    last=None;errors=[]
    for i in range(a.days-1,-1,-1):
        day=today()-dt.timedelta(days=i+1)
        try:z=daily(day)
        except urllib.error.HTTPError as e:
            if e.code in (404,410):print('GFS not available',day,flush=True);continue
            errors.append(str(e));continue
        except Exception as e:errors.append(str(e));continue
        store_rows([('gfs_global_t2m_c',day,globalmean(z)-273.15,'analysis four UTC cycles',GFS_URL)])
        last=(day,z);print('GFS',day,flush=True)
    if not last:
        status('gfs',False,'; '.join(errors) or 'No complete GFS day');raise RuntimeError('No complete GFS day')
    day,z=last
    try:draw(z-273.15,'gfs-temp',day)
    except Exception as e:status('gfs',False,str(e));raise
    status('gfs',not errors,f'Four analysis cycles through {day}'+('; earlier requests failed' if errors else ''))
    if not a.no_departure:
        try:departure(day,z)
        except Exception as e:print('GFS departure unavailable:',e,flush=True);errors.append(str(e))
    # Only keep a short private cache; scalar archive is never pruned.
    for p in CACHE.glob('*.grib2'):
        if p.stat().st_mtime<dt.datetime.now().timestamp()-21*86400:p.unlink()
    for p in CACHE.glob('gfs-daily-*.nc'):
        if p.stat().st_mtime<dt.datetime.now().timestamp()-21*86400:p.unlink()
    return int(bool(errors))
if __name__=='__main__':raise SystemExit(main())
