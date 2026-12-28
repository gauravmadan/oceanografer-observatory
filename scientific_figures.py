"""Publication figures computed solely from allowlisted observations."""
import hashlib, pathlib
import numpy as np
import pandas as pd
from figure_style import setup, BG, FG, MUTED, GRID, GOLD, BLUE, RED, TEAL, DECADES
plt=setup()
from annual_mean import annual_mean, annual_gaps, METHOD
import matplotlib.dates as mdates
from matplotlib.ticker import MaxNLocator
SEASONAL={'era5_pulse_global_t2m_c':(1991,2020),'arctic_ice_extent_mkm2':(1981,2010),'antarctic_ice_extent_mkm2':(1981,2010),'global60_sst_anomaly_c':(None,None),'global60_sst_c':(None,None)}
DAYS=pd.date_range('2001-01-01','2001-12-31').strftime('%m-%d')
def clean(points):
    if not points:return pd.Series(dtype=float)
    a=pd.DataFrame(points,columns=['date','value'])
    a['date']=pd.to_datetime(a.date,utc=True,errors='coerce').dt.tz_convert(None)
    a['value']=pd.to_numeric(a.value,errors='coerce')
    a=a.dropna();a=a[np.isfinite(a.value)].sort_values('date').drop_duplicates('date',keep='last')
    return a.set_index('date').value
def matrix(s):
    if s.empty:return pd.DataFrame(index=DAYS)
    a=s.to_frame('value');a['year']=a.index.year;a['day']=a.index.strftime('%m-%d')
    a=a[a.day!='02-29'];return a.pivot(index='day',columns='year',values='value').reindex(DAYS)
def reference(m, years, minimum):
    a=m.reindex(columns=list(years));return a.mean(axis=1).where(a.count(axis=1)>=minimum)
def canvas(title,subtitle,unit):
    f,ax=plt.subplots(figsize=(12,6.5))
    f.subplots_adjust(left=.105,right=.965,bottom=.18,top=.79)
    f.text(.105,.935,title,fontsize=24 if len(title)<51 else 19,fontweight='semibold',ha='left',va='top')
    f.text(.105,.855,subtitle,fontsize=12,color=MUTED,ha='left',va='top')
    ax.set_ylabel(unit,fontsize=12);ax.grid(axis='y');ax.yaxis.set_major_locator(MaxNLocator(7))
    ax.tick_params(length=4);return f,ax
def note(f,source,detail):
    f.text(.105,.075,source,fontsize=10,color=MUTED)
    f.text(.105,.039,detail,fontsize=9,color=MUTED)
def gaps(s,gap_factor=2.1):
    if len(s)<3:return s
    cadence=s.index.to_series().diff().dropna().median()
    breaks=s.index[1:][np.diff(s.index.values)>gap_factor*cadence.to_timedelta64()]
    if not len(breaks):return s
    return pd.concat([s,pd.Series(np.nan,index=breaks-pd.Timedelta(seconds=1))]).sort_index()
def write(f,site,key,meta,caption,date,kind):
    path=site/'maps';path.mkdir(exist_ok=True,parents=True)
    import tempfile
    with tempfile.NamedTemporaryFile(dir=path,suffix='.png',delete=False) as fd:tmp=pathlib.Path(fd.name)
    try:f.savefig(tmp,dpi=145)
    finally:plt.close(f)
    digest=hashlib.sha256(tmp.read_bytes()).hexdigest()[:12];dest=path/(key+'-'+digest+'.png');tmp.replace(dest)
    return {'file':'maps/'+dest.name,'title':meta['title'],'section':meta['section'],
            'source':meta['source'],'source_url':meta.get('source_url'),'caption':caption,'series_id':meta.get('id'),
            'observation_date':date,'kind':kind}
def timeseries(meta,s,site):
    anomaly='anomaly' in meta['id'] or meta['id'] in ('nino34_ersstv6_c','gistemp_monthly_c','gistemp_annual_c')
    f,ax=canvas(meta['title'],meta['definition'],meta['unit'])
    g=gaps(s,1.1 if meta["id"]=="co2_mlo_daily_ppm" else 2.1)
    if anomaly:
        ax.axhline(0,color=MUTED,lw=.8)
        ax.fill_between(g.index,g.values,0,where=g.values>=0,color=RED,alpha=.57)
        ax.fill_between(g.index,g.values,0,where=g.values<0,color=BLUE,alpha=.65)
        ax.plot(g.index,g.values,lw=.65,color=FG,alpha=.5)
    else:ax.plot(g.index,g.values,lw=1.3,color=TEAL,marker='o' if len(s)<20 else None)
    annual=annual_mean(s,meta['id'])
    if not annual.empty:
        plotted=annual_gaps(annual)
        ax.plot(plotted.index,plotted.values,color=GOLD,lw=2.2,zorder=5,marker='o',markersize=3.7,label='Annual mean (available data)')
        ax.legend(loc='upper left',fontsize=10)
    loc=mdates.AutoDateLocator(minticks=4,maxticks=8);ax.xaxis.set_major_locator(loc);ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    ax.margins(x=.015)
    start,end=s.index[0].date().isoformat(),s.index[-1].date().isoformat()
    note(f,meta['source'],f'{start} to {end}  |  {meta.get("quality","Published observations")}')
    return write(f,site,meta['id']+'-history',meta,meta['definition']+'. Gaps are not interpolated.'+(' '+METHOD if not annual.empty else ''),end,'history')
def seasonal(meta,s,site):
    m=matrix(s);years=sorted(m.columns)
    if not years or len(s)<60:return None
    latest=years[-1];x=np.arange(365)
    f,ax=canvas(meta['title'],f'Seasonal evolution · latest available year {latest}',meta['unit'])
    first,last=SEASONAL[meta['id']]
    if first:
        ref=reference(m,range(first,last+1),20 if meta['id'].endswith('_ice_extent_mkm2') else 24)
        if ref.notna().sum()>200:ax.plot(x,ref,color=FG,lw=1.6,ls='--',label=f'{first}–{last} mean',zorder=4)
    for decade in range((years[0]//10)*10,latest//10*10,10):
        curve=reference(m,range(decade,decade+10),8)
        if curve.notna().sum()>200:ax.plot(x,curve,color=DECADES.get(decade,'#a0a0a0'),lw=1.25,alpha=.90,label=f'{decade}s')
    if latest-1 in m:ax.plot(x,m[latest-1],color=RED,lw=1.25,label=str(latest-1))
    ax.plot(x,m[latest],color=GOLD,lw=3,label=str(latest),zorder=5)
    ax.set_xlim(0,364)
    month=pd.date_range('2001-01-01','2001-12-01',freq='MS')
    ax.set_xticks(month.dayofyear-1,month.strftime('%b'))
    ax.legend(loc='upper center',bbox_to_anchor=(.5,-.085),ncol=min(7,len(ax.lines)),fontsize=9,handlelength=2)
    f.subplots_adjust(bottom=.25)
    end=s.index[-1].date().isoformat()
    note(f,meta['source'],f'Latest observation: {end}  |  Feb 29 omitted; incomplete years retained')
    meta=dict(meta,title=meta['title']+' · seasonal cycle')
    return write(f,site,meta['id']+'-seasonal',meta,'Calendar-day means: completed decades require at least eight yearly values per day; reference requires 20 yearly samples for ice and 24 for air temperature. Missing dates are not filled.',end,'seasonal')
def research_plot(study,site):
    if not study['experiments']:return None
    f,ax=canvas(study['diagnostic'],'Equal-weight model means · 5th–95th percentile across models',study['unit'])
    colors={'historical':FG,'hist-ghg':RED,'hist-aer':BLUE,'hist-nat':TEAL,'ssp585':GOLD}
    last=0
    for i,(exp,rows) in enumerate(study['experiments'].items()):
        if not rows:continue
        ar=np.array([[int(r[0][:4]),*r[1:4]] for r in rows],float)
        col=colors.get(exp.lower(),list(DECADES.values())[i%len(DECADES)])
        # Insert missing years explicitly so neither line nor ribbon bridges gaps.
        a=pd.DataFrame(ar[:,1:],index=ar[:,0].astype(int)).reindex(range(int(ar[0,0]),int(ar[-1,0])+1))
        ax.fill_between(a.index,a[1].values,a[2].values,color=col,alpha=.13)
        ax.plot(a.index,a[0].values,color=col,label=exp,lw=1.6)
        last=max(last,int(ar[-1,0]))
    if not last:plt.close(f);return None
    ax.legend(loc='best',fontsize=10)
    note(f,'CMIP6 / DAMIP · explicitly approved study',str(study['reference'])[:125])
    meta={'title':study['diagnostic'],'section':'research','source':'CMIP6 / DAMIP'}
    key='study-'+hashlib.sha256(study['study'].encode()).hexdigest()[:12]
    return write(f,site,key,meta,study['definition']+'; '+study['reference']+'; '+study['calendar'],str(last),'research')
def rapid_comparison(series,site):
    from figure_style import PURPLE
    wanted=[('rapid_amoc_sv','Depth',BLUE),('rapid_amoc_sigma0_sv','σ₀',TEAL),('rapid_amoc_sigma2_sv','σ₂',PURPLE)]
    by={s['id']:s for s in series}
    if not all(k in by for k,_,_ in wanted):return None
    f,ax=canvas('RAPID AMOC across coordinate systems','Native monthly observations (faint) and available-data annual means (solid)','Sv')
    last=[]
    for k,label,col in wanted:
        s=clean(by[k]['points']);g=gaps(s)
        ax.plot(g.index,g.values,color=col,lw=.6,alpha=.24)
        annual=annual_mean(s,k);g=annual_gaps(annual)
        if not annual.empty:ax.plot(g.index,g.values,color=col,lw=2,marker='o',markersize=3.7,label=label)
        else:ax.plot([],[],color=col,lw=1,label=label+' (monthly)')
        last.append(s.index[-1].date().isoformat())
    ax.legend(loc='upper right',ncol=3)
    note(f,'RAPID-MOCHA-WBTS','Coordinate-specific maxima; not independent observing arrays.')
    return write(f,site,'rapid-coordinate-comparison',{'title':'RAPID AMOC · depth and density coordinates','section':'circulation','source':'RAPID-MOCHA-WBTS'},'Monthly curves and calendar-year means; σ₀ and σ₂ use distinct main-cell thresholds. '+METHOD,min(last),'comparison')

def create_figures(series,research,site):
    result=[]
    for meta in series:
        if meta['id']=='era5_pulse_global_climatology_c':continue
        s=clean(meta['points'])
        if s.empty:continue
        if meta['id'].startswith('gfs_') and len(s)<2:continue
        if meta['section']=='ocean':
            minimum=6 if ('monthly' in meta['id'] or 'monthend' in meta['id'] or meta['id'].startswith('ohc_')) else 14
            if len(s)<minimum:continue  # sparse records remain snapshot cards, never a misleading line
        if meta['id'] in SEASONAL:
            r=seasonal(meta,s,site)
            if r:result.append(r)
        result.append(timeseries(meta,s,site))
    comparison=rapid_comparison(series,site)
    if comparison:result.append(comparison)
    for study in research:
        r=research_plot(study,site)
        if r:result.append(r)
    return result
