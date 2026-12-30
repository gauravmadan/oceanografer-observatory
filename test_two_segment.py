"""Offline scientific and publication regression tests. No production DB or credentials."""
import datetime as dt,os,tempfile,unittest,json,hashlib
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
import xarray as xr
TEST=tempfile.TemporaryDirectory(prefix='observatory-operational-test-')
os.environ['OBSERVATORY_STATE']=str(Path(TEST.name)/'state')
import operational_ocean as o
import operational_gfs as g
from common import conn,store_rows,status
from catalog import SERIES,MAPS
from segments import series_segments,period_kind
from publish import dbseries,health,map_entry,build
from settings import JOBS
from update import command
from figure_style import STYLE

def fixture(value=10.,salinity=34.):
    dims=('depth','lat','lon')
    coords={'depth':[.5,100,500,700,1000,1500,2000,2100],'lat':[45.,55.,65.],'lon':[-60.,-35.,-10.]}
    t=xr.DataArray(np.full((8,3,3),value),dims=dims,coords=coords,attrs={'units':'degrees_C'})
    s=xr.full_like(t,salinity);s.attrs={'units':'1e-3'}
    return o.normalized(t,'thetao'),o.normalized(s,'so')

class TwoSegment(unittest.TestCase):
    def setUp(self):
        with conn() as c:c.execute('DELETE FROM observation');c.execute('DELETE FROM update_status')
    def test_catalog_and_segments(self):
        for key in SERIES:self.assertTrue(series_segments(key))
        self.assertEqual(series_segments('rapid_amoc_sv'),['archive'])
        self.assertEqual(series_segments('glorys_spna_sss_monthly'),['archive'])
        self.assertEqual(series_segments('op_spna_so_0m'),['operational'])
        self.assertEqual(series_segments('arctic_ice_extent_mkm2'),['operational','archive'])
        self.assertEqual(period_kind('rapid_amoc_sv'),'release')
        self.assertEqual(period_kind('glorys_spna_sss_monthly'),'monthly')
        self.assertTrue({'gfs','ostia','operational-ocean','operational-departure'}<=JOBS)
        self.assertIn('--no-departure',command('gfs',{'approved_providers':['noaa'],'sst_days':7,'marine_mld_dataset':'fixture'}))
    def test_argo_only_mode(self):
        with patch.dict(os.environ):
            from cloud_run import choose
        cfg={'enabled':['pulse','argo','gfs'],'approved_providers':['rapid']}
        self.assertEqual(choose(cfg,'argo-only'),['argo'])
        self.assertEqual(choose(cfg,'historical'),['rapid-release'])
        with self.assertRaises(ValueError):choose({'enabled':['gfs'],'approved_providers':[]},'argo-only')
    def test_twice_daily_schedule_historical_only_monday_morning(self):
        from cloud_run import choose
        cfg={'enabled':['gfs','pulse','ocean-history'],'approved_providers':['rapid']}
        monday=dt.date(2026,12,28)
        self.assertIn('ocean-history',choose(cfg,'auto',monday,'0 6 * * *'))
        self.assertIn('rapid-release',choose(cfg,'auto',monday,'0 6 * * *'))
        self.assertEqual(choose(cfg,'auto',monday,'0 18 * * *'),['gfs','pulse'])
        self.assertEqual(choose(cfg,'auto',monday+dt.timedelta(days=1),'0 6 * * *'),['gfs','pulse'])
    def test_gfs_index(self):
        d=dt.date(2026,12,27)
        idx=b'579:100:d=2026122700:TMP:surface:anl:\n580:200:d=2026122700:TMP:2 m above ground:anl:\n581:444:d=2026122700:RH:2 m above ground:anl:\n'
        self.assertEqual(g.field_range(idx,d,0),(200,443))
        with self.assertRaises(ValueError):g.field_range(idx,d,6)
        with self.assertRaises(ValueError):g.field_range(idx+b'582:500:d=2026122700:TMP:2 m above ground:anl:\n',d,0)
    def test_heat_freshwater_and_density(self):
        t,s=fixture()
        metrics,digest=o.diagnose(t,s)
        area=6371000.**2*(np.sin(np.deg2rad(65))-np.sin(np.deg2rad(45)))*np.deg2rad(50)
        self.assertAlmostEqual(metrics['op_spna_ohc_0_2000m_zj'],area*2000*1025*3990*10/1e21)
        self.assertAlmostEqual(metrics['op_spna_fwc_0_1000m_km3'],area*1000/35/1e9)
        self.assertAlmostEqual(metrics['op_spna_thetao_1000m'],10.)
        self.assertTrue(24<metrics['op_spna_sigma0_500m']<29)
        self.assertTrue(33<metrics['op_spna_sigma2_500m']<39)
        self.assertEqual(len(digest),64)
        self.assertEqual(len(metrics),24)
        s[0,0,0]=np.nan
        with self.assertRaises(ValueError):o.diagnose(t,s)
    def test_partial_bottom_and_depth(self):
        t,s=fixture()
        t[2:,0,0]=np.nan;s[2:,0,0]=np.nan
        metrics,_=o.diagnose(t,s)
        self.assertLess(metrics['op_spna_ohc_0_2000m_zj'],o.diagnose(*fixture())[0]['op_spna_ohc_0_2000m_zj'])
        self.assertAlmostEqual(float(o.at_depth(t,100)[0,0]),10.)
        self.assertEqual(o.layer_thickness(t.depth,700).sum(),700.)
    def test_revision_and_no_duplicate_download(self):
        from contextlib import contextmanager
        day=dt.date(2026,12,27);t,s=fixture()
        @contextmanager
        def fields(dataset,var,*args,**kwargs):
            base=t if var=='thetao' else s
            yield base.expand_dims(time=[pd.Timestamp(day)]).to_dataset(name=var)
        with patch.object(o,'CACHE',Path(TEST.name)/'ocean-cache'),patch.object(o,'today',return_value=day+dt.timedelta(days=1)),patch.object(o,'open_field',side_effect=fields),patch.object(o,'depth_panels'),patch.object(o,'diagnose',wraps=o.diagnose) as diag:
            self.assertFalse(o.collect(1,sections=False));self.assertEqual(diag.call_count,1)
            self.assertFalse(o.collect(1,sections=False));self.assertEqual(diag.call_count,1)
            with conn() as c:self.assertEqual(c.execute('SELECT count(*) FROM observation').fetchone()[0],24)
    def test_snapshot_provenance_approval_and_health(self):
        d=dt.date(2020,1,1)
        store_rows([('gfs_global_t2m_c',d,13.,'analysis four UTC cycles','fixture'),('gfs_global_departure_c',d,0.5,'cross-product departure','fixture'),('op_spna_so_0m',d,34.,'operational provisional','fixture'),('rapid_amoc_sv',d,17.,'released','fixture'),('private_unapproved',d,900.,'published','fixture')])
        status('gfs',False,'PRIVATE_TOKEN')
        only=dbseries({'noaa'})
        self.assertEqual([s['id'] for s in only],['gfs_global_t2m_c'])
        allseries=dbseries({'noaa','era5','cmems','rapid'})
        self.assertEqual(len(allseries),4)
        self.assertEqual(next(s for s in allseries if s['id']=='rapid_amoc_sv')['segments'],['archive'])
        self.assertNotIn('PRIVATE_TOKEN',json.dumps(health({'noaa'})))
        self.assertEqual(health({'noaa'})[0]['state'],'check_failed')
        root=Path(TEST.name)/'map-fixture';root.mkdir(exist_ok=True)
        b=b'\x89PNG\r\n\x1a\n'+b'fixture'
        name='gfs-departure-robinson.png';(root/name).write_bytes(b)
        (root/(name+'.json')).write_text(json.dumps({'style':STYLE,'sha256':hashlib.sha256(b).hexdigest(),'date':'2020-01-01','caption':'fixture'}))
        self.assertIsNone(map_entry(name,MAPS[name],{'noaa'},Path(TEST.name)/'public',root))
        entry=map_entry(name,MAPS[name],{'noaa','era5'},Path(TEST.name)/'public',root)
        self.assertEqual(entry['segments'],['operational'])
        self.assertEqual(entry['caption'],'fixture')
from test_argo_gdac import ArgoCacheTests, ArgoScientificTests
if __name__=='__main__':unittest.main()

