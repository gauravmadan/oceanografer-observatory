"""Offline scientific/plotting regression tests. Fixtures are never published."""
import datetime as dt, math, tempfile, unittest, os
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
import xarray as xr
import common
from reference_period import monthly_rebase,ice_derived,STANDARD
from oisst_reference import indices,baseline,departure,regional,normalized
import migrate_reference as migration
import scientific_figures as sf

class ReferenceTests(unittest.TestCase):
    def test_rebase_all_dates_and_calendar_months(self):
        rows=[('gistemp_monthly_c',dt.date(y,m,1),m+(y-1990)*.1,'published','native')
              for y in range(1980,2023) for m in range(1,13)]
        new=monthly_rebase(rows)
        self.assertEqual([r[:2] for r in rows],[r[:2] for r in new])
        for m in range(1,13):
            values=[r[2] for r in new if 1991<=r[1].year<=2020 and r[1].month==m]
            self.assertAlmostEqual(sum(values)/30,0,places=12)
        with self.assertRaises(ValueError):monthly_rebase([r for r in rows if r[1]!=dt.date(2000,2,1)])
        annual=[('gistemp_annual_c',dt.date(y,7,1),float(y),'published','native') for y in range(1991,2021)]
        self.assertAlmostEqual(sum(r[2] for r in monthly_rebase(annual)),0)
    def test_seaice_daily_and_leap_day(self):
        start,end=dt.date(1991,1,1),dt.date(2021,1,1)
        raw={start+dt.timedelta(days=i):float((start+dt.timedelta(days=i)).month) for i in range((end-start).days)}
        out=list(ice_derived(raw,'arctic'))
        self.assertEqual(len(out),2*len(raw))
        self.assertTrue(all(abs(v)<1e-12 for k,d,v in out if 'anomaly' in k))
        self.assertEqual(indices(dt.date(2020,2,29)),(58,59))
        self.assertEqual(baseline({'global60':list(range(365))},'global60',dt.date(2020,2,29)),58.5)
    def test_native_grid_alignment_and_missing(self):
        a=xr.DataArray([[1.,2.],[3.,np.nan]],coords={'lat':[45.,55.],'lon':[310.,320.]},dims=['lat','lon'],attrs={'units':'degC'})
        b=normalized(a)-.5;b.attrs['units']='degC'
        with patch('oisst_reference.field',return_value=b):
            z=departure(a,dt.date(2020,1,1))
        np.testing.assert_allclose(z.values,[[.5,.5],[.5,np.nan]],equal_nan=True)
        with patch('oisst_reference.field',return_value=b.assign_coords(lat=[45.1,55.1])):
            with self.assertRaises(ValueError):departure(a,dt.date(2020,1,1))
    def test_migration_preserves_dates_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(common,'STATE',Path(tmp)),patch.object(common,'DB',Path(tmp)/'db.sqlite3'),patch('oisst_reference.table',return_value={'global60':[10.]*365,'spna':[5.]*365}):
            rows=[('gistemp_monthly_c',dt.date(y,m,1),m+float(y),'published','old') for y in range(1991,2021) for m in range(1,13)]
            rows += [('global60_sst_c',dt.date(2020,1,1),12.,'final','raw'),('global60_sst_anomaly_c',dt.date(2020,1,1),4.,'final','old')]
            common.store_rows(rows)
            self.assertTrue(migration.migrate());migration.check();self.assertFalse(migration.migrate())
            with common.conn() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM observation").fetchone()[0],len(rows))
                self.assertAlmostEqual(c.execute("SELECT value FROM observation WHERE series='global60_sst_anomaly_c'").fetchone()[0],2.)
                self.assertEqual(c.execute("SELECT quality FROM observation WHERE series='global60_sst_anomaly_c'").fetchone()[0],'final')
                self.assertAlmostEqual(c.execute("SELECT avg(value) FROM observation WHERE series='gistemp_monthly_c'").fetchone()[0],0)
    def test_publication_no_annual_overlay_and_wordmark(self):
        meta={'id':'era5_pulse_global_anomaly_c','title':'Daily global air temperature anomaly','definition':'Daily, 1991–2020','unit':'°C','section':'climate','source':'Fixture','quality':'Published'}
        dates=pd.date_range('2000-01-01','2003-12-31',freq='D')
        s=pd.Series(np.sin(np.arange(len(dates))/100),index=dates)
        with patch.object(sf,'write',side_effect=lambda f,*args:f) as write:
            f=sf.timeseries(meta,s,Path('.'))
            self.assertTrue(f.artists)
            self.assertFalse(any('annual mean' in line.get_label().lower() for line in f.axes[0].lines))
            sf.plt.close(f)
            f=sf.seasonal(meta,s,Path('.'))
            from matplotlib.collections import PolyCollection
            self.assertFalse(any(isinstance(x,PolyCollection) for x in f.axes[0].collections))
            self.assertTrue(any(l.get_label()=='2000–2002 (3 yr)' for l in f.axes[0].lines))
            self.assertTrue(any(l.get_label()=='2003' for l in f.axes[0].lines))
            sf.plt.close(f)
    def test_publication_typography_and_footer_geometry(self):
        from matplotlib import font_manager
        from figure_style import publication_font,publication_footer
        for weight,file in [('normal','Montserrat-Regular.otf'),('bold','Montserrat-Bold.otf')]:
            self.assertEqual(Path(font_manager.findfont(publication_font(12,weight))).name,file)
        for size in [(12,7),(8,8.5),(13.2,6.5)]:
            f=sf.plt.figure(figsize=size)
            left,mark=publication_footer(f,[
                ('DATA: Copernicus Climate Change Service / ECMWF (preliminary ERA5)',9.5,sf.FG,'normal'),
                ('SOURCE: pulse.climate.copernicus.eu',9,sf.MUTED,'normal'),
                ('Latest observation: 2026-11-27 | Reference: 1991–2020 | σ₀, m³, °C | no gap filling',8.8,sf.MUTED,'normal'),
            ])
            f.canvas.draw()
            r=f.canvas.get_renderer()
            a,b=left.get_window_extent(r),mark.get_window_extent(r)
            self.assertAlmostEqual((a.y0+a.y1)/2,(b.y0+b.y1)/2,places=5)
            self.assertLess(a.x1,b.x0)
            self.assertGreaterEqual(a.y0,0)
            self.assertGreaterEqual(b.y0,0)
            self.assertLess(b.x1,f.bbox.width)
            self.assertGreater(b.width/f.bbox.width,.24)
            self.assertLess(a.y1,f.bbox.height*.15)
            sf.plt.close(f)
    def test_decade_lines_are_individual_years_and_keep_gaps(self):
        meta={'id':'era5_pulse_global_anomaly_c','title':'Daily anomaly','definition':'Fixture','unit':'°C','section':'climate','source':'Fixture'}
        dates=pd.date_range('1990-01-01','2013-06-01',freq='D')
        s=pd.Series(dates.year.astype(float)-1990,index=dates)
        s=s.drop(pd.to_datetime(['1990-01-01','1991-01-01','1992-01-01']))
        with patch.object(sf,'write',side_effect=lambda f,*args:f):
            f=sf.seasonal(meta,s,Path('.'))
            lines={l.get_gid():l for l in f.axes[0].lines if l.get_gid()}
            self.assertEqual(set(lines),{f'year-{y}' for y in range(1990,2014)})
            self.assertEqual(lines['year-1990'].get_color(),sf.DECADES[1990])
            self.assertEqual(lines['year-1999'].get_color(),sf.DECADES[1990])
            self.assertEqual(lines['year-2000'].get_color(),sf.DECADES[2000])
            self.assertEqual(lines['year-2012'].get_color(),sf.DECADES[2010])
            self.assertEqual(lines['year-2013'].get_color(),sf.RED)
            self.assertTrue(np.isnan(lines['year-1990'].get_ydata()[0]))
            self.assertAlmostEqual(lines['year-1990'].get_ydata()[1],0.)
            self.assertAlmostEqual(lines['year-1999'].get_ydata()[1],9.)
            self.assertTrue(np.isnan(lines['year-2013'].get_ydata()[-1]))
            labels=[t.get_text() for t in f.axes[0].get_legend().texts]
            self.assertEqual(labels.count('1990s'),1)
            self.assertEqual(labels.count('2000s'),1)
            self.assertIn('2010–2012 (3 yr)',labels)
            sf.plt.close(f)

if __name__=='__main__':unittest.main()
