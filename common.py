"""Standalone local storage. No PostgreSQL service, and no public database endpoint."""
import datetime as dt, os, pathlib, urllib.request, urllib.error, tempfile, sqlite3, math, contextlib
ROOT=pathlib.Path(__file__).resolve().parent
STATE=pathlib.Path(os.environ.get('OBSERVATORY_STATE',str(ROOT/'private'))).expanduser().resolve()
DATA=STATE/'cache'
MAPS=STATE/'maps'
DB=STATE/'observations.sqlite3'
UTC=dt.timezone.utc
def today():return dt.datetime.now(UTC).date()
def stamp(day):return dt.datetime.combine(day,dt.time(),tzinfo=UTC)
def now():return dt.datetime.now(UTC).isoformat(timespec='microseconds')
def timestamp(t):
    if isinstance(t,str):t=dt.datetime.fromisoformat(t.replace('Z','+00:00'))
    if isinstance(t,dt.date) and not isinstance(t,dt.datetime):t=stamp(t)
    if t.tzinfo is None:t=t.replace(tzinfo=UTC)
    return t.astimezone(UTC).isoformat(timespec='microseconds')
def fetch(url,limit=50_000_000):
    req=urllib.request.Request(url,headers={'User-Agent':'Oceanografer Observatory (scientific personal research)'})
    with urllib.request.urlopen(req,timeout=90) as r:out=r.read(limit+1)
    if len(out)>limit:raise ValueError('Download exceeded limit: '+url)
    return out
def atomic(path,data):
    path=pathlib.Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp=pathlib.Path(f.name);f.write(data)
    try:tmp.replace(path)
    finally:tmp.unlink(missing_ok=True)
SCHEMA="""
CREATE TABLE IF NOT EXISTS observation(series TEXT NOT NULL, observed_at TEXT NOT NULL,
 value REAL NOT NULL, quality TEXT NOT NULL, source TEXT NOT NULL, retrieved_at TEXT NOT NULL,
 PRIMARY KEY(series,observed_at));
CREATE TABLE IF NOT EXISTS update_status(feed TEXT PRIMARY KEY,attempted_at TEXT NOT NULL,
 last_success_at TEXT,ok INTEGER NOT NULL,detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS research_study(study TEXT PRIMARY KEY,diagnostic TEXT NOT NULL,
 units TEXT NOT NULL,reference TEXT NOT NULL,definition TEXT NOT NULL,calendar_note TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS research_member(study TEXT REFERENCES research_study(study),experiment TEXT NOT NULL,
 model TEXT NOT NULL,member TEXT NOT NULL,year INTEGER NOT NULL CHECK(year BETWEEN 1 AND 9999),
 value REAL NOT NULL,source TEXT NOT NULL,PRIMARY KEY(study,experiment,model,member,year));
CREATE TABLE IF NOT EXISTS array_series(series TEXT PRIMARY KEY,label TEXT NOT NULL,source TEXT NOT NULL,
 definition TEXT NOT NULL,cadence TEXT NOT NULL,units TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS array_sample(series TEXT REFERENCES array_series(series),observed_at TEXT NOT NULL,
 value REAL NOT NULL,PRIMARY KEY(series,observed_at));
"""
@contextlib.contextmanager
def conn():
    STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    c=sqlite3.connect(DB,timeout=60)
    try:
        c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA journal_mode=WAL')
        c.executescript(SCHEMA)
        with c:yield c
    finally:c.close()
def status(feed,ok,detail):
    t=now()
    with conn() as c:
        c.execute("""INSERT INTO update_status VALUES(?,?,?,?,?)
        ON CONFLICT(feed) DO UPDATE SET attempted_at=excluded.attempted_at,ok=excluded.ok,detail=excluded.detail,
        last_success_at=COALESCE(excluded.last_success_at,update_status.last_success_at)""",
        (feed,t,t if ok else None,int(ok),str(detail)[:1000]))
def store_rows(rows,replace=False,guard=False):
    """Validate all rows first; transaction protects prior releases on failure."""
    clean=[];dates={};seen=set();t=now()
    for s,d,v,q,src in rows:
        d=timestamp(d);v=float(v);key=s,d
        if not s or not q or not src or d>t or not math.isfinite(v) or key in seen:
            raise ValueError('Invalid, future or duplicate sample: '+str(key))
        seen.add(key);dates.setdefault(s,[]).append(d);clean.append((s,d,v,q,src,t))
    if not clean:raise ValueError('No valid observations')
    with conn() as c:
        c.execute('BEGIN IMMEDIATE')
        if guard or replace:
            for s,ds in dates.items():
                latest,n=c.execute('SELECT max(observed_at),count(*) FROM observation WHERE series=?',(s,)).fetchone()
                if latest and (max(ds)<latest or len(ds)<.95*n):
                    raise ValueError(f'{s}: archive regressed; previous release preserved')
        if replace:
            # Authoritative release imports may revise values, but a missing old date
            # is never silently treated as an official retraction. Review separately.
            for s,ds in dates.items():
                old_dates={d for d, in c.execute('SELECT observed_at FROM observation WHERE series=?',(s,))}
                missing=old_dates-set(ds)
                if missing:raise ValueError(f'{s}: {len(missing)} previously archived dates missing; previous release preserved')
            # All old dates are present. Upsert instead of DELETE, so final-quality
            # observations cannot be downgraded by a replacement release.
        c.executemany("""INSERT INTO observation VALUES(?,?,?,?,?,?)
        ON CONFLICT(series,observed_at) DO UPDATE SET value=excluded.value,quality=excluded.quality,
        source=excluded.source,retrieved_at=excluded.retrieved_at
        WHERE (observation.quality!='final' OR excluded.quality='final')
        AND (observation.value!=excluded.value OR observation.quality!=excluded.quality OR observation.source!=excluded.source)""",clean)
    return len(clean)
