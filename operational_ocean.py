"""Near-real-time Mercator regional diagnostics. Never calls future model times observations."""
import argparse,datetime as dt,hashlib,json,tempfile
from contextlib import ExitStack
from pathlib import Path
import numpy as np
import pandas as pd
from common import DATA,MAPS,atomic,conn,status,store_rows,today
from operational_catalog import DEPTHS,SECTION_LATITUDES,OCEAN_URL,TS
from figure_style import STYLE,LAYOUT,BG,FG,MUTED,MISSING,setup,standard_map,thermal,static_title,static_footer
TID='cmems_mod_glo_phy-thetao_anfc_0.083deg_P1D-m'
SID='cmems_mod_glo_phy-so_anfc_0.083deg_P1D-m'
GLORYS='cmems_mod_glo_phy_my_0.083deg_P1M-m'
BOX=(-60,-10,45,65)
CACHE=DATA/'operational-ocean'
MATURE_DAYS=22
def open_field(dataset,var,box,start,end,max_depth=None):
    import copernicusmarine as cm
    kw=dict(dataset_id=dataset,variables=[var],minimum_longitude=box[0],maximum_longitude=box[1],
            minimum_latitude=box[2],maximum_latitude=box[3],start_datetime=str(start)+'T00:00:00',
            end_datetime=str(end)+'T23:59:59')
    if max_depth is not None:kw.update(minimum_depth=0,maximum_depth=max_depth)
    return cm.open_dataset(**kw)
def dates(ds):
    if 'time' not in ds.coords:raise ValueError('Provider time coordinate absent')
    idx=pd.DatetimeIndex(pd.to_datetime(ds.time.values))
    if idx.hasnans or not idx.is_monotonic_increasing or len(set(idx.date))!=len(idx):raise ValueError('Invalid or duplicate source dates')
    return dict(zip(idx.date,range(len(idx))))
def normalized(a,var,section=False):
    ren={k:v for k,v in [('latitude','lat'),('longitude','lon')] if k in a.dims}
    a=a.rename(ren).assign_coords(lon=((a.rename(ren).lon+180)%360)-180).sortby('lon').sortby('lat')
    if set(a.dims)!={'lon','lat','depth'}:raise ValueError(f'{var}: expected depth × lat × lon')
    a=a.transpose('depth','lat','lon')
    if not all(np.isfinite(a[d]).all() and np.all(np.diff(a[d])>0) for d in ('depth','lat','lon')):raise ValueError('Unexpected or unordered native grid')
    d=a.depth.values
    if not 0<=d[0]<=1 or d[-1]<2000 or str(a.depth.attrs.get('units','m')).strip().lower() not in ('m','meter','metre','meters','metres'):raise ValueError(
        f'Unexpected depth coverage: '
        f'min={d[0]}, max={d[-1]}, '
        f'units={a.depth.attrs.get("units")!r}'
    )
    u=str(a.attrs.get('units','')).lower().replace(' ','').replace('_','')
    if var=='thetao':
        if u in ('k','kelvin'):a=a-273.15
        elif u not in ('degrees_celsius','degreecelsius','degreescelsius','degreec','degreesc','degc','celsius','c','°c'):raise ValueError(f'Unknown potential temperature unit: {u}')
    elif u not in ('1','psu','pss','1e-3','1e-03','0.001','dimensionless','practicalsalinityunit','1/1000','10-3'):
        raise ValueError(f'Unknown practical salinity unit: {u}')
    if var=='so' and 'absolute_salinity' in str(a.attrs.get('standard_name','')).lower():raise ValueError('Expected practical salinity, not absolute salinity')
    a=a.load()
    v=a.values; finite=np.isfinite(v)
    if not finite.any() or np.isinf(v).any():raise ValueError(f'Invalid {var} field')
    lo,hi=(-3,40) if var=='thetao' else (0,42)
    if np.nanmin(v)<lo or np.nanmax(v)>hi:raise ValueError(f'Out of range {var}')
    a.attrs['units']='degC' if var=='thetao' else '1'
    return a
def pair(t,s):
    import xarray as xr
    # Same native product family, no silently interpolated grids.
    t,s=xr.align(t,s,join='exact')
    if t.shape!=s.shape or not np.array_equal(np.isfinite(t),np.isfinite(s)):raise ValueError('Temperature/salinity masks or depths differ')
    return t,s
def region(a):
    return a.where((a.lon>=BOX[0])&(a.lon<=BOX[1])&(a.lat>=BOX[2])&(a.lat<=BOX[3]),drop=True)
def at_depth(a,z):
    if z==0:return a.isel(depth=0,drop=True)
    if z>float(a.depth[-1]):raise ValueError('Missing target depth')
    if z in a.depth.values:return a.sel(depth=z,drop=True)
    return a.interp(depth=float(z)).drop_vars('depth',errors='ignore')
def horizontal_area(a):
    import xarray as xr
    # Regular grid, spherical cell areas clipped at exact rectangular bounds.
    lat,lon=a.lat.values,a.lon.values
    if len(lat)<2 or len(lon)<2:raise ValueError('Regional area needs multiple grid cells')
    dy,dx=np.median(np.diff(lat)),np.median(np.diff(lon))
    if not np.allclose(np.diff(lat),dy,atol=1e-4) or not np.allclose(np.diff(lon),dx,atol=1e-4):raise ValueError('Expected regular grid')
    y0=np.maximum(lat-dy/2,BOX[2]);y1=np.minimum(lat+dy/2,BOX[3])
    x0=np.maximum(lon-dx/2,BOX[0]);x1=np.minimum(lon+dx/2,BOX[1])
    area=6371000.**2*(np.sin(np.deg2rad(y1))-np.sin(np.deg2rad(y0)))[:,None]*np.deg2rad(x1-x0)[None,:]
    if (area<=0).any():raise ValueError('Invalid cell areas')
    return xr.DataArray(area,dims=('lat','lon'),coords={'lat':lat,'lon':lon})
def layer_thickness(depth,zmax):
    # Depth-centre midpoint approximation; partial bottom thickness not supplied.
    z=np.asarray(depth,float)
    if len(z)<3 or z[0]>1 or z[-1]<zmax or not np.all(np.diff(z)>0):raise ValueError('Incomplete depth coverage')
    edges=np.r_[0,(z[:-1]+z[1:])/2,z[-1]+(z[-1]-z[-2])/2]
    w=np.maximum(0,np.minimum(edges[1:],zmax)-np.minimum(edges[:-1],zmax))
    if not np.isclose(w.sum(),zmax):raise ValueError('Layer integration does not span requested thickness')
    return w
def diagnose(t,s):
    import xarray as xr,gsw
    t,s=pair(region(t),region(s))
    area=horizontal_area(t)
    mask=np.isfinite(t.values)
    if np.any(mask[1:]&~mask[:-1]):raise ValueError('Interior holes in wet-cell mask')
    if not mask[0].any():raise ValueError('No regional wet cells')
    metrics={}
    for depth in DEPTHS:
        tp,sp=pair(at_depth(t,depth),at_depth(s,depth))
        zz=float(t.depth[0]) if depth==0 else depth
        lon,lat=np.meshgrid(t.lon.values,t.lat.values)
        p=gsw.p_from_z(-zz,lat)
        sa=gsw.SA_from_SP(sp.values,p,lon,lat)
        ct=gsw.CT_from_pt(sa,tp.values)
        sig0=tp.copy(data=gsw.sigma0(sa,ct));sig2=tp.copy(data=gsw.sigma2(sa,ct))
        for k,v in [('thetao',tp),('so',sp),('sigma0',sig0),('sigma2',sig2)]:
            if int(v.notnull().sum())<3:raise ValueError(f'Insufficient wet cells for {k} {depth} m')
            metrics[f'op_spna_{k}_{depth}m']=float(v.weighted(area).mean(('lat','lon'),skipna=True))
    for maxz in (700,1000,2000):
        w=xr.DataArray(layer_thickness(t.depth.values,maxz),dims='depth',coords={'depth':t.depth})
        volume=w*area
        if maxz in (700,2000):metrics[f'op_spna_ohc_0_{maxz}m_zj']=float((t*volume).sum(skipna=True))*1025*3990/1e21
        if maxz in (1000,2000):metrics[f'op_spna_fwc_0_{maxz}m_km3']=float(((35-s)/35*volume).sum(skipna=True))/1e9
    if not all(np.isfinite(v) for v in metrics.values()):raise ValueError('Nonfinite ocean diagnostic')
    return metrics,hashlib.sha256(mask.tobytes()+t.depth.values.tobytes()+t.lat.values.tobytes()+t.lon.values.tobytes()).hexdigest()
def validate_mask(digest):
    p=CACHE/'wet-mask.sha256'
    if p.exists() and p.read_text().strip()!=digest:raise ValueError('Operational bathymetric mask/grid changed; no mixed-volume archive')
    if not p.exists():atomic(p,digest.encode())
def write_nc(t,s,day):
    import xarray as xr
    CACHE.mkdir(parents=True,exist_ok=True)
    out=CACHE/f'ocean-{day}.nc'
    with tempfile.TemporaryDirectory(dir=CACHE) as td:
        p=Path(td)/'field.nc'
        xr.Dataset({'thetao':t.astype('float32'),'so':s.astype('float32')},attrs={'date':str(day),'source':TID+'; '+SID,'kind':'past-valid operational model'}).to_netcdf(p,engine='netcdf4',encoding={k:{'zlib':True,'complevel':2} for k in ('thetao','so')})
        p.replace(out)
    return out
def read_nc(path,day):
    import xarray as xr
    with xr.open_dataset(path) as ds:
        if ds.attrs.get('date')!=str(day):raise ValueError('Cache date mismatch')
        return pair(normalized(ds.thetao,'thetao'),normalized(ds.so,'so'))
def digest_fields(*arrays):
    h=hashlib.sha256()
    for a in arrays:h.update(np.ascontiguousarray(a.values).tobytes())
    return h.hexdigest()
def current_map(name,day,digest):
    p=MAPS/name
    try:
        info=json.loads(p.with_suffix('.png.json').read_text())
        return info.get('date')==str(day) and info.get('layout')==LAYOUT and info.get('input_sha256')==digest and info.get('sha256')==hashlib.sha256(p.read_bytes()).hexdigest()
    except (OSError,ValueError):return False
def previous_newer(name,day):
    try:return json.loads((MAPS/name).with_suffix('.png.json').read_text()).get('date','')>str(day)
    except (OSError,ValueError):return False
def figure_save(f,name,day,caption,digest):
    from spatial import atomic_figure
    p=MAPS/name;atomic_figure(f,p)
    atomic(p.with_suffix('.png.json'),json.dumps({'style':STYLE,'layout':LAYOUT,'date':str(day),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'caption':caption,'input_sha256':digest}).encode())
def depth_panels(a,field,day,departure=False):
    import cartopy.crs as ccrs
    from matplotlib.colors import BoundaryNorm
    from matplotlib.cm import ScalarMappable
    name=f'op-{field}-'+('departure' if departure else 'absolute')+'.png'
    digest=digest_fields(a)
    if previous_newer(name,day) or current_map(name,day,digest):return
    plt=setup()
    f=plt.figure(figsize=(13.4,9.4),facecolor=BG)
    param='Potential temperature' if field=='thetao' else 'Practical salinity'
    unit='°C' if field=='thetao' else '1'
    subtitle='Past valid-time operational model · not observations; recent data provisional.'
    if departure:subtitle+=' Unadjusted departure from GLORYS 1993–2020 calendar-month mean.'
    static_title(f,'Subpolar North Atlantic · '+param+(' departure' if departure else ''),points=22)
    for i,z in enumerate(DEPTHS):
        x=.055+(i%3)*.31;y=.52-(i//3)*.33
        ax=f.add_axes([x,y,.285,.27],projection=ccrs.PlateCarree(),facecolor=MISSING);ax.set_extent([-60,-10,45,65],crs=ccrs.PlateCarree())
        fielda=a.sel(level=z) if 'level' in a.dims else at_depth(a,z)
        if int(fielda.notnull().sum())<3:raise ValueError(f'Insufficient data for {z} m map')
        if departure:lev=np.linspace(-3,3,25) if field=='thetao' else np.linspace(-.8,.8,25);cmap=thermal()
        else:lev=np.arange(-2,26,1) if field=='thetao' and z<=100 else (np.arange(-2,16,1) if field=='thetao' else np.linspace(31,37,25));cmap='viridis'
        im=ax.contourf(fielda.lon,fielda.lat,fielda,levels=lev,cmap=cmap,extend='both',transform=ccrs.PlateCarree())
        standard_map(ax,ocean=True,scale='50m');ax.set_title('Surface (native)' if z==0 else f'{z} m',fontsize=12)
        cb=f.colorbar(im,cax=f.add_axes([x+.025,y-.035,.235,.017]),orientation='horizontal',extend='both');cb.ax.tick_params(labelsize=8);cb.set_label(unit,fontsize=9)
    static_footer(f,'Copernicus Marine operational model',day,reference='GLORYS 1993–2020' if departure else None)
    figure_save(f,name,day,subtitle+' Wet cells only; grey land.'+(' Source/model differences are included.' if departure else ''),digest)
def section(lat,day,regional=None):
    name=f'op-section-{str(lat).replace(".","p")}.png'
    # Float identifiers in catalogue use 50 and 60, not 50.0 / 60.0.
    if previous_newer(name,day):return
    try:
        p=MAPS/name;meta=json.loads(p.with_suffix('.png.json').read_text())
        if meta.get('date')==str(day) and meta.get('layout')==LAYOUT and meta.get('sha256')==hashlib.sha256(p.read_bytes()).hexdigest():return
    except (OSError,ValueError):pass
    if regional is not None and BOX[2]<=lat<=BOX[3]:
        t,s=regional
    else:
        box=(BOX[0],BOX[1],lat-.06,lat+.06)
        with open_field(TID,'thetao',box,day,day,2400) as td,open_field(SID,'so',box,day,day,2400) as sd:
            ti,si=dates(td),dates(sd)
            if day not in ti or day not in si:raise ValueError('Section date not available')
            t,s=pair(normalized(td.thetao.isel(time=ti[day],drop=True),'thetao'),normalized(sd.so.isel(time=si[day],drop=True),'so'))
    il=int(np.argmin(abs(t.lat.values-lat)));actual=float(t.lat[il])
    if abs(actual-lat)>.05:raise ValueError('Section latitude not covered')
    t=t.isel(lat=il);s=s.isel(lat=il);digest=digest_fields(t,s)
    plt=setup();f,axs=plt.subplots(2,1,figsize=(12,8),sharex=True)
    f.subplots_adjust(left=.105,right=.95,bottom=.19,top=.84,hspace=.37)
    for ax,z,title,lev,cmap,unit in [(axs[0],t,'Potential temperature',np.arange(-2,26,1),'turbo','°C'),(axs[1],s,'Practical salinity',np.linspace(31,37,25),'viridis','1')]:
        ax.set_facecolor(MISSING);im=ax.contourf(z.lon,z.depth,z,levels=lev,cmap=cmap,extend='both');ax.set_ylim(2000,0);ax.set_ylabel('Depth (m)');ax.set_title(title);f.colorbar(im,ax=ax,label=unit,pad=.02)
    axs[-1].set_xlabel('Longitude (°E)');static_title(f,f'Atlantic section at {actual:.3f}°N (60–10°W)')
    static_footer(f,'Copernicus Marine operational model',day)
    figure_save(f,name,day,f'Native latitude {actual:.3f}°N; 60–10°W; 0–2000 m. '+TS,digest)
def collected():
    with conn() as c:
        return {dt.date.fromisoformat(v[:10]):q for v,q in c.execute("SELECT observed_at,quality FROM observation WHERE series='op_spna_thetao_0m'")}
def latest_from_datasets(td,sd,limit):
    return sorted(k for k in dates(td).keys()&dates(sd).keys() if k<=limit)
def collect(days=7,refresh=False,sections=True):
    limit=today()-dt.timedelta(days=1)
    start=limit-dt.timedelta(days=max(days+5,7))
    old=collected();done=[];errors=[]
    # Once a provisional archived date is mature, revisit at most one per cycle.
    mature=sorted(d for d,q in old.items() if q=='operational provisional' and MATURE_DAYS<=(today()-d).days<=700)
    revisit=mature[0] if mature else None
    if revisit:start=min(start,revisit)
    with open_field(TID,'thetao',BOX,start,limit,2400) as td,open_field(SID,'so',BOX,start,limit,2400) as sd:
        ti,si=dates(td),dates(sd)
        avail=latest_from_datasets(td,sd,limit)
        if not avail:raise ValueError('No common completed past-day operational source dates')
        recent=avail[-days:];latest=recent[-1]
        jobs=sorted(set(recent+([revisit] if revisit in avail else [])))
        for day in jobs:
            path=CACHE/f'ocean-{day}.nc'
            wants=refresh or day not in old or day==revisit or (day==latest and not path.exists())
            if not wants:continue
            t,s=pair(normalized(td.thetao.isel(time=ti[day],drop=True),'thetao'),normalized(sd.so.isel(time=si[day],drop=True),'so'))
            t,s=region(t),region(s)
            metrics,digest=diagnose(t,s);validate_mask(digest)
            q='operational mature' if (today()-day).days>=MATURE_DAYS else 'operational provisional'
            store_rows([(key,day,v,q,TID+'; '+SID+'; '+TS) for key,v in metrics.items()])
            if day==latest:write_nc(t,s,day)
            done.append(day);print('Operational SPNA',day,len(metrics),'diagnostics',flush=True)
    t,s=read_nc(CACHE/f'ocean-{latest}.nc',latest)
    depth_panels(t,'thetao',latest);depth_panels(s,'so',latest)
    for lat in SECTION_LATITUDES if sections else ():
        try:section(lat,latest,(t,s))
        except Exception as e:errors.append(f'{lat:g}°N: {e}');print('Section failed',lat,e,flush=True)
    status('operational-ocean',True,f'Past valid model dates through {latest}; {len(done)} dates collected/revised')
    if sections:status('operational-sections',not errors,'; '.join(errors) or f'Sections through {latest}')
    for p in CACHE.glob('ocean-*.nc'):
        if p.name!=f'ocean-{latest}.nc' and p.stat().st_mtime<dt.datetime.now().timestamp()-7*86400:p.unlink()
    return bool(errors)
def monthly_reference(day,t,s):
    import xarray as xr
    p=CACHE/f'glorys-clim-1993-2020-{day.month:02}.nc'
    if p.exists():
        with xr.open_dataset(p) as ds:
            if ds.attrs.get('reference')!='1993-2020' or int(ds.attrs.get('month_number',0))!=day.month or not np.array_equal(ds.level,DEPTHS):raise ValueError('Invalid monthly reference cache')
            return ds.load()
    expected=set(range(1993,2021));res={}
    for var in ('thetao','so'):
        with open_field(GLORYS,var,BOX,dt.date(1993,day.month,1),dt.date(2020,day.month,28),2400) as ds:
            idx=pd.DatetimeIndex(ds.time.values);positions=np.flatnonzero((idx.month==day.month)&np.isin(idx.year,list(expected)))
            if set(idx[positions].year)!=expected or len(positions)!=28:raise ValueError('Expected all 28 GLORYS reference months')
            # Subset before downloading: only adjacent native levels needed for interpolation.
            z=ds.depth.values;indexes={0}
            for level in DEPTHS[1:]:
                j=int(np.searchsorted(z,level));indexes.update([j-1,j])
            small=ds[var].isel(time=positions,depth=sorted(indexes)).mean('time',skipna=False,keep_attrs=True)
            # Normalization requires valid origin/depth coverage; sparse subgrid still spans 2000 m.
            ref=region(normalized(small,var))
            res[var]=xr.concat([at_depth(ref,level) for level in DEPTHS],dim=xr.IndexVariable('level',list(DEPTHS)))
    out=xr.Dataset(res,attrs={'reference':'1993-2020','month_number':day.month,'source':GLORYS})
    with tempfile.TemporaryDirectory(dir=CACHE) as td:
        q=Path(td)/'ref.nc';out.astype('float32').to_netcdf(q,engine='netcdf4',encoding={x:{'zlib':True,'complevel':2} for x in res});q.replace(p)
    return out
def departures():
    import xarray as xr
    paths=sorted(CACHE.glob('ocean-????-??-??.nc'))
    if not paths:raise ValueError('Run operational-ocean first')
    path=paths[-1];day=dt.date.fromisoformat(path.stem[6:])
    t,s=read_nc(path,day);ref=monthly_reference(day,t,s)
    for kind,a in [('thetao',t),('so',s)]:
        z=xr.concat([at_depth(a,i) for i in DEPTHS],dim=xr.IndexVariable('level',list(DEPTHS)))
        # Interpolate spatially only if required; no extrapolation, keep wet mask.
        r=ref[kind]
        if not (np.array_equal(z.lat,r.lat) and np.array_equal(z.lon,r.lon)):
            r=r.interp(lat=z.lat,lon=z.lon)
        z,r=xr.align(z,r,join='exact');an=z-r
        for k in DEPTHS:
            if int(an.sel(level=k).notnull().sum())<.90*int(z.sel(level=k).notnull().sum()):raise ValueError('Insufficient matched GLORYS wet cells')
        depth_panels(an,kind,day,departure=True)
    status('operational-departure',True,f'{day}; GLORYS 1993–2020 month reference')
def main():
    p=argparse.ArgumentParser();p.add_argument('--days',type=int,default=7);p.add_argument('--refresh',action='store_true');p.add_argument('--no-sections',action='store_true');p.add_argument('--departures',action='store_true');a=p.parse_args()
    if not 1<=a.days<=30:p.error('--days 1..30')
    try:
        if a.departures:departures();return 0
        return int(collect(a.days,a.refresh,not a.no_sections))
    except Exception as e:status('operational-departure' if a.departures else 'operational-ocean',False,str(e));raise
if __name__=='__main__':raise SystemExit(main())
