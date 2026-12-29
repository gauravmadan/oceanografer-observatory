"""Idempotent, atomic checkpoint migration of existing anomaly values.
All archived timestamps and original quality flags are retained.
No legacy anomalies are published under a new label.
"""
import argparse
from common import conn, now, timestamp
from reference_period import monthly_rebase, ice_derived, day, PERIOD, MONTHLY, ANNUAL, DAILY_SST
MIGRATION='reference-1991-2020-v1'
def migrate():
    from oisst_reference import table,baseline,URLS
    with conn() as c:
        c.execute('CREATE TABLE IF NOT EXISTS scientific_migration (id TEXT PRIMARY KEY, applied_at TEXT NOT NULL)')
        if c.execute('SELECT 1 FROM scientific_migration WHERE id=?',(MIGRATION,)).fetchone():return False
    means=table()
    with conn() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT 1 FROM scientific_migration WHERE id=?',(MIGRATION,)).fetchone():return False
        def rows(k):
            return c.execute('SELECT series,observed_at,value,quality,source FROM observation WHERE series=? ORDER BY observed_at',(k,)).fetchall()
        updates=[]
        # Rebase the complete existing archive, not only the latest response.
        for k in MONTHLY+ANNUAL:
            old=rows(k)
            if old:
                if any('rebased to '+PERIOD in r[4] for r in old):
                    if not all('rebased to '+PERIOD in r[4] for r in old):raise ValueError('Mixed references: '+k)
                    # Already normalised on a fresh install.
                    continue
                updates.extend(monthly_rebase(old))
        for k in DAILY_SST:
            old=rows(k)
            actual={r[1]:r for r in rows(k.replace('_anomaly',''))}
            if any(r[1] not in actual for r in old):raise ValueError('Missing raw SST for historical anomaly: '+k)
            reg=k.split('_')[0]
            for d,raw in actual.items():
                updates.append((k,d,raw[2]-baseline(means,reg,day(d)),raw[3],raw[4]+'; NOAA PSL 1991-2020 daily reference; '+URLS[0]))
        for hemi in ('arctic','antarctic'):
            raw={day(r[1]):r for r in rows(hemi+'_ice_extent_mkm2')}
            if not raw:
                if rows(hemi+'_ice_anomaly_mkm2'):raise ValueError('Missing raw sea ice extent')
                continue
            results=list(ice_derived({d:r[2] for d,r in raw.items()},hemi))
            for k in (hemi+'_ice_anomaly_mkm2',hemi+'_ice_climatology_mkm2'):
                if any(day(r[1]) not in raw for r in rows(k)):raise ValueError('Missing raw extent for historical anomaly: '+k)
            updates.extend((k,timestamp(d),v,'derived_1991_2020',raw[d][4]+'; 1991-2020') for k,d,v in results)
        t=now()
        c.executemany('''INSERT INTO observation VALUES(?,?,?,?,?,?) ON CONFLICT(series,observed_at) DO UPDATE
                         SET value=excluded.value,quality=excluded.quality,source=excluded.source,retrieved_at=excluded.retrieved_at''',
                      [(k,timestamp(d),v,q,src,t) for k,d,v,q,src in updates])
        c.execute('INSERT INTO scientific_migration VALUES(?,?)',(MIGRATION,t))
    print(f'1991–2020 migration: {len(updates):,} values recalculated; all original timestamps preserved',flush=True)
    return True
def check():
    with conn() as c:
        exists=c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='scientific_migration'").fetchone()
        if not exists or not c.execute('SELECT 1 FROM scientific_migration WHERE id=?',(MIGRATION,)).fetchone():
            raise ValueError('Reference migration must complete before publication')
if __name__=='__main__':migrate()
