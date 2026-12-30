"""Ocean interior from Argo observations, not a gridded estimate."""
import argparse, datetime as dt
import numpy as np
import pandas as pd
from common import DATA, today, status
from ingest import observations
from plotting import setup,publish
from figure_style import standard_map,GOLD,BLUE,MISSING,static_title,static_footer
BOX=[-60,-10,45,65,0,2000]
def chars(a):
    return np.asarray(a).astype('U').astype(str)
def qc_good(values):
    a = np.asarray(values)
    numeric = pd.to_numeric(
        a.ravel(), errors='coerce'
    )
    return np.isin(
        numeric, [1, 2]
    ).reshape(a.shape)

def accepted(ds,var):
    """Use adjusted measurement for A/D mode, raw for R; no fallback across modes."""
    mode_name=var+'_DATA_MODE' if var+'_DATA_MODE' in ds else 'DATA_MODE'
    mode=np.char.strip(chars(ds[mode_name].values))
    raw=np.array(ds[var].values,dtype=float)
    qc=qc_good(ds[var+'_QC'].values)
    result=np.where((mode=='R')&qc,raw,np.nan)
    if var+'_ADJUSTED' in ds and var+'_ADJUSTED_QC' in ds:
        adj=np.asarray(ds[var+'_ADJUSTED'].values,dtype=float)
        aqc=qc_good(ds[var+'_ADJUSTED_QC'].values)
        result=np.where(np.isin(mode,['A','D'])&aqc,adj,result)
    return result
def at_depth(p,v,target,maxgap=150):
    """Exact pressure or interpolation within a bracket; never extrapolate."""
    mask=np.isfinite(p)&np.isfinite(v)
    if not mask.any(): return np.nan
    q=pd.DataFrame({'p':np.asarray(p)[mask],'v':np.asarray(v)[mask]}).groupby('p').v.median()
    x=q.index.to_numpy(); y=q.to_numpy()
    if target in x: return float(y[x==target][0])
    i=np.searchsorted(x,target)
    if i==0 or i==len(x) or x[i]-x[i-1]>maxgap: return np.nan
    return float(np.interp(target,x[i-1:i+1],y[i-1:i+1]))
def interp_grid(p,v,grid,maxgap=150):
    mask=np.isfinite(p)&np.isfinite(v)
    if not mask.any(): return np.full(len(grid),np.nan)
    q=pd.DataFrame({'p':np.asarray(p)[mask],'v':np.asarray(v)[mask]}).groupby('p').v.median()
    x=q.index.to_numpy(); y=q.to_numpy()
    right=np.searchsorted(x,grid); clipped=np.minimum(right,len(x)-1)
    exact=x[clipped]==grid
    left=np.maximum(right-1,0)
    valid=exact|((right>0)&(right<len(x))&((x[clipped]-x[left])<=maxgap))
    return np.where(valid,np.interp(grid,x,y),np.nan)
def mld_pressure(p,density):
    ref=at_depth(p,density,10,20)
    if not np.isfinite(ref): return np.nan
    t=pd.DataFrame({'p':p,'density':density}).dropna().groupby('p').density.median()
    below=t[t.index>10]; prevp,prevd=10,ref
    for q,d in below.items():
        if q-prevp>50: return np.nan
        if d>=ref+.03:
            return prevp+(q-prevp)*((ref+.03)-prevd)/(d-prevd)
        prevp,prevd=q,d
    return np.nan
def point_frame(ds):
    if 'N_POINTS' not in ds.dims: raise ValueError('Expected Argo point data')
    frame=pd.DataFrame({k:ds[k].values for k in ['PLATFORM_NUMBER','CYCLE_NUMBER','TIME','LATITUDE','LONGITUDE']})
    frame.columns=['float','cycle','time','lat','lon']
    frame['direction']=chars(ds['DIRECTION'].values) if 'DIRECTION' in ds else ''
    for k,var in [('p','PRES'),('t','TEMP'),('s','PSAL')]: frame[k]=accepted(ds,var)
    for k in ['POSITION_QC','TIME_QC']:
        if k in ds: frame=frame.loc[qc_good(ds[k].values)[frame.index]]
    return frame
def run(end,days):
    import argopy,gsw
    start=end-dt.timedelta(days=days-1)
    region = BOX + [
        str(start),
        str(end + dt.timedelta(days=1))
    ]

    cached = []
    cache = DATA / 'argo-gdac'
    try:
        print('Argo: trying ERDDAP', flush=True)
        ds = argopy.DataFetcher(src='erddap', mode='expert', api_timeout=45).region(region).to_xarray()
        if not ds.sizes.get('N_POINTS', 0):
            raise ValueError('No Argo point data returned')
        frame = point_frame(ds)
        source = 'Argo GDAC via ERDDAP'
    except Exception as exc:
        print(f'ERDDAP: {type(exc).__name__}: {exc}', flush=True)
        from argo_gdac import cached_window, decode_profile
        name, cached = cached_window(region, cache)
        frames = []
        for i,path in enumerate(cached,1):
            try:
                frames.append(point_frame(decode_profile(path)))
            except Exception as exc:
                # A software/metadata decoding exception does not establish file
                # corruption. Preserve the verified download for a future repair.
                # Fail the whole window rather than omit the problematic profile.
                raise RuntimeError(f'Decode failed for cached GDAC profile {path.name}; raw file retained') from exc
            if i%100==0 or i==len(cached):
                print(f'GDAC decoded {i}/{len(cached)} profile files',flush=True)
        if not frames:
            raise ValueError('No individual GDAC profile data')
        frame = pd.concat(frames, ignore_index=True)
        source = 'Argo GDAC direct via ' + name

    frame['time']=pd.to_datetime(frame.time,utc=True,errors='coerce')
    frame['lon']=frame.lon.where(frame.lon.between(-180,360))
    frame['lon']=((frame.lon+180)%360)-180
    print(f'Points before joint QC: {len(frame):,}', flush=True)
    frame=frame.dropna(subset=['time','lat','lon','p','t','s','float','cycle'])
    frame=frame[frame.lat.between(45,65)&frame.lon.between(-60,-10)&frame.p.between(0,2000)&frame.t.between(-3,40)&frame.s.between(0,42)]
    frame=frame[frame.time.dt.date.between(start,end)]
    print(f'Points remaining after QC: {len(frame):,}', flush=True)
    print(f'Profile groups: {frame.groupby(["float","cycle","direction","time"]).ngroups:,}', flush=True)
    profiles=[]; raw=[]
    for _,q in frame.groupby(['float','cycle','direction','time'],sort=False):
        q=q.sort_values('p')
        if len(q)<5: continue
        p=q.p.to_numpy(); t=q.t.to_numpy(); s=q.s.to_numpy(); lat=float(q.lat.median()); lon=float(q.lon.median())
        sa=gsw.SA_from_SP(s,p,lon,lat); ct=gsw.CT_from_t(sa,t,p); sig=gsw.sigma0(sa,ct)
        mp=mld_pressure(p,sig)
        row={'lat':lat,'lon':lon,'time':q.time.iloc[0],'mld':float(-gsw.z_from_p(mp,lat)) if np.isfinite(mp) else np.nan}
        for target in [100,500,1000]:
            row[f'ct{target}']=at_depth(p,ct,target)
            row[f'sp{target}']=at_depth(p,s,target)
        profiles.append(row); raw.append((p,ct,s,sig))
    if not profiles: raise ValueError('No usable jointly QC-filtered profiles')
    prof=pd.DataFrame(profiles); n=len(prof)
    desc=f'Argo • SPNA box 45–65°N, 60–10°W • {start} to {end} UTC • {n} profiles'
    plt=setup(); import cartopy.crs as ccrs; import cartopy.feature as cf
    f=plt.figure(figsize=(11,7)); ax=f.add_axes([.12,.22,.76,.63],projection=ccrs.PlateCarree())
    ax.set_extent([-65,-5,42,68]); ax.set_facecolor(MISSING)
    standard_map(ax,ocean=True,scale='50m',grid=False)
    ax.gridlines(draw_labels=True,linewidth=.4,alpha=.35,linestyle=':')
    ax.scatter(prof.lon,prof.lat,s=16,c=BLUE,alpha=.85,zorder=7,transform=ccrs.PlateCarree())
    static_title(f,'Argo profile locations')
    window=f'{start} to {end}'
    static_footer(f,'Argo GDAC',window,extra=f'{n} QC profiles')
    publish(f,'argo-locations.png',observation_date=end,caption=desc+' · Sample locations, not a gridded observing field.')
    f,axes=plt.subplots(1,3,figsize=(13,7),sharey=True)
    f.subplots_adjust(left=.105,right=.96,bottom=.20,top=.84,wspace=.13)
    for p,ct,s,sg in raw:
        for ax,z in zip(axes,[ct,s,sg]): ax.plot(z,p,alpha=.13,color=BLUE,linewidth=.55)
    grid=np.arange(10,2001,10)
    for k,(ax,label) in enumerate(zip(axes,['Conservative temperature (°C)','Practical salinity','Potential density anomaly σ₀ (kg m⁻³)'])):
        stack=np.array([interp_grid(r[0],r[k+1],grid) for r in raw])
        c=np.isfinite(stack).sum(axis=0); med=np.full(grid.shape,np.nan,dtype=float)
        enough=c>=3
        if enough.any(): med[enough]=np.nanmedian(stack[:,enough],axis=0)
        ax.plot(med,grid,color=GOLD,lw=2,label='Median (≥3 profiles)'); ax.set_xlabel(label); ax.grid(alpha=.16)
    axes[0].invert_yaxis(); axes[0].set_ylabel('Pressure (dbar)'); axes[0].legend(loc='best')
    static_title(f,'Argo vertical profiles')
    static_footer(f,'Argo GDAC',window,extra=f'{n} QC profiles')
    publish(f,'argo-profiles.png',observation_date=end,caption=desc+' · Individual profiles and profile median; at least three contributing profiles per level.')
    f,ax=plt.subplots(figsize=(9,7))
    f.subplots_adjust(left=.135,right=.945,bottom=.20,top=.84)
    for p,ct,s,sg in raw: ax.scatter(s,ct,c=p,cmap='viridis_r',vmin=0,vmax=2000,s=3,alpha=.35)
    import matplotlib.cm as cm
    sm=cm.ScalarMappable(norm=plt.Normalize(0,2000),cmap='viridis_r')
    f.colorbar(sm,ax=ax,label='Pressure (dbar)')
    ax.set(xlabel='Practical salinity',ylabel='Conservative temperature (°C)')
    ax.grid(alpha=.15);static_title(f,'Argo temperature–salinity')
    static_footer(f,'Argo GDAC',window,extra=f'{n} QC profiles')
    publish(f,'argo-ts.png',observation_date=end,caption=desc+' · Observed temperature and salinity, coloured by pressure.')
    rows=[('argo_spna_profile_count',end,n,'rolling window end: '+str(start),source)]
    for k in ['ct100','ct500','ct1000','sp100','sp500','sp1000','mld']:
        values=prof[k].dropna()
        if len(values)>=3:
            rows.append(('argo_spna_'+k,end,float(values.median()),f'profile median; n={len(values)}; {start}–{end}',source))
        rows.append(('argo_spna_'+k+'_n',end,len(values),'number of contributing profiles',source))
    rows.append(('argo_spna_latest_profile_age_days',end,(end-prof.time.max().date()).days,'age relative to window end',source))
    observations(rows)
    if cached:
        from argo_gdac import prune_profiles
        prune_profiles(cache, cached)
    return desc
def main():
    p=argparse.ArgumentParser(); p.add_argument('--end',type=dt.date.fromisoformat,default=today()); p.add_argument('--days',type=int,default=30); a=p.parse_args()
    if a.days!=30: p.error('Fixed 30-day window keeps time series comparable')
    try: message=run(a.end,a.days)
    except Exception as e: status('argo',False,str(e)); raise
    else: status('argo',True,message); print(message)
if __name__=='__main__': main()

