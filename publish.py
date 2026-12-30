"""Build a compatible schema-1 public snapshot; only allowlisted data can leave private storage."""
import argparse,datetime as dt,hashlib,json,math,pathlib,fcntl
import numpy as np
from common import ROOT,MAPS as PRIVATE_MAPS,STATE,conn,atomic,now
from catalog import SERIES,MAPS
from figure_style import STYLE
from reference_period import STANDARD, NATIVE, PERIOD
from scientific_figures import create_figures, clean
from annual_mean import public_points, METHOD
from settings import config,PROVIDERS as VALID
from segments import series_segments, period_kind, map_segments, HEALTH
SITE=ROOT/'observatory'
PROVIDERS={'NOAA NCEP GFS':'noaa','Met Office OSTIA':'cmems','ECMWF Climate Pulse':'era5','NASA GISTEMP v4':'nasa','NOAA GML':'noaa','NOAA PSL ERSST':'noaa','NOAA NCEI':'noaa','NOAA OISST v2.1':'noaa','NSIDC Sea Ice Index':'nsidc','RAPID-MOCHA-WBTS':'rapid','Copernicus Marine DUACS':'cmems','Argo GDAC':'argo','Copernicus Marine operational ocean physics':'cmems','Copernicus Marine GLORYS12':'cmems'}
def quality(value):
    s=str(value).lower()
    if s=='final':return 'Final'
    if 'prelim' in s or 'nrt' in s:return 'Preliminary / NRT'
    if s=='released':return 'Released observational record'
    if 'operational' in s:return 'Operational model · '+('revisited mature estimate' if 'mature' in s else 'provisional')
    if 'four utc cycles' in s:return 'Analysis · four UTC cycles'
    if 'cross-product' in s:return 'Cross-product departure · not homogenised'
    if 'reanalysis' in s:return 'Ocean reanalysis'
    if 'reprocessed' in s:return 'Reprocessed satellite product'
    if 'window' in s or 'median' in s:return 'Rolling sample statistic'
    if 'derived' in s:return 'Derived from published observations'
    return 'Published value'
def feed_for(key):
    if key.startswith('gfs_global_departure'):return 'gfs-departure'
    if key.startswith('gfs_'):return 'gfs'
    if key.startswith('op_spna_'):return 'operational-ocean'
    if key.startswith('ostia_'):return 'ostia'
    if key.startswith('era5_pulse_'):return 'climate_pulse'
    if key.startswith('gistemp_'):return 'gistemp'
    if key.startswith('co2_mlo_'):return 'co2'
    if key.startswith('nino34_'):return 'nino'
    if key.startswith('ohc_global_'):return 'ohc-global'
    if key.startswith('ohc_atlantic_'):return 'ohc-atlantic'
    if key.startswith(('global60_sst_','spna_sst_')):return 'history:sst-monthly' if '_monthly_' in key else 'oisst'
    if key.startswith('arctic_ice_'):return 'arctic_ice'
    if key.startswith('antarctic_ice_'):return 'antarctic_ice'
    if key in ('rapid_mht_pw','rapid_fwt_sv'):return 'rapid_'+('mht' if key=='rapid_mht_pw' else 'fwt')
    if key.startswith('rapid_amoc_'):
        return 'rapid_'+('monthly' if key=='rapid_amoc_sv' else key.removeprefix('rapid_amoc_').removesuffix('_sv'))
    if key.startswith('duacs_my_'):return 'history:duacs-monthly'
    if key.startswith('duacs_'):return 'history:altimetry'
    if key=='glorys_spna_sss_monthly':return 'history:glorys-sss-monthly'
    if key.startswith('glorys_'):return 'history:glorys-monthly'
    if key.startswith('model_spna_'):return 'history:mld'
    if key.startswith('argo_'):return 'history:argo-monthend' if key.endswith('monthend') else 'argo'
    return None

def dbseries(approved):
    keys=[k for k,s in SERIES.items() if PROVIDERS[s[3]] in approved and (k!='gfs_global_departure_c' or 'era5' in approved)]
    out=[]
    with conn() as c:
        for key in keys:
            title,unit,section,source,url,definition=SERIES[key]
            rows=c.execute('SELECT observed_at,value,quality,retrieved_at FROM observation WHERE series=? AND observed_at<=? ORDER BY observed_at',(key,now())).fetchall()
            if not rows:continue
            pts=[[d,v] for d,v,q,r in rows if math.isfinite(v)]
            if not pts:continue
            check=c.execute('SELECT attempted_at,last_success_at,ok FROM update_status WHERE feed=?',(feed_for(key),)).fetchone()
            # Public only timestamps and coarse status, never exception text, paths or credentials.
            out.append(dict(id=key,title=title,unit=unit,section=section,source=source,source_url=url,definition=definition,reference_period=PERIOD if key in STANDARD or key=='gfs_global_departure_c' else NATIVE.get(key),points=pts,segments=series_segments(key),period_kind=period_kind(key),annual_mean=public_points(clean(pts),key),quality=quality(rows[-1][2]),retrieved=max(r[3] for r in rows),
                            first_observation=pts[0][0],latest_observation=pts[-1][0],
                            last_attempt=check[0] if check else None,last_success=check[1] if check else None,
                            update_state=('ok' if check[2] else 'check_failed') if check else 'not_recorded',
                            cadence_note='Release-driven / official archive' if key.startswith('rapid_') else None))
    return out
def map_entry(name,spec,approved,site=SITE,private=PRIVATE_MAPS):
    version,section,title,source,provider=spec
    if provider not in approved or (name.startswith('gfs-departure-') and 'era5' not in approved):return None
    path=private/name
    if not path.is_file() or path.is_symlink() or path.stat().st_size>20_000_000:return None
    b=path.read_bytes()
    if not b.startswith(b'\x89PNG\r\n\x1a\n'):return None
    digest=hashlib.sha256(b).hexdigest()
    meta=private/(name.split('-')[0]+'.json') if version=='v3' else path.with_suffix('.png.json')
    try:raw=json.loads(meta.read_text())
    except (OSError,ValueError):return None
    if raw.get('style')!=STYLE:return None
    if name.startswith('sst-') and raw.get('reference_period')!=PERIOD:return None
    if version=='v4' and raw.get('sha256')!=digest:return None
    if version=='v3' and raw.get('sha256',{}).get(name)!=digest:return None
    observed=raw.get('date') or raw.get('observation_date')
    observed=str(observed)[:10] if observed else None
    dest=site/'maps'/f'{path.stem}-{digest[:12]}.png'
    atomic(dest,b)
    caption=str(raw.get('caption') or '')
    if name.startswith('ice-'):
        caption='Polar stereographic; grey land; concentration 0–100%; gold 15% contour where present.'
        if raw.get('ice_blue_background'):caption+=' Blue includes open water and unobserved ocean; missing cells are not assigned zero.'
        extra=' · '.join(x for x in [str(raw.get('subtitle','')),str(raw.get('source',''))] if x)
        if extra:caption+=' '+extra
    elif name.startswith(('air-','sst-')):caption=caption or ' · '.join(x for x in [str(raw.get('subtitle','')),str(raw.get('source',''))] if x) or ('Daily OISST SST minus NOAA PSL 1991–2020 calendar-day climatology' if name.startswith('sst-') else '')
    elif name.startswith('sla-'):caption='Native DUACS 1993–2012 sea level reference; not a 1991–2020 climate anomaly. '+caption
    elif name=='geostrophic-eke.png':caption='Native DUACS velocity anomalies; kinetic energy, not a climate anomaly. '+caption
    elif name.startswith('rapid-stream-'):caption=f'Native monthly streamfunction (Sv), record-mean profile at right; release {raw.get("release","")}; DOI {raw.get("doi","")}. Grey indicates missing values.'
    elif name.startswith(('gfs-','op-','ostia-')):caption=str(raw.get('caption',''))
    return dict(segments=map_segments(name,section),file='maps/'+dest.name,title=title,section=section,source=source,observation_date=observed,kind='polar' if name.startswith('ice-') else 'map',caption=caption,reference_period=PERIOD if name.startswith(('air-','sst-','gfs-departure-')) else '1993-2012' if name.startswith('sla-') else '1993-2020' if name.startswith('op-') and '-departure' in name else None)
def is_longrun(s):return 'longrunmip' in ''.join(ch for ch in s.lower() if ch.isalnum())
def public_studies(ids):
    out=[]
    with conn() as c:
        for study in ids:
            meta=c.execute('SELECT diagnostic,units,reference,definition,calendar_note FROM research_study WHERE study=?',(study,)).fetchone()
            if not meta:raise ValueError('Study not found: '+study)
            if is_longrun(' '.join([study,*meta])):raise ValueError('LongRunMIP excluded')
            if any(is_longrun(r[0]+' '+r[1]) for r in c.execute('SELECT DISTINCT experiment,source FROM research_member WHERE study=?',(study,))):raise ValueError('LongRunMIP excluded from public study')
            rows=c.execute('SELECT experiment,year,model,avg(value) FROM research_member WHERE study=? GROUP BY experiment,year,model ORDER BY experiment,year,model',(study,))
            groups={}
            for exp,yr,model,value in rows:groups.setdefault((exp,yr),[]).append(value)
            exps={}
            for (exp,yr),v in groups.items():
                exps.setdefault(exp,[]).append([f'{yr:04d}-07-01',float(np.mean(v)),float(np.quantile(v,.05)),float(np.quantile(v,.95)),len(v)])
            out.append(dict(study=study,diagnostic=meta[0],unit=meta[1],reference=meta[2],definition=meta[3],calendar=meta[4],experiments=exps))
    return out
def health(approved):
    out=[]
    with conn() as c:
        for feed,(title,provider) in HEALTH.items():
            if provider not in approved:continue
            if feed=='gfs-departure' and 'noaa' not in approved:continue
            r=c.execute('SELECT attempted_at,last_success_at,ok FROM update_status WHERE feed=?',(feed,)).fetchone()
            out.append(dict(id=feed,title=title,last_attempt=r[0] if r else None,last_success=r[1] if r else None,state=('ok' if r[2] else 'check_failed') if r else 'not_recorded'))
    return out

def build(approved,ids,site=SITE):
    if not approved and not ids:raise ValueError('No providers/studies approved. Set approved_providers in config.json or pass --approve.')
    if approved-VALID:raise ValueError('Unknown providers: '+str(approved-VALID))
    STATE.mkdir(parents=True,exist_ok=True)
    with (STATE/'publish.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        from migrate_reference import check
        check()
        series=dbseries(approved)
        research=public_studies(ids)
        maps=[m for name,spec in MAPS.items() if (m:=map_entry(name,spec,approved,site))]
        figures=create_figures(series,research,site)
        # All assets are complete before the new snapshot replaces the old. Keep previous hashed
        # images for older browser sessions; only current manifest assets are synced.
        rapid_release=None
        if 'rapid' in approved:
            from rapid_check import RELEASE_FILE
            import re
            try:
                release=json.loads(RELEASE_FILE.read_text())
                if re.fullmatch(r'v\d{4}[A-Za-z0-9.\-]*',release.get('release','')):
                    from rapid_release import ready,receipt
                    with conn() as c:
                        check=c.execute("SELECT attempted_at,ok FROM update_status WHERE feed='rapid_release_check'").fetchone()
                    rapid_release={'advertised':release['release'],'checked':release['checked'],'confirmed_in_local_sources':ready(release['release']),'imported_release':receipt().get('release'),'last_check_ok':bool(check[1]) if check else None}
            except (OSError,ValueError,KeyError):pass
        snap={'schema':1,'generated':now(),'series':series,'maps':maps,'india':{},'research':research,'figures':figures,'rapid_release':rapid_release,'feed_health':health(approved)}
        atomic(site/'data'/'snapshot.json',json.dumps(snap,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())
        print(f'Published schema 1: {len(series)} series, {len(maps)} maps, {len(figures)} figures, {len(research)} studies',flush=True)
        return snap
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',type=pathlib.Path);p.add_argument('--approve');p.add_argument('--public-study',action='append');a=p.parse_args()
    cfg=config(a.config);approved=set(x.strip() for x in a.approve.split(',') if x.strip()) if a.approve is not None else set(cfg['approved_providers'])
    build(approved,a.public_study if a.public_study is not None else cfg['public_studies'])
if __name__=='__main__':main()
