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
            self.assertTrue(any('Historical range' in x.get_label() for x in f.axes[0].collections))
            self.assertTrue(any(l.get_label()=='2003' for l in f.axes[0].lines))
            sf.plt.close(f)

if __name__=='__main__':unittest.main()
