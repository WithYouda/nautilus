"""Exercise script identity and opt-in boundaries on the actual desktop checker, without a model."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from app.artifact_checker import DesktopArtifactChecker

ROOT = Path(__file__).resolve().parents[3]


async def check(node):
    checker = DesktopArtifactChecker.available(node, ROOT)
    if checker is None:
        raise RuntimeError('Desktop checker unavailable')
    script = "document.querySelector('#go').onclick = () => {\n  const missing = undefined;\n  missing.push(1);\n};"
    spec = {'version':2,'initialHeight':180,'css':'','html':'<button id="go">前进</button>',
            'jsFunctions':'window.unrelated = true;','jsExpressions':['void 0;',script]}
    results = {}
    for name, code, locate in [('expression',script,True),('author_source_url',script+'\n//# sourceURL=author.js',True),
                               ('old_contract',script,False)]:
        spec['jsExpressions'][1] = code
        candidate = json.dumps(spec,ensure_ascii=False)
        digest = hashlib.sha256(candidate.encode()).hexdigest()
        req = {'contract':'interaction/1','candidate':candidate,'parent_digest':digest,
               'checks':[{'op':'click','selector':'#go'},{'op':'visible','selector':'#go'}],
               'initial':None,'parent_spec':spec,'inspect_original':True,'locate_source':locate}
        result = await checker.check(req,digest,digest)
        assert result['passed'] is False and result['failed_step']=='1.click' and 'push' in result['detail']
        if name == 'expression':
            point = result['source_location']
            assert (point['field'],point['line'],point['column'],point['excerpt']) == ('jsExpressions.1',3,11,'  missing.push(1);')
        else:
            assert 'source_location' not in result
        results[name] = result
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node',required=True,type=Path)
    print(json.dumps(asyncio.run(check(parser.parse_args().node)),ensure_ascii=False,indent=2))
