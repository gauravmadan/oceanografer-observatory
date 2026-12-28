"""Copy only static, manifest-listed public assets into a website checkout. No Git push."""
import argparse,json,pathlib,re,shutil,os
from common import ROOT,atomic
SITE=ROOT/'observatory'
def deploy(root,allow_existing=False):
    root=root.resolve()
    if not root.is_dir():raise ValueError('Website root must exist')
    dest=root/'observatory'
    if dest.resolve()==SITE.resolve():raise ValueError('Destination is the project source')
    if dest.is_symlink():raise ValueError('Refusing symlink destination')
    marker=dest/'.oceanografer-observatory'
    if dest.exists() and not marker.is_file() and not allow_existing:raise ValueError('Existing unmanaged observatory. Back it up, then use --replace-existing.')
    snap=json.loads((SITE/'data/snapshot.json').read_text())
    if snap.get('schema')!=1 or not snap.get('generated'):raise ValueError('Generate actual publication snapshot first')
    assets=['index.html','style.css','app.js']
    for item in snap.get('maps',[])+snap.get('figures',[]):
        name=item['file']
        if not re.fullmatch(r'maps/[a-zA-Z0-9_-]+\.png',name):raise ValueError('Invalid manifest asset')
        assets.append(name)
    # Validate all files first; previous snapshot remains intact until all copies succeed.
    assets=list(dict.fromkeys(assets))+['data/snapshot.json']
    for rel in assets:
        src=SITE/rel;target=dest/rel
        if not src.is_file() or src.is_symlink() or target.is_symlink() or target.parent.is_symlink():raise ValueError('Missing/symlinked asset: '+rel)
    for rel in assets:
        target=dest/rel;atomic(target,(SITE/rel).read_bytes());target.chmod(0o644)
    atomic(marker,b'Managed Oceanografer standalone observatory\n')
    print('Synced',len(assets),'files to',dest)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('website_root',type=pathlib.Path);p.add_argument('--replace-existing',action='store_true');a=p.parse_args();deploy(a.website_root,a.replace_existing)
