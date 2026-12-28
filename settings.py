import json,pathlib
from common import ROOT
PROVIDERS={'era5','nasa','noaa','nsidc','rapid','cmems','argo'}
JOBS={'pulse','climate','ice-extent','sst','sst-maps','ice-maps','era5-maps','spilhaus','argo','altimetry','mld','section','ocean-history','rapid-release','gfs','gfs-departure','operational-ocean','operational-departure','ostia'}
def config(path=None):
    p=pathlib.Path(path) if path else ROOT/'config.json'
    if not p.exists() and path:raise FileNotFoundError(p)
    raw=json.loads((p if p.exists() else ROOT/'config.example.json').read_text())
    for k in ('enabled','approved_providers','public_studies'):
        if not isinstance(raw.get(k),list) or not all(isinstance(x,str) for x in raw[k]):raise ValueError(k+' must be a list of strings')
    if set(raw['enabled'])-JOBS:raise ValueError('Unknown jobs: '+str(set(raw['enabled'])-JOBS))
    if set(raw['approved_providers'])-PROVIDERS:raise ValueError('Unknown publication provider')
    if type(raw.get('sst_days')) is not int or not 1<=raw['sst_days']<=3660:raise ValueError('sst_days must be 1..3660')
    if raw.get('marine_section_datasets') is not None and (not isinstance(raw['marine_section_datasets'],list) or len(raw['marine_section_datasets'])!=2 or not all(isinstance(x,str) and x for x in raw['marine_section_datasets'])):raise ValueError('Expected two section dataset IDs')
    return raw
