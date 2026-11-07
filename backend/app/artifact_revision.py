"""Run-local proposals and host verdicts. Only the answer owner publishes a revision."""
from __future__ import annotations

import json

from .generative_ui import MAX_BYTES, generation_allowed
from .harness_journal import canonical, digest
from .harness_model import HarnessTool, HarnessToolError
from .interactive_learning import definitions
from .providers import ProviderError


CONTRACT = 'interaction/1'
MAX_CANDIDATES = 3
MAX_CHECKS = 3
CHECK_OPS = {'click', 'fill', 'visible', 'absent', 'text', 'value', 'state', 'reload'}
ASSERTIONS = {'visible', 'absent', 'text', 'value', 'state'}


def check_plan(value):
    if type(value) is not list or not 1 <= len(value) <= 16:
        raise HarnessToolError('请提供1至16个实际操作或断言')
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get('op'), str) or item['op'] not in CHECK_OPS:
            raise HarnessToolError('作品检查动作无效')
        op = item['op']
        fields = {'op'}
        if op not in ('state', 'reload'):
            fields.add('selector')
            selector = item.get('selector')
            if not isinstance(selector, str) or not 1 <= len(selector.strip()) <= 320 or '>>' in selector:
                raise HarnessToolError('请使用作品内的单个CSS选择器')
        if op in ('text', 'value', 'state', 'fill'):
            fields.add('value')
            if not isinstance(item.get('value'), str) or len(item['value']) > 4000:
                raise HarnessToolError('请输入有效的期望值或操作内容')
        if op == 'state':
            try:
                json.loads(item['value'])
            except (ValueError, RecursionError):
                raise HarnessToolError('状态断言的值必须是JSON') from None
        if set(item) != fields:
            raise HarnessToolError('作品检查参数不匹配')
    if not any(item['op'] in ASSERTIONS for item in value):
        raise HarnessToolError('作品检查至少需要一个可以判定结果的断言')


def parameters(fields):
    return {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}


def tool_schema(name, description, fields):
    return {'name': name, 'description': description, 'parameters': parameters(fields)}


def strings(args, fields):
    if not isinstance(args, dict) or set(args) != set(fields) or not all(isinstance(args[k], str) for k in fields):
        raise HarnessToolError('作品工具参数无效')


def fence(code):
    return '\n\n```open-generative-ui\n' + code + '\n```'


def revision_prompt(messages):
    messages = [dict(message) for message in messages]
    messages[0]['content'] += ('\n本轮有当前作品。修改它时先artifact_read，使用artifact_propose、artifact_verify、artifact_commit。'
        '检查实际操作、刷新状态和用户指定的改变；失败时按检查结果修正。若要另做独立作品，用artifact_create给出完整定义。'
        '这两种方式都由宿主把选定作品附到回答；正文只写给用户的话。单纯解释可直接回答。')
    return messages


def candidate_code(raw, *, allow_legacy=False):
    code = raw.strip()
    if len(code.encode()) > MAX_BYTES:
        raise HarnessToolError('作品定义过大')
    parsed = definitions(fence(code))
    spec = parsed[0].get('spec') if parsed else None
    if not spec or parsed[0]['code'] != code or not allow_legacy and spec['version'] != 2:
        raise HarnessToolError('作品需要完整有效的定义')
    return code, parsed[0]['digest']


class ArtifactRevision:
    """The local execution journal owns intermediates and expires them with the run."""
    def __init__(self, source, journal, checker):
        self.source, self.journal, self.checker = source, journal, checker

    @property
    def parent(self):
        return self.source.reference['digest']

    def records(self, name):
        return [r for r in self.journal.effects() if r['tool_name'] == name]

    def result(self, name, key):
        row = next((r for r in self.records(name) if r['operation_key'] == key and r['state'] == 'applied'), None)
        if row is None:
            raise HarnessToolError('这个候选或检查回执不属于本次修改')
        return json.loads(row['result_json'])

    async def propose(self, args):
        strings(args, ('parent_digest', 'code'))
        if args['parent_digest'] != self.parent:
            raise HarnessToolError('原作品版本已变化，请重新读取')
        self.source.resolve(self.source.reference)
        if self.records('artifact_standalone'):
            raise HarnessToolError('本轮已生成独立作品')
        code, candidate = candidate_code(args['code'])
        key = 'candidate:' + candidate
        existing = self.records('artifact_candidate')
        if len(existing) >= MAX_CANDIDATES and not any(r['operation_key'] == key for r in existing):
            raise HarnessToolError('本轮候选版本次数已用完')
        meta = {'parent_digest': self.parent, 'candidate_digest': candidate}
        self.journal.apply_transactional(key, 'artifact_candidate', meta, lambda *_: {**meta, 'code': code})
        return canonical(meta)

    async def create(self, args):
        strings(args, ('code',))
        if self.records('artifact_candidate'):
            raise HarnessToolError('本轮已开始修改原作品，请检查并提交候选')
        code, version = candidate_code(args['code'], allow_legacy=True)
        existing = self.records('artifact_standalone')
        if existing and existing[0]['arguments_hash'] != digest({'digest': version}):
            raise HarnessToolError('本轮已有独立作品')
        self.journal.apply_transactional('standalone', 'artifact_standalone', {'digest': version}, lambda *_: {'code': code})
        return canonical({'digest': version})

    async def verify(self, args, call_id):
        self.validate_verify(args)
        candidate = self.result('artifact_candidate', 'candidate:' + args['candidate_digest'])
        source = json.loads(self.source.resolve(self.source.reference))
        initial = source['submitted_state']
        key = 'verify:' + call_id
        info = {'contract': CONTRACT, 'parent_digest': self.parent, 'candidate_digest': args['candidate_digest'],
                'checks_digest': digest(args['checks']), 'state_digest': digest(initial)}
        attempts = self.records('artifact_verdict')
        if len(attempts) >= MAX_CHECKS and not any(r['operation_key'] == key for r in attempts):
            raise HarnessToolError('本轮作品检查次数已用完')
        prior = self.journal.prepare_effect(key, 'artifact_verdict', info)
        if prior['state'] == 'applied':
            if not prior['result']['passed']:
                raise HarnessToolError(canonical(prior['result']))
            return canonical(prior['result'])
        if prior['state'] != 'new':
            raise HarnessToolError('此前检查尚无可用回执，请重新发起检查')
        request = {'contract': CONTRACT, 'parent_digest': self.parent, 'candidate': candidate['code'],
                   'checks': args['checks'], 'initial': initial, 'parent_spec': source['spec']}
        try:
            verdict = await self.checker.check(request, self.parent, candidate['candidate_digest'])
        except (OSError, HarnessToolError) as error:
            verdict = {'passed': False, 'failed_step': 'browser', 'detail':
                       str(error) if isinstance(error, HarnessToolError) else '作品检查宿主不可用'}
        self.source.check()
        result = {**verdict, **info, 'receipt': key}
        self.journal.apply_transactional(key, 'artifact_verdict', info, lambda *_: result)
        if not result['passed']:
            raise HarnessToolError(canonical(result))
        return canonical(result)

    @staticmethod
    def validate_verify(args):
        if not isinstance(args, dict) or set(args) != {'candidate_digest', 'checks'} or not isinstance(args['candidate_digest'], str):
            raise HarnessToolError('请选择本轮候选及需要检查的操作')
        check_plan(args['checks'])

    def approved(self, args):
        strings(args, ('candidate_digest', 'receipt'))
        receipt = self.result('artifact_verdict', args['receipt'])
        source = json.loads(self.source.resolve(self.source.reference))
        if (receipt['passed'] is not True or receipt['contract'] != CONTRACT or receipt['parent_digest'] != self.parent
                or receipt['candidate_digest'] != args['candidate_digest'] or receipt['state_digest'] != digest(source['submitted_state'])):
            raise HarnessToolError('此版本没有通过当前作品的检查')
        return {'parent_answer_id': source['answer_id'], 'parent_digest': self.parent,
                'candidate_digest': args['candidate_digest'], 'contract': CONTRACT, 'state_digest': receipt['state_digest'],
                **({'local_state_shape': receipt['local_state_shape']} if receipt.get('local_state_shape') else {})}

    def validate_commit(self, args):
        self.approved(args)
        for row in self.records('artifact_commit'):
            if row['arguments_hash'] != digest(args):
                raise HarnessToolError('本轮已选择另一个检查回执')

    def tools(self):
        string = {'type': 'string'}
        step = {'type': 'object', 'properties': {
            'op': {'type': 'string', 'enum': sorted(CHECK_OPS)}, 'selector': string, 'value': string},
            'required': ['op'], 'additionalProperties': False}
        async def unavailable(args):
            raise HarnessToolError('作品操作缺少本轮宿主')
        return [
            HarnessTool(tool_schema('artifact_create', '仅用于用户要另做独立作品。提供完整JSON，宿主随回答附上；不继承旧作品状态。'
                '修改当前作品请用artifact_propose。', {'code': string}), lambda a: strings(a, ('code',)), self.create),
            HarnessTool(tool_schema('artifact_propose', '修改当前作品时先读取原版并提交完整候选JSON。后续必须检查并提交，通过前不覆盖原版。',
                {'parent_digest': string, 'code': string}), lambda a: strings(a, ('parent_digest', 'code')), self.propose),
            HarnessTool(tool_schema('artifact_verify', '实际运行候选。按次序指定CSS选择器的click/fill、visible/absent/text/value断言、reload或state断言。'
                'text/fill的value为字符串，state的value为JSON字符串。检查用户要求和需保留的行为；失败后修正。',
                {'candidate_digest': string, 'checks': {'type': 'array', 'items': step}}),
                self.validate_verify, unavailable, execute_scoped=self.verify),
            HarnessTool(tool_schema('artifact_commit', '选择通过检查的候选随本轮回答发布。提交后用简短文字回答，由宿主附上作品。',
                {'candidate_digest': string, 'receipt': string}), self.validate_commit, unavailable, effect='transactional',
                operation_key=lambda _: 'answer', execute_transactional=lambda conn, args, key: canonical(args)),
        ]

    def publication(self, text):
        commits = self.records('artifact_commit')
        if not commits:
            if self.records('artifact_candidate'):
                raise ProviderError('修改尚未通过检查并提交，原作品已保留。', 'artifact_unverified')
            independent = self.records('artifact_standalone')
            if independent:
                code = self.result('artifact_standalone', 'standalone')['code']
                present = definitions(text)
                suffix = '' if present else fence(code)
                parsed = definitions(text + suffix)
                if not parsed or not parsed[0].get('spec') or parsed[0]['code'] != code:
                    raise ProviderError('回答与本轮新作品版本不一致。', 'artifact_version_mismatch')
                return None, suffix
            if definitions(text):
                raise ProviderError('作品尚未通过本轮提交步骤，请重新生成。', 'artifact_unverified')
            return None
        row = commits[0]
        if row['state'] != 'applied':
            raise ProviderError('作品提交没有完整回执', 'artifact_unverified')
        selection = json.loads(json.loads(row['result_json'])['content'])
        meta = self.approved(selection)
        code = self.result('artifact_candidate', 'candidate:' + meta['candidate_digest'])['code']
        snapshot = json.loads(self.source.chats.owned_run(self.source.owner, self.source.run_id)['config_snapshot_json'])
        if not generation_allowed(snapshot):
            raise ProviderError('本轮呈现方式不支持交互作品', 'artifact_unavailable')
        present = definitions(text)
        suffix = '' if present else fence(code)
        verify_answer(text + suffix, meta)
        return meta, suffix


def verify_answer(content, meta):
    parsed = definitions(content)
    if len(parsed) != 1 or (parsed[0].get('spec') or {}).get('version') != 2 or parsed[0]['digest'] != meta['candidate_digest']:
        raise ProviderError('回答中的作品与通过检查的候选不一致，原作品已保留。', 'artifact_version_mismatch')


def validate_publication(database, conversation_id, snapshot, content, meta):
    from .harness_artifact import source_spec
    current = snapshot.get('executor', {}).get('artifact_source')
    reference = {'kind': 'artifact_answer', 'answer_id': meta['parent_answer_id'], 'digest': meta['parent_digest']}
    if (reference != current or snapshot.get('executor', {}).get('artifact_contract') != meta['contract']
            or not generation_allowed(snapshot) or (snapshot.get('source_scope') or {}).get('purged')
            or digest((snapshot.get('interactive_attempt') or {}).get('state')) != meta['state_digest']):
        raise ProviderError('作品来源已变化，原版本已保留。', 'artifact_version_mismatch')
    source_spec(database, conversation_id, snapshot, reference)
    verify_answer(content, meta)
