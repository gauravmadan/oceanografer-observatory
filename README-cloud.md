# Oceanografer: migration from Mac to GitHub Actions + private R2

This is an incremental migration, not a replacement of the scientific collectors.
It exports the **installed** code, preserving local fixes, and snapshots your existing
SQLite archive, RAPID release and scientific cache. It never commits the raw archive
or credentials to GitHub; provider access is configured using GitHub Actions
encrypted secrets. Your public site remains unchanged until final cutover.

## 1. R2 credentials (once)

In the Cloudflare dashboard, R2 > Overview > API Tokens > Manage > Create Account
API Token, select **Object Read & Write**, and restrict it to the private
`oceanografer-observatory` bucket. Save the S3 endpoint (without a bucket path), Access
Key ID and Secret Access Key. Keep these out of Git and chat. No public R2 URL, custom
domain, CORS, or R2.dev access is necessary. Do not set a bucket lifecycle rule that
deletes checkpoint objects.

## 2. Copy the actual installed source, not an old ZIP

Unzip this download so that the folder is `~/Downloads/oceanografer-cloud-migration`.
Use a **new** Git checkout. If a command fails, stop and inspect rather than blindly
continuing.

```bash
cd ~/Developer
git clone https://github.com/gauravmadan/oceanografer-observatory.git oceanografer-cloud
cd ~/Downloads/oceanografer-cloud-migration
~/Developer/oceanografer-observatory/.venv/bin/python prepare-cloud.py
git -C ~/Developer/oceanografer-cloud status --short
git -C ~/Developer/oceanografer-cloud diff --cached --stat
```

The script copies an explicit allowlist and stages only those files. It refuses
missing/modified destination files, unexpected origin and suspicious literal
credentials. Because this is a PUBLIC repository, review the **entire** staged
diff for private strings before committing. The pattern scan is not a guarantee.
It preserves current code, including local adjustments. It does not modify the
existing local project, website checkout, or launch agent.

```bash
git -C ~/Developer/oceanografer-cloud diff --cached
```

After review (press q to exit the Git pager), commit and push:

```bash
git -C ~/Developer/oceanografer-cloud commit -m "Set up cloud observatory"
git -C ~/Developer/oceanografer-cloud push -u origin main
```

If your brand-new checkout has an unborn branch other than main, rename it with
`git -C ~/Developer/oceanografer-cloud branch -M main` before exporting. GitHub
Desktop can also commit/push the staged files. For HTTPS CLI auth, GitHub CLI can
configure credentials via `gh auth setup-git`.

## 3. Configure private secrets and upload the first checkpoint

If GitHub CLI is not installed, install it and authenticate:

```bash
brew install gh
gh auth login --web
gh auth status
```

Use the existing project environment (only boto3 is added):

```bash
cd ~/Downloads/oceanografer-cloud-migration
~/Developer/oceanografer-observatory/.venv/bin/python -m pip install 'boto3>=1.40,<2'
~/Developer/oceanografer-observatory/.venv/bin/python configure-cloud.py --seed
```

Enter the three R2 values and your existing CDS API personal access token and
Copernicus Marine account credentials when prompted. Secret input is hidden, passed
via stdin to GitHub CLI, and never stored in a local credential file by this script.
Endpoint is not a secret but is stored as a GitHub secret along with the other values.
You must have accepted required dataset licences using the respective provider
accounts. Do not copy credentials directly into your workflow or source code.

The one-time seed locks the local update/publisher, creates a consistent SQLite
backup (including WAL changes), copies the configuration with the local website
path removed, and uploads allowed private cache/map files in immutable hashed objects.
The database and RAPID are verified. If the publisher is running, wait for it to
finish; do not kill it. A seed cannot overwrite an existing committed checkpoint.
If an interrupted initial seed has no current checkpoint, rerun it; uploaded
blobs are reused. If the checkpoint committed successfully, use report instead.

If needed, you can configure the six secrets in the GitHub UI instead
(Settings > Secrets and variables > Actions > New repository secret):
`R2_ENDPOINT`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `CDSAPI_KEY`,
`COPERNICUSMARINE_SERVICE_USERNAME`, `COPERNICUSMARINE_SERVICE_PASSWORD`.
Then seed directly, privately:

```bash
~/Developer/oceanografer-observatory/.venv/bin/python template/cloud_state.py seed --project ~/Developer/oceanografer-observatory --prompt
```

To check the uploaded state privately:

```bash
~/Developer/oceanografer-observatory/.venv/bin/python template/cloud_state.py report --prompt
```

## 4. Test cloud operation (no site changes)

At https://github.com/gauravmadan/oceanografer-observatory/actions open **Oceanografer
cloud observatory** > Run workflow > branch main > mode **validate**.
It installs scientific dependencies on an ephemeral Ubuntu runner, runs offline
regression tests, downloads the current public website and restores the full
private archive from R2. It generates a fresh local snapshot and checks that
previously published dates and RAPID are retained and all figures pass checksum
validation. It cannot update R2 or the public website in this mode.

Then run **operational**. This allows source fetches and persists a new private
checkpoint, but does not publish while CLOUD_PUBLISH is unset. Run **historical**
for the RAPID release check and retrospective ocean history. Use **argo-only** for a
manual Argo retry; it saves a validated private checkpoint but never publishes to
the website. A red run caused by a
single independent provider can still retain a validated checkpoint; see the run
summary. Private source diagnostics (when a checkpoint was committed) can be read
locally with:

```bash
~/Developer/oceanografer-observatory/.venv/bin/python template/cloud_state.py report --prompt --details
```

IMPORTANT: Keep the Mac publisher enabled until the cloud validation and updates
work. If the Mac publishes additional dates after the initial seed, the guard
may reject a cloud snapshot that lacks those dates. Run the necessary cloud
collectors to catch up; do not remove the coverage guard.

## 5. Only after tests: cut over to cloud publication

Create a fine-grained GitHub personal access token restricted to the
**gauravmadan.github.io** repository (not all repositories), with Contents
read/write, choosing a reasonable expiry. This is required because the default
GITHUB_TOKEN of the separate code repo cannot write to the website repository.
For branch-based Pages, commits from a default workflow token also do not trigger
the Pages rebuild. Enter it as a secret in the code repo:

```bash
cd ~/Downloads/oceanografer-cloud-migration
~/Developer/oceanografer-observatory/.venv/bin/python configure-cloud.py --publish-token
```

Run **full** with publication still disabled and verify that it is caught up.
When ready to cut over, ensure no local Mac daily publish is in progress and
disable its launch agent (do not delete your project or local datasets):

```bash
cd ~/Developer/oceanografer-observatory
.venv/bin/python daily-publish.py --remove
```

In the CODE repo Settings > Secrets and variables > Actions > **Variables**,
create `CLOUD_PUBLISH` = `true`. Run workflow mode **publish-only**, verify
the successful Git commit and live https://oceanografer.com/observatory/, then
create `CLOUD_ACTIVE` = `true` to turn on scheduled runs.

The scheduler checks for updates twice daily at 06:00 and 18:00 UTC.
Routine operational and enabled climate source collectors use the existing
cache/conditional-fetch logic; the heavier RAPID release check and ocean-history
jobs run on Monday at 06:00 UTC only. All jobs can be run manually.
A dedicated runner concurrency group and conditional checkpoint writes prevent
overlapping cloud writers. The existing guarded publisher only changes managed
Observatory paths and will reject a dirty website checkout or archive regression.
Do not leave both cloud and Mac publishers enabled.

## Operation and limits

- Argo uses the authoritative GDAC index and retains individual revision-keyed
  profile files in the private checkpoint. For a large backlog it can download
  matching revisions from the official Euro-Argo daily AWS mirror; a mismatched
  or missing revision is never silently substituted. Interrupted downloads are
  resumed from the checkpoint, and a failing/throttling mirror stops receiving
  new requests for the rest of that round. No incomplete profile window is used.
- The full current checkpoint is restored into each fresh runner; only new or
  changed content-addressed blobs are uploaded. External providers are still
  queried according to each collector's existing freshness logic, not blindly
  refetched as a full historical archive. Not every upstream supports ETags.
- The current checkpoint and every checkpoint superseded within the past 48
  hours are retained. Cloud-only cleanup retires older checkpoints and removes
  managed objects only when they are unreferenced by all retained checkpoints
  and at least 48 hours old. Replacement age, not the original image upload
  age, determines the rollback window. Current files, including scientific
  archives and shared blobs, are never deleted. Cleanup runs even when nothing
  changes; the log records reclaimed storage. The 8 GB safety threshold
  applies to this checkpoint namespace, not account-level charges.
  Large growing caches can make a checkpoint fail instead of exceeding the
  threshold. Review stored usage and take action before adjusting the limit.
- Existing manually downloaded RAPID data stays in R2. Newly advertised releases
  are detected weekly; a new consent-gated official file still requires manual
  authorized download/import. No fabricated transports or scraping around consent.
- Standard GitHub runners for a public repository are free, but scheduled
  workflows may be automatically disabled after 60 days of repository inactivity.
  Re-enable the workflow in Actions if necessary; monitor GitHub notifications.
  Scheduled times are not a hard real-time guarantee.
- Secrets can expire/revoke and data providers may have quotas, terms or outages.
  The public website keeps its previous data when a validation fails. Review
  R2 usage/operation charges and GitHub Actions logs. Raw diagnostics are held
  privately, not posted as public job artifacts.
- First-run live provider compatibility, actual cache size, runtime and website
  deployment require validation in your own accounts. This package was tested
  against an earlier installed-source version and mock R2, not your live R2.
- To pause cloud runs, set CLOUD_ACTIVE and CLOUD_PUBLISH to false and let any
  already active workflow finish before switching back to the Mac publisher.
  After cutover, do NOT automatically publish from stale local state. Restore
  the cloud checkpoint into a new, separate directory and reconcile before
  switching back. Your original local data is retained as a backup.

Official references:
https://developers.cloudflare.com/r2/get-started/s3/
https://developers.cloudflare.com/r2/pricing/
https://docs.github.com/en/actions/reference/runners/github-hosted-runners
https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows
https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site

### Reference-period / publication migration

All climatological anomalies use the 1991–2020 reference. GISTEMP monthly and
annual and ERSST Niño 3.4 are rebased from their native anomalies using the
complete 30-year calendar-month (or annual) sample. Sea-ice extent uses each
calendar day's available 1991–2020 observations, requiring at least 27 years
(5 on Feb 29). Daily OISST uses the NOAA PSL native 0.25° 1991–2020 daily long-term
mean; Feb 29 is the average of the Feb 28 and Mar 1 reference fields. Regional
daily departures subtract the regional climatological mean from the absolute
regional SST. Spatial differences use exact native grid alignment. Monthly
OISST and ERA5 already have a 1991–2020 reference. GFS is an unadjusted
cross-product departure from equivalent ERA5 sampling.

Native DUACS sea level reference (1993–2012), GLORYS cross-product departures
(1993–2020), potential density anomaly, kinetic energy of anomalous velocity,
and heat-content changes since 2005 are not recast as climate anomalies.

The first cloud run downloads NOAA's daily reference (listed size ~1.4 GB)
and stores only a compressed, SST-only native grid plus regional climatology
in the private checkpoint. This is a one-time download/derivation; the
existing 8 GB namespace budget remains enforced. Archived anomaly timestamps
are preserved in one SQLite transaction with an idempotent migration marker.
The cached SST maps are regenerated using the original dated SST grids.
Any failed migration or snapshot reference check stops checkpoint and site
writes. Figures show native time series without annual-mean overlays; the
interactive checkbox is still optional and off by default. The interactive plots retain the website typography. Static publication plots and newly generated maps use bundled Montserrat Regular and Bold (version 9.000, subset from the supplied OTF fonts, under the SIL Open Font License in fonts/OFL-Montserrat.txt). The publication chart footer uses tightly stacked, left-aligned data and source metadata, balanced against the enlarged website IBM Plex Mono wordmark and its amber punctuation. Both footer boxes are vertically centred against one another. The same footer layout is used on static maps and sections, with a minimal title and longer scientific context in website captions. Existing cached spatial products stay valid until their collectors regenerate the layout from the same or a newer observation date. RAPID streamfunctions can be restyled from the cached validated release without fetching new data. The summary cards show Period, Last validated and Source only.

**Read-only validation on the staging branch** (restore checkpoint and run
migration in the temporary GitHub runner, without saving or publishing):

    gh workflow run observatory.yml --ref baseline-1991-2020 -f mode=validate
    gh run watch

Once successful and merged, run `--ref main -f mode=publish-only` to commit the
migrated checkpoint and publish. Subsequent scheduled runs reuse it. No changes
to the R2 or website credentials are required.

Seasonal publication plots show each historical year as an individual daily trajectory, coloured by decade, with the latest available year highlighted in coral. Incomplete decades show their actual year span and count. Missing observations remain gaps. No historical averaging, range shading or annual-mean overlay is drawn.
