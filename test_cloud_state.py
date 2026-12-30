"""Offline checkpoint fault, deduplication and rollback tests. No credentials or network."""
import datetime as dt, hashlib, json, sqlite3, tempfile, unittest
from pathlib import Path
import cloud_state as s
class Fake:
    def __init__(self):self.objects={};self.uploaded=0
    def get(self,k,optional=False):
        if optional and k not in self.objects:return None,None
        b,_=self.objects[k];return b,s.sha_bytes(b)
    def put(self,k,b,etag=None,create=False):
        if create and k in self.objects:raise RuntimeError('conflict')
        if etag and self.get(k)[1]!=etag:raise RuntimeError('conflict')
        self.objects[k]=(b,dt.datetime.now(dt.timezone.utc))
    def exists(self,k,e):
        if k not in self.objects:return False
        b,_=self.objects[k];return len(b)==e['size'] and s.sha_bytes(b)==e['sha256']
    def upload(self,k,p,e):
        b=p.read_bytes();assert s.sha_bytes(b)==e['sha256'];self.put(k,b,create=True);self.uploaded+=1
    def download(self,k,p,e):
        b,_=self.objects[k]
        if len(b)!=e['size'] or s.sha_bytes(b)!=e['sha256']:raise ValueError('checksum mismatch')
        p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
    def listing(self):
        for k,(b,ts) in self.objects.items():
            if k.startswith(s.PREFIX):yield {'Key':k,'Size':len(b),'LastModified':ts}
    def delete(self,k):del self.objects[k]
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.project=self.root/'source';self.project.mkdir();self.state=self.project/'private';self.state.mkdir();(self.state/'cache').mkdir();(self.state/'cache/a.nc').write_bytes(b'old data')
        (self.project/'config.json').write_text(json.dumps({'enabled':['gfs'],'approved_providers':['rapid'],'public_studies':[],'sst_days':30,'website_root':'/Users/local'}))
        db=self.state/'observations.sqlite3';self.db=sqlite3.connect(db);self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE observation(series TEXT, observed_at TEXT, value REAL)');self.db.execute("INSERT INTO observation VALUES('rapid_amoc_sv','2024-11-01',17.1)");self.db.commit()
        self.store=Fake()
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def test_seed_restore_save_dedupe_and_conflict(self):
        (self.state/'cache/credentials.json').write_text('private')
        p=s.seed(self.store,self.project,self.state);self.assertEqual(self.store.uploaded,3)
        with self.assertRaises(ValueError):s.seed(self.store,self.project,self.state)
        other=self.root/'runner';other.mkdir();s.restore(self.store,other)
        self.assertEqual(s.validate_db(other/'private/observations.sqlite3'),1)
        self.assertFalse((other/'private/cache/credentials.json').exists())
        self.assertIsNone(json.loads((other/'config.json').read_text())['website_root'])
        (other/'private/cache/a.nc').write_bytes(b'new')
        p2=s.save(self.store,other);self.assertEqual(len(p2['refs']),2);self.assertEqual(p2['refs'][1],p['refs'][0])
        self.assertGreaterEqual(self.store.uploaded,4);self.assertLessEqual(self.store.uploaded,5)
        with self.assertRaises(RuntimeError):s.save(self.store,other)
        third=self.root/'fresh';third.mkdir();s.restore(self.store,third)
        n=self.store.uploaded;s.save(self.store,third);self.assertLessEqual(self.store.uploaded,n+1)
    def test_corrupt_restore(self):
        p=s.seed(self.store,self.project,self.state);m=s.load_manifest(self.store,p['refs'][0]);k=s.blob_key(m['files']['private/cache/a.nc']['sha256'])
        self.store.objects[k]=(b'broken',dt.datetime.now(dt.timezone.utc));other=self.root/'runner';other.mkdir()
        with self.assertRaises(ValueError):s.restore(self.store,other)
        self.assertFalse((other/'.cloud-restore.json').exists())
    def test_gc_scope(self):
        p=s.seed(self.store,self.project,self.state);_,etag=s.pointer(self.store);old=dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=3)
        orphan=s.blob_key('a'*64);self.store.objects[orphan]=(b'x',old);outside='other-folder/user-data';self.store.objects[outside]=(b'x',old)
        q=s.blob_key('b'*64);self.store.objects[q]=(b'y',dt.datetime.now(dt.timezone.utc));self.assertEqual(s.prune(self.store,p,etag),1)
        self.assertNotIn(orphan,self.store.objects);self.assertIn(outside,self.store.objects);self.assertIn(q,self.store.objects)
        s.load_manifest(self.store,p['refs'][0])
    def test_replaced_png_survives_48_hours_then_is_pruned(self):
        now=dt.datetime(2026,12,30,18,tzinfo=dt.timezone.utc)
        # A long-lived PNG (uploaded weeks ago) is only retired when replaced.
        p=s.seed(self.store,self.project,self.state)
        old_manifest=s.load_manifest(self.store,p['refs'][0])
        pngs=[]
        base=now-dt.timedelta(days=30)
        for i in range(6):
            content=f'fixture-png-{i}'.encode()
            blob=s.blob_key(s.sha_bytes(content))
            self.store.objects[blob]=(content,base)
            pngs.append(blob)
        # Six generations at 12-hour spacing: current and last four
        # replacements (exactly 48h-old retirement is eligible).
        refs=[]
        for i in range(6):
            t=now-dt.timedelta(hours=12*i)
            files=dict(old_manifest['files'])
            h=pngs[i].split('/')[-1]
            files['private/maps/ice-arctic.png']={'sha256':h,'size':len(self.store.objects[pngs[i]][0])}
            body=s.canonical({'schema':1,'created':t.isoformat(),'files':files})
            ref={'id':t.strftime('%Y%m%dT%H%M%SZ')+'-'+f'{i:012x}','sha256':s.sha_bytes(body)}
            self.store.objects[s.manifest_key(ref)]=(body,t)
            refs.append(ref)
        p={'schema':1,'refs':refs}
        self.store.put(s.POINTER,s.canonical(p))
        _,etag=s.pointer(self.store)
        # At 18 UTC, the fourth-oldest generation was just retired 36h ago,
        # the fifth-oldest 48h ago. Shared data always stays live.
        kept,tag=s.expire_retired(self.store,p,etag,now)
        self.assertEqual(kept['refs'],refs[:5])
        s.prune(self.store,kept,tag,now)
        self.assertTrue(all(k in self.store.objects for k in pngs[:5]))
        self.assertNotIn(pngs[5],self.store.objects)
        self.assertIsNotNone(s.load_manifest(self.store,kept['refs'][0]))
        # With no new data, the cleanup still retires the now-expired refs;
        # the current image and every scientific file in the current manifest remain.
        late=now+dt.timedelta(hours=48)
        kept,tag=s.expire_retired(self.store,kept,tag,late)
        self.assertEqual(kept['refs'],refs[:1])
        s.prune(self.store,kept,tag,late)
        self.assertIn(pngs[0],self.store.objects)
        self.assertFalse(any(k in self.store.objects for k in pngs[1:]))
        self.assertTrue(all(s.blob_key(e['sha256']) in self.store.objects for e in old_manifest['files'].values()))

    def test_stale_pointer_never_prunes(self):
        p=s.seed(self.store,self.project,self.state);_,tag=s.pointer(self.store)
        old=dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=7)
        orphan=s.blob_key('c'*64);self.store.objects[orphan]=(b'x',old)
        with self.assertRaises(RuntimeError):s.prune(self.store,p,'stale-etag')
        self.assertIn(orphan,self.store.objects)

    def test_reject_paths(self):
        for rel in ['../config.json','private/cache/../a.nc','/private/cache/a.nc','private/cache/.env','private/cache/cds-api-key.txt','private/other.nc']:
            self.assertFalse(s.valid_rel(rel),rel)
        self.assertTrue(s.valid_rel('private/cache/a.nc'))
if __name__=='__main__':unittest.main()
