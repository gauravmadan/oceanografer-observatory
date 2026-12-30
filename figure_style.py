"""Original Oceanografer publication theme. Same conventions for maps and series."""
import numpy as np
from pathlib import Path
STYLE='oceanografer-figures-r2'
LAYOUT='montserrat-footer-v2'  # Presentation only; historical valid maps remain eligible.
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
FONT_DIR=Path(__file__).resolve().parent/'fonts'
PUBLICATION_FONT='Montserrat'
_fonts_registered=False
def register_fonts():
    """Register the bundled static faces without relying on runner system fonts."""
    global _fonts_registered
    if _fonts_registered:return
    from matplotlib import font_manager
    paths=[FONT_DIR/f'Montserrat-{style}.otf' for style in ('Regular','Bold')]
    for p in paths:
        if not p.is_file():raise FileNotFoundError(f'Missing publication font: {p}')
    # Prefer exactly the version shipped with this project, even on a Mac or
    # runner that also has Montserrat installed. addfont clears lookup caches.
    manager=font_manager.fontManager
    manager.ttflist[:]=[entry for entry in manager.ttflist if entry.name!=PUBLICATION_FONT]
    for p in paths:manager.addfont(p)
    _fonts_registered=True
def publication_font(size,weight='normal'):
    from matplotlib.font_manager import FontProperties
    register_fonts()
    return FontProperties(family=[PUBLICATION_FONT,'DejaVu Sans'],size=size,weight=weight)
def setup():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    register_fonts()
    plt.rcParams.update({'font.family':[PUBLICATION_FONT,'DejaVu Sans'],'mathtext.fontset':'dejavusans','figure.facecolor':BG,'axes.facecolor':BG,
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

def wrap_pixels(fig,text,points,weight='normal',width=.845):
    """Wrap to the actual Montserrat glyph widths, including long source URLs."""
    prop=publication_font(points,weight)
    renderer=fig.canvas.get_renderer()
    target=fig.bbox.width*width
    def measure(s):return renderer.get_text_width_height_descent(s,prop,False)[0]
    lines=[]
    for paragraph in str(text).splitlines() or ['']:
        current=''
        for word in paragraph.split():
            trial=(current+' '+word).strip()
            if measure(trial)<=target:
                current=trial;continue
            if current:lines.append(current);current=''
            # Break an unusually long unspaced identifier rather than overflow.
            if measure(word)>target:
                part=''
                for char in word:
                    if part and measure(part+char)>target:
                        lines.append(part);part=''
                    part+=char
                current=part
            else:current=word
        if current:lines.append(current)
    return '\n'.join(lines)

def wordmark(fig,x=.96,y=.075,size=23):
    """Website's tracked IBM Plex Mono mark, anchored at its vertical centre."""
    from matplotlib.offsetbox import TextArea, HPacker, AnchoredOffsetbox
    from matplotlib.font_manager import FontProperties
    font=FONT_DIR/'IBMPlexMono-Medium.ttf'
    if not font.is_file():raise FileNotFoundError('Missing bundled website wordmark font')
    prop=FontProperties(fname=font,size=size)
    chars=[TextArea(c,textprops=dict(fontproperties=prop,
                     color='#D08A3C' if c=='.' else '#DCEBEC')) for c in 'OCEANOGRAFER.']
    mark=HPacker(children=chars,align='baseline',pad=0,sep=size*.22)
    box=AnchoredOffsetbox(loc='center right',child=mark,frameon=False,pad=0,borderpad=0,
                         bbox_to_anchor=(x,y),bbox_transform=fig.transFigure)
    box.set_gid('oceanografer-wordmark');fig.add_artist(box)
    return box

def publication_footer(fig,entries,xleft=.105,xright=.96,y=.075,max_height=.115):
    """Compact, left-aligned provenance and a prominent right-hand brand.

    Both boxes share their vertical midpoint. Measure their extents rather
    than estimating with character counts; wrap long details on narrow maps.
    The caller reserves the footer band outside the plotting area.
    """
    from matplotlib.offsetbox import TextArea, VPacker, AnchoredOffsetbox
    renderer=fig.canvas.get_renderer()
    area=xright-xleft
    size=23*min(1,fig.get_figwidth()/12)
    mark=wordmark(fig,xright,y,size)
    # Leave a consistent gutter between the provenance and brand.
    mark_width=mark.get_window_extent(renderer).width/fig.bbox.width
    left_width=area-mark_width-.035
    if left_width<.30:raise ValueError('Publication footer is too narrow')
    for scale in (1.,.95,.9,.85,.8,.75):
        items=[TextArea(wrap_pixels(fig,text,pt*scale,weight,width=left_width),
                textprops=dict(fontproperties=publication_font(pt*scale,weight),
                               color=color,linespacing=1.05,ha='left'))
                for text,pt,color,weight in entries if text]
        stack=VPacker(children=items,align='left',pad=0,sep=1.2)
        left=AnchoredOffsetbox(loc='center left',child=stack,frameon=False,pad=0,borderpad=0,
                              bbox_to_anchor=(xleft,y),bbox_transform=fig.transFigure)
        left.set_figure(fig)
        extent=left.get_window_extent(renderer)
        if extent.height<=fig.bbox.height*max_height and extent.x1<mark.get_window_extent(renderer).x0:break
    else:raise ValueError('Publication footer text exceeds reserved band')
    left.set_gid('oceanografer-provenance');fig.add_artist(left)
    return left,mark


def static_title(fig,title,x=.055,right=.945,y=.95,points=20):
    """One concise title, wrapped against the actual figure width."""
    text=wrap_pixels(fig,title,points,'bold',width=right-x)
    for size in (points,points-2,points-4):
        text=wrap_pixels(fig,title,size,'bold',width=right-x)
        if '\n' not in text or size==points-4:break
    return fig.text(x,y,text,fontsize=size,weight='bold',ha='left',va='top',linespacing=1.05)

def static_footer(fig,source,period,reference=None,extra=None,xleft=.055,xright=.945,y=.065,max_height=.10):
    """Minimal standalone provenance, with longer explanations in the caption."""
    entries=[('DATA: '+source,9.5,FG,'normal'),
             ('PERIOD: '+str(period),9,MUTED,'normal')]
    if reference:entries.append(('REFERENCE: '+reference,8.8,MUTED,'normal'))
    if extra:entries.append((extra,8.8,MUTED,'normal'))
    return publication_footer(fig,entries,xleft,xright,y,max_height)
