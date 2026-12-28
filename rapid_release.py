"""Release-aware RAPID inbox. No unattended consent submission or speculative downloads."""
import json,re,hashlib
from pathlib import Path
from common import DATA,MAPS,atomic,fetch,now,status,conn
URL='https://rapid.ac.uk/data/data-download/'
RELEASE_FILE=DATA/'rapid-release.json'
INBOX=DATA/'rapid-inbox'
RECEIPT=DATA/'rapid-import.json'
DOI='10.5285/5c39bf4e-5140-5546-e063-7086abc027bc'

def parse_release(body):
    text=body.decode('utf-8',errors='replace') if isinstance(body,bytes) else body
    found=set(re.findall(r'\bRAPID_transports_(v\d{4}[A-Za-z0-9.\-]*)\.nc\b',text,re.I))
    if len(found)!=1:raise ValueError('Could not identify one advertised RAPID transport release')
    return found.pop()

def parse_doi(body,release):
    from html import unescape
    text=unescape(re.sub(r'<[^>]*>',' ',body.decode(errors='replace') if isinstance(body,bytes) else body))
    m=re.search(r'Digital Object Identifier\s*\(doi\)\s*for version\s+'+re.escape(release)+r'\b(.{0,1500})',text,re.I|re.S)
    if m:
        match=re.search(r'10\.5285/[a-z0-9-]+',m[1],re.I)
        if match:return match.group()
    if release=='v2024-2':return DOI
    raise ValueError('The advertised release DOI was not identified; review the release manually.')

def receipt():
    try:return json.loads(RECEIPT.read_text())
    except (OSError,ValueError):return {}

def ready(release):
    from rapid_transports import KEYS, STREAMS
    r=receipt()
    if r.get('release')!=release:return False
    with conn() as c:
        for k in KEYS.values():
            n=c.execute('SELECT count(*) FROM observation WHERE series=? AND source LIKE ?',(k,f'RAPID-MOCHA-WBTS {release};%')).fetchone()[0]
            if n!=r.get('counts',{}).get(k) or not n:return False
    for key in STREAMS:
        p=MAPS/f'rapid-stream-{key}.png'
        try:
            if hashlib.sha256(p.read_bytes()).hexdigest()!=r['maps'][key]:return False
            m=json.loads(p.with_suffix('.png.json').read_text())
            if m.get('sha256')!=r['maps'][key] or m.get('release')!=release:return False
        except (OSError,KeyError,ValueError):return False
    return True

def check():
    from http_fresh import check as http_check,commit
    page=DATA/'rapid-release.html'
    try:
        body,meta=http_check(URL,page,5_000_000)
        text=page.read_bytes() if body is None else body
        release=parse_release(text);doi=parse_doi(text,release)
        commit(page,body,meta)
        if ready(release):
            result='Current release already imported; no NetCDF download or reprocessing'
        else:
            INBOX.mkdir(parents=True,exist_ok=True)
            path=INBOX/f'RAPID_transports_{release}.nc'
            if path.is_file():
                from rapid_transports import import_file
                import_file(path,release=release,doi=doi)
                result='New local release imported'
            else:
                result=f'Awaiting official download: {path.name}; place in private/cache/rapid-inbox'
        data={'release':release,'doi':doi,'checked':now(),'confirmed_in_local_sources':ready(release),'imported_release':receipt().get('release')}
        atomic(RELEASE_FILE,json.dumps(data).encode())
        print(release,result,flush=True);status('rapid_release_check',True,result)
    except Exception as e:status('rapid_release_check',False,str(e));raise

if __name__=='__main__':check()
