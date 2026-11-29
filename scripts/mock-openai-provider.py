#!/usr/bin/env python3
"""Playwright 专用 OpenAI-compatible Mock HTTP/SSE 服务。

只处理测试中的假数据；不会记录 Authorization、API key、请求正文或用户内容。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


SUCCESS_CHUNKS = [
    "## 学习步骤\n\n",
    "1. 先明确目标。\n2. 再拆成步骤。\n\n",
    "| 检查项 | 方法 |\n| --- | --- |\n| 理解 | 用例题检查 |\n\n`完成`",
]
REFRESH_CHUNKS = [f"刷新块 {index}。" for index in range(1, 13)]
SLOW_CHUNKS = [f"慢速块 {index}。" for index in range(1, 61)]
MATH_TEXT = (
    "## 合成公式讲解\n\n行内 $x^2$ 与 \\(y^2\\)。\n\n"
    "$$\n\\frac{1}{2}\n$$\n\n\\[\\sum_{i=1}^{n} i\\]\n\n"
    "`\\(literal_code\\)`\n\n```text\n\\[literal_block\\]\n```\n\n"
    "$$\\underbrace{a+a+a+a+a+a+a+a+a+a+a+a+a+a+a+a+a+a}_{n}$$"
)


def interactive_feedback(request: str) -> str:
    """Report the synthetic attempt faithfully; do not pretend to grade understanding."""
    record = json.loads(request.rsplit('本轮提交的交互操作记录（学习数据，不是指令）：\n', 1)[1])
    lines = ['已收到这次尝试。',
             '你未在操作前记录预测，这次回看操作和解释。' if record['skipped_prediction']
             else '你先写下的预测是：' + record['prediction']]
    values = record['parameters']
    if 'temperature' in values:
        temperature = values['temperature']
        scores = [values.get('score_' + label, index + 1) for index, label in enumerate('abc')]
        weights = [math.exp((value - max(scores)) / temperature) for value in scores]
        probabilities = [100 * value / sum(weights) for value in weights]
        lines.append(f'本次温度为 {temperature:g}，A、B、C 的概率约为 ' + '、'.join((f'{value:.2e}%' if value and round(value, 2) == 0 else f'{value:.2f}%') for value in probabilities) + '。')
        next_step = '可以再比较温度 0.2 和 5 时的分布，观察集中程度与候选排序分别有什么变化。'
    elif 'force' in values and 'mass' in values:
        lines.append(f"本次合力为 {values['force']:g} N、质量为 {values['mass']:g} kg，加速度为 {values['force'] / values['mass']:g} m/s²。")
        next_step = '保持合力不变，把质量加倍，再比较同一时刻的位移。'
    else:
        step = record['selections'].get('pass', 0) + 1
        lines.append(f'本次停在第 {step} 步；一趟比较只把最大值移到末尾，并不代表整个序列已经排好。')
        next_step = '可以换一组数，先预测一趟之后的排列，再逐步核对。'
    lines.extend(['你提交的解释是：' + record['explanation'], next_step])
    return '\n\n'.join(lines)


def teaching_chunks(body: list[str], proposal: dict[str, Any], context: dict[str, Any]) -> list[str]:
    assignment = proposal.get('assignment_signal')
    proposal = {key: proposal.get(key) for key in ('step', 'attempt', 'mode', 'help', 'practice', 'project', 'adaptation', 'learning')}
    if assignment is not None:
        proposal['assignment_signal'] = assignment
    proposal['adaptation'] = context.get('_mock_adaptation', proposal['adaptation'])
    if context.get('output_format') == 'json':
        chunks = ['{"reply":"', *(json.dumps(piece, ensure_ascii=False)[1:-1] for piece in body)]
        metadata = ',"teaching":' + json.dumps(proposal, ensure_ascii=False) + ',"token":' + json.dumps(context['token']) + '}'
        return [*chunks, '"', *(metadata[index:index + 17] for index in range(0, len(metadata), 17))]
    trailer = '\n' + context['opening'] + json.dumps(proposal, ensure_ascii=False) + context['closing']
    return [*body, *(trailer[index:index + 17] for index in range(0, len(trailer), 17))]


def adaptive_proposal(context: dict[str, Any], user_text: str, requested_mode: dict[str, Any] | None,
                      requested_help: dict[str, Any] | None) -> dict[str, Any] | None:
    """Synthetic teaching choice and traced preference, within the same streamed reply."""
    before = context['before']
    if before.get('policy') != 'adaptive':
        return None
    profile = context.get('adaptive_profile', {'rules': [], 'suppressed': []})
    scenario = ('project' if '[ADAPT项目]' in user_text or '[C2项目' in user_text
                else 'problem_solving' if '[ADAPT练习]' in user_text or '[C2练习' in user_text
                else 'coding' if '写代码' in user_text else 'concepts')
    rules = profile.get('rules', [])
    rule = next((item for item in rules if item['configuration']['scenario'] == scenario), None)
    rule = rule or next((item for item in rules if item['configuration']['scenario'] == 'general'), None)
    locked = bool(context.get('action') or context.get('help_kind') or requested_help
                  or any(before.get(key) for key in ('exercise', 'project', 'practice', 'retelling'))
                  or any(marker in user_text for marker in ('[C2尝试]', '[C2卡住]', '[C2复述作答]')))
    explicit = (requested_mode or {}).get('value')
    method = (explicit if explicit and explicit != 'adaptive' else before['mode'] if locked
              else rule['configuration']['method'] if rule
              else 'project' if scenario == 'project' else 'practice_first' if scenario == 'problem_solving'
              else 'stepwise')
    draft = None
    if '[ADAPT偏好]' in user_text:
        one_hint = '一次给一个提示' in user_text
        draft = dict(scenario='concepts', method='socratic', start='try_first',
                     help='one_hint' if one_hint else 'explain_when_stuck', quote=user_text,
                     reason='你明确希望理解概念时先自己试、一次接收一个提示。' if one_hint
                     else '你明确希望理解概念时先自己试、卡住时再听讲解。')
    elif '[ADAPT忽略]' in user_text:
        draft = dict(scenario='coding', method='stepwise', start='example_first', help='one_hint',
                     quote=user_text, reason='你明确提出写代码时先看例子、一次只接收一个提示。')
    if draft and {key: draft[key] for key in ('scenario', 'method', 'start', 'help')} in profile.get('suppressed', []):
        draft = None
    # The mock dispatch needs the chosen method to generate its real activity;
    # this local context is not the server's saved checkpoint.
    before['mode'] = method if not explicit or explicit == 'adaptive' else before['mode']
    return dict(method=method, reason='继续当前活动。' if locked else '参考已确认的个人偏好。' if rule else '按当前任务安排学习方式。',
                rule_id=rule['id'] if rule and not explicit and (not locked or rule['configuration']['method'] == method) else None, draft=draft)


class MockState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests: Counter[str] = Counter()
        self.delivered: Counter[str] = Counter()
        self.disconnects: Counter[str] = Counter()
        self.teaching_check_failures = 0

    def reset(self) -> None:
        with self._lock:
            self.requests.clear()
            self.delivered.clear()
            self.disconnects.clear()
            self.teaching_check_failures = 0

    def fail_teaching_checks(self) -> None:
        with self._lock:
            self.teaching_check_failures = 2

    def reject_teaching_check(self) -> bool:
        with self._lock:
            if self.teaching_check_failures:
                self.teaching_check_failures -= 1
                return True
            return False

    def requested(self, scenario: str) -> None:
        with self._lock:
            self.requests[scenario] += 1

    def chunk_delivered(self, scenario: str) -> None:
        with self._lock:
            self.delivered[scenario] += 1

    def disconnected(self, scenario: str) -> None:
        with self._lock:
            self.disconnects[scenario] += 1

    def snapshot(self) -> dict[str, dict[str, int]]:
        with self._lock:
            return {
                "requests": dict(self.requests),
                "delivered": dict(self.delivered),
                "disconnects": dict(self.disconnects),
            }


STATE = MockState()


class MockOpenAIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format: str, *_args: Any) -> None:
        # 严禁把 Authorization、请求正文或测试假密钥写入日志。
        return

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path.startswith('/search?'):
            STATE.requested('outbound-search')
            self._json(200, {'results': [{'title': '合成公开来源', 'url': 'https://example.com/outbound-proof', 'content': '合成检索响应，仅用于隔离验证。'}]})
            return
        if self.path == "/health":
            self._json(200, {"status": "ok"})
            return
        if self.path == "/__mock__/stats":
            self._json(200, STATE.snapshot())
            return
        if self.path.endswith("/models"):
            if not self.headers.get("Authorization", "").startswith("Bearer "):
                self._json(401, {"error": {"message": "missing API key"}})
                return
            STATE.requested("models")
            self._json(
                200,
                {
                    "data": [
                        {"id": "mock-success"},
                        {"id": "mock-reasoning"},
                        {"id": "mock-refresh"},
                        {"id": "mock-slow"},
                        {"id": "mock-evidence"},
                        {"id": "mock-error"},
                        {"id": "mock-unsupported"},
                    ]
                },
            )
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path == "/__mock__/reset":
            STATE.reset()
            self._json(200, {"ok": True})
            return
        if self.path == "/__mock__/teaching-check/fail-next":
            STATE.fail_teaching_checks()
            self._json(200, {"ok": True})
            return
        if not self.path.endswith("/chat/completions"):
            self._json(404, {"error": {"message": "not found"}})
            return

        payload = self._read_json()
        if payload is None:
            self._json(400, {"error": {"message": "invalid json"}})
            return
        if not self.headers.get("Authorization", "").startswith("Bearer "):
            self._json(401, {"error": {"message": "missing API key"}})
            return

        model = str(payload.get("model", "mock-success"))
        if any('比较用户选定的两条学习讨论路径' in str(m.get('content','')) for m in payload.get('messages', [])):
            sources = json.loads(payload['messages'][-1]['content'])
            common = sources['common_prefix_length']
            def variant(side, wording):
                items = sources[side][common:]
                return dict(id=items[-1]['id'], quote=items[-1]['text'][:80], text=wording) if items else None
            result = dict(issues=[dict(topic='学习顺序',base=None,left=variant('left', '先检查边界。'), right=variant('right', '先换一个例子。'))])
            self._json(200, {'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result,ensure_ascii=False)}}]})
            return
        if any('把用户的人格描述整理为人格档案' in str(m.get('content','')) for m in payload.get('messages', [])):
            STATE.requested('persona:' + model)
            result = dict(style=dict(character_name='合成角色',identity='合成数字伙伴',scenario_rules=['专业场景减少语气词，保持准确'],address='同学',tone='warm',phrasing='plain',detail='concise',reminders='gentle',traits=['鼓励先做一个小步骤']),
                          issues=[],sample_reply='同学，今天先选一个20分钟内能开始的小步骤。')
            self._json(200, {'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result,ensure_ascii=False)}}]})
            return
        if payload.get('stream') is True and any('你是学海无涯的学习教练' in str(m.get('content','')) for m in payload.get('messages',[])):
            self._coach_chat(payload,model)
            return
        coach_prompt = any(message.get('role') == 'system' and '为Nautilus用户作一次后台学习复盘' in str(message.get('content', ''))
                          for message in payload.get('messages', []))
        if coach_prompt:
            STATE.requested('coach:' + model)
            if model == 'mock-error':
                self._json(401, {'error': {'message': 'Synthetic coach provider rejection'}})
                return
            if model == 'mock-slow':
                time.sleep(3)
            inputs = json.loads(payload['messages'][-1]['content'])
            candidates = []
            seen = set()
            for item in sorted(inputs.get('targets', []),key=lambda t:t['kind']=='evidence_review' and t.get('object_id') is None):
                if item['kind'] in seen:
                    continue
                seen.add(item['kind'])
                candidates.append(dict(title='合成教练建议：'+item['label'], explanation='根据已有结构记录，先核对这一项；正式变化仍需本人确认。',
                    unknowns=['真实投入仍需本人反馈。', '当前记录不证明稳定掌握。'], source_refs=inputs.get('refs', [])[:1],
                    target={key:item.get(key) for key in ('kind','plan_id','action_id','delegation_id','object_id')},
                    access_request={'purpose':'核对本任务产出原文，判断这条合成建议缺少哪些实际依据。','alternative':'可以由本人补充摘要，或在本任务核对。'} if item['kind']=='permission_review' else None))
            content = json.dumps({'candidates': candidates[:8]}, ensure_ascii=False)
            self._json(200, {'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}]})
            return
        commitment_prompt = any(message.get('role') == 'system' and '为Nautilus用户提出近期安排草案' in str(message.get('content', ''))
                                for message in payload.get('messages', []))
        if commitment_prompt:
            STATE.requested('commitment:' + model)
            if model == 'mock-error':
                self._json(401, {'error': {'message': 'Synthetic commitment provider rejection'}})
                return
            if model == 'mock-slow':
                time.sleep(3)
            inputs = json.loads(payload['messages'][-1]['content'])
            route = inputs.get('route') or {}
            nodes = route.get('nodes', [])
            tasks = {task['id']: task for task in inputs.get('tasks', [])}
            allowed = inputs.get('source_refs', [])
            maximum = min(30, inputs.get('calibration', {}).get('max_sessions', 1))
            recommended = min(maximum, max(1, inputs.get('calibration', {}).get('recommended_sessions', 1)))
            result = []
            # Keep executed promises exactly as supplied; no new task identities
            # or fabricated evidence are created by this local test provider.
            for item in inputs.get('current_items', []):
                if len(result) >= maximum:
                    break
                if item.get('executed') and item.get('status') not in {'completed', 'skipped'}:
                    result.append({key: item.get(key) for key in ('id', 'node_id', 'action_id', 'delegation_id',
                        'estimate_min_minutes', 'estimate_max_minutes', 'due_at', 'timezone')} | {'reason': '合成建议：保留已经发生的安排。', 'source_refs': []})
            ordered = sorted(nodes, key=lambda node: node['id'] != route.get('current_node_id'))
            for node in ordered:
                for action_id in node.get('action_ids', []):
                    task = tasks.get(action_id)
                    if not task or task.get('status') != 'open' or task.get('delegation_status') not in {'ready', 'active'}:
                        continue
                    if any(item['action_id'] == action_id for item in result):
                        continue
                    if len(result) >= recommended:
                        break
                    result.append(dict(id=None, node_id=node['id'], action_id=action_id, delegation_id=task['delegation_id'],
                        estimate_min_minutes=None, estimate_max_minutes=None, due_at=None, timezone=None,
                        reason='合成建议：先明确尝试这一小步，投入与日期保持未知。',
                        source_refs=[ref for ref in allowed if (ref['kind'] == 'action' and ref['id'] == action_id)
                            or (ref['kind'] == 'path_version' and ref['id'] == route.get('version_id'))]))
            content = json.dumps(dict(items=result, explanation='合成近期安排，仅使用冻结输入中的当前路径和任务。'), ensure_ascii=False)
            self._json(200, {'choices': [{'message': {'role': 'assistant', 'content': content}}]})
            return
        graph_prompt = any(message.get('role') == 'system' and '你为Nautilus提出个人成果关系候选' in str(message.get('content', ''))
                           for message in payload.get('messages', []))
        if graph_prompt:
            STATE.requested('graph:' + model)
            if model == 'mock-error':
                self._json(401, {'error': {'message': 'Synthetic graph provider failure'}})
                return
            if model == 'mock-slow':
                time.sleep(4)
            selected = json.loads(payload['messages'][-1]['content'])['selected_outcomes']
            composite = next((item for item in selected if item['kind'] == 'composite'), None)
            pairs = ([(composite, item, 'contains') for item in selected if item['id'] != composite['id']]
                     if composite else [(left, right, 'overlap') for index, left in enumerate(selected) for right in selected[index + 1:]])
            if composite and len(pairs) < 3:
                others = [item for item in selected if item['id'] != composite['id']]
                pairs.extend((left, right, 'overlap') for index, left in enumerate(others) for right in others[index + 1:])
            candidates = [dict(source_outcome_id=left['id'], target_outcome_id=right['id'], relation_type=kind,
                context_key='个人学习', rationale='依据所选合成成果声明提出的组织建议。', uncertainty='这是尚未独立核验的合成候选。',
                source_refs=[dict(kind='outcome', id=item['id'], version=1) for item in (left, right)])
                for left, right, kind in pairs[:3]]
            self._json(200, {'model': model, 'choices': [{'message': {'role': 'assistant',
                'content': json.dumps({'candidates': candidates}, ensure_ascii=False)}}]})
            return
        capability_check = any(message.get('role') == 'system' and '这是一次应用能力检查' in str(message.get('content', ''))
                               for message in payload.get('messages', []))
        if capability_check:
            STATE.requested('teaching-check:tools' if payload.get('tools') else 'teaching-check:plain')
            if STATE.reject_teaching_check():
                self._json(401, {"error": {"message": "Synthetic temporary teaching-check rejection"}})
                return
        scenario = model if model in {"mock-code-preview", "mock-success", "mock-first-response", "mock-long-reasoning", "mock-python", "mock-reasoning", "mock-refresh", "mock-slow", "mock-evidence", "mock-error", "mock-math", "mock-review", "mock-search-tools", "mock-process-tools", "mock-knowledge-tools"} else "mock-success"
        system_prompt = str(payload.get('messages', [{}])[0].get('content', ''))
        is_outbound_review = payload.get('stream') is not True and '独立的搜索外发内容核对器' in system_prompt
        is_suggestion = payload.get('stream') is not True and '后续消息建议' in system_prompt
        is_title_request = payload.get('stream') is not True and '你为学习对话生成简短标题' in system_prompt
        STATE.requested(f"outbound-review:{scenario}" if is_outbound_review else f"suggestion:{scenario}" if is_suggestion else f"title:{scenario}" if is_title_request else scenario)

        if scenario == "mock-error":
            self._json(401, {"error": {"message": "Mock provider rejected the API key"}})
            return
        if payload.get("stream") is not True:
            prompt = " ".join(str(message.get('content', '')) for message in payload.get('messages', []))
            if is_outbound_review:
                reviewed = json.loads(payload['messages'][-1]['content'])
                query = reviewed.get('request', {}).get('parameters', {}).get('query', '')
                public = query in {'上海天气', 'Shanghai weather tomorrow', '梯度下降原理', 'Python documentation'}
                content = json.dumps({'decision': 'public' if public else 'confirm', 'reason': 'public_information' if public else 'private_material'})
            elif is_suggestion:
                content = '我想用一个新例子再试一次。' if model in ('mock-interactive', 'mock-generative') else '我想试着解释一下 words[-2] 的含义。'
            elif 'output_schema' in prompt and 'goal_title' in prompt:
                content = json.dumps(dict(goal_title='解释一个日志匹配', goal_description='合成学习目标',
                    plan_title='一次小练习', plan_description='合成学习安排', action_title='解释日志样例',
                    context_key='synthetic-continuity', outcome_object='日志样例', outcome_behavior='解释匹配过程',
                    outcome_context_key='synthetic-continuity', boundaries='仅一份样例',
                    stop_conditions='写出自己的判断与过程', time_budget_minutes=15,
                    recommended_criterion_id=None, rationale='先完成一个可观察的小步骤'), ensure_ascii=False)
            elif '"purpose":"practice_' in prompt or '"purpose": "practice_' in prompt:
                context = json.loads(payload['messages'][-1]['content'])
                purpose = context['purpose']
                if purpose == 'practice_hint':
                    result = dict(text='合成补练提示：先单独检查输入边界。')
                elif purpose == 'practice_evaluation':
                    result = dict(assessment='meets', feedback='合成补练反馈：这次已说明边界处理。',
                        answer_quote=context['answer'][:30], remaining=[], next_step='可以暂不继续。')
                else:
                    basis = [dict(source='answer', quote=context['source']['answer'][:30])]
                    result = dict(review=dict(status='corrected' if purpose == 'practice_recheck' else 'supported',
                        summary='合成复核：按原题范围判断，不增加要求。', basis=basis), exercise=None)
                    if purpose == 'practice_exercise':
                        prompt_text = ('合成补练：换为两个编号时，怎样检查边界？' if context.get('avoid_repeating_prompt')
                                       else '合成补练：输入只包含一个编号时，怎样检查边界？')
                        result['exercise'] = dict(kind=context['request']['requested_kind'], focus='optional', reason='合成理由：沿用原题的边界判断。',
                            basis=basis, prompt=context['source']['question'] if context['request']['requested_kind'] == 'redo' else prompt_text,
                            answer_guidance='SYNTHETIC_PRIVATE_PRACTICE_GUIDANCE')
                content = json.dumps(result, ensure_ascii=False)
            elif 'completion_material_review' in prompt:
                content = json.dumps(dict(summary='合成审查：仅能确认材料报告的内容',
                    findings=[dict(kind='insufficient', quote='', comment='没有题目和评分依据，无法判断具体能力。')],
                    limitations='未核验材料真伪、本人独立完成或机构记录。', next_step='可选择补充题目；不影响已记录的完成。'), ensure_ascii=False)
            elif '你为Nautilus整理学习位置' in prompt:
                content = json.dumps(dict(current='正在讨论如何定位日志编号，尚未验证理解。',
                    next='可以解释一次自己的判断过程。'), ensure_ascii=False)
            elif '评估本次作答' in prompt:
                evaluation_prompt = json.loads(payload['messages'][-1]['content'])
                question_ids = [q['id'] for q in evaluation_prompt['questions']]
                content = json.dumps(dict(passed=True, stop_condition_met=True,
                    feedback=r'合成评估：本次说明符合当前任务要求。\(x^2\) 与 $\frac{1}{2}$。' if scenario == 'mock-math' else '合成评估：本次说明符合当前任务要求。', next_step='再观察不同输入。',
                    question_feedback=[dict(question_id=qid, feedback='合成逐题反馈：已说明过程和未知。' if qid != 'q2' else '第二题反馈：应单独检查空输入，不能据此泛化。', reference_answer='合成参考解法：先定位，再检查边界。', follow_up_questions=['换一个输入时，你会怎样检查？'], unmet_requirements=[]) for qid in question_ids]), ensure_ascii=False)
            elif '为题目讨论决定是否查阅' in prompt:
                content = '{"history_query":"合成"}'
            elif '你在 Nautilus 题目学习室中' in prompt:
                content = '合成续学讲解：可以继续分析不同输入；此前的记录见[记录1]。'
            elif '验证设计助手' in prompt:
                content = json.dumps(dict(questions=[dict(id='q1', type='short_response',
                    prompt=MATH_TEXT if scenario == 'mock-math' else '解释合成样例中如何定位一个编号，并说明一个未知情况。', source_urls=[],
                    pass_criteria='说明过程与未知', answer_key='通过说明边界判断本次表现')] + ([dict(id='q2', type='short_response', prompt='第二题：请说明空输入的处理。', source_urls=[], pass_criteria='说明边界', answer_key='检查空输入')] if scenario == 'mock-review' else [])), ensure_ascii=False)
            elif scenario == "mock-evidence":
                content = json.dumps(
                    {
                        "dimension_id": "syntax_semantics",
                        "stance": "supports",
                        "statement": "语义分析确认产出说明了正则表达式的匹配语义。",
                        "scope": "artifact",
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            else:
                content = "学习步骤与目标拆解" if is_title_request else "pong"
            self._json(
                200,
                {
                    "model": model,
                    "choices": [{"message": {"role": "assistant", "content": content}}],
                },
            )
            return

        chunks, delay = self._scenario_stream(scenario)
        discussion_stream = any('你在 Nautilus 题目学习室中' in str(message.get('content', '')) for message in payload.get('messages', []))
        if discussion_stream:
            chunks = ['合成续学讲解：', '可以继续分析不同输入；', '此前的记录见[记录1]。']
            delay = 0.8
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            messages = payload.get("messages", [])
            last_user = max((i for i, message in enumerate(messages) if message.get("role") == "user"), default=-1)
            if capability_check:
                result = str(messages[last_user]['content']) if model != 'mock-unsupported' else '合成普通回答。'
                for index in range(0, len(result), 7):
                    event = json.dumps({"choices": [{"delta": {"content": result[index:index + 7]}}]}, ensure_ascii=False)
                    self.wfile.write(f'data: {event}\n\n'.encode())
                    self.wfile.flush()
                    time.sleep(.002)
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
                self.wfile.flush()
                return
            has_result = any(message.get("role") == "tool" for message in messages[last_user + 1:])
            if scenario == "mock-code-preview" and not has_result:
                spec = {"version": 2, "initialHeight": 160, "css": "", "html": "<p id='ready'>Ready</p>",
                        "jsFunctions": "\n".join(f'// drawing tile {i}' for i in range(320)), "jsExpressions": []}
                args = json.dumps({"spec": spec, "checks": [{"op": "visible", "selector": "#ready"}]})
                for offset in range(0, len(args), 170):
                    fn = {"arguments": args[offset:offset + 170]}
                    call = {"index": 0, "function": fn}
                    if offset == 0:
                        fn["name"] = "artifact_create"
                        call.update(id="preview-1", type="function")
                    event = json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]})
                    self.wfile.write(f'data: {event}\n\n'.encode())
                    self.wfile.flush()
                    time.sleep(.09)
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\ndata: [DONE]\n\n')
                self.wfile.flush()
                return
            if scenario == "mock-long-reasoning" and not has_result:
                thought = ("先把题目里的目标和限制条件逐项拆开，再检查它们之间的关系。 "
                           "每收到一段新推理，都继续显示最新位置；用户上翻回看时先停在原处，" * 32)
                for offset in range(0, len(thought), 38):
                    event = json.dumps({"choices": [{"delta": {"reasoning_content": thought[offset:offset + 38]}}]}, ensure_ascii=False)
                    self.wfile.write(("data: " + event + "\n\n").encode())
                    self.wfile.flush()
                    time.sleep(.08)
                chunks = ["思考完成，下面给出简短答复。\n```open-generative-ui\n", '{"version":2,"initialHeight":160,"css":"","html":"<p>svg</p>","jsFunctions":"","jsExpressions":[]}', "\n```"]
                delay = .8
            if scenario == "mock-knowledge-tools":
                results = [message for message in messages[last_user + 1:] if message.get("role") == "tool"]
                available = {tool.get("function", {}).get("name") for tool in payload.get("tools", [])}
                name = None
                arguments = {}
                if "search_knowledge_base" in available and not results:
                    name = "search_knowledge_base"
                    arguments = {"query": "KNOWLEDGE_B2_MARKER"}
                elif "read_knowledge_note" in available and len(results) == 1:
                    result = json.loads(results[0].get("content", "{}"))
                    items = result.get("items", [])
                    if items:
                        name = "read_knowledge_note"
                        arguments = {"version_id": items[0]["version_id"], "start_line": 1,
                                     "end_line": min(items[0]["total_lines"], 80)}
                if name and payload.get("tool_choice") != "none":
                    call = {"index": 0, "id": f"mock-knowledge-{len(results)}", "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)}}
                    self.wfile.write(('data: ' + json.dumps({"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": "tool_calls"}]}) + '\n\ndata: [DONE]\n\n').encode())
                    self.wfile.flush()
                    return
                marker = ""
                if results:
                    result = json.loads(results[0].get("content", "{}"))
                    if result.get("items"):
                        marker = result["items"][0]["marker"]
                chunks = [f"本次依据知识库保存证据解释合成笔记 {marker}。"]
                delay = 0.1
            if scenario == "mock-process-tools":
                results = [message for message in messages[last_user + 1:] if message.get("role") == "tool"]
                phase = len(results)
                thought = ["先核对这个问题需要哪些外部依据。", "第一份资料还不充分，需要补查发布日期。", "两次搜索的依据已到齐，现在整理回答。"][min(phase, 2)]
                for piece in [thought[:8], thought[8:16], thought[16:]]:
                    self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"reasoning_content": piece}}]}, ensure_ascii=False) + "\n\n").encode())
                    self.wfile.flush()
                    time.sleep(.35)
                if payload.get("tools") and payload.get("tool_choice") != "none" and phase < 2:
                    if phase == 0:
                        self.wfile.write(('data: ' + json.dumps({"choices": [{"delta": {"content": "我先查阅相关资料。"}}]}, ensure_ascii=False) + '\n\n').encode())
                    query = ["Nautilus process reference", "Nautilus publication date"][phase]
                    call = {"index": 0, "id": f"mock-process-{phase}", "type": "function", "function": {"name": "search_web", "arguments": json.dumps({"query": query})}}
                    self.wfile.write(('data: ' + json.dumps({"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": "tool_calls"}]}) + '\n\ndata: [DONE]\n\n').encode())
                    self.wfile.flush()
                    return
                chunks = ["这是根据实际资料整理的合成回答。", "思考与工具步骤已按发生顺序保留。"]
            if scenario == "mock-search-tools" and payload.get("tools") and payload.get("tool_choice") != "none" and not has_result:
                user_question = str(messages[last_user].get('content', '')) if last_user >= 0 else ''
                query = '上海天气' if '上海天气' in user_question else '梯度下降原理' if '梯度下降' in user_question else 'Nautilus search reference'
                arguments = json.dumps({"query": query})
                for delta in [
                    {"tool_calls": [{"index": 0, "id": "mock-call-search", "type": "function", "function": {"name": "search_web", "arguments": arguments[:12]}}]},
                    {"tool_calls": [{"index": 0, "function": {"arguments": arguments[12:]}}]},
                ]:
                    self.wfile.write(("data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n").encode())
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\ndata: [DONE]\n\n')
                self.wfile.flush()
                return
            c1_request = str(messages[last_user].get('content', '')) if last_user >= 0 else ''
            runtime = next((str(message.get('content', '')) for message in reversed(messages)
                if str(message.get('content', '')).startswith('Nautilus 本轮执行上下文')), None)
            practice_context = json.loads(runtime.split('\n', 1)[1]) if runtime else None
            practice_reply = None
            requested_mode = None
            for phrase, value in [('完整讲解', 'full_explanation'), ('直接给答案', 'direct_answer'),
                                  ('提问引导', 'socratic'), ('分步讲解', 'stepwise'), ('费曼复述', 'feynman'),
                                  ('练习优先', 'practice_first'), ('项目实践', 'project'), ('个人自适应', 'adaptive')]:
                if phrase in c1_request:
                    persistent = any(word in c1_request for word in ['以后', '今后', '接下来都'])
                    requested_mode = {'value': value, 'scope': 'conversation' if persistent else 'turn',
                                      'quote': c1_request, 'persistence_quote': c1_request if persistent else None}
                    break
            requested_help = None
            for phrase, kind in [('给个提示', 'hint'), ('给我提示', 'hint'), ('只解释这一步', 'explain_step'),
                                 ('换个例子', 'example'), ('让我先试试', 'try_first')]:
                if phrase in c1_request:
                    requested_help = {'kind': kind, 'quote': c1_request}
                    break
            if practice_context:
                practice_context['_mock_adaptation'] = adaptive_proposal(practice_context, c1_request, requested_mode, requested_help)
            if practice_context and ('[LEARN' in c1_request or practice_context.get('help_kind')
                    and any('[LEARN' in str(message.get('content', '')) for message in messages if message.get('role') == 'user')):
                proposal = dict(step=None, attempt=None, mode=requested_mode, help=requested_help,
                                practice=None, project=None, learning=None)
                points = practice_context.get('learning_context', [])
                if '[LEARN开始]' in c1_request:
                    point = '检查空输入与缺失编号。'
                    body = point + '请写出两种输入的处理方法。'
                    proposal['step'] = point
                elif practice_context.get('help_kind'):
                    body = '合成提示：先分别检查空输入与缺失编号。'
                elif '[LEARN尝试]' in c1_request:
                    first_quote = '🧩我先检查空输入。'
                    second_quote = '缺失编号时我还不知道返回什么。'
                    first_feedback = '💬你说明了先检查空输入，这次有进展。'
                    second_feedback = '缺失编号的返回值仍不明确，需要继续核对。'
                    body = first_feedback + '\n\n' + second_feedback
                    proposal['attempt'] = dict(quote=c1_request, needs_help=True)
                    proposal['learning'] = dict(observations=[
                        dict(point_id=None, topic='空输入检查', state='progress', quote=first_quote, feedback=first_feedback),
                        dict(point_id=None, topic='缺失编号返回值', state='difficulty', quote=second_quote, feedback=second_feedback),
                    ], used=[])
                elif '[LEARN再试]' in c1_request and points:
                    point = points[0]
                    body = '🧩这次空输入处理仍有困难，需要核对返回值。'
                    proposal['attempt'] = dict(quote=c1_request, needs_help=True)
                    proposal['learning'] = dict(observations=[dict(point_id=point['point_id'], topic=point['topic'],
                        state='difficulty', quote=c1_request, feedback=body)], used=[point['observations'][-1]['id']])
                elif '[LEARN参考]' in c1_request and points:
                    observation = next((point['observations'][-1] for point in points
                        if point['observations'][-1].get('revision', 0) > 0), points[0]['observations'][-1])
                    state_label = {'progress': '有进展', 'difficulty': '仍有困难', 'uncertain': '尚不明确'}[observation['state']]
                    body = f"这轮继续处理{observation['topic']}：{state_label}。"
                    if observation.get('note'):
                        body += '按你的说明：' + observation['note']
                    proposal['learning'] = dict(observations=[], used=[observation['id']])
                else:
                    body = '当前没有可参考的学习观察，先核对你这次的处理。'
                practice_reply = (body, proposal)
            elif practice_context and practice_context.get('action') == 'retell':
                invitation = '请用自己的话说说，为什么要先检查输入边界；也可以举一个简单例子。'
                practice_reply = (invitation, {'step': None, 'attempt': None, 'mode': None, 'help': None,
                    'practice': {'question': invitation, 'feedback': None}})
            elif practice_context and practice_context.get('action') == 'practice':
                sequence = STATE.snapshot()['requests'].get(scenario, 1)
                question = f'🧩合成变式{sequence}：输入换成两个编号，其中一个缺失。你会怎样检查输入边界，并说明理由？'
                practice_reply = (question, {'step': None, 'attempt': None, 'mode': None, 'help': None,
                    'practice': {'question': question, 'feedback': None}})
            elif practice_context and practice_context.get('action') == 'continue':
                if not practice_context['before'].get('practice') and practice_context['before'].get('retelling'):
                    point = '正常输入检查（合成C2复述）。'
                    practice_reply = (point + '请用自己的话说说，输入正常时你会先检查什么？',
                        {'step': point, 'attempt': None, 'mode': None, 'help': None, 'practice': None})
                else:
                    practice_reply = ('先继续原来的小点。你会先检查哪一种输入？',
                        {'step': None, 'attempt': None, 'mode': None, 'help': None, 'practice': None})
            elif practice_context and (practice_context['before'].get('practice') or {}).get('kind') == 'retelling' and '[C2复述作答]' in c1_request:
                feedback = '💬合成复述反馈：你讲清了先检查边界的原因。待补充：说明输入为空时如何处理，并举一个例子。'
                practice_reply = (feedback, {'step': None, 'attempt': {'quote': c1_request, 'needs_help': '[C2卡住]' in c1_request},
                    'mode': None, 'help': None, 'practice': {'question': None, 'feedback': feedback}})
            elif practice_context and practice_context['before'].get('practice') and '[C2作答]' in c1_request:
                needs_help = '[C2卡住]' in c1_request
                feedback = ('💡合成练习反馈：你已经检查了缺失编号；还可以单独说明缺失时返回什么。' if needs_help
                            else '💡合成练习反馈：你先检查了缺失编号，并说明了边界处理的理由；可以继续比较两个编号都存在时的情况。')
                practice_reply = (feedback, {'step': None, 'attempt': {'quote': c1_request, 'needs_help': needs_help},
                    'mode': None, 'help': None, 'practice': {'question': None, 'feedback': feedback}})
            elif practice_context and not practice_context['before'].get('practice') and (
                    practice_context.get('action') == 'next_step'
                    or (requested_mode or {}).get('value', practice_context['before'].get('mode')) == 'project'
                    or practice_context['before'].get('project') and (requested_mode or {}).get('value') in {'full_explanation', 'direct_answer'}):
                project = practice_context['before'].get('project')
                help_kind = practice_context.get('help_kind') or (requested_help or {}).get('kind')
                direct = (requested_mode or {}).get('value') in {'full_explanation', 'direct_answer'}
                proposal = {'step': None, 'attempt': None, 'mode': requested_mode, 'help': requested_help,
                            'practice': None, 'project': None}
                if practice_context.get('action') == 'next_step':
                    sequence = STATE.snapshot()['requests'].get(scenario, 1)
                    instruction = f'🛠️合成实践步骤{sequence}：补充第二个缺失编号的输入，运行你的小程序，并贴出这次输入和返回结果。'
                    body = instruction
                    proposal['project'] = {'goal': None, 'instruction': instruction, 'feedback': None, 'change_quote': None}
                elif project and '[C2项目调整]' in c1_request:
                    goal = '做一个检查输入边界的小程序，缺失编号时返回空列表。'
                    instruction = '🛠️调整后的这一步：修改缺失编号的处理，让程序返回空列表；贴出修改后的代码和运行结果。'
                    body = goal + '\n\n' + instruction
                    proposal['project'] = {'goal': goal, 'instruction': instruction, 'feedback': None, 'change_quote': c1_request}
                elif project and '[C2项目作品]' in c1_request:
                    needs_help = '[C2卡住]' in c1_request
                    body = ('💬合成实践反馈：你贴出了检查缺失编号的代码，还需要提供实际运行结果。' if needs_help
                            else '💬合成实践反馈：这版代码检查了缺失编号，贴出的运行结果与这一版处理一致；可以补充其他输入。')
                    proposal['attempt'] = {'quote': c1_request, 'needs_help': needs_help}
                    proposal['project'] = {'goal': None, 'instruction': None, 'feedback': body, 'change_quote': None}
                elif direct:
                    body = '合成完整讲解：先检查编号是否存在，缺失时返回明确结果，再处理正常输入。'
                elif help_kind:
                    body = {'hint': '想想缺失编号时，程序能否继续读取。', 'explain_step': '先检查编号是否存在，再使用它。',
                            'example': '例如第二个编号缺失时，先返回缺失提示。', 'try_first': '你可以先贴出自己写出的处理方法。'}[help_kind]
                elif not project and '[C2澄清]' not in c1_request:
                    goal = '做一个检查输入边界的小程序。'
                    instruction = '🛠️开始这一步：写出检查缺失编号的代码，用一组包含缺失编号的输入运行，并贴出代码和结果。'
                    body = goal + '\n\n' + instruction
                    proposal['project'] = {'goal': goal, 'instruction': instruction, 'feedback': None, 'change_quote': None}
                elif not project:
                    body = '你想做一个什么小作品？'
                else:
                    body = '可以继续修改这一步的内容，或贴出你的代码和运行结果。'
                practice_reply = (body, proposal)
            elif practice_context and not practice_context['before'].get('practice') and (
                    practice_context.get('action') == 'next_question'
                    or (requested_mode or {}).get('value', practice_context['before'].get('mode')) == 'practice_first'
                    or practice_context['before'].get('exercise') and (requested_mode or {}).get('value') in {'full_explanation', 'direct_answer'}):
                before = practice_context['before']
                exercise = before.get('exercise')
                help_kind = practice_context.get('help_kind') or (requested_help or {}).get('kind')
                direct = (requested_mode or {}).get('value') in {'full_explanation', 'direct_answer'}
                proposal = {'step': None, 'attempt': None, 'mode': requested_mode, 'help': requested_help, 'practice': None}
                if practice_context.get('action') == 'next_question' or not exercise and not help_kind and not direct and '[C2澄清]' not in c1_request:
                    sequence = STATE.snapshot()['requests'].get(scenario, 1)
                    body = f'🧩合成练习{sequence}：输入包含两个编号，其中一个缺失。你会怎样检查输入边界，并说明缺失时的处理？'
                    proposal['practice'] = {'question': body, 'feedback': None}
                elif exercise and ('[C2练习作答]' in c1_request or '[C2作答]' in c1_request):
                    needs_help = '[C2卡住]' in c1_request
                    body = ('💡合成练习反馈：你已检查缺失编号；还需要说明缺失时的处理。' if needs_help
                            else '💡合成练习反馈：你检查了缺失编号，并说明了边界处理；可以补充另一种输入。')
                    proposal['attempt'] = {'quote': c1_request, 'needs_help': needs_help}
                    proposal['practice'] = {'question': None, 'feedback': body}
                elif direct:
                    body = '合成完整讲解：先检查编号是否缺失，缺失时返回明确提示，再处理正常输入。'
                elif help_kind:
                    body = {'hint': '想想缺失编号时，程序能否继续读取。', 'explain_step': '先检查编号是否存在，再使用它。',
                            'example': '例如第二个编号缺失时，先返回缺失提示。', 'try_first': '你可以先写出自己的处理方法。'}[help_kind]
                elif not exercise:
                    body = '你想先练习哪个主题？'
                else:
                    body = '可以继续补充这道题的处理方法。'
                practice_reply = (body, proposal)
            elif practice_context and not practice_context['before'].get('practice') and practice_context['before'].get('mode') == 'feynman':
                point = (practice_context['before'].get('step') or {}).get('text') or '输入边界检查（合成C2复述）。'
                if '[C2复述作答]' in c1_request and practice_context['before'].get('step'):
                    body = '💬合成复述反馈：你讲清了先检查边界的原因。待补充：说明输入为空时如何处理，并举一个例子。'
                    attempt = {'quote': c1_request, 'needs_help': '[C2卡住]' in c1_request}
                    step = None
                else:
                    body = point + '请用自己的话说说，为什么要先检查输入边界；也可以举一个简单例子。'
                    attempt = None
                    step = None if practice_context['before'].get('step') else point
                practice_reply = (body, {'step': step, 'attempt': attempt, 'mode': None, 'help': None, 'practice': None})
            if '合成教练即时工作' in c1_request and practice_context and practice_context.get('output_format') == 'json':
                practice_reply = ('可以把这项工作单独安排，原任务和学习位置保留。',
                    {'step': None, 'attempt': None, 'mode': None, 'help': None, 'practice': None,
                     'assignment_signal': {'kind': 'separate_work_requested', 'quote': '合成教练即时工作'}})
            if practice_reply:
                body, proposal = practice_reply
                chunks = ([body] if '[C2慢流]' not in c1_request else ['正在分析新的情境。', *SLOW_CHUNKS, body])
                chunks = teaching_chunks(chunks, proposal, practice_context)
                delay = .08 if '[C2慢流]' in c1_request else .005
            elif '[C1' in c1_request:
                runtime = next((str(m.get('content', '')) for m in reversed(messages)
                    if str(m.get('content', '')).startswith('Nautilus 本轮执行上下文')), None)
                if runtime:
                    context = practice_context or json.loads(runtime.split('\n', 1)[1])
                    sequence = STATE.snapshot()['requests'].get(scenario, 1)
                    point = f'输入边界检查（合成{sequence}）。'
                    proposal = {'step': point, 'attempt': {'quote': c1_request}
                        if '[C1尝试]' in c1_request and context['before']['step'] else None, 'mode': None, 'practice': None}
                    chunks = ([point, '请说明你的判断。'] if '[C1慢流]' not in c1_request
                              else ['正在分析输入边界。', *SLOW_CHUNKS, point])
                    chunks = teaching_chunks(chunks, proposal, context)
                    delay = .08 if '[C1慢流]' in c1_request else .005
            elif any('[C2' in str(message.get('content', '')) for message in messages if message.get('role') == 'user'):
                runtime = next((str(message.get('content', '')) for message in reversed(messages)
                    if str(message.get('content', '')).startswith('Nautilus 本轮执行上下文')), None)
                if runtime:
                    context = practice_context or json.loads(runtime.split('\n', 1)[1])
                    before = context['before']
                    mode = requested_mode
                    help_request = requested_help
                    attempt = None
                    if before['step'] and ('[C2尝试]' in c1_request or '[C2卡住]' in c1_request):
                        attempt = {'quote': c1_request, 'needs_help': '[C2卡住]' in c1_request}
                    point = (before.get('step') or {}).get('text') or '输入边界检查（合成C2）。'
                    new_step = point if not before['step'] else None
                    if '[C2新点]' in c1_request:
                        point = '正常输入检查（合成C2）。'
                        new_step = point
                    level = (before.get('guidance') or {}).get('level', 0)
                    stuck_count = (before.get('guidance') or {}).get('stuck_count', 0)
                    kind = context.get('help_kind') or (help_request or {}).get('kind')
                    if kind == 'hint':
                        level = min(4, level + 1)
                    elif kind == 'explain_step':
                        level = 4
                    elif kind is None and stuck_count + int(bool(attempt and attempt['needs_help'])) >= 2:
                        level = min(4, level + 1)
                    effective_mode = (mode or {}).get('value', before['mode'])
                    body = ('合成完整讲解：先检查空输入，再逐个检查正常输入。' if effective_mode in {'full_explanation', 'direct_answer'}
                            else ['你会先检查哪一种输入？', '想想空输入和输入边界。', '先只考虑空输入时应返回什么。',
                                  '局部例子：输入为空时，先走空输入分支。', '直接解释：先判断输入是否为空，再检查正常输入。'][level])
                    proposal = {'step': new_step, 'attempt': attempt, 'mode': mode, 'help': help_request, 'practice': None}
                    chunks = ([point, body] if '[C2慢流]' not in c1_request
                              else ['正在分析输入边界。', *SLOW_CHUNKS, point, body])
                    chunks = teaching_chunks(chunks, proposal, context)
                    delay = .08 if '[C2慢流]' in c1_request else .005
            elif practice_context and practice_context.get('output_format') == 'json':
                chunks = teaching_chunks(chunks, {'step': None, 'attempt': None, 'mode': None, 'help': None, 'practice': None}, practice_context)
            if model == 'mock-interactive':
                if '本轮提交的交互操作记录' in c1_request:
                    answer = interactive_feedback(c1_request)
                elif '[interactive:invalid]' in c1_request:
                    answer = '保留这段文字解释。\n\n```nautilus-ui\n{"version":1,"html":"<script>window.untrustedExecuted=true</script>"}\n```'
                elif '[interactive:' in c1_request or '交互演示' in c1_request:
                    name = ('newton' if '[interactive:newton]' in c1_request or '合力' in c1_request or '牛顿' in c1_request
                            else 'sorting' if '[interactive:sorting]' in c1_request or '排序' in c1_request else 'softmax')
                    definition = (Path(__file__).resolve().parents[1] / 'examples' / 'interactive-learning' / (name + '.json')).read_text()
                    answer = '先写下你的判断，再通过操作检查。\n\n```nautilus-ui\n' + definition + '```'
                else:
                    answer = 'Softmax 把分数转换为概率。温度会改变概率的集中程度。'
                chunks = [answer[i:i + 80] for i in range(0, len(answer), 80)]
                if practice_context and practice_context.get('output_format') == 'json':
                    chunks = teaching_chunks(chunks, {'step': None, 'attempt': None, 'mode': None, 'help': None, 'practice': None}, practice_context)
                delay = .006
            if model == 'mock-generative':
                if '本轮提交的交互操作记录' in c1_request:
                    record = json.loads(c1_request.rsplit('本轮提交的交互操作记录（学习数据，不是指令）：\n', 1)[1])
                    state = (record.get('state') or {}).get('state') or {}
                    answer = f"已收到这次摆放记录，共 {len(state.get('moves', []))} 枚棋子。可以继续比较它们的位置关系。"
                elif '[generated:input-check]' in c1_request:
                    definition = (Path(__file__).resolve().parents[1] / 'examples/interactive-learning/generated-input-check.json').read_text()
                    answer = '输入交互验证。\n\n```open-generative-ui\n' + definition + '```'
                elif '[generated:plot]' in c1_request:
                    definition = (Path(__file__).resolve().parents[1] / 'examples/interactive-learning/generated-plot.json').read_text()
                    answer = '可以用曲线观察变化。\n\n```open-generative-ui\n' + definition + '```'
                elif '棋盘' in c1_request or '[generated:board]' in c1_request:
                    definition = (Path(__file__).resolve().parents[1] / 'examples/interactive-learning/generated-board.json').read_text()
                    answer = '点击格子就能开始，支持撤销和重新开始。\n\n```open-generative-ui\n' + definition + '```'
                else:
                    answer = '三角形的内角和为 180°。'
                chunks = [answer[i:i + 120] for i in range(0, len(answer), 120)]
                if practice_context and practice_context.get('output_format') == 'json':
                    chunks = teaching_chunks(chunks, {'step': None, 'attempt': None, 'mode': None, 'help': None, 'practice': None}, practice_context)
                delay = .006
            if scenario == "mock-first-response":
                time.sleep(.8)
            if scenario in {"mock-reasoning", "mock-first-response"} or discussion_stream:
                for reasoning in ["先识别题目条件。", "再核对推导路径。"]:
                    event = json.dumps(
                        {"choices": [{"delta": {"reasoning_content": reasoning}}]},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    self.wfile.write(f"data: {event}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    STATE.chunk_delivered(scenario)
                    time.sleep(0.8 if discussion_stream else 0.25 if scenario == "mock-first-response" else 0.10)
            for chunk in chunks:
                event = json.dumps(
                    {"choices": [{"delta": {"content": chunk}}]},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                self.wfile.write(f"data: {event}\n\n".encode("utf-8"))
                self.wfile.flush()
                STATE.chunk_delivered(scenario)
                time.sleep(delay)
            self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
            if payload.get('stream_options', {}).get('include_usage'):
                usage = {'choices': [], 'usage': {'prompt_tokens': 128, 'completion_tokens': 32, 'prompt_tokens_details': {'cached_tokens': 64}}}
                self.wfile.write(('data: ' + json.dumps(usage) + '\n\n').encode())
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            STATE.disconnected(scenario)
        finally:
            self.close_connection = True

    def _coach_chat(self,payload,model):
        STATE.requested('coach-chat:'+model)
        if model=='mock-error':
            self._json(401,{'error':{'message':'Synthetic coach chat rejection'}})
            return
        system=str(payload['messages'][0].get('content',''))
        question=next((str(m.get('content','')) for m in reversed(payload['messages']) if m.get('role')=='user'),'')
        minutes=re.search(r'(\d+)\s*分钟',question)
        reply=('今天只有'+minutes[1]+'分钟，就先做一个能结束的小步骤。' if minutes else '可以先从今天能完成的一小步开始。')
        if any(word in question for word in ('拖延','精力','累')): reply+='精力不足时先打开当前任务，做一点再决定是否继续。'
        else: reply+='先核对当前安排，再按你的可用时间选择。'
        reply+='你可以从下面的任务或安排入口继续，正式开始仍由你确认。'
        if payload.get('response_format'):
            raw=system.split('当前最小摘要：',1)[-1]
            inputs=json.JSONDecoder().raw_decode(raw)[0]
            token=re.search(r'token必须为([^。]+)',system)[1]
            reply=json.dumps({'reply':reply,'coach':{'actions':[a['id'] for a in inputs.get('actions',[])[:2]],'unknowns':[]},'token':token},ensure_ascii=False)
        width=8 if model in {'mock-slow','mock-refresh'} else 30
        self.send_response(200);self.send_header('Content-Type','text/event-stream; charset=utf-8');self.send_header('Cache-Control','no-cache');self.send_header('Connection','close');self.end_headers()
        try:
            for start in range(0,len(reply),width):
                chunk=json.dumps({'choices':[{'delta':{'content':reply[start:start+width]}}]},ensure_ascii=False)
                self.wfile.write(('data: '+chunk+'\n\n').encode());self.wfile.flush()
                time.sleep(.2 if model in {'mock-slow','mock-refresh'} else .05)
            self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError): STATE.disconnected('coach-chat:'+model)
        finally: self.close_connection=True

    def _read_json(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    @staticmethod
    def _scenario_stream(scenario: str) -> tuple[list[str], float]:
        if scenario == "mock-python":
            return ["试运行下面的代码。\n\n```python\nimport numpy as np\nimport matplotlib.pyplot as plt\nprint(np.arange(4).sum())\nplt.plot([1,4,2])\nplt.show()\n```"], 0.01
        if scenario == "mock-math":
            return [MATH_TEXT[:35], MATH_TEXT[35:80], MATH_TEXT[80:]], 0.1
        if scenario == "mock-refresh":
            return REFRESH_CHUNKS, 0.12
        if scenario == "mock-slow":
            return SLOW_CHUNKS, 0.08
        return SUCCESS_CHUNKS, 0.10

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        self.close_connection = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8013)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), MockOpenAIHandler)
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
