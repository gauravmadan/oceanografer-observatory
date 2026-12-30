"""Copernicus Marine daily altimetry and optional operational ocean state."""
import argparse, datetime as dt, tempfile
import numpy as np
from common import today, DATA, status
from ingest import observations
from plotting import map_field, mean_box, setup, publish
from figure_style import static_title,static_footer
DUACS='cmems_obs-sl_glo_phy-ssh_nrt_allsat-l4-duacs-0.125deg_P1D'
PHYS='cmems_mod_glo_phy_anfc_0.083deg_P1D-m'
def subset(dataset,variables,date,box=None,depth=None):
    import copernicusmarine as cm, xarray as xr
    with tempfile.TemporaryDirectory() as td:
        kw=dict(dataset_id=dataset,variables=variables,start_datetime=str(date)+'T00:00:00',
           end_datetime=str(date)+'T23:59:59',output_directory=td,output_filename='slice.nc')
        if box: kw.update(zip(['minimum_longitude','maximum_longitude','minimum_latitude','maximum_latitude'],box))
        if depth: kw.update(minimum_depth=depth[0],maximum_depth=depth[1])
        cm.subset(**kw)
        from pathlib import Path
        files=list(Path(td).glob('*.nc'))
        if len(files)!=1: raise RuntimeError('Expected one NetCDF file, got '+str(files))
        with xr.open_dataset(files[0]) as ds: ds=ds.load()
    if 'time' not in ds.coords or ds.sizes.get('time')!=1: raise ValueError('Expected one daily time slice')
    actual=dt.date.fromisoformat(str(ds.time.values[0])[:10])
    if actual!=date: raise ValueError(f'Requested {date}; returned {actual}')
    return ds.isel(time=0,drop=True)
def altimetry(date):
    d=subset(DUACS,['sla'],date)
    a=subset(DUACS,['sla','ugos','vgos','ugosa','vgosa'],date,(-80,0,20,70))
    sub=f'Copernicus Marine DUACS NRT • observation product date {date} • SLA reference 1993–2012'
    lv=np.linspace(-.5,.5,21)
    map_field(d.sla,'sla-robinson.png','Sea level anomaly | global',sub,lv,'RdBu_r','m',reference_period='1993-2012',source='Copernicus Marine DUACS NRT',observation_date=date)
    map_field(a.sla,'sla-atlantic.png','Sea level anomaly | North Atlantic',sub,lv,'RdBu_r','m','regional',[-80,0,20,70],reference_period='1993-2012',source='Copernicus Marine DUACS NRT',observation_date=date)
    speed=np.hypot(a.ugos,a.vgos)
    eke=.5*(a.ugosa**2+a.vgosa**2)
    map_field(speed,'geostrophic-speed.png','Surface geostrophic speed',f'DUACS NRT • {date} • absolute geostrophic currents, not total currents',np.linspace(0,1.2,19),'magma','m s⁻¹','regional',[-80,0,20,70],source='Copernicus Marine DUACS NRT',observation_date=date)
    map_field(eke,'geostrophic-eke.png','Anomaly kinetic energy',f'DUACS NRT • {date} • ½(u′²+v′²), instantaneous anomaly energy',np.linspace(0,.12,17),'magma','m² s⁻²','regional',[-80,0,20,70],source='Copernicus Marine DUACS NRT',observation_date=date)
    observations([('duacs_spna_sla_m',date,mean_box(a.sla),'NRT',DUACS),
       ('duacs_spna_anomaly_ke',date,mean_box(eke),'NRT',DUACS)])
    try: map_field(d.sla,'sla-spilhaus.png','Sea level anomaly | ocean perspective',sub,lv,'RdBu_r','m','spilhaus',reference_period='1993-2012',source='Copernicus Marine DUACS NRT',observation_date=date)
    except Exception as e: print('Optional Spilhaus:',e); status('spilhaus_sla',False,str(e))
    else: status('spilhaus_sla',True,str(date))
def mld(date,dataset):
    d=subset(dataset,['mlotst'],date,(-80,0,20,70))
    map_field(d.mlotst,'mld-model.png','Mixed layer depth | North Atlantic',
        f'Copernicus operational analysis/forecast product • valid {date} • model diagnostic (not Argo)',
        np.array([0,10,20,30,50,75,100,150,200,300,500,750,1000]),'viridis','m','regional',[-80,0,20,70],source='Copernicus Marine operational model',observation_date=date)
    observations([('model_spna_mld_m',date,mean_box(d.mlotst),'operational product',dataset)])
def section(date,tdataset,sdataset):
    t=subset(tdataset,['thetao'],date,(-60,-10,49.96,50.04),(0,2000)).thetao
    s=subset(sdataset,['so'],date,(-60,-10,49.96,50.04),(0,2000)).so
    plt=setup()
    import xarray as xr
    t,s=xr.align(t,s,join='exact')
    if t.sizes['latitude']!=1: raise ValueError('Expected exactly one latitude')
    lat=float(t.latitude.values[0])
    f,axes=plt.subplots(2,1,figsize=(12,8))
    f.subplots_adjust(left=.11,right=.94,bottom=.21,top=.85,hspace=.46)
    for ax,z,label,cmap,lv in [(axes[0],t,'Potential temperature (°C)','turbo',np.arange(0,27,1)),(axes[1],s,'Salinity (product units)','viridis',np.linspace(32,37,21))]:
        z=z.isel(latitude=0).transpose('depth','longitude')
        im=ax.contourf(z.longitude,z.depth,z,levels=lv,cmap=cmap,extend='both')
        ax.invert_yaxis(); ax.set_ylabel('Depth (m)'); ax.set_xlabel('Longitude (°E)')
        f.colorbar(im,ax=ax,label=label)
    static_title(f,f'North Atlantic section at {lat:.3f}°N')
    static_footer(f,'Copernicus Marine operational model',date)
    publish(f,'atlantic-section.png',observation_date=date,caption=f'Past valid-time model section at {lat:.3f}°N, 60–10°W, 0–2000 m; not direct observations.')
def main():
    p=argparse.ArgumentParser(); p.add_argument('feed',choices=['altimetry','mld','section']); p.add_argument('--date',type=dt.date.fromisoformat,default=today()-dt.timedelta(days=3)); p.add_argument('--dataset',default=PHYS)
    p.add_argument('--temperature-dataset'); p.add_argument('--salinity-dataset'); a=p.parse_args()
    try:
        if a.feed=='altimetry': altimetry(a.date)
        elif a.feed=='mld': mld(a.date,a.dataset)
        else:
            if not (a.temperature_dataset and a.salinity_dataset): p.error('Specify exact temperature and salinity dataset IDs from copernicusmarine describe')
            section(a.date,a.temperature_dataset,a.salinity_dataset)
    except Exception as e: status(a.feed,False,str(e)); raise
    else: status(a.feed,True,str(a.date))
if __name__=='__main__': main()
