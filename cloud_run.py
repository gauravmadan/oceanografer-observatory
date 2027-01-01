"""Cloud collector orchestrator. No publishing credentials; no raw diagnostics in public logs."""
import argparse,datetime as dt,hashlib,json,os,re,signal,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
STATE=ROOT/'private'
os.environ['OBSERVATORY_STATE']=str(STATE)
os.environ['MPLBACKEND']='Agg'
from settings import config
from publication_safety import protect_series,retain_maps
HISTORY={'rapid-release','ocean-history'}
PRIORITY=['gfs','ostia','operational-ocean','pulse','climate','ice-extent','sst','sst-maps','ice-maps','altimetry','mld','argo','era5-maps','section','spilhaus','gfs-departure','operational-departure','rapid-release','ocean-history']
ORDER={v:i for i,v in enumerate(PRIORITY)}
SECRET_KEYS=('CDSAPI_KEY','COPERNICUSMARINE_SERVICE_USERNAME','COPERNICUSMARINE_SERVICE_PASSWORD')
def redact(s):
    for key in SECRET_KEYS:
        v=os.environ.get(key)
        if v:s=s.replace(v,'[REDACTED]')
    s=re.sub(r'(https?://[^\s?\]"\']+)\?[^\s\]"\']+',r'\1?[query redacted]',s)
    return s
def diagnostic(label,raw):
    p=STATE/'cloud-diagnostics.txt';STATE.mkdir(exist_ok=True)
    with p.open('a',encoding='utf-8') as f:f.write('\n=== '+label+' ===\n'+redact(raw[-120_000:])+'\n')
def climate_failures(raw):
    """Extract only allowlisted feed names and safe error categories."""
    pattern=r'CLIMATE_FAILURE (gistemp|co2|nino|ohc-global|ohc-atlantic) (http-[1-5][0-9]{2}|http-error|timeout|network-error|certificate-error|archive-validation|collector-error)'
    return [m.groups() for line in raw.splitlines() if (m:=re.fullmatch(pattern,line))]
def run(label,argv,timeout):
    print('Starting',label,flush=True)
    started=time.monotonic()
    # Use a file, not a public log. Bound persisted diagnostics to last 120k characters per job.
    import tempfile
    with tempfile.TemporaryFile() as out:
        proc=subprocess.Popen(argv,cwd=ROOT,stdout=out,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)
        timed_out=False
        try:rc=proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out=True;os.killpg(proc.pid,signal.SIGTERM)
            try:proc.wait(timeout=15)
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            rc=124
        out.seek(max(0,out.seek(0,os.SEEK_END)-180_000));raw=out.read().decode(errors='replace')
    diagnostic(label,raw+('\nCloud job timed out' if timed_out else ''))
    if rc and label in ('Standardize 1991–2020 reference','Rebuild reference-dependent maps'):
        print(redact(raw[-6000:]),flush=True)
    if rc and label=='climate':
        for feed,category in climate_failures(raw):
            print(f'::warning title=Climate source check failed::{feed}: {category}. See private diagnostics for details.',flush=True)
    print(f'{label}: '+('OK' if rc==0 else f'FAILED (exit {rc})')+f' ({time.monotonic()-started:.0f}s)',flush=True)
    return rc
def choose(cfg,mode,day=None,schedule=None):
    enabled=list(dict.fromkeys(cfg['enabled']+(['rapid-release'] if 'rapid' in cfg['approved_providers'] else [])))
    day=day or dt.datetime.now(dt.timezone.utc).date()
    if mode in ('validate','publish-only'):return []
    if mode=='argo-only':
        if 'argo' not in enabled:raise ValueError('Argo collector is not enabled')
        return ['argo']
    if mode=='climate-only':
        if 'climate' not in enabled:raise ValueError('Climate collector is not enabled')
        return ['climate']
    if mode=='operational':enabled=[x for x in enabled if x not in HISTORY]
    elif mode=='historical':enabled=[x for x in enabled if x in HISTORY]
    elif mode=='auto' and (day.weekday()!=0 or (schedule if schedule is not None else os.environ.get('OBSERVATORY_SCHEDULE'))=='0 18 * * *'):enabled=[x for x in enabled if x not in HISTORY]
    return sorted(enabled,key=lambda x:ORDER.get(x,999))
def validate(website):
    cfg=config(ROOT/'config.json')
    oldsite=website/'observatory';old=json.loads((oldsite/'data/snapshot.json').read_text())
    if old.get('schema')!=1 or not old.get('generated'):raise ValueError('Existing website snapshot invalid')
    if not (oldsite/'.oceanografer-observatory').is_file():raise ValueError('Website is not managed Observatory')
    if run('Build publication snapshot',[sys.executable,'publish.py'],25*60):raise RuntimeError('Snapshot generation failed; no checkpoint or publication')
    site=ROOT/'observatory';snap=json.loads((site/'data/snapshot.json').read_text())
    if snap.get('schema')!=1 or not snap.get('generated') or not snap.get('series'):raise ValueError('Fresh snapshot invalid')
    protect_series(old,snap)
    from reference_period import STANDARD,PERIOD
    for item in snap['series']:
        if item['id'] in STANDARD and item.get('reference_period')!=PERIOD:raise ValueError('Invalid climate reference: '+item['id'])
    if not any(x['id'].startswith('rapid_amoc_') for x in snap['series']):raise ValueError('Missing RAPID transport record')
    retain_maps(old,snap,oldsite,site,set(cfg['approved_providers']))
    for item in snap.get('maps',[])+snap.get('figures',[]):
        if item['file'].startswith('maps/sst-') and item.get('reference_period')!=PERIOD:raise ValueError('Legacy SST map would be republished: '+item['file'])
        name=item['file']
        match=re.fullmatch(r'maps/[A-Za-z0-9_-]+-([a-f0-9]{12})\.png',name)
        if not match:raise ValueError('Invalid map path')
        path=site/name
        if not path.is_file() or path.is_symlink():raise ValueError('Missing figure')
        if hashlib.sha256(path.read_bytes()).hexdigest()[:12]!=match[1]:raise ValueError('Figure checksum mismatch')
    from common import atomic
    atomic(site/'data/snapshot.json',json.dumps(snap,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())
    print(f'Coverage guard passed: {len(snap["series"])} series, {len(snap.get("maps",[]))} maps, {len(snap.get("figures",[]))} figures',flush=True)
    return len(snap['series'])
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--mode',choices=['validate','operational','historical','full','auto','publish-only','argo-only','climate-only'],required=True);ap.add_argument('--website',type=Path,required=True);a=ap.parse_args()
    cfg=config(ROOT/'config.json');fail=[];skipped=[]
    if a.mode!='validate':
        (STATE/'cloud-diagnostics.txt').unlink(missing_ok=True)
    # Critical one-time migration. A failure here prevents any checkpoint or site write.
    if run('Standardize 1991–2020 reference',[sys.executable,'migrate_reference.py'],50*60):raise RuntimeError('Reference migration failed; existing checkpoint/site retained')
    if run('Rebuild reference-dependent maps',[sys.executable,'reference_maps.py'],25*60):raise RuntimeError('Reference map migration failed; existing checkpoint/site retained')
    if 'rapid' in cfg['approved_providers']:
        if run('Refresh cached RAPID figure layout',[sys.executable,'-c','from rapid_transports import refresh_layout; refresh_layout()'],10*60):fail.append('rapid-figure-layout')
    jobs=choose(cfg,a.mode);deadline=time.monotonic()+3.5*3600
    for job in jobs:
        left=int(deadline-time.monotonic())
        if left<60:skipped.append(job);continue
        limit=min(left,25*60 if job=='argo' else 50*60 if job in ('gfs-departure','operational-departure','era5-maps','ocean-history') else 30*60)
        rc=run(job,[sys.executable,'update.py','--only',job,'--no-publish'],limit)
        if rc:
            fail.append(job)
            if rc==124:
                from common import status
                status('job:'+job,False,'Cloud time budget exhausted; previous validated data retained')
    validate(a.website.resolve())
    result={'mode':a.mode,'failed':fail,'skipped':skipped,'validated':True}
    (ROOT/'.cloud-result.json').write_text(json.dumps(result))
    summary=os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary,'a') as f:f.write('### Observatory validation\n\nCoverage guard passed.\n\nFailed: '+(', '.join(fail) or 'none')+'\n\nDeferred: '+(', '.join(skipped) or 'none')+'\n')
    print('Failed jobs:',', '.join(fail) or 'none','; deferred:',', '.join(skipped) or 'none')
    # Failed independent sources are surfaced after persisting/publishing the validated subset.
if __name__=='__main__':main()

