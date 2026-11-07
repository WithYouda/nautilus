"""Check two known single faults against the alternate-label curve grader, without a provider."""
import argparse
import asyncio
import json
from pathlib import Path

from app.artifact_checker import DesktopArtifactChecker
from n06_app import HERE, ROOT, sha


async def check(node):
    suite = json.loads((HERE/'n08-suite.json').read_text())
    parent = (ROOT/suite['fixture']).read_text().strip()
    source = '74ccc10cc6dac7a417b99364974dc0244cce117049973277a8510a917098338f'
    path = HERE.parent/'results/2026-11-08-artifact-policy/followup/candidates'/f'{source}.json'
    assert sha(path.read_bytes()) == source
    original = json.loads(path.read_text())
    checker = DesktopArtifactChecker.available(node, ROOT)
    variants = [
        ('different_button_action', 'html', '下一点 →</button>', '删除下一点</button>', 'render'),
        ('wrong_square', 'jsFunctions', "'，y = ' + (x * x)", "'，y = ' + (x * x + 1)", 'render'),
    ]
    results = {}
    for name, field, old, new, expected in variants:
        assert original[field].count(old) == 1
        code = json.dumps({**original, field: original[field].replace(old, new)}, ensure_ascii=False)
        result = await checker.check({'contract':'N08/behavior-v4', 'parent':parent, 'candidate':code, 'published_initial':None},
                                     sha(parent.encode()), sha(code.encode()))
        assert not result['passed'] and result['failed_step'] == expected
        results[name] = {key:result[key] for key in ('candidate_digest','contract','passed','failed_step')}
    return results


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--node', type=Path, required=True)
    print(json.dumps(asyncio.run(check(cli.parse_args().node)), ensure_ascii=False, indent=2))
