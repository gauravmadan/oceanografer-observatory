"""Explicit public allowlist. Never queries or copies private research series."""
SERIES={
'era5_pulse_global_t2m_c':('Global surface air temperature','°C','climate','ECMWF Climate Pulse','https://climate.copernicus.eu/climate-pulse','Daily ERA5-based average'),
'era5_pulse_global_anomaly_c':('Global air temperature anomaly','°C','climate','ECMWF Climate Pulse','https://climate.copernicus.eu/climate-pulse','Published daily anomaly, 1991–2020'),
'era5_pulse_global_climatology_c':('Global daily temperature climatology','°C','climate','ECMWF Climate Pulse','https://climate.copernicus.eu/climate-pulse','1991–2020 calendar-day reference'),
'gistemp_monthly_c':('Global surface temperature anomaly','°C','climate','NASA GISTEMP v4','https://data.giss.nasa.gov/gistemp/','Monthly, rebased from NASA 1951–1980 to 1991–2020 calendar-month means'),
'co2_mlo_daily_ppm':('Mauna Loa atmospheric CO₂','ppm','climate','NOAA GML','https://gml.noaa.gov/ccgg/trends/data.html','Daily dry-air mole fraction; Dec 2022–4 Jul 2023: Maunakea'),
'nino34_ersstv6_c':('Niño 3.4','°C','climate','NOAA PSL ERSST','https://psl.noaa.gov/data/climateindices/','Monthly SST anomaly; rebased to 1991–2020 calendar-month means'),
'ohc_global_2000_change_2005_zj':('Global ocean heat content change since 2005','ZJ','ocean','NOAA NCEI','https://www.ncei.noaa.gov/access/global-ocean-heat-content/','0–2000 m, relative to 2005'),
'global60_sst_anomaly_c':('Global 60°S–60°N SST anomaly','°C','ocean','NOAA OISST v2.1','https://www.ncei.noaa.gov/products/optimum-interpolation-sst','Daily regional SST minus NOAA PSL 1991–2020 calendar-day climatology'),
'spna_sst_anomaly_c':('Subpolar North Atlantic SST anomaly','°C','ocean','NOAA OISST v2.1','https://www.ncei.noaa.gov/products/optimum-interpolation-sst','45–65°N, 60–10°W; daily regional SST minus NOAA PSL 1991–2020 calendar-day climatology'),
'arctic_ice_extent_mkm2':('Arctic sea ice extent','million km²','cryosphere','NSIDC Sea Ice Index','https://nsidc.org/data/g02135','Daily extent; preliminary where indicated'),
'antarctic_ice_extent_mkm2':('Antarctic sea ice extent','million km²','cryosphere','NSIDC Sea Ice Index','https://nsidc.org/data/g02135','Daily extent; preliminary where indicated'),
'arctic_ice_anomaly_mkm2':('Arctic sea ice extent anomaly','million km²','cryosphere','NSIDC Sea Ice Index','https://nsidc.org/data/g02135','1991–2020 daily baseline, computed from available observations'),
'antarctic_ice_anomaly_mkm2':('Antarctic sea ice extent anomaly','million km²','cryosphere','NSIDC Sea Ice Index','https://nsidc.org/data/g02135','1991–2020 daily baseline, computed from available observations'),
'rapid_amoc_sv':('RAPID AMOC at 26.5°N','Sv','circulation','RAPID-MOCHA-WBTS','https://rapid.ac.uk/rapidmoc/','Released monthly transport; not real time'),
'duacs_spna_sla_m':('SPNA sea level departure · DUACS native reference','m','ocean','Copernicus Marine DUACS','https://data.marine.copernicus.eu/product/SEALEVEL_GLO_PHY_L4_NRT_008_046/description','Satellite altimetry NRT, native 1993–2012 reference; not a 1991–2020 climate anomaly'),
'duacs_spna_anomaly_ke':('SPNA anomaly kinetic energy','m²/s²','ocean','Copernicus Marine DUACS','https://data.marine.copernicus.eu/product/SEALEVEL_GLO_PHY_L4_NRT_008_046/description','Instantaneous ½(u′²+v′²) of native DUACS anomalous velocity; not a climatological departure or transport'),
'argo_spna_profile_count':('Argo profiles in 30-day window','profiles','ocean','Argo GDAC','https://argo.ucsd.edu/data/','Rolling sample count; not area weighted'),
'argo_spna_ct500':('Argo conservative temperature at 500 dbar','°C','ocean','Argo GDAC','https://argo.ucsd.edu/data/','Median of QC profiles in rolling window'),
'argo_spna_mld':('Argo sample median mixed layer depth','m','ocean','Argo GDAC','https://argo.ucsd.edu/data/','Density threshold Δσ₀=0.03 kg/m³ from 10 dbar'),
'model_spna_mld_m':('Model SPNA mixed layer depth','m','ocean','Copernicus Marine operational ocean physics','https://data.marine.copernicus.eu/product/GLOBAL_ANALYSISFORECAST_PHY_001_024/description','Area-weighted native model diagnostic'),
}
SERIES.update({
 'rapid_mht_pw':('RAPID meridional heat transport at 26.5°N','PW','circulation','RAPID-MOCHA-WBTS','https://rapid.ac.uk/data/heat-transport-data','Released monthly total heat transport; northward positive'),
 'rapid_fwt_sv':('RAPID meridional freshwater transport at 26.5°N','Sv','circulation','RAPID-MOCHA-WBTS','https://rapid.ac.uk/data/heat-transport-data','Released monthly total freshwater transport; northward positive'),
})
# Native-cadence RAPID records stay separate; no fabricated monthly averages.
for key,label in [('annual','Annual'),('5day','5-day'),('10day','10-day'),('daily','Daily')]:
 SERIES['rapid_amoc_'+key+'_sv']=(f'RAPID AMOC at 26.5°N · {label}','Sv','circulation','RAPID-MOCHA-WBTS','https://rapid.ac.uk/data/data-download/',f'{label} released transport; not real time')
SERIES.update({
 'global60_sst_c':('Global ocean surface temperature (60°S–60°N)','°C','ocean','NOAA OISST v2.1','https://www.ncei.noaa.gov/products/optimum-interpolation-sst','Daily, cosine-latitude weighted over valid ocean cells'),
 'spna_sst_c':('SPNA sea surface temperature','°C','ocean','NOAA OISST v2.1','https://www.ncei.noaa.gov/products/optimum-interpolation-sst','45–65°N, 60–10°W; daily area-weighted average'),
 'gistemp_annual_c':('Global annual surface temperature anomaly','°C','climate','NASA GISTEMP v4','https://data.giss.nasa.gov/gistemp/','Complete calendar years, rebased to 1991–2020 annual mean'),
 'ohc_atlantic_2000_change_2005_zj':('Atlantic ocean heat content change since 2005','ZJ','ocean','NOAA NCEI','https://www.ncei.noaa.gov/access/global-ocean-heat-content/','0–2000 m, relative to 2005; Atlantic includes Arctic'),
})
# Native calendar-month records and explicitly separate reanalysis products.
SERIES.update({
 'global60_sst_monthly_c':('Global ocean surface temperature · monthly','°C','ocean','NOAA OISST v2.1','https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html','60°S–60°N, area-weighted monthly wet-cell mean'),
 'global60_sst_monthly_anomaly_c':('Global ocean SST anomaly · monthly','°C','ocean','NOAA OISST v2.1','https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html','60°S–60°N; regional calendar-month 1991–2020 reference'),
 'spna_sst_monthly_c':('SPNA sea surface temperature · monthly','°C','ocean','NOAA OISST v2.1','https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html','45–65°N, 60–10°W, monthly wet-cell mean'),
 'spna_sst_monthly_anomaly_c':('SPNA SST anomaly · monthly','°C','ocean','NOAA OISST v2.1','https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html','Regional monthly 1991–2020 reference; 45–65°N, 60–10°W'),
 'duacs_my_spna_sla_monthly_m':('SPNA sea level departure · DUACS native reference · monthly','m','ocean','Copernicus Marine DUACS','https://data.marine.copernicus.eu/product/SEALEVEL_GLO_PHY_L4_MY_008_047/description','Satellite reprocessed DUACS; native 1993–2012 reference; area weighted; not a 1991–2020 climate anomaly'),
 'glorys_spna_sss_monthly':('SPNA near-surface salinity · GLORYS reanalysis','1','ocean','Copernicus Marine GLORYS12','https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_PHY_001_030/description','45–65°N, 60–10°W; monthly area-weighted practical salinity at uppermost native level (0–1 m); reanalysis'),
 'glorys_spna_mld_monthly_m':('SPNA mixed layer depth · GLORYS reanalysis','m','ocean','Copernicus Marine GLORYS12','https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_PHY_001_030/description','Monthly area-weighted model diagnostic; not an Argo observation'),
 'argo_spna_profile_count_monthend':('Argo profile count · month-end','profiles','ocean','Argo GDAC','https://argo.ucsd.edu/data/','Jointly QC-passed profiles in 30 days ending each month'),
 'argo_spna_ct500_monthend':('Argo conservative temperature at 500 dbar · month-end','°C','ocean','Argo GDAC','https://argo.ucsd.edu/data/','30-day profile median; ≥10 valid samples; not area weighted'),
 'argo_spna_sp500_monthend':('Argo practical salinity at 500 dbar · month-end','1','ocean','Argo GDAC','https://argo.ucsd.edu/data/','30-day profile median; ≥10 valid samples; not area weighted'),
 'argo_spna_mld_monthend':('Argo mixed layer depth · month-end','m','ocean','Argo GDAC','https://argo.ucsd.edu/data/','30-day profile median; ≥10 valid samples; density threshold 0.03 kg/m³'),
})
MAPS={}
for name,section,title,source,provider in [
 ('air','climate','Surface air temperature anomaly','ERA5 / Copernicus Climate Change Service','era5'),
 ('sst','ocean','Sea surface temperature anomaly','NOAA OISST v2.1','noaa'),
 ('ice','cryosphere','Sea ice concentration','NOAA / NSIDC','nsidc')]:
 for proj,label in [('robinson','Robinson'),('atlantic','Atlantic orthographic'),('pacific','Pacific orthographic'),('arctic','North polar stereographic'),('antarctic','South polar stereographic')]:
  if name=='ice' and proj not in ('arctic','antarctic'):continue
  MAPS[f'{name}-{proj}.png']=('v3',section,f'{title} · {label}',source,provider)
for name,section,title,source,provider in [
 ('sst-spilhaus','ocean','SST anomaly · Spilhaus','NOAA OISST','noaa'),
 ('sla-robinson','ocean','Sea level anomaly · Robinson','Copernicus Marine DUACS','cmems'),
 ('sla-spilhaus','ocean','Sea level anomaly · Spilhaus','Copernicus Marine DUACS','cmems'),
 ('sla-atlantic','ocean','North Atlantic sea level anomaly','Copernicus Marine DUACS','cmems'),
 ('geostrophic-speed','ocean','Geostrophic speed','Copernicus Marine DUACS','cmems'),
 ('geostrophic-eke','ocean','Anomaly kinetic energy','Copernicus Marine DUACS','cmems'),
 ('argo-locations','ocean','Argo profile sampling','Argo GDAC','argo'),
 ('argo-profiles','ocean','Ocean vertical structure','Argo GDAC','argo'),
 ('argo-ts','ocean','Temperature–salinity diagram','Argo GDAC','argo'),
 ('mld-model','ocean','Operational mixed layer depth','Copernicus Marine','cmems'),
 ('atlantic-section','ocean','Atlantic section at 50°N','Copernicus Marine','cmems')]:
 MAPS[name+'.png']=('v4',section,title,source,provider)

SERIES.update({
 'rapid_amoc_sigma0_sv':('RAPID AMOC · σ₀ coordinates','Sv','circulation','RAPID-MOCHA-WBTS','https://rapid.ac.uk/data/','Maximum in σ₀ > 27 kg m⁻³; monthly; potential density referenced to the surface'),
 'rapid_amoc_sigma2_sv':('RAPID AMOC · σ₂ coordinates','Sv','circulation','RAPID-MOCHA-WBTS','https://rapid.ac.uk/data/','Maximum in σ₂ > 36 kg m⁻³; monthly; potential density referenced to 2000 dbar'),
})
for key,label in [('depth','depth coordinates'),('sigma0','σ₀ coordinates'),('sigma2','σ₂ coordinates')]:
 MAPS[f'rapid-stream-{key}.png']=('v4','circulation',f'RAPID overturning streamfunction · {label}','RAPID-MOCHA-WBTS','rapid')

from operational_catalog import SERIES as OP_SERIES, MAPS as OP_MAPS
SERIES.update(OP_SERIES)
MAPS.update(OP_MAPS)
