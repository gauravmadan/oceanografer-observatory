"""Run independent jobs and publish a local snapshot; no hosting credential or Git push."""
import argparse,fcntl,sys,subprocess,pathlib
from common import ROOT,STATE,status
from settings import config,JOBS
def command(job,cfg):
    jobs={
     'pulse':['pulse.py'],'climate':['climate_collect.py'],'ice-extent':['ocean_collect.py','--only','ice'],
     'sst':['ocean_collect.py','--only','sst','--sst-days',str(cfg['sst_days'])],
     'sst-maps':['spatial.py','--only','sst'],'ice-maps':['spatial.py','--only','ice'],
     'era5-maps':['spatial.py','--only','air','--era5'],'spilhaus':['sst_spilhaus.py'],
     'argo':['argo.py'],'altimetry':['marine.py','altimetry'],'mld':['marine.py','mld','--dataset',cfg['marine_mld_dataset']],
     'gfs':['operational_gfs.py','--no-departure'], 'gfs-departure':['operational_gfs.py','--departure-only'], 'operational-ocean':['operational_ocean.py'], 'operational-departure':['operational_ocean.py','--departures'], 'ostia':['operational_ostia.py'],
     'section':['marine.py','section'],'rapid-release':['rapid_release.py'],'ocean-history':['ocean_history.py','--recent']}
    cmd=jobs[job]
    if job=='gfs-departure' and not {'era5','noaa'}<=set(cfg['approved_providers']):raise ValueError('GFS departure requires ERA5 and NOAA approval')
    if job=='era5-maps' and cfg.get('era5_daily_climatology'):cmd+=['--daily-climatology',str(pathlib.Path(cfg['era5_daily_climatology']).expanduser().resolve())]
    if job=='section':
        if not cfg.get('marine_section_datasets'):raise ValueError('Configure section dataset IDs first')
        cmd+=['--temperature-dataset',cfg['marine_section_datasets'][0],'--salinity-dataset',cfg['marine_section_datasets'][1]]
    return [sys.executable,*cmd]
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',type=pathlib.Path);p.add_argument('--only',choices=sorted(JOBS),action='append');p.add_argument('--no-publish',action='store_true');p.add_argument('--sync',action='store_true',help='Copy curated public files to explicitly configured website root');a=p.parse_args()
    cfg=config(a.config);STATE.mkdir(parents=True,exist_ok=True)
    with (STATE/'update.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print('Another update is running');return 0
        failed=[]
        jobs=list(a.only or cfg['enabled'])
        if not a.only and 'rapid' in cfg['approved_providers'] and 'rapid-release' not in jobs:jobs.append('rapid-release')
        if not a.only:
            priority=['gfs','ostia','operational-ocean','gfs-departure','operational-departure']
            jobs=sorted(dict.fromkeys(jobs),key=lambda x: (priority.index(x) if x in priority else 9 if x!='ocean-history' else 10))
        for job in jobs:
            print('Starting',job,flush=True)
            try:
                res=subprocess.run(command(job,cfg),cwd=ROOT,stdin=subprocess.DEVNULL,check=False,timeout=4*3600)
                if res.returncode:raise RuntimeError(f'exit code {res.returncode}')
            except Exception as e:
                failed.append(job);status('job:'+job,False,e);print(job,'FAILED',e,flush=True)
            else:status('job:'+job,True,'Collector completed; consult source dates')
        if not a.no_publish:
            if cfg['approved_providers'] or cfg['public_studies']:
                try:
                    from publish import build
                    build(set(cfg['approved_providers']),cfg['public_studies'])
                    if a.sync:
                        if not cfg.get('website_root'):raise ValueError('Configure website_root to sync')
                        from sync_site import deploy
                        deploy(pathlib.Path(cfg['website_root']).expanduser())
                except Exception as e:failed.append('publish/sync');status('publish',False,e);print('Publish failed:',e)
                else:status('publish',True,'Static snapshot built')
            else:print('Collection complete. No publication until providers/studies are explicitly approved.')
        print('Failures:',', '.join(failed) or 'none',flush=True)
        return int(bool(failed))
if __name__=='__main__':raise SystemExit(main())
