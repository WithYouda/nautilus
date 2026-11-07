"""H01. Only public parent and agent-chosen checks go to the six normal clients."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

from app.artifact_checker import DesktopArtifactChecker
from n06_app import HERE, ROOT, run as app_run, sha
from n06_native import run_product
from repair_trial import RepairTrial

SUITE = HERE/'holdout-cards.json'
NATIVE = HERE/'holdout-cards-native.json'
GRADER = HERE/'grade_holdout_cards.mjs'


def terminal_checker(node):
    checker = DesktopArtifactChecker.available(node, ROOT)
    if checker is None:
        raise RuntimeError('missing_browser')
    return replace(checker,script=GRADER)


class CardTrial(RepairTrial):
    async def final_grade(self):
        checker = terminal_checker(self.checker.node)
        return await checker.check({'contract':self.case['grader'],'parent':self.parent,'candidate':self.selected,
                                    'published_initial':None},sha(self.parent.encode()),sha(self.selected.encode()))


async def run(product,args,output):
    artifacts = Path(output)/'candidates'
    options = SimpleNamespace(**{**vars(args),'case':'H01','product':product,'artifacts':artifacts,'structured':True})
    case = json.loads(SUITE.read_text())
    if product.startswith('nautilus-'):
        options.suite_file = SUITE.name
        options.terminal_checker = terminal_checker(args.node)
        row = await asyncio.to_thread(app_run,options)
    else:
        native = json.loads(NATIVE.read_text())
        row = await run_product(product,options,NATIVE.name,native,case,CardTrial(args.node,case))
    if row['main_wall_seconds'] > case['main_wall_limit_seconds']:
        row.update(reward=0, failure='timeout')
    row['terminal_grader_sha256'] = sha(GRADER.read_bytes())
    return row
