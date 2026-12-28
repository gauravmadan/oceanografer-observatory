"""Backfill regional ocean histories from providers, not map snapshots.
No credentials embedded; existing Copernicus Marine login and Argo access apply.
"""
import argparse
import datetime as dt
import math
import pathlib
import sys
import numpy as np
import pandas as pd
from common import ROOT, conn, status, store_rows, today

PSL = "https://psl.noaa.gov/thredds/dodsC/Datasets/noaa.oisst.v2.highres/sst.mon.mean.nc"
DUACS_NRT = "cmems_obs-sl_glo_phy-ssh_nrt_allsat-l4-duacs-0.125deg_P1D"
DUACS_MY = "cmems_obs-sl_glo_phy-ssh_my_allsat-l4-duacs-0.125deg_P1M-m"
MODEL_NRT = "cmems_mod_glo_phy_anfc_0.083deg_P1D-m"
GLORYS = "cmems_mod_glo_phy_my_0.083deg_P1M-m"
BOX = (-60, -10, 45, 65)
JOBS = ("rapid-release", "sst-daily", "sst-monthly", "altimetry", "mld", "duacs-monthly", "glorys-monthly", "glorys-sss-monthly", "argo-monthend")

def log(*args):
    print(*args, flush=True)

def month_start(d):
    return d.replace(day=1)

def shift_month(d, n):
    return (pd.Timestamp(month_start(d)) + pd.DateOffset(months=n)).date()

def previous_month_end():
    return month_start(today()) - dt.timedelta(days=1)

def existing(series):
    with conn() as c:
        return {d[:10] for d, in c.execute("SELECT observed_at FROM observation WHERE series=?", (series,))}

def units(da, allowed):
    val = str(da.attrs.get("units", "")).strip().lower()
    val = val.replace(" ", "").replace("_", "").replace("^", "").replace("*", "")
    if val not in allowed:
        raise ValueError(f"{da.name}: unsupported units {da.attrs.get('units')}")

def region_mean(da, south=45, north=65, west=-60, east=-10):
    """Regular lon/lat grid, cosine area weights; land and missing cells excluded."""
    lat = next(k for k in ("lat", "latitude") if k in da.dims)
    lon = next(k for k in ("lon", "longitude") if k in da.dims)
    other = set(da.dims) - {lat, lon, "time"}
    if other:
        for k in other:
            if da.sizes[k] != 1:
                raise ValueError(f"Unexpected non-singleton dimension {k}")
        da = da.squeeze(list(other), drop=True)
    shifted = (da[lon] + 180) % 360 - 180
    # Integer indexing avoids expensive remote sort/where on source arrays.
    ii = np.flatnonzero((da[lat].values >= south) & (da[lat].values <= north))
    jj = np.arange(da.sizes[lon]) if west is None else np.flatnonzero((shifted.values >= west) & (shifted.values <= east))
    if len(ii) < 2 or len(jj) < 2:
        raise ValueError("Region not covered by dataset")
    da = da.isel({lat: ii, lon: jj})
    da = da.where(np.isfinite(da))
    return da.weighted(np.cos(np.deg2rad(da[lat]))).mean((lat, lon), skipna=True)

def time_index(ds):
    if "time" not in ds.coords or not ds.sizes.get("time"):
        raise ValueError("Time coordinate unavailable")
    idx = pd.DatetimeIndex(pd.to_datetime(ds.time.values))
    if idx.hasnans or not idx.is_unique or not idx.is_monotonic_increasing:
        raise ValueError("Invalid, duplicate or unordered timestamps")
    return idx

def chunks(idx, start, end, seen, size, refresh=0):
    """Only actual source dates; skip archived dates except a recent revision window."""
    end = min(end, today())
    recent = end - dt.timedelta(days=refresh)
    positions = [i for i,t in enumerate(idx)
                 if start <= t.date() <= end and (t.date().isoformat() not in seen or (refresh and t.date() >= recent))]
    for at in range(0,len(positions),size):
        yield positions[at:at+size]

def finite_rows(keys, times, values, source, quality, limits):
    rows=[]
    for key,col,lim in zip(keys,values,limits):
        for t,v in zip(times,col):
            if not np.isfinite(v):
                continue
            if not lim[0] <= v <= lim[1]:
                raise ValueError(f"{key}: out-of-range value {v}")
            if t.date() > today():
                raise ValueError("Future observations not allowed")
            rows.append((key,t.date(),float(v),quality,source))
    return rows

MONTHLY_KEYS=("global60_sst_monthly_c","spna_sst_monthly_c")
MONTHLY_METHOD="OISST native monthly; corrected full SPNA 45–65N / 60–10W; area-weighted wet cells"

def monthly_region_means(da):
    # The global diagnostic is 60S–60N, but SPNA extends to 65N.
    lat=da.lat.values
    ilat=np.flatnonzero((lat>=-60)&(lat<=65))
    a=da.isel(lat=slice(ilat[0],ilat[-1]+1)).load()
    return region_mean(a,-60,60,None,None),region_mean(a)

def monthly_rows(path,end):
    """Validate the native 0.25° archive and rebuild both regional series together.
    All monthly values are collected before any database write. Crucially the loaded
    latitude slice reaches 65N, not 60N (the earlier global-band cap truncated SPNA).
    """
    import xarray as xr
    with xr.open_dataset(path,engine="netcdf4") as ds:
        idx=time_index(ds)
        da=ds.sst
        units(da,{"degc","degreec","degreecelsius","degreescelsius","celsius","c","°c"})
        if set(da.dims)!={"time","lat","lon"} or da.sizes['lat']!=720 or da.sizes['lon']!=1440:
            raise ValueError("Expected NOAA native 720 × 1440 monthly SST grid")
        for coord,first,last in [('lat',-89.875,89.875),('lon',0.125,359.875)]:
            values=np.sort(da[coord].values)
            if not np.allclose(values,np.arange(first,last+.01,.25),rtol=0,atol=1e-5):
                raise ValueError(f"Unexpected {coord} coordinates")
        periods=idx.to_period('M')
        expected=pd.period_range('1981-09',periods[-1],freq='M')
        if not periods.equals(expected) or not (idx.day==1).all() or len(idx)<500:
            raise ValueError('Monthly SST archive is incomplete, non-native or has calendar gaps')
        if idx[-1].date()>today():raise ValueError('Future archive dates')
        end=min(end,previous_month_end())
        inds=np.flatnonzero(idx.date<=end)
        if len(inds)<500:raise ValueError('Insufficient historical monthly coverage')
        dates=idx[inds]
        # Ensure a cached older release cannot overwrite a newer database archive.
        with conn() as c:
            old=c.execute('SELECT max(observed_at) FROM observation WHERE series IN (?,?)',MONTHLY_KEYS).fetchone()[0]
        if old and dates[-1].date()<dt.date.fromisoformat(old[:10]):
            raise ValueError('Monthly source regressed behind existing archive')
        values=[[],[]]
        for offset in range(0,len(inds),12):
            block=inds[offset:offset+12]
            for target,mean in zip(values,monthly_region_means(da.isel(time=block))):
                v=np.asarray(mean.values,dtype=float)
                if not np.isfinite(v).all() or not ((v>=-3)&(v<=45)).all():
                    raise ValueError('Missing or out-of-range regional SST month')
                target.extend(v.tolist())
            log('OISST monthly',idx[block[0]].date(),idx[block[-1]].date())
    rows=[]
    for key,vals in zip(MONTHLY_KEYS,values):
        series=pd.Series(vals,index=dates)
        baseline=series[(series.index.year>=1991)&(series.index.year<=2020)]
        if len(baseline)!=360:raise ValueError('Incomplete 1991–2020 monthly climatology')
        climatology=baseline.groupby(baseline.index.month).mean()
        if len(climatology)!=12:raise ValueError('Incomplete calendar-month climatology')
        anomaly=series.to_numpy()-climatology.reindex(dates.month).to_numpy()
        for t,v,an in zip(dates,vals,anomaly):
            rows.append((key,t.date(),v,'as_published',PSL+'; '+MONTHLY_METHOD))
            rows.append((key.replace('_monthly_c','_monthly_anomaly_c'),t.date(),float(an),'derived_1991_2020',PSL+'; '+MONTHLY_METHOD+'; complete 360-month climatology'))
    return rows,dates[-1].date()

def monthly_sst(start,end,input_file=None):
    from archive_cache import use_monthly_archive
    # A complete rebuild is intentional: prior SPNA monthly values used a truncated
    # northern boundary and cannot be mixed with the corrected method.
    if start>dt.date(1981,9,1):log('Monthly SST rebuild uses full archive from September 1981 (climatology and SPNA correction).')
    (rows,latest),errors=use_monthly_archive(lambda f:monthly_rows(f,end),manual=input_file)
    store_rows(rows,guard=True)
    log(f'Monthly SST archive: {len(rows)} values; latest {latest}')
    if errors:raise RuntimeError('Retained local archive through '+str(latest)+'; upstream refresh failed')
    if (today()-latest).days>100:
        raise RuntimeError('Valid but unexpectedly old monthly SST archive through '+str(latest))
    return latest

def marine_history(job,start,end):
    import copernicusmarine as cm
    from settings import config
    specs={
        "altimetry":(DUACS_NRT,["sla","ugosa","vgosa"],["duacs_spna_sla_m","duacs_spna_anomaly_ke"],"NRT",[(-3,3),(0,10)]),
        "mld":(config()["marine_mld_dataset"],["mlotst"],["model_spna_mld_m"],"operational product",[(0,6000)]),
        "duacs-monthly":(DUACS_MY,["sla"],["duacs_my_spna_sla_monthly_m"],"reprocessed monthly",[(-3,3)]),
        "glorys-monthly":(GLORYS,["mlotst"],["glorys_spna_mld_monthly_m"],"reanalysis monthly",[(0,6000)]),
        "glorys-sss-monthly":(GLORYS,["so"],["glorys_spna_sss_monthly"],"reanalysis monthly",[(20,40)]),
    }
    dataset,variables,keys,quality,limits=specs[job]
    monthly=job.endswith("monthly")
    if monthly:end=min(end,previous_month_end())
    else:end=min(end,today()-dt.timedelta(days=3))
    # Toolbox lazy service: inspect actual available dates, then load bounded
    # time chunks and only the SPNA box. No full global 3-D fields are fetched.
    depth={'minimum_depth':0,'maximum_depth':1} if job=='glorys-sss-monthly' else {}
    with cm.open_dataset(dataset_id=dataset,variables=variables,
                         minimum_longitude=BOX[0],maximum_longitude=BOX[1],
                         minimum_latitude=BOX[2],maximum_latitude=BOX[3],**depth) as ds:
        idx=time_index(ds)
        if monthly and len(set(idx.to_period("M")))!=len(idx):
            raise ValueError("Expected monthly data")
        if not monthly and len(set(idx.date))!=len(idx):
            raise ValueError("Expected one daily record")
        for v in variables:
            if v=='so':
                units(ds[v],{'1','psu','1e-3','1e-03','0.001','practicalsalinityunit','dimensionless','1/1000','10-3'})
                if 'depth' not in ds[v].dims or ds.sizes['depth']!=1 or not 0<=float(ds.depth.values[0])<=1:
                    raise ValueError('Expected only GLORYS near-surface salinity level (0–1 m)')
                if 'absolute_salinity' in str(ds[v].attrs.get('standard_name','')):
                    raise ValueError('Unexpected absolute salinity instead of practical salinity')
            else:units(ds[v],{"m","meter","metre","meters","metres"} if v in ("sla","mlotst") else {"ms-1","m/s","ms−1","meterpersecond","metrepersecond"})
        seen=set.intersection(*(existing(k) for k in keys))
        n=0
        for inds in chunks(idx,start,end,seen,12 if monthly else 31,refresh=60 if monthly else 10):
            d=ds[variables].isel(time=inds).load()
            if job=="altimetry":
                arr=[region_mean(d.sla).values,region_mean(.5*(d.ugosa**2+d.vgosa**2)).values]
            else:arr=[region_mean(d[variables[0]]).values]
            source=dataset+"; SPNA 45–65N / 60–10W; area-weighted ocean cells"
            if job=='glorys-sss-monthly':source+=f'; practical salinity at {float(ds.depth.values[0]):g} m'
            rows=finite_rows(keys,idx[inds],arr,source,quality,limits)
            if len(rows)!=len(inds)*len(keys):raise ValueError('Incomplete regional means in marine chunk')
            if rows:store_rows(rows);n+=len(rows)
            log(job,idx[inds[0]].date(),idx[inds[-1]].date(),len(rows))
        if not any(start<=t.date()<=end for t in idx):
            raise ValueError(f"No source dates in requested range; coverage {idx[0].date()}–{idx[-1].date()}")
        log(job,"stored",n,"values; source through",idx[-1].date())

def flags(a):
    v=np.char.strip(np.asarray(a).astype("U"))
    return np.char.replace(v,".0","")

def accepted(ds,var):
    mode_name=var+"_DATA_MODE" if var+"_DATA_MODE" in ds else "DATA_MODE"
    mode=flags(ds[mode_name].values)
    raw=np.asarray(ds[var].values,dtype=float)
    qc=flags(ds[var+"_QC"].values)
    r=np.where((mode=="R")&np.isin(qc,["1","2"]),raw,np.nan)
    if var+"_ADJUSTED" in ds and var+"_ADJUSTED_QC" in ds:
        adj=np.asarray(ds[var+"_ADJUSTED"].values,dtype=float)
        aq=flags(ds[var+"_ADJUSTED_QC"].values)
        r=np.where(np.isin(mode,["A","D"])&np.isin(aq,["1","2"]),adj,r)
    return r

def argo_profiles(ds,start,end):
    """Joint pressure/temp/salinity QC; one record per profile, no area weighting."""
    import gsw
    from argo import at_depth,mld_pressure
    if "N_POINTS" not in ds.dims:raise ValueError("Expected Argo point observations")
    frame=pd.DataFrame({k:ds[k].values for k in ["PLATFORM_NUMBER","CYCLE_NUMBER","TIME","LATITUDE","LONGITUDE"]})
    frame.columns=["float","cycle","time","lat","lon"]
    frame["direction"]=flags(ds["DIRECTION"].values) if "DIRECTION" in ds else ""
    for k,v in [("p","PRES"),("t","TEMP"),("s","PSAL")]:frame[k]=accepted(ds,v)
    for v in ["POSITION_QC","TIME_QC"]:
        if v in ds:frame=frame.loc[np.isin(flags(ds[v].values)[frame.index],["1","2"])]
    frame.time=pd.to_datetime(frame.time,utc=True,errors="coerce")
    frame=frame.dropna(subset=["time","lat","lon","p","t","s","float","cycle"])
    frame=frame[frame.lat.between(45,65)&frame.lon.between(-60,-10)&frame.p.between(0,2000)&frame.t.between(-3,40)&frame.s.between(0,42)&frame.time.dt.date.between(start,end)]
    records=[]
    for _,q in frame.groupby(["float","cycle","direction","time"],sort=False):
        if len(q)<5:continue
        p=q.p.to_numpy();t=q.t.to_numpy();s=q.s.to_numpy();lat=float(q.lat.median());lon=float(q.lon.median())
        sa=gsw.SA_from_SP(s,p,lon,lat);ct=gsw.CT_from_t(sa,t,p)
        depth=mld_pressure(p,gsw.sigma0(sa,ct))
        records.append({"ct500":at_depth(p,ct,500),"sp500":at_depth(p,s,500),"mld":float(-gsw.z_from_p(depth,lat)) if np.isfinite(depth) else np.nan})
    return pd.DataFrame(records)

def argo_monthend(months,recent=False):
    import argopy
    latest=previous_month_end()
    endpoints=[shift_month(latest,1-n)-dt.timedelta(days=1) for n in range(months)]
    seen=existing("argo_spna_profile_count_monthend")
    failures=0
    if recent:
        recent_ends=[d for d in endpoints if (latest-d).days<=62]
        older=[d for d in endpoints if (latest-d).days>62 and str(d) not in seen]
        with conn() as c:
            attempts=dict(c.execute("SELECT feed,attempted_at FROM update_status WHERE feed LIKE 'history:argo-window:%'"))
        # Never-attempted windows first, then oldest attempts: a failing window
        # cannot permanently starve other months.
        older.sort(key=lambda d:attempts.get('history:argo-window:'+str(d),''))
        endpoints=recent_ends+older[:4]
    for end in endpoints:
        # Retry only the newest 2 completed month-ends to incorporate delayed profiles.
        if str(end) in seen and (latest-end).days>62:continue
        start=end-dt.timedelta(days=29)
        box=[*BOX,0,2000,str(start),str(end+dt.timedelta(days=1))]
        errors=[]
        for src in ("erddap","gdac"):
            try:
                log("Argo",start,end,src)
                f=argopy.DataFetcher(src=src,mode="expert",parallel=True,cache=True)
                d=f.region(box).to_xarray()
                profiles=argo_profiles(d,start,end)
                if profiles.empty:raise ValueError("No usable jointly QC-filtered profiles")
                break
            except Exception as e:errors.append(f"{src}: {type(e).__name__}: {e}")
        else:
            failures+=1;status("history:argo-window:"+str(end),False,"No usable jointly QC-filtered profiles");log("Argo skipped",end,"; ".join(errors))
            continue
        source=f"Argo GDAC via {src}; 30-day window {start}–{end}; profile-weighted, not area-weighted"
        rows=[("argo_spna_profile_count_monthend",end,len(profiles),"30-day rolling window",source)]
        for k in ("ct500","sp500","mld"):
            v=profiles[k].dropna()
            rows.append((f"argo_spna_{k}_n_monthend",end,len(v),"contributing profile count",source))
            if len(v)>=10:
                rows.append((f"argo_spna_{k}_monthend",end,float(v.median()),f"sample median; n={len(v)}",source))
        # A transient weaker refresh must not erase or contradict a previously
        # accepted month-end estimate; try the window again on a later run.
        newids={r[0] for r in rows}
        oldids={f"argo_spna_{k}_monthend" for k in ("ct500","sp500","mld")
                if str(end) in existing(f"argo_spna_{k}_monthend")}
        if oldids-newids:
            failures+=1;status("history:argo-window:"+str(end),False,"QC sample count fell below threshold");log("Argo retained prior window",end,"QC sample count fell below threshold")
            continue
        store_rows(rows);status("history:argo-window:"+str(end),True,f"{len(profiles)} profiles");log("Argo",end,len(profiles),"profiles")
    if failures:raise RuntimeError(f"{failures} Argo windows failed; valid windows retained")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--only",choices=[*JOBS,"all"],default="all")
    p.add_argument("--days",type=int,default=730,help="OISST daily lookback")
    p.add_argument("--marine-days",type=int,default=365,help="NRT marine daily lookback")
    p.add_argument("--argo-months",type=int,default=24)
    p.add_argument("--start",type=dt.date.fromisoformat,help="Override monthly start for SST and reanalyses")
    p.add_argument("--sst-monthly-file",type=pathlib.Path,help="Use a locally downloaded NOAA PSL sst.mon.mean.nc instead of refreshing the private cache")
    p.add_argument("--recent",action="store_true",help="Small recurring refresh, not full backfill")
    a=p.parse_args()
    if not 1<=a.days<=3660 or not 1<=a.marine_days<=730 or not 1<=a.argo_months<=240:p.error("Invalid history window")
    end=today()
    small=shift_month(end,-6)
    jobs=list(JOBS) if a.only=="all" else [a.only]
    if a.recent and a.only=="all":
        jobs.remove("sst-daily") # existing updater handles latest SST
        jobs.remove("rapid-release") # dedicated daily release monitor in update.py
    failed=[]
    for job in jobs:
        if a.recent:
            with conn() as c:
                last=c.execute("SELECT ok,last_success_at FROM update_status WHERE feed=?",("history:"+job,)).fetchone()
            if last and last[0] and last[1]:
                interval=28 if job.endswith('monthly') else 7
                # Do not skip the one-time fix even if a prior version reported success.
                if job=='sst-monthly':
                    with conn() as c:
                        needs_fix=c.execute("SELECT count(*) FROM observation WHERE series IN (?,?) AND source NOT LIKE ?",(*MONTHLY_KEYS,'%'+MONTHLY_METHOD+'%')).fetchone()[0] or not all(existing(k) for k in MONTHLY_KEYS)
                else:needs_fix=0
                if not needs_fix and (dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(last[1])).days<interval:
                    log(job,f"recent refresh already completed within {interval} days")
                    continue
        try:
            if job=="sst-daily":
                from ocean_collect import update_sst
                if not update_sst(21 if a.recent else a.days):raise RuntimeError("OISST daily returned errors")
            elif job=="sst-monthly":monthly_sst(a.start or (small if a.recent else dt.date(1981,9,1)),end,a.sst_monthly_file)
            elif job=="argo-monthend":argo_monthend(a.argo_months,a.recent)
            elif job=="rapid-release":
                from rapid_check import check
                check()
            elif job.endswith("monthly"):
                # Retry ALL missing native months on a recurring run, not just the last six.
                # chunks() skips older records, so this is inexpensive after a full backfill.
                marine_history(job,a.start or dt.date(1993,1,1),end)
            else:marine_history(job,end-dt.timedelta(days=14 if a.recent else a.marine_days),end)
        except Exception as e:
            log(job,"FAILED:",type(e).__name__,e);status("history:"+job,False,str(e));failed.append(job)
        else:status("history:"+job,True,"Backfill/refresh completed; consult archive coverage")
    log("History failures:",", ".join(failed) or "none")
    return bool(failed)

if __name__=="__main__":sys.exit(main())
