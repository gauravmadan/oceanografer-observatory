"""Calendar-based trailing 12-month means. No interpolation or annual upsampling."""
import math
import numpy as np
import pandas as pd

METHOD = ("Trailing 12 consecutive calendar-month means, equal month weighting; "
          "submonthly months require >=80% expected samples and complete time coverage; "
          "no interpolation or smoothing of annual records.")

def cadence(series_id, s):
    if len(s)<3:return None
    if 'annual' in series_id or series_id.startswith('ohc_'):
        return None  # these NOAA OHC records are annual
    if 'monthly' in series_id or series_id.endswith('monthend') or series_id in {
        'rapid_amoc_sv','rapid_amoc_sigma0_sv','rapid_amoc_sigma2_sv','rapid_mht_pw','rapid_fwt_sv','nino34_ersstv6_c','gistemp_monthly_c'}:
        return 30
    if '_5day_' in series_id:return 5
    if '_10day_' in series_id:return 10
    dates=s.index.normalize().unique().sort_values()
    if len(dates)<3:return None
    step=float(np.median(np.diff(dates.values)/np.timedelta64(1,'D')))
    if .9<=step<=1.1:return 1
    if 4<=step<=6:return 5
    if 9<=step<=11:return 10
    # Irregular daily/Argo samples are not native monthly records.
    return None

def running_mean(s, series_id=''):
    """Series indexed by UTC-naive observation timestamps, returned at final month's date."""
    s=s.dropna().sort_index()
    s=s[~s.index.duplicated(keep='last')]
    step=cadence(series_id,s)
    if step is None:return pd.Series(dtype=float)
    # Daily/subdaily duplicates must not count toward monthly sampling completeness.
    if step!=30:
        s=s.groupby(s.index.normalize()).mean()
    periods=s.index.to_period('M')
    groups=s.groupby(periods)
    means={}; labels={}
    first,last=s.index.min().normalize(),s.index.max().normalize()
    for period,a in groups:
        start,end=period.start_time,period.end_time.normalize()
        if step==30:
            if len(a)!=1:continue  # cannot treat irregular multiple samples as a monthly mean
        else:
            expected=period.days_in_month/step
            if len(a)<math.ceil(.8*expected):continue
            if first>start+pd.Timedelta(days=step-1) or last<end-pd.Timedelta(days=step-1):continue
        means[period]=float(a.mean())
        labels[period]=a.index[-1] if step==30 else end
    if not means:return pd.Series(dtype=float)
    # Explicit missing months invalidate every intersecting 12-month window.
    idx=pd.period_range(min(means),max(means),freq='M')
    m=pd.Series(means,dtype=float).reindex(idx)
    v=m.rolling(12,min_periods=12).mean().dropna()
    return pd.Series(v.values,index=pd.DatetimeIndex([labels[p] for p in v.index]),dtype=float)

def public_points(s,series_id):
    return [[d.isoformat()+'Z',float(v)] for d,v in running_mean(s,series_id).items()]
