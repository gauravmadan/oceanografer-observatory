"""Public allowlist for the new operational layer; observations and model estimates stay separate."""
GFS_URL='https://www.ncei.noaa.gov/products/weather-climate-models/global-forecast'
OCEAN_URL='https://data.marine.copernicus.eu/product/GLOBAL_ANALYSISFORECAST_PHY_001_024/description'
OSTIA_URL='https://data.marine.copernicus.eu/product/SST_GLO_SST_L4_NRT_OBSERVATIONS_010_001/description'
GFS_SOURCE='NOAA NCEP GFS'
OCEAN_SOURCE='Copernicus Marine operational ocean physics'
OSTIA_SOURCE='Met Office OSTIA'
DEPTHS=(0,100,500,1000,2000)
SECTION_LATITUDES=(26.5,50,60)
TS= 'Past valid-time operational model; recent dates are provisional and may include earlier forecast runs; not direct observations.'
OCEAN_SERIES={}
for depth in DEPTHS:
    label='uppermost native level' if depth==0 else f'{depth} m (vertical linear interpolation)'
    for v,title,unit in [('thetao','Potential temperature','°C'),('so','Practical salinity','1'),('sigma0','Potential density anomaly σ₀','kg/m³'),('sigma2','Potential density anomaly σ₂','kg/m³')]:
        OCEAN_SERIES[f'op_spna_{v}_{depth}m']=(f'SPNA {title.lower()} · {label}',unit,'ocean',OCEAN_SOURCE,OCEAN_URL, f'45–65°N, 60–10°W; area-weighted wet cells; {TS}')
for depth in (700,2000):
    OCEAN_SERIES[f'op_spna_ohc_0_{depth}m_zj']=(f'SPNA heat content · 0–{depth} m','ZJ','ocean',OCEAN_SOURCE,OCEAN_URL,f'Integrated over finite wet cells; θ relative to 0 °C; constant ρ=1025 kg/m³, cₚ=3990 J/kg/K; midpoint-inferred layer thickness. {TS}')
for depth in (1000,2000):
    OCEAN_SERIES[f'op_spna_fwc_0_{depth}m_km3']=(f'SPNA freshwater content · 0–{depth} m','km³','ocean',OCEAN_SOURCE,OCEAN_URL,f'Volume integral of (35−Sₚ)/35; Sₚ reference 35; midpoint-inferred layer thickness; signed freshwater equivalent. {TS}')
SERIES={'gfs_global_t2m_c':('Global 2 m temperature · GFS','°C','climate',GFS_SOURCE,GFS_URL,'Arithmetic mean of 00, 06, 12 and 18 UTC analysis initial fields; area-weighted; not an ERA5 daily mean'),
        'gfs_global_departure_c':('Global 2 m temperature departure · GFS','°C','climate',GFS_SOURCE,GFS_URL,'GFS four-synoptic-time daily mean minus ERA5 1991–2020 same calendar day and six-hour sampling; cross-product, unadjusted'),
        'ostia_spna_sst_c':('SPNA foundation SST · OSTIA','°C','ocean',OSTIA_SOURCE,OSTIA_URL,'0.05° daily L4 satellite/in-situ foundation SST; cosine-latitude-weighted valid ocean cells'),
        **OCEAN_SERIES}
MAPS={}
for proj,label in [('robinson','Robinson'),('atlantic','Atlantic orthographic'),('pacific','Pacific orthographic'),('arctic','North polar stereographic'),('antarctic','South polar stereographic')]:
    for kind,title in [('gfs-temp','GFS 2 m temperature'),('gfs-departure','GFS 2 m temperature departure')]:
        MAPS[f'{kind}-{proj}.png']=('v4','climate',f'{title} · {label}',GFS_SOURCE,'noaa')
MAPS['ostia-spna.png']=('v4','ocean','OSTIA foundation SST · North Atlantic',OSTIA_SOURCE,'cmems')
for field,title in [('thetao','Potential temperature'),('so','Practical salinity')]:
    for kind,label in [('absolute','daily fields'),('departure','departures from GLORYS monthly climatology')]:
        MAPS[f'op-{field}-{kind}.png']=('v4','ocean',f'SPNA {title.lower()} · {label}',OCEAN_SOURCE,'cmems')
for lat in SECTION_LATITUDES:
    key=str(lat).replace('.','p')
    MAPS[f'op-section-{key}.png']=('v4','ocean',f'Atlantic temperature and salinity section · {lat:g}°N, 60–10°W',OCEAN_SOURCE,'cmems')
