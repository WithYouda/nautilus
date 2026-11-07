"""Calibrate the N07 behavior and local-inheritance graders against the public fixture."""
import argparse
import asyncio
import json
from pathlib import Path

from app.artifact_checker import DesktopArtifactChecker
from n06_app import HERE, ROOT, sha


async def run(node):
    suite = json.loads((HERE / 'n07-suite.json').read_text())
    parent = (ROOT / suite['fixture']).read_text().strip()
    correct = parent.replace('moves.pop();', 'moves.splice(-2,2);')
    broken_reset = correct.replace('moves=[];window.nautilusState.write', 'moves.pop();window.nautilusState.write')
    assert parent != correct != broken_reset
    checker = DesktopArtifactChecker.available(node, ROOT)
    # Obtain the real compatible-state description from the production checker.
    plan = [{'op':'click','selector':'#board button:nth-child(2)'},
            {'op':'text','selector':'#board button:nth-child(2)','value':'●'}]
    receipt = await checker.check({'contract':'interaction/1','checks':plan,'parent_digest':sha(parent.encode()),
        'initial':None,'parent_spec':json.loads(parent),'candidate':correct},sha(parent.encode()),sha(correct.encode()))
    assert receipt['passed'] and receipt.get('local_state_shape')
    cases = [('reference',correct,True,None), ('unchanged',parent,False,'undo_even_and_reload'),
             ('broken_reset',broken_reset,False,'reset_note_and_black_first')]
    results = {}
    for name,code,passed,failed_step in cases:
        request = {'contract':suite['grader'],'parent':parent,'candidate':code}
        if name == 'reference':
            request.update(parent_answer_id='source', local_parent={
                'answer_id':'source','digest':sha(parent.encode()),'shape':receipt['local_state_shape']})
        result = await checker.check(request,sha(parent.encode()),sha(code.encode()))
        results[name] = result
        assert result['passed'] == passed and result.get('failed_step') == failed_step, result
        if name == 'reference':
            assert result['private_state']['passed'], result
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', type=Path, required=True)
    print(json.dumps(asyncio.run(run(parser.parse_args().node)),ensure_ascii=False,indent=2))
