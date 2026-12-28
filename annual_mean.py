"""Calendar-year means of available finite native observations."""
import numpy as np
import pandas as pd

METHOD = ("Calendar-year arithmetic means of available finite native observations; "
          "missing values are skipped and partial years (including the current year) are included. "
          "No minimum coverage threshold, interpolation or zero filling. "
          "Annual points are displayed at 1 July, clipped to the observed date range when necessary. "
          "Missing years are not interpolated. Already-annual records retain their native values.")

def annual_mean(s, series_id='', as_of=None):
    """Mean of available finite observations per calendar year; no coverage gate."""
    if s.empty or 'annual' in series_id or series_id.startswith('ohc_'):
        return pd.Series(dtype=float)
    if not isinstance(s.index,pd.DatetimeIndex):
        raise TypeError('Expected datetime-indexed observations')
    s=pd.to_numeric(s,errors='coerce').copy()
    if s.index.tz is not None:
        s.index=s.index.tz_convert('UTC').tz_localize(None)
    s=s[s.index.notna()].sort_index(kind='stable')
    s=s[np.isfinite(s.to_numpy(dtype=float))]
    s=s[~s.index.duplicated(keep='last')]
    if as_of is not None:
        end=pd.Timestamp(as_of)
        if end.tzinfo is not None:end=end.tz_convert('UTC').tz_localize(None)
        s=s[s.index<end.normalize()+pd.Timedelta(days=1)]
    values={}
    for year,a in s.groupby(s.index.year):
        center=pd.Timestamp(year=int(year),month=7,day=1)
        date=min(max(center,a.index[0]),a.index[-1])
        values[date]=float(a.mean())
    return pd.Series(values,dtype=float).sort_index()

def public_points(s,series_id):
    return [[d.isoformat()+'Z',float(v)] for d,v in annual_mean(s,series_id).items()]

def annual_gaps(s):
    """Explicit NaN separators for every missing year, including two-point records."""
    if len(s)<2:return s
    missing=s.index[1:][np.diff(s.index.year)>1]
    return pd.concat([s,pd.Series(np.nan,index=missing-pd.Timedelta(seconds=1))]).sort_index()
