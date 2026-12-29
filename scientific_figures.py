"""Publication figures computed solely from allowlisted observations."""
import hashlib, pathlib
import numpy as np
import pandas as pd
from figure_style import setup, BG, FG, MUTED, GRID, GOLD, BLUE, RED, TEAL, DECADES
plt=setup()
from figure_style import wordmark
from reference_period import STANDARD, LABEL, NATIVE
import matplotlib.dates as mdates
from matplotlib.ticker import MaxNLocator
SEASONAL={key:(1991,2020) for key in (
    'era5_pulse_global_t2m_c','era5_pulse_global_anomaly_c',
    'arctic_ice_extent_mkm2','antarctic_ice_extent_mkm2',
    'arctic_ice_anomaly_mkm2','antarctic_ice_anomaly_mkm2',
    'global60_sst_anomaly_c','global60_sst_c','spna_sst_anomaly_c','spna_sst_c')}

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
def wrap_pixels(fig,text,points,weight='normal',width=.845):
    """Wrap according to glyph extents, not character count."""
    from matplotlib.font_manager import FontProperties
    prop=FontProperties(family='DejaVu Sans',size=points,weight=weight)
    renderer=fig.canvas.get_renderer()
    target=fig.bbox.width*width
    lines=[];current=''
    for word in str(text).split():
        trial=(current+' '+word).strip()
        if current and renderer.get_text_width_height_descent(trial,prop,False)[0]>target:
            lines.append(current);current=word
        else:current=trial
    if current:lines.append(current)
    return '\n'.join(lines)
def canvas(title,subtitle,unit):
    import re
    f,ax=plt.subplots(figsize=(12,7))
    head=''.join(c.upper() if c.isascii() else c for c in title)
    head=re.sub(r'(?<=\d) (M|DBAR|KM)(?=\b)',lambda m:' '+m.group(1).lower(),head)
    title_y=.945
    title_pt=22 if len(title)<62 else 18
    lines=wrap_pixels(f,head,title_pt,'bold')
    details=wrap_pixels(f,subtitle,10.5) if subtitle else ''
    subtitle_y=title_y-(lines.count('\n')+1)*title_pt/72/7*1.25-.025
    plot_top=min(.79,subtitle_y-(details.count('\n')+1)*10.5/72/7*1.3-.025)
    f.subplots_adjust(left=.105,right=.96,bottom=.22,top=plot_top)
    f.text(.105,title_y,lines,fontsize=title_pt,fontweight='bold',ha='left',va='top',linespacing=1.05)
    if details:f.text(.105,subtitle_y,details,fontsize=10.5,color=MUTED,ha='left',va='top')
    ax.set_ylabel(unit,fontsize=12);ax.grid(axis='y',alpha=.6);ax.yaxis.set_major_locator(MaxNLocator(7))
    ax.tick_params(length=5,width=1.1);return f,ax
def note(f,source,detail,url=None):
    from urllib.parse import urlsplit
    domain=urlsplit(url).netloc if url else ''
    data=wrap_pixels(f,'DATA: '+source+('  |  SOURCE: '+domain if domain else ''),9.5,width=.84)
    f.text(.105,.11,data,fontsize=9.5,color=FG,va='top')
    y=.11-(data.count('\n')+1)*9.5/72/7*1.25-.012
    f.text(.105,y,wrap_pixels(f,detail,8.5,width=.68),fontsize=8.5,color=MUTED,va='top')
    wordmark(f,.96,.024)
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
            'observation_date':date,'kind':kind,'reference_period':meta.get('reference_period')}
def timeseries(meta,s,site):
    anomaly=meta['id'] in STANDARD and not meta['id'].endswith('climatology_c')
    f,ax=canvas(meta['title'],meta['definition'],meta['unit'])
    g=gaps(s,1.1 if meta["id"]=="co2_mlo_daily_ppm" else 2.1)
    if anomaly:
        ax.axhline(0,color=MUTED,lw=.8)
        ax.fill_between(g.index,g.values,0,where=g.values>=0,color=RED,alpha=.57)
        ax.fill_between(g.index,g.values,0,where=g.values<0,color=BLUE,alpha=.65)
        ax.plot(g.index,g.values,lw=.65,color=FG,alpha=.5)
    else:ax.plot(g.index,g.values,lw=1.3,color=TEAL,marker='o' if len(s)<20 else None)
    loc=mdates.AutoDateLocator(minticks=4,maxticks=8);ax.xaxis.set_major_locator(loc);ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    ax.margins(x=.015)
    start,end=s.index[0].date().isoformat(),s.index[-1].date().isoformat()
    reference='  |  Reference: '+LABEL if meta['id'] in STANDARD else ('  |  Native reference: '+NATIVE[meta['id']] if meta['id'] in NATIVE else '')
    note(f,meta['source'],f'{start} to {end}  |  {meta.get("quality","Published observations")}'+reference,meta.get('source_url'))
    return write(f,site,meta['id']+'-history',meta,meta['definition']+'. Native observations only; gaps are not interpolated.',end,'history')
def seasonal(meta,s,site):
    m=matrix(s);years=sorted(m.columns)
    if not years or len(s)<60:return None
    latest=years[-1];x=np.arange(365)
    f,ax=canvas(meta['title'],f'Individual daily curves by decade · latest available year {latest}',meta['unit'])
    first,last=SEASONAL[meta['id']]
    # Every earlier year is a separate native daily trajectory. Colours are
    # assigned by calendar decade, never by the values or number of years.
    historical=[y for y in years if y<latest]
    for decade in sorted({(int(y)//10)*10 for y in historical}):
        group=[y for y in historical if decade<=y<decade+10]
        if group==list(range(decade,decade+10)):
            label=f'{decade}s'
        elif len(group)==1:label=str(group[0])
        else:label=f'{group[0]}–{group[-1]} ({len(group)} yr)'
        color=DECADES.get(decade,plt.cm.viridis((decade%100)/100))
        for i,y in enumerate(group):
            recent=y==latest-1
            # Slightly emphasize the previous year without breaking the decade
            # colour convention. NaNs separate gaps; no averaging or infilling.
            line,=ax.plot(x,m[y],color=color,lw=1.25 if recent else .62,
                         alpha=.88 if recent else .52,label=label if i==0 else '_nolegend_',
                         marker='.' if m[y].notna().sum()<2 else None,zorder=4 if recent else 3)
            line.set_gid(f'year-{y}')
    if meta['id'] in STANDARD:
        ax.axhline(0,color=MUTED,lw=.9,ls='--',label='1991–2020 reference',zorder=2)
    else:
        ref=reference(m,range(first,last+1),27)
        if ref.notna().sum()>200:ax.plot(x,ref,color='#8cb9bd',lw=1.5,ls='--',label=f'{first}–{last} mean',zorder=3)
    current,=ax.plot(x,m[latest],color=RED,lw=2.8,label=str(latest),zorder=5)
    current.set_gid(f'year-{latest}')
    latest_values=m[latest].dropna()
    if not latest_values.empty:
        i=DAYS.get_loc(latest_values.index[-1]);ax.scatter([i],[latest_values.iloc[-1]],color=RED,s=25,zorder=6)
    ax.set_xlim(0,364)
    month=pd.date_range('2001-01-01','2001-12-01',freq='MS')
    ax.set_xticks(month.day_of_year-1,month.strftime('%b'))
    legend=ax.legend(loc='upper center',bbox_to_anchor=(.5,-.085),ncol=min(6,len(ax.get_legend_handles_labels()[0])),fontsize=9,handlelength=2.4,columnspacing=1.6)
    for handle in legend.get_lines():handle.set_alpha(1);handle.set_linewidth(2)
    f.subplots_adjust(bottom=.29)
    end=s.index[-1].date().isoformat()
    refnote=' | Reference: 1991–2020' if meta['id'] in STANDARD or len(ref.dropna())>200 else ''
    note(f,meta['source'],f'Latest observation: {end}{refnote} | Feb 29 omitted; no gap filling',meta.get('source_url'))
    meta=dict(meta,title=meta['title']+' · seasonal cycle')
    return write(f,site,meta['id']+'-seasonal',meta,'Each earlier year is an individual daily line, coloured by its calendar decade. Partial decades are labelled by the actual year span and count. The preceding year is slightly emphasised in its decade colour; coral: most recent available year. Missing dates are not filled. No historical averaging or range shading.',end,'seasonal')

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
    f,ax=canvas('RAPID AMOC across coordinate systems','Native monthly observations · no annual smoothing','Sv')
    last=[]
    for k,label,col in wanted:
        s=clean(by[k]['points']);g=gaps(s)
        ax.plot(g.index,g.values,color=col,lw=1.4,label=label)
        last.append(s.index[-1].date().isoformat())
    ax.legend(loc='upper right',ncol=3)
    note(f,'RAPID-MOCHA-WBTS','Coordinate-specific maxima; not independent observing arrays.')
    return write(f,site,'rapid-coordinate-comparison',{'title':'RAPID AMOC · depth and density coordinates','section':'circulation','source':'RAPID-MOCHA-WBTS'},'Native monthly curves; σ₀ and σ₂ use distinct main-cell thresholds.',min(last),'comparison')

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
