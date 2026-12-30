"""Import the five published monthly RAPID transports plus three native streamfunctions."""
import argparse,hashlib,json,re,shutil,tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from common import DATA,MAPS,atomic,conn,status,store_rows,timestamp,today
from rapid_release import DOI,RECEIPT,INBOX
from rapid_transports_legacy import factor,monthly_coordinate

KEYS={'depth':'rapid_amoc_sv','sigma0':'rapid_amoc_sigma0_sv','sigma2':'rapid_amoc_sigma2_sv','mht':'rapid_mht_pw','fwt':'rapid_fwt_sv'}
NAMES={'depth':'amoc_depth_1m','sigma0':'amoc_sigma0_1m','sigma2':'amoc_sigma2_1m','mht':'heat_trans_1m','fwt':'frwa_trans_1m'}
STREAMS={'depth':'stream_depth_1m','sigma0':'stream_sigma0_1m','sigma2':'stream_sigma2_1m'}
UNITS={k:('PW' if k=='mht' else 'Sv') for k in KEYS}
LABELS={'depth':'Depth (m)','sigma0':'σ₀ (kg m⁻³)','sigma2':'σ₂ (kg m⁻³)'}
MEANS={'depth':17.10,'sigma0':17.54,'sigma2':17.66,'mht':1.22,'fwt':-1.38}
DOCUMENT='https://doi.org/10.5194/essd-2026-922'

def inspected(path):
    import xarray as xr
    with xr.open_dataset(path) as ds:
        for n,a in ds.variables.items():
            print(n,tuple(a.dims),a.shape,str(a.attrs.get('units','')),str(a.attrs.get('long_name','')))
        for name in NAMES.values():
            if name in ds:
                a=ds[name]
                print(name,'mean',float(a.mean()),'SD',float(a.std()))

def dates_for(ds,name,release):
    a=ds[name].squeeze(drop=True)
    t=monthly_coordinate(ds,a)
    if t is None:raise ValueError(f'{name}: cannot identify unique monthly time')
    dates=t[1].to_period('M').to_timestamp()
    if not dates.equals(pd.period_range(dates[0],dates[-1],freq='M').to_timestamp()):
        raise ValueError(f'{name}: missing calendar months')
    if release=='v2024-2' and (len(dates)!=248 or str(dates[0].date())!='2004-04-01' or str(dates[-1].date())!='2024-11-01'):
        raise ValueError(f'{name}: expected 248 months for v2024-2')
    return a,t[0],dates

def scale(a,kind,release,override=None):
    u=override or a.attrs.get('units') or a.attrs.get('Units','')
    # Only the exact documented v2024-2 variable names have a metadata-free fallback.
    if not u and release=='v2024-2' and a.name in {*NAMES.values(),*STREAMS.values()}:
        u='PW' if kind=='mht' else 'Sv'
    if not u:raise ValueError(f'{a.name}: missing units; confirm release documentation before importing')
    return factor(u,kind)

def stream(ds,kind,time_name,dates,release,scalar):
    a=ds[STREAMS[kind]].squeeze(drop=True)
    td=ds[time_name].dims[0]
    if a.ndim!=2 or td not in a.dims:raise ValueError(f'{a.name}: expected monthly time × vertical grid')
    vd=next(d for d in a.dims if d!=td)
    # Use the attached native coordinate, never auxiliary pressure.
    coord=kind
    if coord not in a.coords or a.coords[coord].dims!=(vd,):
        raise ValueError(f'{a.name}: native {coord} coordinate missing')
    v=np.asarray(a.coords[coord].values,dtype=float)
    if len(v)<=5 or not np.isfinite(v).all() or not (
        np.all(np.diff(v)>0) or np.all(np.diff(v)<0)
    ):
        raise ValueError(f'{a.name}: invalid native {coord} coordinate')
    if kind=='depth':
        if np.max(v)<=0:v=-v
        if np.min(v)<0 or np.max(v)>8000 or np.max(v)<2000:raise ValueError('Unexpected depth axis')
        select=(v>=200)&(v<=2000)
    else:
        if np.min(v)>1000:v=v-1000
        if np.min(v)<0 or np.max(v)>60:raise ValueError('Unexpected sigma coordinate')
        select=v>(27 if kind=='sigma0' else 36)
    z=np.asarray(a.transpose(vd,td).values,dtype=float)*scale(a,kind,release)
    if z.shape!=(len(v),len(dates)) or np.isinf(z).any() or not np.isfinite(z).any() or np.nanmax(np.abs(z))>100:
        raise ValueError(f'{a.name}: invalid streamfunction values')
    if not select.any():raise ValueError('AMOC maximum domain not covered')
    within=z[select,:]
    valid=np.isfinite(within).any(axis=0)
    if not valid.all():raise ValueError(f'{a.name}: missing overturning cell for one or more months')
    maxima=np.nanmax(within,axis=0)
    if np.nanmax(np.abs(maxima-scalar))>1.0:
        raise ValueError(f'{a.name}: restricted streamfunction maximum differs from published AMOC by >1 Sv; verify axis/units')
    order=np.argsort(v)
    print(f'{a.name}: {z.shape}, {coord} {v.min():g}–{v.max():g}, max mismatch {np.max(np.abs(maxima-scalar)):.3f} Sv',flush=True)
    return v[order],z[order,:]

def load(path,release,doi,overrides=None):
    import xarray as xr
    overrides=overrides or {};rows=[];profiles={};scalars={};canonical=None
    with xr.open_dataset(path) as ds:
        for kind,key in KEYS.items():
            name=overrides.get(kind) or NAMES[kind]
            a,tn,dates=dates_for(ds,name,release)
            if canonical is None:canonical=dates
            elif not dates.equals(canonical):raise ValueError('Transport calendars differ')
            vals=np.asarray(a.values,dtype=float)*scale(a,kind,release,overrides.get(kind+'_units'))
            lim=10 if kind=='mht' else 20 if kind=='fwt' else 100
            if not np.isfinite(vals).all() or np.max(np.abs(vals))>lim:raise ValueError(f'{name}: missing or implausible values')
            if release=='v2024-2' and abs(vals.mean()-MEANS[kind])>(.06 if kind in ('mht','fwt') else .3):
                raise ValueError(f'{name}: mean {vals.mean():g} disagrees with published v2024-2 statistics; verify source and units')
            src=f'RAPID-MOCHA-WBTS {release}; DOI {doi}; /{name}; monthly; northward positive'
            print(f'{key}: {len(vals)} months, {dates[0].date()} to {dates[-1].date()}, mean {vals.mean():.3f} {UNITS[kind]}, SD {vals.std():.3f}',flush=True)
            # Match legacy timestamps month-by-month instead of destroying existing published series.
            with conn() as c:
                old=[d for d, in c.execute('SELECT observed_at FROM observation WHERE series=?',(key,))]
            old_by_month={d[:7]:d for d in old}
            if len(old_by_month)!=len(old):raise ValueError(f'{key}: prior archive is not monthly')
            if set(old_by_month)-set(dates.strftime('%Y-%m')):raise ValueError(f'{key}: prior months missing; refusing regression')
            rows.extend((key,old_by_month.get(str(d.date())[:7],d.to_pydatetime()),float(x),'released',src) for d,x in zip(dates,vals))
            scalars[kind]=vals
            if kind in STREAMS:profiles[kind]=stream(ds,kind,tn,dates,release,vals)
    return rows,canonical,profiles

def draw(kind,axis,field,dates,release,doi,dest):
    from figure_style import setup,FG,MUTED,BG,GRID,GOLD,STYLE,static_title,static_footer
    from matplotlib.colors import LinearSegmentedColormap,TwoSlopeNorm
    import matplotlib.dates as mdates
    plt=setup()
    f,(ax,profile)=plt.subplots(1,2,figsize=(13.2,6.5),sharey=True,gridspec_kw={'width_ratios':[4.8,1]})
    f.subplots_adjust(left=.095,right=.95,top=.85,bottom=.255,wspace=.12)
    names={'depth':'Depth','sigma0':'Potential density · σ₀ (0 dbar)','sigma2':'Potential density · σ₂ (2000 dbar)'}
    static_title(f,'Atlantic overturning at 26.5°N · '+names[kind],x=.095,right=.95,points=20)
    cmap=LinearSegmentedColormap.from_list('rapid',['#9f483e','#daaaa0','#eff1ed','#75c3bd','#182b59'])
    cmap.set_bad('#343940')
    norm=TwoSlopeNorm(vmin=-5,vcenter=0,vmax=30)
    te=pd.period_range(dates[0],dates[-1]+pd.offsets.MonthBegin(1),freq='M').to_timestamp()
    # True cell edges: monthly gaps are never interpolated (calendar validated above).
    ye=np.r_[axis[0]-(axis[1]-axis[0])/2,(axis[:-1]+axis[1:])/2,axis[-1]+(axis[-1]-axis[-2])/2]
    if kind=='depth':ye[0]=max(0,ye[0])
    im=ax.pcolormesh(te,ye,np.ma.masked_invalid(field),cmap=cmap,norm=norm,shading='flat')
    ax.set_facecolor('#343940')
    # Zero and 10 Sv isolines add interpretation without overplotting every contour.
    lo,hi=np.nanmin(field),np.nanmax(field)
    levels=[v for v in [0,10,20] if lo<v<hi]
    if levels:ax.contour(dates,axis,field,levels=levels,colors='#27333c',linewidths=.55,alpha=.8)
    ax.set_ylabel(LABELS[kind]);ax.set_ylim(ye[-1],ye[0]);ax.set_xlim(te[0],te[-1])
    loc=mdates.YearLocator(4);ax.xaxis.set_major_locator(loc);ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y'))
    # Count finite observations per coordinate; empty levels stay masked.
    n=np.isfinite(field).sum(axis=1);avg=np.divide(np.nansum(field,axis=1),n,out=np.full(len(axis),np.nan),where=n>0)
    profile.plot(avg,axis,color=GOLD,lw=2);profile.axvline(0,color=MUTED,lw=.7);profile.grid(axis='x')
    profile.set_title('Record mean',fontsize=12);profile.set_xlabel('Sv');profile.tick_params(axis='y',labelleft=False)
    cax=f.add_axes([.095,.16,.61,.025]);cb=f.colorbar(im,cax=cax,orientation='horizontal',extend='both',ticks=[-5,0,5,10,15,20,25,30]);cb.set_label('Overturning streamfunction (Sv)')
    static_footer(f,'RAPID-MOCHA-WBTS · '+release,f'{dates[0]:%b %Y}–{dates[-1]:%b %Y}',extra='DOI: '+doi,xleft=.095,xright=.95,y=.055,max_height=.095)
    f.savefig(dest,dpi=150,facecolor=BG);plt.close(f)
    return hashlib.sha256(dest.read_bytes()).hexdigest()

def import_file(path,release='v2024-2',doi=DOI,dry_run=False,overrides=None):
    path=Path(path).expanduser().resolve()
    if not re.fullmatch(r'v\d{4}[A-Za-z0-9.\-]*',release) or not re.fullmatch(r'10\.5285/[a-zA-Z0-9-]+',doi):raise ValueError('Valid RAPID release and DOI required')
    rows,dates,profiles=load(path,release,doi,overrides)
    if dry_run:return
    from figure_style import STYLE,LAYOUT
    DATA.mkdir(parents=True,exist_ok=True);MAPS.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA) as tmp:
        stage=Path(tmp);hashes={}
        for kind,(axis,values) in profiles.items():
            p=stage/f'rapid-stream-{kind}.png'
            hashes[kind]=draw(kind,axis,values,dates,release,doi,p)
        store_rows(rows,replace=True)
        for kind,h in hashes.items():
            p=MAPS/f'rapid-stream-{kind}.png'
            atomic(p,(stage/p.name).read_bytes())
            atomic(p.with_suffix('.png.json'),json.dumps({'style':STYLE,'layout':LAYOUT,'sha256':h,'date':str(dates[-1].date()),'release':release,'doi':doi}).encode())
    for k,key in KEYS.items():
        feed='monthly' if k=='depth' else k
        status('rapid_'+feed,True,f'{release}; DOI {doi}; through {dates[-1].date()}')
    INBOX.mkdir(parents=True,exist_ok=True)
    inbox=INBOX/f'RAPID_transports_{release}.nc'
    if path!=inbox:
        with tempfile.NamedTemporaryFile(dir=INBOX,delete=False) as f:
            tmp=Path(f.name)
            try:
                with path.open('rb') as src:shutil.copyfileobj(src,f)
                f.flush();tmp.replace(inbox)
            finally:tmp.unlink(missing_ok=True)
    atomic(RECEIPT,json.dumps({'release':release,'doi':doi,'counts':dict.fromkeys(KEYS.values(),len(dates)),'maps':hashes,'latest':str(dates[-1].date())}).encode())
    print(f'Imported {release}: 5 series, 3 streamfunctions; source retained in private RAPID inbox',flush=True)

def refresh_layout():
    """Regenerate a complete imported release from its official cached file only."""
    from figure_style import STYLE,LAYOUT
    from rapid_release import receipt,ready
    r=receipt();release=r.get('release');doi=r.get('doi')
    if not release or not doi or not ready(release):return False
    def current(kind):
        try:return json.loads((MAPS/f'rapid-stream-{kind}.png.json').read_text()).get('layout')==LAYOUT
        except (OSError,ValueError):return False
    if all(current(k) for k in STREAMS):return False
    if not re.fullmatch(r'v\d{4}[A-Za-z0-9.\-]*',release) or not re.fullmatch(r'10\.5285/[a-zA-Z0-9-]+',doi):raise ValueError('Invalid cached release metadata')
    path=INBOX/f'RAPID_transports_{release}.nc'
    if not path.is_file():return False
    _,dates,profiles=load(path,release,doi)
    with tempfile.TemporaryDirectory(dir=DATA) as tmp:
        stage=Path(tmp);hashes={}
        for kind,(axis,values) in profiles.items():
            p=stage/f'rapid-stream-{kind}.png'
            hashes[kind]=draw(kind,axis,values,dates,release,doi,p)
        # Only replace the existing maps after all renders succeed.
        for kind,h in hashes.items():
            p=MAPS/f'rapid-stream-{kind}.png'
            atomic(p,(stage/p.name).read_bytes())
            atomic(p.with_suffix('.png.json'),json.dumps({'style':STYLE,'layout':LAYOUT,'sha256':h,'date':str(dates[-1].date()),'release':release,'doi':doi}).encode())
        atomic(RECEIPT,json.dumps(dict(r,maps=hashes)).encode())
    print('Refreshed RAPID figure layout from cached release',release,flush=True)
    return True

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('file',type=Path);p.add_argument('--inspect',action='store_true');p.add_argument('--dry-run',action='store_true')
    p.add_argument('--release',default='v2024-2');p.add_argument('--doi')
    for k in KEYS:p.add_argument('--'+k);p.add_argument('--'+k+'-units')
    a=p.parse_args()
    if a.inspect:inspected(a.file);return
    doi=a.doi or (DOI if a.release=='v2024-2' else None)
    if not doi:p.error('--doi required for a new release')
    import_file(a.file,a.release,doi,a.dry_run,vars(a))
if __name__=='__main__':main()
