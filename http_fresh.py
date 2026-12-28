"""Conditional HTTP reads; validator metadata is recorded only after validation."""
import hashlib,json,urllib.request,urllib.error
from pathlib import Path
from common import atomic

def read_meta(path):
    try:return json.loads(Path(path).read_text())
    except (OSError,ValueError):return {}

def probe(url,limit,meta=None):
    headers={'User-Agent':'Oceanografer Observatory (scientific research)','Accept-Encoding':'identity'}
    if meta:
        if meta.get('etag'):headers['If-None-Match']=meta['etag']
        if meta.get('last_modified'):headers['If-Modified-Since']=meta['last_modified']
    try:
        with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=90) as r:
            body=r.read(limit+1)
            if not body or len(body)>limit:raise ValueError('Empty or oversized response: '+url)
            expected=r.headers.get('Content-Length')
            if expected and int(expected)!=len(body):raise ValueError('Incomplete HTTP response')
            return body,dict(url=url,etag=r.headers.get('ETag'),last_modified=r.headers.get('Last-Modified'),sha256=hashlib.sha256(body).hexdigest())
    except urllib.error.HTTPError as e:
        if e.code==304 and meta:return None,meta
        raise

def validated_cache(path,url):
    path=Path(path)
    m=read_meta(meta_path(path))
    if m.get('url')==url and path.is_file() and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest()==m.get('sha256'):
        return m
    return {}

def meta_path(path):return Path(str(path)+'.http.json')

def check(url,path,limit,ready=True,series=None):
    """Return (body or None, metadata). None means validated unchanged local bytes."""
    m=validated_cache(path,url) if ready else {}
    if series is not None and m.get('db_signature')!=db_signature(series):m={}
    body,new=probe(url,limit,m)
    if body is None:return None,new
    if series is not None:new['db_signature']=db_signature(series)
    if m and m.get('sha256')==new['sha256']:
        atomic(meta_path(path),json.dumps(new).encode())
        return None,new
    return body,new

def commit(path,body,meta):
    if body is not None:
        atomic(path,body)
        atomic(meta_path(path),json.dumps(meta).encode())

def db_signature(keys):
    from common import conn
    with conn() as c:return {k:list(c.execute('SELECT count(*),max(observed_at),max(retrieved_at) FROM observation WHERE series=?',(k,)).fetchone()) for k in keys}

def coverage(keys,minimums=None):
    from common import conn
    with conn() as c:
        return all(c.execute('SELECT count(*) FROM observation WHERE series=?',(key,)).fetchone()[0]>= (minimums or {}).get(key,1) for key in keys)
