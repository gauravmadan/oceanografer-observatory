"""Regional OSTIA foundation SST, separate from OISST; no cross-product SST anomaly."""
import argparse,datetime as dt, json, hashlib
import numpy as np
import pandas as pd
from common import MAPS,status,store_rows,today,conn
from operational_catalog import OSTIA_URL
from plotting import map_field,mean_box
from figure_style import LAYOUT
from figure_style import STYLE
ID='METOFFICE-GLO-SST-L4-NRT-OBS-SST-V2'
BOX=(-80,0,20,70)
def main():
    import copernicusmarine as cm
    p=argparse.ArgumentParser();p.add_argument('--days',type=int,default=3);a=p.parse_args()
    if not 1<=a.days<=30:p.error('--days 1..30')
    end=today()-dt.timedelta(days=1);start=end-dt.timedelta(days=a.days+4)
    try:
        with conn() as c:old={d[:10] for d, in c.execute("SELECT observed_at FROM observation WHERE series='ostia_spna_sst_c'")}
        with cm.open_dataset(dataset_id=ID,variables=['analysed_sst'],minimum_longitude=BOX[0],maximum_longitude=BOX[1],minimum_latitude=BOX[2],maximum_latitude=BOX[3],start_datetime=str(start),end_datetime=str(end)+'T23:59:59') as ds:
            idx=pd.DatetimeIndex(ds.time.values)
            if idx.hasnans or len(set(idx.date))!=len(idx):raise ValueError('Invalid OSTIA dates')
            isel=[i for i,t in enumerate(idx) if start<=t.date()<=end][-a.days:]
            if not isel:raise ValueError('No published OSTIA fields')
            latest=idx[isel[-1]].date();pmap=MAPS/'ostia-spna.png'
            try:
                side=json.loads(pmap.with_suffix('.png.json').read_text());map_day=side.get('observation_date','') if side.get('sha256')==hashlib.sha256(pmap.read_bytes()).hexdigest() else ''
                layout_current=side.get('layout')==LAYOUT
            except (OSError,ValueError):map_day='';layout_current=False
            for i in isel:
                day=idx[i].date()
                replace_map=day==latest and (map_day<str(day) or (map_day==str(day) and not layout_current))
                if str(day) in old and not replace_map:continue
                z=ds.analysed_sst.isel(time=i).squeeze(drop=True).load()
                u=str(z.attrs.get('units','')).lower().replace(' ','_')
                if u in ('k','kelvin'):z=z-273.15
                elif u not in ('degc','degree_celsius','degrees_celsius','degreecelsius','degreescelsius','celsius','°c'):raise ValueError('Unexpected OSTIA SST units')
                if not np.isfinite(z).any() or np.nanmin(z)<-3 or np.nanmax(z)>45:raise ValueError('Invalid OSTIA foundation SST')
                v=mean_box(z);store_rows([('ostia_spna_sst_c',day,v,'NRT L4 analysis',OSTIA_URL)])
                if replace_map:
                    map_field(z,'ostia-spna.png','North Atlantic foundation SST · OSTIA',f'{day} | Met Office 0.05° daily L4 satellite / in-situ analysis',np.arange(-2,33,1),'turbo','°C','regional',list(BOX),source='Met Office OSTIA',observation_date=day)
                print('OSTIA',day,v,flush=True)
        status('ostia',True,str(latest))
    except Exception as e:status('ostia',False,str(e));raise
if __name__=='__main__':main()
