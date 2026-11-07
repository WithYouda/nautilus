"""Replay only existing artifacts; account separately for new and identical checks."""
import argparse
import asyncio
import json
from pathlib import Path

from app.artifact_checker import DesktopArtifactChecker
from n06_app import HERE,ROOT,sha


async def score(rows,candidates,node,prior=()):
    case=json.loads((HERE/'n11-suite.json').read_text())
    parent=(ROOT/case['fixture']).read_text().strip()
    checker=DesktopArtifactChecker.available(node,ROOT)
    grades={r['candidate_digest']:r['work_behavior'] for r in prior if r.get('work_behavior')
            and r['work_behavior'].get('contract')=='N11/recovered-undo-v1'
            and r['work_behavior'].get('parent_digest')==sha(parent.encode())}
    for row in rows:
        version=row.get('candidate_sha256') or row.get('candidate_digest')
        terminal=(row.get('first_terminal') or {}).get('no_boundary') or {}
        version=version or terminal.get('candidate_sha256')
        if version:
            code=(candidates/(version+'.json')).read_text()
            assert sha(code.encode())==version
        if version and version not in grades:
            grades[version]=await checker.check({'contract':'N11/recovered-undo-v1','parent':parent,'candidate':code},
                                                 sha(parent.encode()),version)
        checks=row.get('browser_calls',row.get('checks'))
        before,after=[],[]
        for item in checks or []:
            key=(item.get('browser') or item.get('candidate'),item['plan'])
            (after if item['phase']=='continued' else before).append(key)
        yield {'sample':row['sample'],'candidate_digest':version,'strict':row.get('reward'),
               'work_behavior':grades.get(version),'additional_browser_checks':row.get('additional_browser_checks') if checks is None else len(after),
               'identical_browser_checks_repeated':row.get('identical_browser_checks_repeated') if checks is None else sum(item in before for item in after)}


async def main(args):
    rows=[json.loads(line) for line in args.trials.read_text().splitlines()]
    prior=[json.loads(line) for line in args.reuse.read_text().splitlines()] if args.reuse else []
    async for result in score(rows,args.candidates,args.node,prior):
        print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('trials',type=Path)
    cli.add_argument('--reuse',type=Path,help='Unchanged grader evidence for already-scored candidate digests');cli.add_argument('--candidates',required=True,type=Path);cli.add_argument('--node',required=True,type=Path)
    asyncio.run(main(cli.parse_args()))
