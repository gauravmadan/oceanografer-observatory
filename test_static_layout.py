"""Synthetic-only layout regression tests; no upstream data or coastline download."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import xarray as xr
from matplotlib.colors import BoundaryNorm, Normalize
import figure_style as fs
import spatial
import operational_ocean as oo
import operational_gfs as gfs

class LayoutTests(unittest.TestCase):
    def verify(self,fig):
        fig.canvas.draw()
        r=fig.canvas.get_renderer()
        boxes={a.get_gid():a.get_window_extent(r) for a in fig.artists if a.get_gid()}
        a,b=boxes['oceanografer-provenance'],boxes['oceanografer-wordmark']
        self.assertAlmostEqual((a.y0+a.y1)/2,(b.y0+b.y1)/2,places=5)
        self.assertLess(a.x1,b.x0)
        self.assertGreaterEqual(min(a.y0,b.y0),0)
        self.assertLessEqual(b.x1,fig.bbox.width)
        for ax in fig.axes:
            bounds=ax.get_tightbbox(r)
            if bounds is not None:
                self.assertFalse(a.overlaps(bounds),f'Footer overlaps axis: {bounds}, {a}')
                self.assertFalse(b.overlaps(bounds),f'Wordmark overlaps axis: {bounds}, {b}')
        fs.setup().close(fig)

    def test_ice_background_and_footer(self):
        fs.setup()
        xy=np.linspace(-2e6,2e6,15)
        a=xr.DataArray(np.tile(np.linspace(0,100,15),(15,1)),dims=('y','x'),coords={'y':xy,'x':xy})
        with tempfile.TemporaryDirectory() as tmp,patch.object(spatial,'standard_map'),patch.object(spatial,'atomic_figure',side_effect=lambda f,p:self.verify(f)) as save:
            spatial._render_projections('ice',[('north',a),('south',a)],dt.date(2026,1,1),'Fixture','Fixture','Fixture','%',np.linspace(0,100,11),fs.ice_cmap(),Normalize(0,100),Path(tmp))
            self.assertEqual(save.call_count,2)

    def test_ocean_panels_and_sections(self):
        z=[.5,100,500,1000,1500,2000,2100]
        y=np.linspace(45,65,5)
        x=np.linspace(-60,-10,6)
        coords={'depth':z,'lat':y,'lon':x}
        a=xr.DataArray(np.broadcast_to(np.linspace(12,3,len(z))[:,None,None],(len(z),len(y),len(x))).copy(),dims=('depth','lat','lon'),coords=coords)
        b=xr.full_like(a,35.)
        day=dt.date(2026,1,1)
        with tempfile.TemporaryDirectory() as tmp,patch.object(oo,'MAPS',Path(tmp)),patch.object(oo,'standard_map'),patch.object(oo,'figure_save',side_effect=lambda f,*args:self.verify(f)) as save:
            oo.depth_panels(a,'thetao',day)
            oo.depth_panels(a,'thetao',day,departure=True)
            oo.section(50,day,(a,b))
            self.assertEqual(save.call_count,3)

if __name__=='__main__':unittest.main()
