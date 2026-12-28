"""Render ocean-centred SST anomaly from the standalone NOAA OISST cache."""
import argparse, datetime as dt, pathlib, numpy as np
from common import DATA,status
from plotting import map_field
def main():
    p=argparse.ArgumentParser(); p.add_argument('--file',type=pathlib.Path,default=DATA/'oisst-latest.nc'); a=p.parse_args()
    try:
        import xarray as xr
        with xr.open_dataset(a.file) as d:
            if d.time.size!=1: raise ValueError('Expected one OISST date')
            day=dt.date.fromisoformat(str(d.time.values.ravel()[0])[:10])
            z=d.anom.squeeze(drop=True).load()
            units=str(z.attrs.get('units','')).lower().replace(' ','').replace('_','')
            if units not in ('degreecelsius','degreescelsius','degreec','degreesc','degc','celsius','c','°c'): raise ValueError('Unexpected SST units')
        map_field(z.where(abs(z)<30),'sst-spilhaus.png','Sea surface temperature anomaly | ocean perspective',f'NOAA OISST v2.1 • data {day} • 1971–2000 reference • cached analysis (may be preliminary)',np.linspace(-4,4,33),'RdBu_r','°C','spilhaus')
    except Exception as e: status('spilhaus_sst',False,str(e)); raise
    else: status('spilhaus_sst',True,str(day))
if __name__=='__main__': main()
