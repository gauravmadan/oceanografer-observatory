"""Use the existing guarded publisher; token is never put in an URL or command argument."""
import argparse,os,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def main():
    p=argparse.ArgumentParser();p.add_argument('--website',type=Path,required=True);a=p.parse_args()
    if os.environ.get('CLOUD_PUBLISH')!='true':raise ValueError('Publication not enabled')
    if not os.environ.get('PAGES_TOKEN'):raise ValueError('PAGES_TOKEN missing')
    import json
    result=json.loads((ROOT/'.cloud-result.json').read_text())
    if not result.get('validated') or result['mode']=='validate':raise ValueError('Refusing publication of test run')
    with tempfile.TemporaryDirectory() as d:
        ask=Path(d)/'askpass.sh';ask.write_text('#!/bin/sh\ncase "$1" in\n  *Username*) printf "%s\\n" "x-access-token";;\n  *) printf "%s\\n" "$PAGES_TOKEN";;\nesac\n');ask.chmod(0o700)
        env=dict(os.environ,GIT_ASKPASS=str(ask),GIT_TERMINAL_PROMPT='0',OBSERVATORY_STATE=str(ROOT/'private'),GIT_AUTHOR_NAME='Oceanografer Observatory',GIT_AUTHOR_EMAIL='41898282+github-actions[bot]@users.noreply.github.com',GIT_COMMITTER_NAME='Oceanografer Observatory',GIT_COMMITTER_EMAIL='41898282+github-actions[bot]@users.noreply.github.com')
        # Existing publisher enforces the known website origin, clean checkout, snapshot coverage and allowed paths.
        subprocess.run([sys.executable,'daily-publish.py','--repo',str(a.website.resolve()),'--publish-only'],cwd=ROOT,env=env,check=True,timeout=45*60)
if __name__=='__main__':main()
