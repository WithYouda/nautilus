"""Checked independent work. No parent state or history is inherited by a new artifact."""
from __future__ import annotations

import json

from .artifact_revision import (
    CHECK_COVERAGE_GUIDE, CONTRACT, MAX_CANDIDATES, MAX_CHECKS, SPAN_GUIDE, apply_edits, candidate_code, check_plan, check_schema,
    fence, output_source, parameters, previous_pass, strings, validate_edit, verify_answer,
)
from .generative_ui import ARTIFACT_EXECUTION_GUIDE, CONTENT_FIELDS, DIRECT_ARTIFACT_DELIVERY, generation_allowed
from .harness_journal import canonical, digest
from .harness_model import HarnessTool, HarnessToolError
from .interactive_learning import definitions
from .providers import ProviderError


SMOKE = []  # The host always checks visible rendering and a real reload.


def creation_prompt(messages, *, compact=False):
    messages = [dict(message) for message in messages]
    delivery = ('新建可运行作品时用artifact_create提交spec对象和实际检查动作；失败可按候选摘要局部修正。'
                '通过后只写简短答复，宿主附上作品。普通文字直接回答。')
    original = messages[0]['content']
    instructions = DIRECT_ARTIFACT_DELIVERY
    if compact:
        instructions = ARTIFACT_EXECUTION_GUIDE
        delivery = ('新建交互作品直接用artifact_create提交spec和完成用户要求所需的检查。用window.nautilusState.read()/write(value)'
                    '保存和恢复作品状态。需要运行说明可用空参数调用；失败按候选摘要修正。普通文字直接回答。')
    messages[0]['content'] = (original.replace(instructions, delivery, 1)
                              if instructions in original else original + '\n' + delivery)
    return messages


class ArtifactCreation:
    def __init__(self, journal, checker, check, *, allow_span=False, task_guidance=False, progress=None, typed_actions=False, visible_guidance=False):
        self.journal, self.checker, self.check = journal, checker, check
        self.allow_span = allow_span
        self.task_guidance = task_guidance
        self.progress = progress
        self.typed_actions = typed_actions
        self.visible_guidance = visible_guidance

    def records(self, name):
        return [r for r in self.journal.effects(results_for=name) if r['tool_name'] == name]

    def started(self):
        return bool(self.records('artifact_new_candidate') or self.records('artifact_standalone'))

    def result(self, name, key):
        row = next((r for r in self.records(name) if r['operation_key'] == key and r['state'] == 'applied'), None)
        if row is None:
            raise HarnessToolError('这个候选不属于本轮新作品')
        return json.loads(row['result_json'])

    def selected(self):
        rows = self.records('artifact_standalone')
        return next((json.loads(row['result_json']) for row in rows if row['state']=='applied'),None)

    def tool(self, *, compact=False, repair=False, existing_work=False):
        string = {'type': 'string'}
        step = check_schema(['click','fill','visible','absent','text','value','state','reload'], self.allow_span,
                            typed_actions=self.typed_actions, visible_guidance=self.visible_guidance)
        spec = parameters({'version':{'type':'integer','enum':[2]},'initialHeight':{'type':'integer'},'css':string,
                           'html':string,'jsFunctions':string,'jsExpressions':{'type':'array','items':string}})
        properties = {'checks':{'type':'array','items':step}}
        if not repair:
            properties.update(spec=spec, code=string)
        if not compact or repair:
            properties.update(base_digest=string, edits={'type':'array','items':parameters({
                'field':string,'old_string':string,'new_string':string})})
        description = ('修正本轮新作品，只需base_digest和必要的检查动作；修改内容时用edits做唯一匹配。' if repair else
            '创建并检查独立作品。直接提交spec对象和完成用户要求所需的检查动作与结果断言，不必凑检查数量。空参数读取运行说明。')
        if self.task_guidance:
            if existing_work and not repair:
                description = ('仅当用户要求另建独立作品时使用，不继承原作品状态。'
                               '修改当前作品用artifact_edit或artifact_propose。' + description)
            description += CHECK_COVERAGE_GUIDE
        schema = {'name':'artifact_repair' if repair else 'artifact_create','description':description + (SPAN_GUIDE if self.allow_span else ''),
                  'parameters':{'type':'object','properties':properties,'additionalProperties':False}}
        async def unavailable(args):
            raise HarnessToolError('作品操作缺少本轮宿主')
        def validate_call(args):
            self.validate(args)
            if self.typed_actions and 'checks' in args and args['checks'] != SMOKE:
                check_plan(args['checks'], allow_span=self.allow_span)

        return HarnessTool(schema, validate_call, unavailable, execute_scoped=self.create, recover_result=self.recover_result, step_receipt=True)

    @staticmethod
    def validate(args):
        if args == {}:
            return
        if not isinstance(args, dict) or set(args) - {'spec','code','base_digest','edits','checks'}:
            raise HarnessToolError('请输入完整定义或本轮候选的局部替换')
        content = {key:value for key,value in args.items() if key != 'checks' and value is not None}
        if 'spec' in content:
            if set(content) != {'spec'} or not isinstance(content['spec'], dict) or set(content['spec']) != set(CONTENT_FIELDS):
                raise HarnessToolError('spec是完整对象，字段为 ' + '、'.join(CONTENT_FIELDS))
        elif 'code' in content:
            strings(content, ('code',))
        elif set(content) == {'base_digest'}:
            strings(content, ('base_digest',))
            if len(content['base_digest']) != 64:
                raise HarnessToolError('请输入本轮候选摘要')
        else:
            validate_edit(content)

    async def verify(self, code, version, checks, call_id=None):
        self.check()
        try:
            request = {'contract':CONTRACT, 'parent_digest':None, 'parent_spec':None,
                'candidate':code, 'checks':checks, 'initial':None}
            options = {'progress':lambda step:self.progress(call_id, step)} if self.progress and call_id else {}
            receipt = await self.checker.check(request, None, version, **options)
        except (OSError, HarnessToolError) as error:
            receipt = {'passed':False,'failed_step':'browser','detail':str(error) if isinstance(error,HarnessToolError) else '作品检查宿主不可用'}
        self.check()
        return receipt

    def candidate(self, args):
        raw = (json.dumps(args['spec'], ensure_ascii=False, separators=(',', ':'), allow_nan=False)
               if args.get('spec') is not None else args.get('code'))
        if raw is None:
            base = self.result('artifact_new_candidate','new:'+args['base_digest'])
            raw = apply_edits(base['code'],args['edits']) if args.get('edits') else base['code']
        if 'code' in args:
            raw = output_source(self.journal, raw, args.get('checks'))
        return candidate_code(raw, allow_legacy=True)

    def recover_result(self, args, call_id):
        self.check()
        if not args:
            return None
        try:
            _, version = self.candidate(args)
        except (ValueError,HarnessToolError):
            return None
        chosen = self.selected()
        if chosen is not None:
            if chosen['digest'] == version:
                return canonical({k:v for k,v in chosen.items() if k != 'code'}), False
            return None
        checks = args.get('checks')
        if checks is None and 'code' in args:
            checks = SMOKE
        info = {'digest':version,'checks_digest':digest(checks)}
        verdict = self.journal.applied_effect('new-check:'+call_id,'artifact_new_verdict',info)
        if verdict is None:
            return None
        report = {'candidate_digest':version, **verdict}
        if verdict['passed']:
            # The browser finished but selection never committed. The matching
            # plan may be completed explicitly without running the browser again.
            report['retry'] = '已有通过的检查，本轮新作品尚未选定。用 base_digest 和相同的 checks 继续。'
        return 'Error: ' + canonical(report), True

    async def create(self, args, call_id):
        self.validate(args)
        self.check()
        if not args:
            return ARTIFACT_EXECUTION_GUIDE.replace(DIRECT_ARTIFACT_DELIVERY,
                '用artifact_create提交spec和完成用户要求所需的检查，通过后简短回答。')
        if self.records('artifact_candidate') or self.records('artifact_commit'):
            raise HarnessToolError('本轮已开始修改原作品')
        code, version = self.candidate(args)
        prior = self.selected()
        if prior is not None:
            if prior['digest'] != version:
                raise HarnessToolError('本轮已选定另一份新作品')
            return canonical({k:v for k,v in prior.items() if k != 'code'})
        key = 'new:' + version
        candidates = self.records('artifact_new_candidate')
        if len(candidates) >= MAX_CANDIDATES and not any(r['operation_key'] == key for r in candidates):
            raise HarnessToolError('本轮候选版本次数已用完')
        self.journal.apply_transactional(key, 'artifact_new_candidate', {'digest':version}, lambda *_: {'code':code})
        meta = {'digest':version}
        if json.loads(code).get('version') == 2:
            checks = args.get('checks')
            try:
                retry_smoke = (args.get('base_digest') == version and checks in (None, SMOKE)
                               and previous_pass(self.records('artifact_new_verdict'),'new-check:'+call_id,
                                                 {'digest':version,'checks_digest':digest(SMOKE)}) is not None)
                if (checks is None and 'code' in args and not candidates) or retry_smoke:
                    checks = SMOKE
                else:
                    check_plan(checks, allow_span=self.allow_span)
                    if not any(s['op'] in ('visible','text','value','state','horizontal_span') for s in checks):
                        raise HarnessToolError('检查参数被拒：新作品需要肯定断言')
            except HarnessToolError as error:
                raise HarnessToolError(canonical({'candidate_digest':version,'detail':str(error),
                    'retry':'用base_digest及修正后的checks重试，无须再发作品正文。'})) from error
            verdict_key = 'new-check:' + call_id
            attempts = self.records('artifact_new_verdict')
            info = {'digest':version,'checks_digest':digest(checks)}
            verdict = previous_pass(attempts,verdict_key,info)
            if verdict is None:
                if len(attempts) >= MAX_CHECKS and not any(r['operation_key'] == verdict_key for r in attempts):
                    raise HarnessToolError('本轮新作品检查次数已用完')
                pending = self.journal.prepare_effect(verdict_key,'artifact_new_verdict',info)
                if pending['state'] == 'new':
                    verdict = await self.verify(code,version,checks,call_id)
                    self.journal.apply_transactional(verdict_key,'artifact_new_verdict',info,lambda *_:verdict)
                elif pending['state'] == 'applied':
                    verdict = pending['result']
                else:
                    raise HarnessToolError('此前检查尚无完整回执，请重新发起检查')
            if not verdict['passed']:
                raise HarnessToolError(canonical({'candidate_digest':version, **verdict}))
            meta.update(contract=CONTRACT, verification='actions' if checks else 'render_reload')
        self.journal.apply_transactional('standalone','artifact_standalone',meta,lambda *_:{'code':code, **meta})
        return canonical(meta)

    def continuation_state(self):
        self.check()
        chosen = self.selected()
        if chosen is not None:
            return {'selected':{'candidate_digest':chosen['digest']},'remaining':'已选定；简短回答即可，由宿主附上这份作品。'}
        candidates = self.records('artifact_new_candidate')
        if candidates:
            return {'candidates':[row['operation_key'].removeprefix('new:') for row in candidates if row['state']=='applied'],
                    'remaining':'新作品尚未选定；按本轮候选摘要完成检查和选定。'}
        return None

    async def publication(self, text, *, final_text=None):
        parsed = definitions(text)
        if self.started():
            chosen = self.selected()
            if chosen is None:
                # A completed text reply may follow a failed new-work check.
                # A pre-tool preamble alone, or an embedded candidate, cannot be delivered this way.
                if final_text and final_text.strip() and not parsed and any(
                        row['state'] == 'applied' and json.loads(row['result_json']).get('passed') is False
                        for row in self.records('artifact_new_verdict')):
                    return None
                raise ProviderError('新作品没有通过本轮检查。', 'artifact_unverified')
            suffix = '' if parsed else fence(chosen['code'])
            items = definitions(text + suffix)
            if len(items) != 1 or not items[0].get('spec') or items[0]['code'] != chosen['code']:
                raise ProviderError('回答与通过检查的新作品不一致。', 'artifact_version_mismatch')
            meta = ({'contract':CONTRACT,'candidate_digest':chosen['digest'],'verification':chosen['verification']}
                    if 'contract' in chosen else None)
            return meta, suffix
        if not parsed:
            return None
        item = parsed[0]
        if not item.get('spec'):
            raise ProviderError('新作品定义无法载入。', 'artifact_unverified')
        if item['spec']['version'] != 2:
            return None
        # Direct definitions from existing callers can still be published.
        # Only the render/reload contract was observed on this compatibility path.
        verdict = await self.verify(item['code'],item['digest'],SMOKE)
        if not verdict['passed']:
            raise ProviderError('新作品未通过运行检查。', 'artifact_unverified')
        return {'contract':CONTRACT,'candidate_digest':item['digest'],'verification':'render_reload'}, ''


def validate_creation(snapshot, content, meta):
    if (meta.get('contract') != CONTRACT or (snapshot.get('executor') or {}).get('creation_contract') != CONTRACT
            or not generation_allowed(snapshot) or (snapshot.get('source_scope') or {}).get('purged')
            or meta.get('verification') not in ('actions','render_reload')):
        raise ProviderError('新作品不再具有本轮发布条件。','artifact_version_mismatch')
    verify_answer(content,meta)
