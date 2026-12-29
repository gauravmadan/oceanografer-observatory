"""Explicit reference definitions; no inferred offsets or publication-only relabelling."""
import datetime as dt
from collections import defaultdict
from math import fsum, isfinite
PERIOD='1991-2020'
LABEL='1991–2020'
START,END=1991,2020
MONTHLY=('gistemp_monthly_c','nino34_ersstv6_c')
ANNUAL=('gistemp_annual_c',)
DAILY_SST=('global60_sst_anomaly_c','spna_sst_anomaly_c')
ICE=('arctic_ice_anomaly_mkm2','antarctic_ice_anomaly_mkm2')
STANDARD=set(MONTHLY+ANNUAL+DAILY_SST+ICE+('era5_pulse_global_anomaly_c','era5_pulse_global_climatology_c','global60_sst_monthly_anomaly_c','spna_sst_monthly_anomaly_c'))
NATIVE={'duacs_spna_sla_m':'1993-2012','duacs_my_spna_sla_monthly_m':'1993-2012','duacs_spna_anomaly_ke':'DUACS native velocity anomalies'}
def day(d):
    return dt.date.fromisoformat(str(d)[:10])
def monthly_rebase(rows):
    """Convert native monthly/annual anomalies using all 30 years of like periods."""
    refs=defaultdict(dict)
    for s,d,v,q,src in rows:
        if s not in MONTHLY+ANNUAL:continue
        d=day(d); key=(s,0 if s in ANNUAL else d.month)
        if START<=d.year<=END:
            if d.year in refs[key] or not isfinite(v):raise ValueError(f'{key}: duplicate or invalid reference year')
            refs[key][d.year]=v
    offsets={}
    for s in {r[0] for r in rows}&set(MONTHLY+ANNUAL):
        for m in ([0] if s in ANNUAL else range(1,13)):
            key=(s,m)
            if set(refs[key])!=set(range(START,END+1)):raise ValueError(f'{key}: incomplete 1991–2020 reference')
            offsets[key]=fsum(refs[key].values())/30
    return [(s,d,v-offsets[(s,0 if s in ANNUAL else day(d).month)],q,src+'; rebased to '+PERIOD)
            if s in MONTHLY+ANNUAL else (s,d,v,q,src) for s,d,v,q,src in rows]
def ice_derived(raw,hemi):
    """Daily extent departures from actual available reference observations."""
    bins=defaultdict(list)
    for d,v in raw.items():
        if START<=d.year<=END:bins[d.month,d.day].append(v)
    required={(d.month,d.day) for d in (dt.date(2000,1,1)+dt.timedelta(days=i) for i in range(366))}
    if any(len(bins[k])<(5 if k==(2,29) else 27) for k in required):
        raise ValueError(f'{hemi}: insufficient daily 1991–2020 reference coverage')
    refs={k:fsum(v)/len(v) for k,v in bins.items()}
    for d,v in sorted(raw.items()):
        clim=refs[d.month,d.day]
        yield f'{hemi}_ice_climatology_mkm2',d,clim
        yield f'{hemi}_ice_anomaly_mkm2',d,v-clim
