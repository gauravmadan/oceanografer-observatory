"""Scientific presentation classification; no interpolation or merging of data."""
def series_segments(key):
    if key.startswith(('gfs_', 'op_spna_', 'ostia_', 'model_spna_')) or (key.startswith('duacs_') and not key.startswith('duacs_my_')) or (key.startswith('argo_') and not key.endswith('monthend')):
        return ['operational']
    if key.startswith(('era5_pulse_', 'co2_mlo_', 'arctic_ice_', 'antarctic_ice_')):
        return ['operational','archive']
    if key.startswith(('global60_sst_', 'spna_sst_')) and 'monthly' not in key:
        return ['operational','archive']
    return ['archive']

def period_kind(key):
    if key.startswith('rapid_'):return 'release'
    if 'annual' in key:return 'annual'
    if key.startswith('ohc_'):return 'archive'
    if 'monthly' in key or key.endswith('monthend') or key.startswith('nino34_'):return 'monthly'
    if key.startswith('argo_'):return 'window'
    return 'daily'

def map_segments(name,section):
    return ['archive'] if section=='circulation' else ['operational']

HEALTH={
    'gfs':('GFS analyses','noaa'),
    'gfs-departure':('GFS / ERA5 departure','era5'),
    'operational-ocean':('Copernicus operational ocean','cmems'),
    'operational-sections':('Operational Atlantic sections','cmems'),
    'operational-departure':('Operational ocean / GLORYS departure','cmems'),
    'ostia':('OSTIA foundation SST','cmems'),
    'history:glorys-sss-monthly':('GLORYS monthly salinity','cmems'),
    'rapid_release_check':('RAPID release monitor','rapid'),
    'job:era5-maps':('ERA5 spatial maps','era5'),
    'job:ocean-history':('Ocean history collection','cmems'),
}
