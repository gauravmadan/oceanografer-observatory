"""Annual NetCDF/CSV bridge for local or JASMIN model output."""
import argparse, pathlib
import numpy as np, pandas as pd
CSV_COLUMNS=['experiment','model','member','year','value','source']
def validate(f):
    if not set(CSV_COLUMNS)<=set(f.columns): raise ValueError('Missing required columns '+str(set(CSV_COLUMNS)-set(f.columns)))
    f=f[CSV_COLUMNS].copy()
    for k in ['experiment','model','member','source']:
        if f[k].isna().any() or (f[k].astype(str).str.strip()=='').any(): raise ValueError('Missing '+k)
        f[k]=f[k].astype(str).str.strip()
    f.year=pd.to_numeric(f.year,errors='raise')
    f.value=pd.to_numeric(f.value,errors='raise')
    if not np.isfinite(f.year).all() or not (f.year%1==0).all() or not f.year.between(1,9999).all(): raise ValueError('Invalid annual years')
    f.year=f.year.astype(int)
    if not np.isfinite(f.value).all() or f.empty or f.duplicated(['experiment','model','member','year']).any(): raise ValueError('Empty/nonfinite values or duplicate member-year')
    return f
def export(a):
    import xarray as xr
    with xr.open_dataset(a.file) as ds:
        x=ds[a.var]
        if x.ndim!=1 or a.time not in x.coords: raise ValueError('Expected annual 1-D data, already aggregated')
        time=x[a.time]
        if np.issubdtype(time.dtype,np.number): years=time.values
        else: years=time.dt.year.values
        f=pd.DataFrame({'year':years,'value':x.values,'experiment':a.experiment,'model':a.model,'member':a.member,'source':a.source})
    f=validate(f.dropna(subset=['value']))
    f.to_csv(a.output,index=False); print(f'Exported {len(f)} annual values')
def import_csv(a):
    from common import conn
    f=validate(pd.read_csv(a.file))
    meta=(a.diagnostic,a.units,a.reference,a.definition,a.calendar_note)
    with conn() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('INSERT INTO research_study VALUES (?,?,?,?,?,?) ON CONFLICT(study) DO NOTHING',(a.study,*meta))
        if c.execute('SELECT diagnostic,units,reference,definition,calendar_note FROM research_study WHERE study=?',(a.study,)).fetchone()!=meta:
            raise ValueError('Study metadata mismatch; choose another study ID')
        c.executemany("""INSERT INTO research_member VALUES (?,?,?,?,?,?,?)
          ON CONFLICT(study,experiment,model,member,year) DO UPDATE SET value=excluded.value,source=excluded.source""",
          [(a.study,e,m,r,int(y),float(v),s) for e,m,r,y,v,s in f.itertuples(index=False,name=None)])
    print(f'Imported {len(f)} member-years into {a.study}')
def main():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='command',required=True)
    e=sub.add_parser('export'); e.add_argument('file',type=pathlib.Path); e.add_argument('--output',type=pathlib.Path,required=True); e.add_argument('--time',default='time')
    for k in ['var','experiment','model','member','source']: e.add_argument('--'+k,required=True)
    i=sub.add_parser('import'); i.add_argument('file',type=pathlib.Path)
    for k in ['study','diagnostic','units','reference','definition','calendar-note']: i.add_argument('--'+k,required=True)
    a=p.parse_args()
    if a.command=='export': export(a)
    else: import_csv(a)
if __name__=='__main__': main()
