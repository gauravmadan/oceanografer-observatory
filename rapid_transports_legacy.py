"""Import published monthly total meridional heat (PW) and freshwater (Sv) transports."""
import argparse
import re
import pathlib
import numpy as np
import pandas as pd
from common import conn, status, store_rows, today, timestamp

DOI='10.5285/5c39bf4e-5140-5546-e063-7086abc027bc'
SPECS={
    'mht':('rapid_mht_pw','PW',{'mht','mhtmonthly','mht1m','transmht1m','mhttot','mhttotal','totalmht','heattransport','meridionalheattransport','heattransport1m','transheat1m','qnet','qtotal'}),
    'fwt':('rapid_fwt_sv','Sv',{'fwt','fwtmonthly','fwt1m','transfwt1m','fwttot','fwttotal','totalfwt','freshwatertransport','meridionalfreshwatertransport','freshwatertransport1m','transfw1m','transfreshwater1m','fwtotal'}),
}

def norm(value):
    return re.sub(r'[^a-z0-9]','',str(value).lower())

def factor(units,kind):
    u=str(units).lower().replace('−','-').replace('³','3').replace('¹','1').replace('⁶','6').replace('⁵','5').replace('⁻','-')
    u=re.sub(r'[\s^*{}()]','',u)
    if kind=='mht':
        if u in {'pw','petawatt','petawatts','10**15w','1015w','1e15w'}:return 1.
        if u in {'w','watt','watts'}:return 1e-15
        if u in {'tw','terawatt','terawatts'}:return 1e-3
    else:
        if u in {'sv','sverdrup','sverdrups','106m3s-1','106m3/s','1e6m3/s','1e6m3s-1'}:return 1.
        if u in {'m3s-1','m3/s','m3sec-1','m3/sec'}:return 1e-6
    raise ValueError(f'Unsupported {kind} units: {units!r}; inspect metadata and supply explicit --{kind}-units')

def groups(path):
    import netCDF4
    def walk(g,p):
        yield p
        for name,v in g.groups.items():yield from walk(v,p.rstrip('/')+'/'+name)
    with netCDF4.Dataset(path) as ds:return list(walk(ds,'/'))

def monthly_coordinate(ds,a):
    if a.ndim!=1:return None
    dim=a.dims[0]
    candidates=[]
    for name,t in ds.variables.items():
        if t.dims!=(dim,):continue
        if not (np.issubdtype(t.dtype,np.datetime64) or name.lower().startswith('time') or str(t.attrs.get('standard_name','')).lower()=='time'):continue
        try:
            dates=pd.DatetimeIndex(pd.to_datetime(t.values))
            if dates.tz is not None:dates=dates.tz_convert('UTC').tz_localize(None)
            periods=dates.to_period('M')
            if dates.isna().any() or not dates.is_monotonic_increasing or not periods.is_unique or len(dates)<12:continue
            step=np.median(np.diff(dates.values)/np.timedelta64(1,'D'))
            if not 25<=step<=35 or dates[0].year<2004 or dates[-1].date()>today():continue
            candidates.append((name,dates))
        except (ValueError,TypeError,OverflowError):continue
    if len(candidates)>1:
        first=candidates[0][1]
        if any(not d.equals(first) for _,d in candidates[1:]):raise ValueError(f'Ambiguous monthly time coordinate for {a.name}')
    return candidates[0] if candidates else None

def candidates(path):
    import xarray as xr
    found=[]
    for g in groups(path):
        with xr.open_dataset(path,group=None if g=='/' else g) as ds:
            for name,var in ds.data_vars.items():
                a=var.squeeze(drop=True)
                if a.ndim!=1:continue
                try:t=monthly_coordinate(ds,a)
                except ValueError:continue
                if t is None:continue
                long=str(a.attrs.get('long_name',a.attrs.get('standard_name','')))
                found.append(dict(group=g,var=name,time=t[0],units=str(a.attrs.get('units','')),description=long,points=len(t[1])))
    return found

def select(found, kind, explicit=None):
    if explicit:
        matches=[v for v in found if v['var']==explicit or v['group'].rstrip('/')+'/'+v['var']==explicit]
    else:
        aliases=SPECS[kind][2]
        def matches_total(v):
            text=norm(v['description'])
            # Never automatically select a transport component.
            if any(w in text for w in ('overturningcomponent','gyrecomponent','ekman','florida','barotropic','eddy','component','compensation','interior','reference','anomaly')):return False
            return norm(v['var']) in aliases or text in aliases or (text.startswith(('meridionalheattransport','totalmeridionalheattransport') if kind=='mht' else ('meridionalfreshwatertransport','totalmeridionalfreshwatertransport'))) or (text.startswith('total') and ('heattransport' if kind=='mht' else 'freshwatertransport') in text)
        matches=[v for v in found if matches_total(v)]
    if len(matches)!=1:
        raise ValueError(f'Expected exactly one monthly total {kind}; found {matches}. Use --inspect then --{kind} /group/variable.')
    return matches[0]

def rows_for(path,kind,selection,release,doi,units=None):
    import xarray as xr
    g=selection['group']; name=selection['var']
    with xr.open_dataset(path,group=None if g=='/' else g) as ds:
        a=ds[name].squeeze(drop=True); t=monthly_coordinate(ds,a)
        if t is None:raise ValueError('No unique monthly coordinate')
        dates=t[1].to_period('M').to_timestamp()
        vals=np.array(a.values,dtype=float)*factor(units or a.attrs.get('units',''),kind)
    if release=='v2024-2' and (dates[0].strftime('%Y-%m')!='2004-04' or dates[-1].strftime('%Y-%m')!='2024-11' or len(dates)<236):
        raise ValueError('Unexpected coverage for v2024-2; check that the downloaded file and monthly variable match the official release')
    finite=np.isfinite(vals)
    # Reject implausible fill values / scaling, but do not discard legitimate zero or negative transport.
    if finite.sum()<12 or np.any(np.abs(vals[finite])>(10 if kind=='mht' else 20)):
        raise ValueError('Too few finite samples or implausible transport; verify units and variable')
    src=f'RAPID-MOCHA-WBTS {release}; DOI {doi}; {g.rstrip("/")}/{name}; northward positive; monthly'
    key=SPECS[kind][0]
    return [(key,d.to_pydatetime(),float(x),'released',src) for d,x in zip(dates,vals) if np.isfinite(x)]

def import_file(path,release,doi,mht=None,fwt=None,mht_units=None,fwt_units=None,dry_run=False):
    found=candidates(path)
    rows=[]
    for kind,var,units in [('mht',mht,mht_units),('fwt',fwt,fwt_units)]:
        selected=select(found,kind,var)
        part=rows_for(path,kind,selected,release,doi,units)
        print(f'{part[0][0]}: {selected["group"]}/{selected["var"]}; {len(part)} months, {part[0][1].date()} through {part[-1][1].date()}, mean {np.mean([r[2] for r in part]):.3f} {SPECS[kind][1]}',flush=True)
        rows.extend(part)
    if dry_run:return
    # Keep exact same canonical monthly timestamps across releases; reject any missing old months.
    with conn() as c:
        for key,_,_ in SPECS.values():
            new={timestamp(r[1]) for r in rows if r[0]==key}
            old={v for v, in c.execute('SELECT observed_at FROM observation WHERE series=?',(key,))}
            if old-new:raise ValueError(f'{key}: prior months absent from new release; not imported')
    store_rows(rows,replace=True)
    for kind,(key,_,__) in SPECS.items():
        status('rapid_'+kind,True,f'{release}; DOI {doi}; through {max(r[1] for r in rows if r[0]==key).date()}')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('file',type=pathlib.Path);p.add_argument('--inspect',action='store_true');p.add_argument('--dry-run',action='store_true')
    p.add_argument('--release',default='v2024-2');p.add_argument('--doi')
    for kind in SPECS:
        p.add_argument('--'+kind,help='Explicit total transport variable or /group/variable')
        p.add_argument('--'+kind+'-units',help='Only override after checking official metadata')
    a=p.parse_args()
    if a.inspect:
        for v in candidates(a.file):print(v)
        return
    doi=a.doi or (DOI if a.release=='v2024-2' else None)
    if not doi:p.error('Supply DOI for a different release')
    import_file(a.file,a.release,doi,a.mht,a.fwt,a.mht_units,a.fwt_units,a.dry_run)
if __name__=='__main__':main()
