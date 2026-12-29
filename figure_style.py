"""Original Oceanografer publication theme. Same conventions for maps and series."""
import numpy as np
STYLE='oceanografer-figures-r2'
BG='#101214'
FG='#f4f3f0'
MUTED='#b6bbc0'
GRID='#343a40'
LAND='#85888b'
COAST='#f0f0e9'
MISSING='#343940'
OCEAN='#0d2337'
BLUE='#64b8dc'
RED='#ff7569'
GOLD='#ffd166'
TEAL='#52c7b7'
PURPLE='#a98be3'
DECADES={1940:'#B7A1DF',1950:'#847DE6',1960:'#5C99E8',1970:'#55C4E3',1980:'#42C8AE',1990:'#8BD178',2000:'#C4DA66',2010:'#FFD166',2020:'#F4A35D'}
def setup():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.family':'DejaVu Sans','figure.facecolor':BG,'axes.facecolor':BG,
        'savefig.facecolor':BG,'text.color':FG,'axes.labelcolor':FG,'axes.edgecolor':'#8d9397',
        'xtick.color':MUTED,'ytick.color':MUTED,'font.size':11,'axes.titlesize':15,
        'axes.titleweight':'normal','axes.spines.top':False,'axes.spines.right':False,
        'axes.axisbelow':True,'grid.color':GRID,'grid.linewidth':.6,'legend.facecolor':BG,
        'legend.edgecolor':'none','legend.labelcolor':FG,'legend.frameon':False})
    return plt
def thermal():
    from matplotlib.colors import LinearSegmentedColormap
    # Symmetric mapping around neutral; distinct negative and positive ends.
    c=LinearSegmentedColormap.from_list('oceanografer_thermal',['#233c84','#3b79bc','#91c4df','#f2f0e7','#f0b184','#dc6357','#882e45'],N=256)
    c.set_bad((0,0,0,0));return c
def ice_cmap():
    from matplotlib.colors import LinearSegmentedColormap
    c=LinearSegmentedColormap.from_list('oceanografer_ice',[OCEAN,'#245382','#4e92bb','#a8d6e5','#f9faf9'],N=256)
    c.set_bad((0,0,0,0));return c
def standard_map(ax, ocean=True, grid=True, scale='110m'):
    """Land above data for marine plots, coastlines always above data."""
    import cartopy.feature as cf
    if ocean:ax.add_feature(cf.LAND.with_scale(scale),facecolor=LAND,edgecolor='none',zorder=5)
    if grid:
        import cartopy.crs as ccrs
        ax.gridlines(crs=ccrs.PlateCarree(),linewidth=.45,color=COAST,alpha=.28,linestyle=':',zorder=4)
    ax.coastlines(scale,linewidth=.55,color=COAST if ocean else '#31383e',zorder=6)
    ax.spines['geo'].set_visible(True);ax.spines['geo'].set_edgecolor('#899095');ax.spines['geo'].set_linewidth(.7)
def polar_extent(ax,hemisphere,edge=45):
    """Limit exact projected circle; no global bounding-box distortion."""
    import cartopy.crs as ccrs
    from matplotlib.path import Path
    if hemisphere not in ('north','south'):raise ValueError('Unknown hemisphere')
    sign=1 if hemisphere=='north' else -1
    lon=float(ax.projection.proj4_params.get('lon_0',0))
    x,y=ax.projection.transform_point(lon,sign*edge,ccrs.PlateCarree())
    radius=float(np.hypot(x,y))
    if not np.isfinite(radius) or radius<=0:raise ValueError('Invalid polar radius')
    ax.set_xlim(-radius,radius);ax.set_ylim(-radius,radius)
    phi=np.linspace(0,2*np.pi,361)
    ax.set_boundary(Path(np.c_[.5+.5*np.cos(phi),.5+.5*np.sin(phi)],closed=True),transform=ax.transAxes)

def wordmark(fig,x=.96,y=.025):
    """Website wordmark: mono capitals, tracked, amber full stop on dark ground."""
    from matplotlib.offsetbox import TextArea, HPacker, AnchoredOffsetbox
    from matplotlib import font_manager
    from pathlib import Path
    font=Path(__file__).resolve().parent/'fonts'/'IBMPlexMono-Medium.ttf'
    if not font.is_file():raise FileNotFoundError('Missing bundled website wordmark font')
    prop=font_manager.FontProperties(fname=font, size=11)
    size=11
    chars=[TextArea(c,textprops=dict(fontproperties=prop,
                     color='#D08A3C' if c=='.' else '#DCEBEC')) for c in 'OCEANOGRAFER.']
    mark=HPacker(children=chars,align='baseline',pad=0,sep=size*.22)
    box=AnchoredOffsetbox(loc='lower right',child=mark,frameon=False,pad=0,borderpad=0,
                         bbox_to_anchor=(x,y),bbox_transform=fig.transFigure)
    fig.add_artist(box)
    return box
