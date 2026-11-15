"""Run-local proposals and host verdicts. Only the answer owner publishes a revision."""
from __future__ import annotations

import json
import re

from .generative_ui import MAX_BYTES, generation_allowed
from .harness_journal import HarnessJournalError, canonical, digest
from .harness_model import HarnessTool, HarnessToolError, StopCorrection
from .interactive_learning import definitions
from .providers import ProviderError
from .run_failures import UNSUBMITTED


CONTRACT = 'interaction/1'
MAX_CANDIDATES = 3
MAX_CHECKS = 3
MAX_INSPECTIONS = 2
MAX_CHECK_STEPS = 64
CHECK_OPS = {'click', 'fill', 'visible', 'absent', 'text', 'value', 'state', 'reload'}
ASSERTIONS = {'visible', 'absent', 'text', 'value', 'state', 'horizontal_span'}
SPAN_GUIDE = ' 对标尺、横条等需要实际对齐的图形，用horizontal_span断言：selector的左右端应位于relative_to元素宽度的start、end比例处（0至1）。'
CHECK_COVERAGE_GUIDE = ' 按用户要求选择必要的操作和结果断言；涉及空内容、清空或恢复时，从相应状态实际操作并断言。'


def previous_pass(attempts, key, info):
    """Reuse only an earlier successful check with identical authority and plan."""
    if any(row['operation_key'] == key for row in attempts):
        return None  # The journal checks this call's own argument fingerprint.
    fingerprint = digest(info)
    for row in attempts:
        if row['state'] == 'applied' and row['arguments_hash'] == fingerprint:
            result = json.loads(row['result_json'])
            if result['passed']:
                return result
    return None


def check_schema(operations, allow_span, *, typed_actions=False, visible_guidance=False):
    props = {'op':{'type':'string','enum':list(operations)}, 'selector':{'type':'string'}, 'value':{'type':'string'}}
    if allow_span:
        props['op']['enum'].append('horizontal_span')
        props.update(relative_to={'type':'string'}, start={'type':'number','minimum':0,'maximum':1},
                     end={'type':'number','minimum':0,'maximum':1})
    if typed_actions:
        fields = {
            'click': ('selector',), 'visible': ('selector',), 'absent': ('selector',),
            'text': ('selector', 'value'), 'value': ('selector', 'value'), 'fill': ('selector', 'value'),
            'state': ('value',), 'reload': (), 'horizontal_span': ('selector', 'relative_to', 'start', 'end'),
        }
        actions = []
        for op in props['op']['enum']:
            action = parameters({'op': {'type': 'string', 'enum': [op]},
                                 **{key: props[key] for key in fields[op]}})
            if op == 'state':
                action['description'] = '读取整个作品的已保存状态。value 是 JSON 字符串。'
            elif op == 'visible' and visible_guidance:
                action['description'] = (
                    'selector 必须恰好匹配一个元素，并且该元素可见。检查整体请选容器，检查部件请用其唯一标识。'
                    '核对 SVG 填充色时，在可见主体的选择器中匹配 fill 属性。渐变还需核对引用的渐变及其预期色标，'
                    '例如 svg:has(#paint > stop[stop-color="#ffcc00"]) #shape[fill="url(#paint)"]。'
                    '请使用作品实际的标识和预期色值，多个色标可串接 :has() 条件。')
            elif op == 'value':
                action['description'] = '检查输入控件的值。检查普通元素文字用 text，可见性用 visible。'
            actions.append(action)
        return {'anyOf': actions}
    return {'type':'object','properties':props,'required':['op'],'additionalProperties':False}


def check_plan(value, *, allow_span=False):
    try:
        _validate_check_plan(value, allow_span=allow_span)
    except HarnessToolError as error:
        raise HarnessToolError('检查参数被拒：' + str(error)) from error


def _validate_check_plan(value, *, allow_span):
    if type(value) is not list or not 1 <= len(value) <= MAX_CHECK_STEPS:
        raise HarnessToolError('请提供必要的实际操作和结果断言')
    for index, item in enumerate(value, 1):
        if not isinstance(item, dict) or not isinstance(item.get('op'), str) or (
                item['op'] not in CHECK_OPS and not (allow_span and item['op'] == 'horizontal_span')):
            raise HarnessToolError('作品检查动作无效')
        op = item['op']
        fields = {'op'}
        if op not in ('state', 'reload'):
            fields.add('selector')
            selector = item.get('selector')
            if not isinstance(selector, str) or not 1 <= len(selector.strip()) <= 320 or '>>' in selector:
                raise HarnessToolError('请使用作品内的单个CSS选择器')
        if op == 'horizontal_span':
            fields.update(('relative_to','start','end'))
            reference = item.get('relative_to')
            if (not isinstance(reference,str) or not 1 <= len(reference.strip()) <= 320 or '>>' in reference
                    or any(type(item.get(k)) not in (int,float) for k in ('start','end'))
                    or not 0 <= item['start'] <= item['end'] <= 1):
                raise HarnessToolError('horizontal_span需要参照元素及从0到1的有序起止比例')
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
            raise HarnessToolError(f'第{index}项{op}只接受 ' + '、'.join(sorted(fields)))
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


def revision_prompt(messages, *, local_edits=True, inline_checks=False, focused_checks=False):
    messages = [dict(message) for message in messages]
    if local_edits:
        messages[0]['content'] += ('\n本轮有当前作品。先用artifact_read读取。修复报错时用artifact_inspect在原版复现。'
            '只修局部行为时优先用artifact_edit逐字替换必要片段，保留其他内容；需要整体改写时使用artifact_propose。'
            + ('修改时在同一次调用中附上 checks，只核对本次要求及受影响的行为。通过就用返回的 choice 调用 artifact_commit；'
               '需要换检查计划时对同一候选调用 artifact_verify。' if inline_checks else
               '候选用artifact_verify检查实际操作和刷新，再用artifact_commit提交。') +
            '另做独立作品用artifact_create；宿主负责附上作品。')
        if focused_checks:
            messages[0]['content'] += (
                ' 先确定这次用户能看到的变化，为每个独立目标选择能在改错时失败的最小断言。'
                '纯外观修改只核对改动部件的实际外观属性，例如两处配色分别核对各自的填充；已命中可见部件就省去容器可见性。'
                '同步更新描述不必逐字核对整段标题。仅在用户要求文字、控件或持久状态变化，或修改确实影响它们时才检查。'
                'click/fill 用于触发待验证的结果。宿主已负责加载与刷新，勿为凑回归项操作无关按钮、读取默认控件值或重复核对状态。')
        return messages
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
        try:
            value = json.loads(code)
        except json.JSONDecodeError as error:
            raise HarnessToolError(f'作品定义不是完整JSON（第{error.lineno}行，第{error.colno}列）。') from None
        except (RecursionError, ValueError):
            raise HarnessToolError('作品定义不是有效JSON') from None
        if isinstance(value, dict) and value.get('version') == 2:
            from .generative_ui import validate_content, GenerativeUIError
            try:
                validate_content(value)
            except GenerativeUIError as error:
                raise HarnessToolError(str(error)) from None
        raise HarnessToolError('作品需要完整有效的定义')
    return code, parsed[0]['digest']


def output_source(journal, code, checks):
    """Only a completed output of this run can stand in for the code argument."""
    if not code.startswith('output:'):
        return code
    if not checks:
        raise HarnessToolError('引用本轮输出时请提供本次要求的检查动作')
    stored = journal.applied_effect(code, 'artifact_output', {'step': code[7:]})
    if stored is None:
        raise HarnessToolError('本轮没有这份已完成的作品输出')
    return stored['code']


def validate_edit(args):
    if (not isinstance(args, dict) or set(args) != {'base_digest', 'edits'} or not isinstance(args['base_digest'], str)
            or not isinstance(args['edits'], list) or not 1 <= len(args['edits']) <= 16):
        raise HarnessToolError('请选择原版或本轮候选，提供1至16处替换')
    for edit in args['edits']:
        strings(edit, ('field', 'old_string', 'new_string'))
        if not edit['old_string'] or edit['old_string'] == edit['new_string']:
            raise HarnessToolError('待替换的片段须非空，且须与替换后内容不同')
    if sum(len((e['old_string'] + e['new_string']).encode()) for e in args['edits']) > MAX_BYTES:
        raise HarnessToolError('替换内容过大')


def apply_edits(code, edits):
    spec = json.loads(code)
    for edit in edits:
        field = edit['field']
        container, key = spec, field
        if field not in ('html', 'css', 'jsFunctions'):
            match = re.fullmatch(r'jsExpressions\.(0|[1-9][0-9]{0,3})', field)
            if match is None or int(match[1]) >= len(spec.get('jsExpressions', [])):
                raise HarnessToolError('请选择现有的HTML、CSS、函数或表达式字段')
            container, key = spec['jsExpressions'], int(match[1])
        if isinstance(container, dict) and not isinstance(container.get(key), str):
            raise HarnessToolError('所选字段不是现有文本')
        text = container[key]
        old = edit['old_string']
        first = text.find(old)
        if first == -1 or text.find(old, first + 1) != -1:
            raise HarnessToolError('片段需要在所选字段中恰好出现一次，请读取源并补足上下文')
        container[key] = text.replace(old, edit['new_string'], 1)
    if spec == json.loads(code):
        raise HarnessToolError('这些替换没有改变作品')
    return json.dumps(spec, ensure_ascii=False, separators=(',', ':'))



class ArtifactRevision:
    """The local execution journal owns intermediates and expires them with the run."""
    def __init__(self, source, journal, checker, *, local_edits=True, creator=None, allow_span=False, numbered_checks=False, locate_source=False,
                 task_guidance=False, progress=None, typed_actions=False, explain_check_state=False, edit_result=None, visible_guidance=False,
                 guide_candidate=False, inline_checks=False, recover_output=False):
        self.source, self.journal, self.checker = source, journal, checker
        self.local_edits = local_edits
        self.creator = creator
        self.allow_span = allow_span
        self.numbered_checks = numbered_checks
        self.locate_source = locate_source
        self.task_guidance = task_guidance
        self.inline_checks = inline_checks
        self.guide_candidate = guide_candidate
        self.recover_output = recover_output
        self.edit_result = edit_result
        self.progress = progress
        self.typed_actions = typed_actions
        self.visible_guidance = visible_guidance
        self.explain_check_state = explain_check_state

    @property
    def parent(self):
        return self.source.reference['digest']

    def records(self, name):
        return [r for r in self.journal.effects(results_for=name) if r['tool_name'] == name]

    def result(self, name, key):
        row = next((r for r in self.records(name) if r['operation_key'] == key and r['state'] == 'applied'), None)
        if row is None:
            raise HarnessToolError('这个候选或检查回执不属于本次修改')
        return json.loads(row['result_json'])

    def modification_fields(self, args):
        if self.inline_checks and isinstance(args, dict) and 'checks' in args:
            check_plan(args['checks'], allow_span=self.allow_span)
            return {key: value for key, value in args.items() if key != 'checks'}
        return args

    def validate_proposal(self, args):
        strings(self.modification_fields(args), ('parent_digest', 'code'))

    def validate_modification(self, args):
        validate_edit(self.modification_fields(args))

    async def finish_candidate(self, candidate, args, call_id):
        if 'checks' not in args:
            return candidate
        version = json.loads(candidate)['candidate_digest']
        if call_id is None:
            raise HarnessToolError('作品检查缺少宿主调用编号')
        return await self.verify({'candidate_digest': version, 'checks': args['checks']}, call_id)

    async def propose(self, args, call_id=None):
        self.validate_proposal(args)
        if args['parent_digest'] != self.parent:
            raise HarnessToolError('原作品版本已变化，请重新读取')
        self.source.resolve(self.source.reference)
        if self.records('artifact_standalone') or self.records('artifact_new_candidate'):
            raise HarnessToolError('本轮已生成独立作品')
        return await self.finish_candidate(self.store_candidate(output_source(self.journal, args['code'], args.get('checks'))), args, call_id)

    def candidate_receipt(self, meta):
        if self.guide_candidate:
            return canonical({**meta, 'next': '用 candidate_digest 调用 artifact_verify 检查本次修改；通过后用 choice 调用 artifact_commit，宿主会附上作品。'})
        return canonical(meta)

    def store_candidate(self, raw):
        code, candidate = candidate_code(raw)
        key = 'candidate:' + candidate
        existing = self.records('artifact_candidate')
        if len(existing) >= MAX_CANDIDATES and not any(r['operation_key'] == key for r in existing):
            raise HarnessToolError('本轮候选版本次数已用完')
        meta = {'parent_digest': self.parent, 'candidate_digest': candidate}
        self.journal.apply_transactional(key, 'artifact_candidate', meta, lambda *_: {**meta, 'code': code})
        return self.candidate_receipt(meta)

    def edit_base(self, args):
        definition, _ = self.source.bound(self.source.reference)
        base = args['base_digest']
        return definition['code'] if base == self.parent else self.result('artifact_candidate', 'candidate:' + base)['code']

    async def edit(self, args, call_id=None):
        self.validate_modification(args)
        if self.records('artifact_standalone') or self.records('artifact_new_candidate'):
            raise HarnessToolError('本轮已生成独立作品')
        before = self.edit_base(args)
        after = apply_edits(before, args['edits'])
        result = self.store_candidate(after)
        if call_id and self.edit_result:
            from .artifact_edit_view import changed_lines
            self.edit_result(call_id, changed_lines(before, after))
        return await self.finish_candidate(result, args, call_id)

    def recovered_candidate(self, raw, args, call_id):
        try:
            code, candidate = candidate_code(raw)
        except HarnessToolError:
            return None
        meta = {'parent_digest':self.parent,'candidate_digest':candidate}
        stored = self.journal.applied_effect('candidate:'+candidate,'artifact_candidate',meta)
        if stored is None:
            return None
        if stored['code'] != code:
            raise HarnessJournalError('effect_conflict')
        if self.inline_checks and 'checks' in args:
            check_args = {'candidate_digest': candidate, 'checks': args['checks']}
            recovered = self.recover_check(check_args, call_id, original=False)
            if recovered is not None:
                return recovered
        return self.candidate_receipt(meta), False

    def recover_proposal(self, args, call_id):
        if args['parent_digest'] != self.parent:
            return None
        self.source.resolve(self.source.reference)
        return self.recovered_candidate(output_source(self.journal, args['code'], args.get('checks')), args, call_id)

    def recover_edit(self, args, call_id):
        try:
            return self.recovered_candidate(apply_edits(self.edit_base(args), args['edits']), args, call_id)
        except HarnessToolError:
            return None  # No completed candidate for this edit.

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
        definition, initial = self.source.bound(self.source.reference)
        result = await self.run_checks(candidate, args['checks'], call_id, definition, initial, original=False)
        if not result['passed']:
            raise HarnessToolError(canonical(result))
        return canonical(result)

    def validate_inspect(self, args):
        if not isinstance(args, dict) or set(args) != {'parent_digest', 'checks'} or args['parent_digest'] != self.parent:
            raise HarnessToolError('请选择本轮原作品及需要检查的操作')
        check_plan(args['checks'], allow_span=self.allow_span)

    async def inspect(self, args, call_id):
        self.validate_inspect(args)
        definition, initial = self.source.bound(self.source.reference)
        original = {'candidate_digest': self.parent, 'code': definition['code']}
        result = await self.run_checks(original, args['checks'], call_id, definition, initial, original=True)
        return canonical(result)

    def check_identity(self, candidate_digest, checks, initial):
        return {'contract':CONTRACT,'parent_digest':self.parent,'candidate_digest':candidate_digest,
                'checks_digest':digest(checks),'state_digest':digest(initial)}

    def recover_check(self, args, call_id, *, original):
        _, initial = self.source.bound(self.source.reference)
        candidate = self.parent if original else args['candidate_digest']
        info = self.check_identity(candidate,args['checks'],initial)
        key = ('inspect:' if original else 'verify:') + call_id
        kind = 'artifact_diagnosis' if original else 'artifact_verdict'
        receipt = self.journal.applied_effect(key,kind,info)
        if receipt is None:
            if not original and self.inline_checks:
                reused = previous_pass(self.records(kind), key, info)
                if reused is not None:
                    return canonical(reused), False
            return None
        if receipt.get('receipt') != key or any(receipt.get(k) != v for k,v in info.items()):
            raise HarnessJournalError('effect_conflict')
        failed = not original and not receipt['passed']
        return ('Error: ' if failed else '') + canonical(receipt), failed

    async def run_checks(self, candidate, checks, call_id, definition, initial, *, original):
        name = 'artifact_diagnosis' if original else 'artifact_verdict'
        limit = MAX_INSPECTIONS if original else MAX_CHECKS
        key = ('inspect:' if original else 'verify:') + call_id
        info = self.check_identity(candidate['candidate_digest'],checks,initial)
        attempts = self.records(name)
        prior_pass = previous_pass(attempts,key,info) if not original else None
        if prior_pass is not None:
            return prior_pass
        if len(attempts) >= limit and not any(r['operation_key'] == key for r in attempts):
            raise HarnessToolError('本轮原版检查次数已用完' if original else '本轮作品检查次数已用完')
        prior = self.journal.prepare_effect(key, name, info)
        if prior['state'] == 'applied':
            return prior['result']
        if prior['state'] != 'new':
            raise HarnessToolError('此前检查尚无可用回执，请重新发起检查')
        request = {'contract': CONTRACT, 'parent_digest': self.parent, 'candidate': candidate['code'],
                   'checks': checks, 'initial': initial, 'parent_spec': definition['spec']}
        if original:
            request['inspect_original'] = True
            if self.locate_source:
                request['locate_source'] = True
        try:
            options = {'progress':lambda step:self.progress(call_id, step)} if self.progress else {}
            verdict = await self.checker.check(request, self.parent, candidate['candidate_digest'], **options)
        except (OSError, HarnessToolError) as error:
            verdict = {'passed': False, 'failed_step': 'browser', 'detail':
                       str(error) if isinstance(error, HarnessToolError) else '作品检查宿主不可用'}
        self.source.check()
        result = {**verdict, **info, 'receipt': key}

        def save_check(connection, _args, _key):
            if self.numbered_checks and not original and result['passed']:
                # Assign within the receipt transaction. Earlier verdicts keep their
                # number across retries, concurrent checks and process restarts.
                completed = connection.execute(
                    "SELECT count(*) FROM learning_harness_effect WHERE owner_id=? AND run_id=? "
                    "AND tool_name='artifact_verdict' AND state='applied'",
                    (self.journal.owner, self.journal.run_id)).fetchone()[0]
                return {**result, 'choice': completed + 1}
            return result

        return self.journal.apply_transactional(key, name, info, save_check)

    def validate_verify(self, args):
        if not isinstance(args, dict) or set(args) != {'candidate_digest', 'checks'} or not isinstance(args['candidate_digest'], str):
            raise HarnessToolError('请选择本轮候选及需要检查的操作')
        check_plan(args['checks'], allow_span=self.allow_span)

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

    def selection(self, args):
        if not self.numbered_checks:
            return args
        if not isinstance(args, dict) or set(args) != {'choice'} or type(args['choice']) is not int:
            raise HarnessToolError('请用检查通过时返回的整数 choice 选定作品')
        choices = {}
        for row in self.records('artifact_verdict'):
            if row['state'] == 'applied':
                verdict = json.loads(row['result_json'])
                if verdict['passed']:
                    choices[verdict['choice']] = {k: verdict[k] for k in ('candidate_digest', 'receipt')}
        if args['choice'] not in choices:
            available = '、'.join(str(n) for n in sorted(choices)) or '无'
            raise HarnessToolError('请选择本轮已通过的检查编号，可选：' + available)
        return choices[args['choice']]

    def validate_commit(self, args):
        self.approved(self.selection(args))
        for row in self.records('artifact_commit'):
            if row['arguments_hash'] != digest(args):
                raise HarnessToolError('本轮已选择另一个检查回执')

    def tools(self):
        string = {'type': 'string'}
        step = check_schema(sorted(CHECK_OPS), self.allow_span,
                            typed_actions=self.typed_actions, visible_guidance=self.visible_guidance)
        commit_description = '选择通过检查的候选随本轮回答发布。提交后用简短文字回答，由宿主附上作品。'
        commit_fields = {'candidate_digest': string, 'receipt': string}
        if self.numbered_checks:
            commit_description += ('只传检查通过时返回的整数 choice。' if self.inline_checks else '只传 artifact_verify 通过时返回的整数 choice。')
            commit_fields = {'choice': {'type': 'integer'}}
        async def unavailable(args):
            raise HarnessToolError('作品操作缺少本轮宿主')
        def modification_schema(name, description, fields):
            schema = tool_schema(name, description, fields)
            if self.inline_checks:
                schema['parameters']['properties']['checks'] = {'type': 'array', 'items': step}
                schema['description'] += (' 通常随本次修改提供 checks，宿主会在同一调用中运行。只验证用户所改或受影响的行为；'
                                          '加载和刷新状态由宿主核对。通过后用 choice 提交，复查只需使用已有候选。')
            return schema

        tools = [
            HarnessTool(tool_schema('artifact_create', '仅用于用户要另做独立作品。提供完整JSON，宿主随回答附上；不继承旧作品状态。'
                '修改当前作品请用artifact_propose。', {'code': string}), lambda a: strings(a, ('code',)), self.create),
            HarnessTool(modification_schema('artifact_propose', '修改当前作品时先读取原版并提交完整候选JSON。后续必须检查并提交，通过前不覆盖原版。',
                {'parent_digest': string, 'code': string}), self.validate_proposal, self.propose, execute_scoped=self.propose if self.inline_checks else None,
                recover_result=self.recover_proposal, step_receipt=self.inline_checks),
            HarnessTool(modification_schema('artifact_edit', '局部修复优先逐字替换。base_digest为原版或本轮候选摘要，field为html、css、'
                'jsFunctions或jsExpressions.索引。每个old_string必须唯一，全部成功后返回新候选摘要；仍须检查和提交。',
                {'base_digest': string, 'edits': {'type': 'array', 'items': parameters({
                    'field': string, 'old_string': string, 'new_string': string})}}), self.validate_modification, self.edit, execute_scoped=self.edit,
                recover_result=self.recover_edit, step_receipt=self.inline_checks),
            HarnessTool(tool_schema('artifact_inspect', '在原作品按给定动作复现故障。用artifact_read的digest；checks与artifact_verify相同。'
                '原版结果仅用于诊断。' + ('浏览器能定位时，source_location 给出原字段、行列和片段。'
                '结合原代码定位原因，局部故障用 artifact_edit 修必要处。' if self.locate_source else ''),
                {'parent_digest': string, 'checks': {'type': 'array', 'items': step}}),
                self.validate_inspect, unavailable, execute_scoped=self.inspect,
                recover_result=lambda args,call_id:self.recover_check(args,call_id,original=True),step_receipt=True),
            HarnessTool(tool_schema('artifact_verify', '实际运行候选。按次序指定CSS选择器的click/fill、visible/absent/text/value断言、reload或state断言。'
                'text/fill的value为字符串，state的value为JSON字符串。检查用户要求和需保留的行为；失败后修正。' +
                ('每次调用都从同一初始状态在独立页面开始。一次调用内的动作按顺序执行。检查中的点击只影响该次检查页面，无需另一次调用恢复，也不会改变发布作品的状态。' if self.explain_check_state else '') +
                ('修改时可随工具附 checks。此工具用于已有候选的补检或复查；已有符合要求的 choice 就直接提交。' if self.inline_checks else '') +
                (CHECK_COVERAGE_GUIDE if self.task_guidance else '') +
                (SPAN_GUIDE if self.allow_span else ''),
                {'candidate_digest': string, 'checks': {'type': 'array', 'items': step}}),
                self.validate_verify, unavailable, execute_scoped=self.verify,
                recover_result=lambda args,call_id:self.recover_check(args,call_id,original=False),step_receipt=True),
            HarnessTool(tool_schema('artifact_commit', commit_description, commit_fields), self.validate_commit, unavailable, effect='transactional',
                operation_key=lambda _: 'answer', execute_transactional=lambda conn, args, key: canonical(self.selection(args))),
        ]
        if self.creator is not None:
            tools[0] = self.creator.tool(existing_work=True)
        if not self.local_edits:
            return [tool for tool in tools if tool.schema['name'] not in ('artifact_edit', 'artifact_inspect')]
        return tools

    def pending_delivery(self):
        """Read only candidate IDs and check receipts needed at a model stop."""
        rows = self.journal.effects(results_for='artifact_verdict')
        applied = [row for row in rows if row['state'] == 'applied']
        if any(row['tool_name'] in ('artifact_commit', 'artifact_standalone', 'artifact_new_candidate') for row in applied):
            return None
        candidates = [row['operation_key'].removeprefix('candidate:') for row in applied
                      if row['tool_name'] == 'artifact_candidate']
        if not candidates:
            output = next((row['operation_key'] for row in applied if row['tool_name'] == 'artifact_output'), None)
            return {'output': output} if output else None
        verified = []
        for row in applied:
            if row['tool_name'] == 'artifact_verdict':
                receipt = json.loads(row['result_json'])
                if receipt['passed']:
                    verified.append({'candidate_digest': receipt['candidate_digest'], 'choice': receipt['choice']})
        return {'candidates': candidates, 'verified': verified}

    def stop_correction(self, text=None, step_ref=None):
        if text is not None:
            return self.output_correction(text, step_ref)
        pending = self.pending_delivery()
        if pending and 'output' in pending:
            return self.unsubmitted_correction(pending['output'])
        if pending:
            verified = pending['verified']
            return StopCorrection(
                ('artifact_commit',) if verified else ('artifact_verify',), 2 if verified else 3,
                'artifact_commit_missing' if verified else 'artifact_check_missing',
                '候选已通过检查，尚未选定提交。' if verified else '候选尚未通过检查，原作品已保留。',
                '宿主：复用本轮候选。' + ('用 artifact_commit 选定 choice。' if verified else
                '用 artifact_verify 检查 candidate_digest，通过后用 choice 提交。') + canonical(pending))
        return None

    def output_correction(self, text, step_ref):
        # This runs only on an actual model stop with no pending revision.
        if not self.recover_output:
            return None
        parsed = definitions(text)
        if not parsed or (parsed[0].get('spec') or {}).get('version') != 2:
            return None
        rows = self.journal.effects(results_for='')
        if any(row['tool_name'] in ('artifact_commit', 'artifact_standalone', 'artifact_new_candidate') for row in rows):
            return None
        ref = 'output:' + step_ref
        self.journal.apply_transactional(ref, 'artifact_output', {'step': step_ref},
                                         lambda *_: {'code': parsed[0]['code']})
        return self.unsubmitted_correction(ref)

    def unsubmitted_correction(self, ref):
        return StopCorrection(('artifact_propose', 'artifact_create'), 2, 'artifact_unverified', UNSUBMITTED,
            f'宿主：完整作品已保存在本轮。将 code 设为 "{ref}"，并附本次要求的 checks。'
            f'修改当前作品用 artifact_propose，parent_digest 为 {self.parent}，通过后用 choice 提交；'
            '另建独立作品用 artifact_create。无需重写代码。')

    def continuation_state(self):
        if self.creator is not None and self.creator.started():
            return self.creator.continuation_state()
        candidates = self.records('artifact_candidate')
        if not candidates:
            if self.recover_output:
                output = self.pending_delivery()
                if output and 'output' in output:
                    return {'remaining': self.unsubmitted_correction(output['output']).notice}
            return None
        commits = self.records('artifact_commit')
        if commits and commits[0]['state'] == 'applied':
            selection = json.loads(json.loads(commits[0]['result_json'])['content'])
            self.approved(selection)
            return {'selected':selection,'remaining':'已选定；简短回答即可，由宿主附上这份作品。'}
        checks = []
        for row in self.records('artifact_verdict'):
            if row['state'] == 'applied':
                value = json.loads(row['result_json'])
                if value['passed']:
                    selection = {k:value[k] for k in ('candidate_digest','receipt')}
                    self.approved(selection)
                    checks.append({**selection, 'choice':value['choice']} if self.numbered_checks else selection)
        instruction = ('用符合要求的检查编号 choice 调用 artifact_commit。' if self.numbered_checks else
                       '选用符合本次要求的已核验版本时，将其 candidate_digest 和 receipt 原样交给 artifact_commit。')
        return {'parent_digest':self.parent,
                'candidates':[json.loads(row['result_json'])['candidate_digest'] for row in candidates if row['state']=='applied'],
                'verified':checks,'remaining':instruction if checks else '候选仍需实际检查，再选择交付。'}

    async def publication(self, text, *, final_text=None):
        if self.creator is not None and self.creator.started():
            return await self.creator.publication(text, final_text=final_text)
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
                raise ProviderError(UNSUBMITTED, 'artifact_unverified')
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
