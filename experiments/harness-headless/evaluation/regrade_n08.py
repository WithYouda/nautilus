"""Apply the supplemental behavioral grader to unchanged synthetic candidates. No model requests."""
import argparse
import asyncio
import json
from pathlib import Path

from app.artifact_checker import DesktopArtifactChecker
from n06_app import HERE, ROOT, sha


async def regrade(args):
    suite = json.loads((HERE / 'n08-suite.json').read_text())
    parent = (ROOT / suite['fixture']).read_text().strip()
    checker = DesktopArtifactChecker.available(args.node, ROOT)
    if not checker:
        raise RuntimeError('missing_browser')
    for path in args.candidate:
        code = path.read_text().strip()
        digest = sha(code.encode())
        result = await checker.check({'contract':args.contract, 'parent':parent,'candidate':code,
                                      'published_initial':None}, sha(parent.encode()), digest)
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', type=Path, required=True)
    parser.add_argument('--contract', choices=('N08/behavior-v2','N08/behavior-v3','N08/behavior-v4'), default='N08/behavior-v2')
    parser.add_argument('candidate', type=Path, nargs='+')
    asyncio.run(regrade(parser.parse_args()))
