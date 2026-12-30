"""Reproducible maps with fixed levels, proper projections and atomic publication."""
import numpy as np
import pathlib, tempfile, json, hashlib, re
from figure_style import STYLE,LAYOUT,BG,FG,MUTED,MISSING,setup,thermal,standard_map,static_title,static_footer
from common import MAPS, atomic
def publish(fig,name,reference_period=None,*,observation_date=None,caption=None):
    import matplotlib.pyplot as plt
    MAPS.mkdir(parents=True,exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(suffix='.png',dir=MAPS) as tmp:
            fig.savefig(tmp.name,dpi=150,facecolor=fig.get_facecolor())
            b=pathlib.Path(tmp.name).read_bytes()
            atomic(MAPS/name,b)
            labels=' '.join(t.get_text() for t in fig.texts)
            dates=re.findall(r'\b\d{4}-\d{2}-\d{2}\b',labels)
            atomic(MAPS/(name+'.json'),json.dumps({'style':STYLE,'layout':LAYOUT,'sha256':hashlib.sha256(b).hexdigest(),'observation_date':str(observation_date) if observation_date is not None else (max(dates) if dates else None),'reference_period':reference_period,'caption':caption}).encode())
    finally: plt.close(fig)
def map_field(da,name,title,subtitle,levels,cmap,unit,projection='robinson',extent=None,reference_period=None,*,source,observation_date):
    import cartopy.crs as ccrs
    import cartopy.feature as cfeature
    from cartopy.util import add_cyclic_point
    plt=setup()
    if projection=='spilhaus':
        if not hasattr(ccrs,'Spilhaus'): raise RuntimeError('Spilhaus needs Cartopy 0.25+ and PROJ 9.6+')
        proj=ccrs.Spilhaus()
    elif projection=='orthographic': proj=ccrs.Orthographic(-35,45)
    elif projection=='robinson': proj=ccrs.Robinson()
    else: proj=ccrs.PlateCarree()
    da=da.squeeze(drop=True)
    lat=next(k for k in ('latitude','lat') if k in da.dims)
    lon=next(k for k in ('longitude','lon') if k in da.dims)
    da=da.assign_coords({lon:((da[lon]+180)%360)-180}).sortby(lon).sortby(lat).transpose(lat,lon)
    x=da[lon].values; y=da[lat].values; z=da.values
    if not np.isfinite(z).any(): raise ValueError('No finite cells')
    if extent is None and len(x)>2 and abs(x[-1]-x[0]+np.median(np.diff(x))-360)<1e-2:
        z,x=add_cyclic_point(z,coord=x)
    f=plt.figure(figsize=(11,7)); ax=f.add_axes([.07,.235,.86,.625],projection=proj,facecolor=MISSING)
    if extent: ax.set_extent(extent,crs=ccrs.PlateCarree())
    else: ax.set_global()
    if cmap=='RdBu_r':cmap=thermal()
    p=ax.contourf(x,y,z,levels=levels,cmap=cmap,extend='both',transform=ccrs.PlateCarree(),zorder=2)
    standard_map(ax,ocean=True,scale='50m' if extent else '110m',grid=projection!='spilhaus')
    static_title(f,title)
    cax=f.add_axes([.20,.16,.60,.022])
    cb=f.colorbar(p,cax=cax,orientation='horizontal');cb.set_label(unit)
    static_footer(f,source,observation_date,reference=reference_period.replace('-', '–') if reference_period else None,y=.055,max_height=.095)
    publish(f,name,reference_period,observation_date=observation_date,caption=subtitle+' · Grey land; charcoal = unavailable data.')
def mean_box(da,west=-60,east=-10,south=45,north=65):
    lat=next(k for k in ('latitude','lat') if k in da.dims)
    lon=next(k for k in ('longitude','lon') if k in da.dims)
    a=da.assign_coords({lon:((da[lon]+180)%360)-180})
    a=a.where((a[lon]>=west)&(a[lon]<=east)&(a[lat]>=south)&(a[lat]<=north),drop=True)
    return float(a.weighted(np.cos(np.deg2rad(a[lat]))).mean((lat,lon),skipna=True))
