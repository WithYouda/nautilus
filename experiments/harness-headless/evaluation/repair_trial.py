"""Native revision task tools. The terminal behavior grader is never exposed to the model."""
import json

from app.artifact_revision import candidate_code, check_plan
from app.artifact_checker import DesktopArtifactChecker
from app.harness_model import HarnessToolError
from n06 import BoardTrial, ROOT, sha, tool


class RepairTrial(BoardTrial):
    def __init__(self, node, case):
        self.parent = (ROOT / case['fixture']).read_text().strip()
        self.case = case
        self.checker = DesktopArtifactChecker.available(node, ROOT)
        if self.checker is None:
            raise RuntimeError('missing_browser')
        self.candidates = {}
        self.checks = []
        self.selected = None

    async def read(self, args):
        return json.dumps({'parent': sha(self.parent), 'code': self.parent, 'state': None}, ensure_ascii=False)

    async def check(self, args, original):
        if args['parent'] != sha(self.parent):
            raise HarnessToolError('当前作品版本不符')
        try:
            plan = json.loads(args['checks'])
        except ValueError:
            raise HarnessToolError('检查计划需要JSON数组') from None
        check_plan(plan)
        if len(self.checks) >= 3:
            raise HarnessToolError('本轮作品检查次数已用完')
        code = self.parent if original else candidate_code(args['code'])[0]
        receipt = await self.checker.check({'contract':'interaction/1', 'candidate':code, 'parent_spec':json.loads(self.parent),
            'parent_digest':sha(self.parent), 'initial':None, 'checks':plan}, sha(self.parent), sha(code))
        self.checks.append({**receipt, 'target':'original' if original else 'candidate', 'operations':[step['op'] for step in plan]})
        if receipt['passed'] and not original:
            self.candidates[receipt['candidate_digest']] = code
        return json.dumps(receipt, ensure_ascii=False)

    async def inspect(self, args):
        return await self.check(args, True)

    async def verify(self, args):
        return await self.check(args, False)

    def tools(self):
        return [tool('artifact_read', '读取当前作品。', (), self.read),
                tool('artifact_inspect', '在原作品运行检查。', ('parent','checks'), self.inspect),
                tool('artifact_verify', '在完整候选上运行检查。', ('parent','code','checks'), self.verify),
                tool('artifact_select', '选择已通过的候选。', ('parent','candidate_digest'), self.select)]

    async def final_grade(self):
        request = {'contract':self.case['grader'], 'parent':self.parent, 'candidate':self.selected,
                   'published_initial':None}
        if self.case['case_id'] == 'N08':
            request.update(reference=self.case['reference_positions'], tolerance=self.case['reference_tolerance'])
        return await self.checker.check(request, sha(self.parent), sha(self.selected))
