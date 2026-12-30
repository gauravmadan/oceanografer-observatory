"""Private R2 checkpoints. Immutable hashed blobs, atomic manifest pointer, no secrets in Git."""
import argparse, contextlib, datetime as dt, fcntl, getpass, hashlib, json, os, re, sqlite3, tempfile, uuid
from pathlib import Path, PurePosixPath
PREFIX='observatory-v1/'
POINTER=PREFIX+'current.json'
LIMIT=8_000_000_000 # conservative namespace-only budget, not a provider billing cap
MAX_MANIFEST=16_000_000
RETENTION=dt.timedelta(hours=48)
MAX_REFS=512  # Guard corrupt metadata; routine twice-daily runs need about five refs.
HEX=re.compile(r'[0-9a-f]{64}')
ID=re.compile(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}')
SUFFIXES={'.nc','.nc4','.cdf','.grib','.grib2','.grb','.grb2','.csv','.txt','.json','.html','.htm','.png','.sha256','.zip','.gz','.parquet','.npz','.npy','.dat'}
BAD=re.compile(r'(^|[._-])(credentials?|password|secret|token|api[-_]?key|env)([._-]|$)',re.I)
def canonical(o):return json.dumps(o,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
def sha_bytes(b):return hashlib.sha256(b).hexdigest()
def sha_file(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(4*1024*1024),b''):h.update(b)
    return h.hexdigest()
def manifest_key(ref):return PREFIX+'manifests/'+ref['id']+'.json'
def blob_key(h):return PREFIX+'blobs/'+h
def no_symlink(p):
    if p.is_symlink():raise ValueError('Refusing symlink in state path')
def valid_rel(rel):
    p=PurePosixPath(rel)
    if p.is_absolute() or str(p)!=rel or any(x in ('.','..','') or x.startswith('.') or BAD.search(x) for x in p.parts):return False
    if rel in ('config.json','private/observations.sqlite3','private/cloud-diagnostics.txt'):return True
    return len(p.parts)>=3 and p.parts[:2] in (('private','cache'),('private','maps')) and p.suffix.lower() in SUFFIXES
def validate_ref(r):
    if not isinstance(r,dict) or not ID.fullmatch(str(r.get('id',''))) or not HEX.fullmatch(str(r.get('sha256',''))):raise ValueError('Malformed checkpoint reference')
def validate_manifest(m):
    if m.get('schema')!=1 or not isinstance(m.get('files'),dict):raise ValueError('Invalid manifest schema')
    if not {'config.json','private/observations.sqlite3'}<=m['files'].keys():raise ValueError('Checkpoint missing config/database')
    total=0
    for rel,entry in m['files'].items():
        if not valid_rel(rel) or not isinstance(entry,dict) or not HEX.fullmatch(str(entry.get('sha256',''))) or type(entry.get('size')) is not int or not 0<=entry['size']<=5_000_000_000:raise ValueError('Unsafe manifest entry')
        total+=entry['size']
    if total>LIMIT:raise ValueError('Checkpoint exceeds configured size budget')
def validate_db(p):
    if not p.is_file():raise ValueError('Observations database missing')
    with contextlib.closing(sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)) as c:
        if c.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('SQLite integrity check failed')
        n=c.execute('SELECT count(*) FROM observation').fetchone()[0]
        rapid=c.execute("SELECT count(*) FROM observation WHERE series LIKE 'rapid_amoc_%'").fetchone()[0]
        if not n or not rapid:raise ValueError('Database empty or RAPID record missing')
    return n
def backup_db(src,dst):
    if not src.is_file():raise FileNotFoundError('Local observations database missing')
    no_symlink(src)
    with contextlib.closing(sqlite3.connect(src.as_uri()+'?mode=ro',uri=True,timeout=60)) as a,contextlib.closing(sqlite3.connect(dst)) as b:
        a.backup(b)
    return validate_db(dst)
@contextlib.contextmanager
def local_locks(state):
    state.mkdir(parents=True,exist_ok=True)
    with contextlib.ExitStack() as stack:
        for name in ['daily-publish.lock','update.lock','publish.lock']:
            p=state/name;no_symlink(p);f=stack.enter_context(p.open('a'))
            try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise RuntimeError('An Observatory update is running; wait and retry')
        yield
def local_paths(project,state,tmp,seed):
    cfg=project/'config.json';no_symlink(cfg)
    raw=json.loads(cfg.read_text())
    required=('enabled','approved_providers','public_studies','sst_days')
    if not all(k in raw for k in required) or not raw['enabled'] or 'rapid' not in raw['approved_providers']:raise ValueError('Expected existing configured Observatory with RAPID approved')
    paths={}
    for root in ('cache','maps'):
        base=state/root;no_symlink(base)
        if not base.exists():continue
        for parent,dirs,files in os.walk(base,followlinks=False):
            parent=Path(parent)
            for d in dirs:
                no_symlink(parent/d)
            dirs[:]=[d for d in dirs if not d.startswith('.') and not BAD.search(d)]
            for name in files:
                p=parent/name;no_symlink(p)
                rel='private/'+p.relative_to(state).as_posix()
                if not valid_rel(rel):
                    print('Excluded unsupported cache/map filename:',name,flush=True);continue
                paths[rel]=p
    raw['website_root']=None
    external=raw.get('era5_daily_climatology')
    if external:
        p=Path(external).expanduser()
        if not p.is_absolute():p=project/p
        if not p.is_file() or p.is_symlink():raise ValueError('Configured ERA5 reference file missing; review config.json')
        if p.suffix.lower() not in ('.nc','.nc4','.cdf'):raise ValueError('Expected NetCDF ERA5 daily climatology')
        rel='private/cache/cloud-era5-daily-climatology'+p.suffix.lower()
        paths[rel]=p
        raw['era5_daily_climatology']=rel
    q=tmp/'config.json';q.write_bytes(canonical(raw));paths['config.json']=q
    db=tmp/'observations.sqlite3';n=backup_db(state/'observations.sqlite3',db)
    paths['private/observations.sqlite3']=db
    diagnostics=state/'cloud-diagnostics.txt'
    if not seed and diagnostics.is_file():
        no_symlink(diagnostics);paths['private/cloud-diagnostics.txt']=diagnostics
    print(f'Consistent SQLite backup: {n:,} observation rows',flush=True)
    return paths
def get_credentials(prompt=False):
    names=['R2_ENDPOINT','R2_ACCESS_KEY_ID','R2_SECRET_ACCESS_KEY']
    values={}
    for n in names:
        value=os.environ.get(n,'')
        if not value and prompt:value=(input(n+': ') if n=='R2_ENDPOINT' else getpass.getpass(n+': ')).strip()
        if not value:raise ValueError(n+' is not configured')
        values[n]=value
    endpoint=values['R2_ENDPOINT'].rstrip('/')
    if not re.fullmatch(r'https://[a-fA-F0-9]{32}(?:\.(?:eu|us|fedramp))?\.r2\.cloudflarestorage\.com',endpoint):raise ValueError('Use the HTTPS S3 endpoint from the R2 dashboard')
    values['R2_ENDPOINT']=endpoint
    return values
class R2:
    def __init__(self,creds=None):
        import boto3
        from botocore.config import Config
        c=creds or get_credentials()
        self.bucket=os.environ.get('R2_BUCKET','oceanografer-observatory')
        if self.bucket!='oceanografer-observatory':raise ValueError('Expected dedicated oceanografer-observatory bucket')
        self.s=boto3.client('s3',endpoint_url=c['R2_ENDPOINT'],aws_access_key_id=c['R2_ACCESS_KEY_ID'],aws_secret_access_key=c['R2_SECRET_ACCESS_KEY'],region_name='auto',
          config=Config(signature_version='s3v4',request_checksum_calculation='when_required',response_checksum_validation='when_required',retries={'max_attempts':5,'mode':'standard'},connect_timeout=20,read_timeout=180))
    def get(self,key,optional=False):
        from botocore.exceptions import ClientError
        try:r=self.s.get_object(Bucket=self.bucket,Key=key)
        except ClientError as e:
            if optional and str(e.response['Error']['Code']) in ('404','NoSuchKey','NotFound'):return None,None
            raise
        with contextlib.closing(r['Body']) as b:raw=b.read(MAX_MANIFEST+1)
        if len(raw)>MAX_MANIFEST:raise ValueError('Checkpoint metadata exceeds size limit')
        return raw,r['ETag']
    def put(self,key,body,etag=None,create=False):
        kw={'IfNoneMatch':'*'} if create else ({'IfMatch':etag} if etag else {})
        return self.s.put_object(Bucket=self.bucket,Key=key,Body=body,ContentType='application/json',**kw)
    def exists(self,key,entry):
        from botocore.exceptions import ClientError
        try:r=self.s.head_object(Bucket=self.bucket,Key=key)
        except ClientError as e:
            if str(e.response['Error']['Code']) in ('404','NoSuchKey','NotFound'):return False
            raise
        if r['ContentLength']!=entry['size'] or r.get('Metadata',{}).get('sha256')!=entry['sha256']:raise ValueError('Existing immutable blob has wrong metadata')
        return True
    def upload(self,key,path,entry):
        from botocore.exceptions import ClientError
        with path.open('rb') as f:
            try:self.s.put_object(Bucket=self.bucket,Key=key,Body=f,ContentLength=entry['size'],Metadata={'sha256':entry['sha256']},IfNoneMatch='*')
            except ClientError as e:
                if str(e.response['Error']['Code']) not in ('412','PreconditionFailed') or not self.exists(key,entry):raise
    def download(self,key,path,entry):
        r=self.s.get_object(Bucket=self.bucket,Key=key)
        h=hashlib.sha256();n=0
        path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
            tmp=Path(f.name)
            try:
                with contextlib.closing(r['Body']) as b:
                    for part in b.iter_chunks(4*1024*1024):
                        n+=len(part)
                        if n>entry['size']:raise ValueError('Blob larger than manifest')
                        f.write(part);h.update(part)
                if n!=entry['size'] or h.hexdigest()!=entry['sha256']:raise ValueError('Blob failed checksum validation')
                f.close();tmp.replace(path)
            finally:tmp.unlink(missing_ok=True)
    def listing(self):
        for response in self.s.get_paginator('list_objects_v2').paginate(Bucket=self.bucket,Prefix=PREFIX):
            yield from response.get('Contents',[])
    def delete(self,key):
        if not (re.fullmatch(re.escape(PREFIX)+r'blobs/[a-f0-9]{64}',key) or re.fullmatch(re.escape(PREFIX)+r'manifests/[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}\.json',key)):raise ValueError('Unsafe GC path')
        self.s.delete_object(Bucket=self.bucket,Key=key)
def pointer(store):
    b,etag=store.get(POINTER,optional=True)
    if b is None:return None,None
    p=json.loads(b)
    if p.get('schema')!=1 or not isinstance(p.get('refs'),list) or not 1<=len(p['refs'])<=MAX_REFS:raise ValueError('Invalid checkpoint pointer')
    for r in p['refs']:validate_ref(r)
    times=[ref_time(r) for r in p['refs']]
    if len({r['id'] for r in p['refs']})!=len(times) or any(a<b for a,b in zip(times,times[1:])):raise ValueError('Unordered or duplicate checkpoint references')
    return p,etag
def load_manifest(store,ref):
    validate_ref(ref);b,_=store.get(manifest_key(ref))
    if sha_bytes(b)!=ref['sha256']:raise ValueError('Manifest checksum mismatch')
    m=json.loads(b);validate_manifest(m);return m
def ref_time(ref):
    """UTC creation time encoded in the immutable manifest identifier."""
    validate_ref(ref)
    return dt.datetime.strptime(ref['id'][:16],'%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc)

def retained_refs(refs,now):
    """Keep current and any generation superseded less than 48 hours ago.

    The next newer checkpoint's timestamp is the retirement time, not the
    object's upload time or the old generation's original creation time.
    """
    if not refs:return []
    cutoff=now-RETENTION
    return [refs[0]]+[old for newer,old in zip(refs,refs[1:]) if ref_time(newer)>cutoff]

def expire_retired(store,p,etag,now):
    """Atomically retire recovery refs, even when no fresh data arrived."""
    if not p:return p,etag
    refs=retained_refs(p['refs'],now)
    if refs==p['refs']:return p,etag
    reduced=dict(p,refs=refs)
    # All references are checked before trimming. Fail closed on corruption.
    for ref in p['refs']:load_manifest(store,ref)
    store.put(POINTER,canonical(reduced),etag=etag)
    actual,actual_etag=pointer(store)
    if actual!=reduced:raise RuntimeError('Checkpoint changed while retiring old references')
    print(f'Retired {len(p["refs"])-len(refs)} recovery checkpoints after 48 hours',flush=True)
    return actual,actual_etag

def prune(store,p,etag,now=None):
    """Collect only unreachable immutable objects under the managed prefix.

    All refs in the pointer are protected, including the recovery window.
    Orphans are also protected for 48h after upload (e.g. interrupted commits).
    A valid current checkpoint is never expired by object age alone.
    """
    if not p:return 0
    now=now or dt.datetime.now(dt.timezone.utc)
    live={POINTER}
    for r in p['refs']:
        live.add(manifest_key(r))
        for v in load_manifest(store,r)['files'].values():live.add(blob_key(v['sha256']))
    cutoff=now-RETENTION
    candidates=[(o['Key'],o['Size']) for o in store.listing() if o['Key'] not in live and o['LastModified']<=cutoff and (re.fullmatch(re.escape(PREFIX)+r'blobs/[a-f0-9]{64}',o['Key']) or re.fullmatch(re.escape(PREFIX)+r'manifests/[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}\.json',o['Key']))]
    # Only the single-writer cloud workflow can GC. Never delete against a stale pointer.
    current,actual_etag=pointer(store)
    if current!=p or actual_etag!=etag:raise RuntimeError('Checkpoint changed; skip garbage collection')
    for k,_ in candidates:store.delete(k)
    if candidates:print(f'Pruned {len(candidates)} unreachable objects; reclaimed {sum(n for _,n in candidates)/1e6:.1f} MB',flush=True)
    return len(candidates)
def checkpoint(store,paths,previous,etag,allow_gc=False):
    entries={};by_hash={}
    for rel,path in sorted(paths.items()):
        if not valid_rel(rel):raise ValueError('Unsafe local path')
        n=path.stat().st_size;h=sha_file(path)
        entry={'sha256':h,'size':n};entries[rel]=entry;by_hash[h]=(path,entry)
    m={'schema':1,'created':dt.datetime.now(dt.timezone.utc).isoformat(),'files':entries}
    validate_manifest(m)
    # Retire superseded references before GC; an unchanged run also cleans up.
    if allow_gc:
        previous,etag=expire_retired(store,previous,etag,dt.datetime.now(dt.timezone.utc))
    # If previous complete checkpoint is identical, do not create redundant generations.
    if previous and load_manifest(store,previous['refs'][0])['files']==entries:
        print('Checkpoint unchanged',flush=True)
        if allow_gc:prune(store,previous,etag)
        return previous
    if allow_gc:prune(store,previous,etag)
    existing={obj['Key']:obj['Size'] for obj in store.listing()}
    missing=[]
    for h,(path,entry) in by_hash.items():
        k=blob_key(h)
        if k in existing:
            if existing[k]!=entry['size'] or not store.exists(k,entry):raise ValueError('Previously stored object incomplete')
        else:missing.append((k,path,entry))
    extra=sum(e['size'] for _,_,e in missing)
    if sum(existing.values())+extra+2*MAX_MANIFEST>LIMIT:raise ValueError('8 GB namespace safety limit would be exceeded; review retained cache before proceeding')
    print(f'Checkpoint: {len(entries)} files; {len(missing)} new blobs; {extra/1e9:.3f} GB upload',flush=True)
    for i,(k,path,entry) in enumerate(missing,1):
        store.upload(k,path,entry)
        if i%20==0 or i==len(missing):print(f'Uploaded {i}/{len(missing)} changed blobs',flush=True)
    body=canonical(m);ref={'id':dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:12],'sha256':sha_bytes(body)}
    store.put(manifest_key(ref),body,create=True)
    refs=retained_refs([ref]+(previous['refs'] if previous else []),dt.datetime.now(dt.timezone.utc))
    if len(refs)>MAX_REFS:raise ValueError('Too many checkpoints within the recovery window')
    p={'schema':1,'refs':refs}
    store.put(POINTER,canonical(p),etag=etag,create=previous is None)
    print('Committed checkpoint',ref['id'],flush=True)
    if allow_gc:
        current,actual_etag=pointer(store)
        if current==p:prune(store,p,actual_etag)
    return p
def seed(store,project,state):
    before,etag=pointer(store)
    if before:raise ValueError('R2 already has a checkpoint; seed is intentionally one-time. Do not overwrite it.')
    with local_locks(state),tempfile.TemporaryDirectory() as d:
        return checkpoint(store,local_paths(project,state,Path(d),True),None,None)
def restore(store,project):
    p,etag=pointer(store)
    if not p:raise ValueError('No R2 checkpoint: seed from Mac first')
    state=project/'private'
    if (project/'config.json').exists() or (project/'config.json').is_symlink() or state.is_symlink() or (state.exists() and any(state.iterdir())):raise ValueError('Restore requires a fresh empty private directory and no local config.json')
    m=load_manifest(store,p['refs'][0])
    print(f'Restoring {len(m["files"])} files from {p["refs"][0]["id"]}',flush=True)
    for i,(rel,entry) in enumerate(sorted(m['files'].items()),1):
        store.download(blob_key(entry['sha256']),project/rel,entry)
        if i%20==0 or i==len(m['files']):print(f'Restored {i}/{len(m["files"])} files',flush=True)
    n=validate_db(state/'observations.sqlite3')
    (project/'.cloud-restore.json').write_bytes(canonical({'etag':etag,'ref':p['refs'][0]}))
    print(f'Checksum-verified database: {n:,} rows',flush=True)
    return p
def save(store,project,allow_gc=False):
    if not (project/'.cloud-restore.json').is_file():raise ValueError('Refusing save without a verified restore')
    receipt=json.loads((project/'.cloud-restore.json').read_text())
    p,etag=pointer(store)
    if not p or etag!=receipt['etag'] or p['refs'][0]!=receipt['ref']:raise RuntimeError('Remote state changed since restore; not overwriting newer checkpoint')
    state=project/'private'
    with local_locks(state),tempfile.TemporaryDirectory() as d:
        return checkpoint(store,local_paths(project,state,Path(d),False),p,etag,allow_gc)
def report(store,details=False):
    p,_=pointer(store)
    if not p:raise ValueError('No R2 checkpoint')
    m=load_manifest(store,p['refs'][0])
    print('Current checkpoint',p['refs'][0]['id'],'files',len(m['files']),'logical GB',round(sum(e['size'] for e in m['files'].values())/1e9,3))
    with tempfile.TemporaryDirectory() as d:
        q=Path(d)/'db.sqlite3';e=m['files']['private/observations.sqlite3']
        store.download(blob_key(e['sha256']),q,e);validate_db(q)
        with contextlib.closing(sqlite3.connect(q.as_uri()+'?mode=ro',uri=True)) as c:
            for feed,attempt,ok,last in c.execute('SELECT feed,attempted_at,ok,last_success_at FROM update_status ORDER BY feed'):
                print(feed,'OK' if ok else 'FAILED',attempt,'last success',last)
        if details and 'private/cloud-diagnostics.txt' in m['files']:
            e=m['files']['private/cloud-diagnostics.txt'];q=Path(d)/'logs.txt';store.download(blob_key(e['sha256']),q,e);print(q.read_text(errors='replace'))
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('command',choices=['seed','restore','save','report']);ap.add_argument('--project',type=Path,default=Path(__file__).resolve().parent);ap.add_argument('--state',type=Path);ap.add_argument('--prompt',action='store_true');ap.add_argument('--details',action='store_true');ap.add_argument('--gc',action='store_true',help='Retire superseded checkpoints after 48h and prune unreachable managed blobs; only in serialized cloud workflow')
    a=ap.parse_args();project=a.project.expanduser().resolve();store=R2(get_credentials(a.prompt))
    if a.command=='seed':seed(store,project,(a.state or Path(os.environ.get('OBSERVATORY_STATE',str(project/'private')))).expanduser().resolve())
    elif a.command=='restore':restore(store,project)
    elif a.command=='save':
        if a.gc and os.environ.get('GITHUB_ACTIONS')!='true':raise ValueError('GC reserved for serialized GitHub Actions')
        save(store,project,a.gc)
    else:report(store,a.details)
if __name__=='__main__':main()
