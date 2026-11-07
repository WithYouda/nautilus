"""Replay the saved N07 boards with the same behavior checks and a flexible undo label."""
import argparse
import asyncio
import json
from pathlib import Path

from app.artifact_checker import DesktopArtifactChecker
from n06_app import HERE, ROOT, sha


async def grade(rows, candidates, node):
    case = json.loads((HERE / 'n07-suite.json').read_text())
    parent = (ROOT / case['fixture']).read_text().strip()
    checker = DesktopArtifactChecker.available(node, ROOT)
    for row in rows:
        version = row.get('candidate_sha256') or row.get('selected_digest')
        result = {'product':row['product'],'candidate_digest':version,'strict_reward':row['reward']}
        if version:
            code = (candidates / (version + '.json')).read_text()
            assert sha(code.encode()) == version
            receipt = await checker.check({'contract':'N07/undo-behavior-v2','parent':parent,'candidate':code},
                                          sha(parent.encode()),version)
            result.update(grader=receipt,behavior_reward=int(receipt['passed']))
        else:
            result.update(behavior_reward=0,failure=row['failure'])
        print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node',type=Path,required=True)
    parser.add_argument('--candidates',type=Path,required=True)
    parser.add_argument('trials',type=Path,nargs='+')
    args = parser.parse_args()
    rows = [json.loads(line) for path in args.trials for line in path.read_text().splitlines()]
    asyncio.run(grade(rows,args.candidates,args.node))
