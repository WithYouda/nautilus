"""Exact, request-local usage observations for the headless harness adapter.

Merge observations with ``dict.update`` within one request, then finalize once.
Never add streaming snapshots or substitute zero for an unreported bucket.
"""
from __future__ import annotations


MAX_COUNT = 2**53 - 1
FIELDS = frozenset({
    'prompt_tokens', 'uncached_input_tokens', 'cache_read_tokens',
    'cache_write_tokens', 'output_tokens', 'reasoning_tokens', 'total_tokens',
})
INPUT_BUCKETS = ('uncached_input_tokens', 'cache_read_tokens', 'cache_write_tokens')


def _count(value: object, field: str) -> int:
    if type(value) is not int or not 0 <= value <= MAX_COUNT:
        raise ValueError(f'Invalid usage counter: {field}')
    return value


def _object(value: object, field: str) -> dict:
    # A null usage envelope is normal in non-terminal Chat streaming events.
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f'Invalid usage object: {field}')
    return value


def _put(target: dict[str, int], field: str, value: object) -> None:
    value = _count(value, field)
    if field in target and target[field] != value:
        raise ValueError(f'Conflicting usage counters: {field}')
    target[field] = value


def _copy(source: dict, target: dict[str, int], names: dict[str, str]) -> None:
    for raw, field in names.items():
        if raw in source:
            _put(target, field, source[raw])


def _sum(values: list[int]) -> int:
    return _count(sum(values), 'derived sum')


def _validate(observation: dict) -> dict[str, int]:
    if not isinstance(observation, dict):
        raise ValueError('Usage observation must be an object')
    result = {key: _count(value, key) for key, value in observation.items() if key in FIELDS}
    subtotal = _sum([result[key] for key in INPUT_BUCKETS if key in result])
    prompt, output, total = (result.get(key) for key in ('prompt_tokens', 'output_tokens', 'total_tokens'))
    if prompt is not None:
        if subtotal > prompt or (all(key in result for key in INPUT_BUCKETS) and subtotal != prompt):
            raise ValueError('Input usage buckets disagree with prompt tokens')
    if output is not None and result.get('reasoning_tokens', 0) > output:
        raise ValueError('Reasoning usage exceeds output tokens')
    if total is not None:
        if any(value > total for value in result.values()):
            raise ValueError('Usage component exceeds total tokens')
        if prompt is not None and output is not None and _sum([prompt, output]) != total:
            raise ValueError('Prompt and output usage disagree with total tokens')
        if output is not None and _sum([subtotal, output]) > total:
            raise ValueError('Known usage buckets exceed total tokens')
    return result


def _openai(usage: dict, protocol: str) -> dict[str, int]:
    responses = protocol == 'openai_responses'
    result: dict[str, int] = {}
    _copy(usage, result, {
        'input_tokens' if responses else 'prompt_tokens': 'prompt_tokens',
        'output_tokens' if responses else 'completion_tokens': 'output_tokens',
        'total_tokens': 'total_tokens',
        'prompt_cache_hit_tokens': 'cache_read_tokens',
        'prompt_cache_miss_tokens': 'uncached_input_tokens',
    })
    prompt_details = _object(usage.get('input_tokens_details' if responses else 'prompt_tokens_details'), 'input details')
    output_details = _object(usage.get('output_tokens_details' if responses else 'completion_tokens_details'), 'output details')
    _copy(prompt_details, result, {'cached_tokens': 'cache_read_tokens', 'cache_write_tokens': 'cache_write_tokens'})
    _copy(output_details, result, {'reasoning_tokens': 'reasoning_tokens'})
    if 'prompt_tokens' in result and 'cache_read_tokens' in result:
        # These protocols report an inclusive prompt and an explicit cache hit
        # count. An optional cache-write breakdown, when supplied, is disjoint.
        _put(result, 'uncached_input_tokens', result['prompt_tokens']
             - result['cache_read_tokens'] - result.get('cache_write_tokens', 0))
    if 'output_tokens' not in result and 'total_tokens' in result and 'prompt_tokens' in result:
        _put(result, 'output_tokens', result['total_tokens'] - result['prompt_tokens'])
    return _validate(result)


def _google(usage: dict) -> dict[str, int]:
    result: dict[str, int] = {}
    _copy(usage, result, {
        'promptTokenCount': 'prompt_tokens', 'cachedContentTokenCount': 'cache_read_tokens',
        'thoughtsTokenCount': 'reasoning_tokens', 'totalTokenCount': 'total_tokens',
    })
    candidates = _count(usage['candidatesTokenCount'], 'candidatesTokenCount') if 'candidatesTokenCount' in usage else None
    tool_input = _count(usage['toolUsePromptTokenCount'], 'toolUsePromptTokenCount') if 'toolUsePromptTokenCount' in usage else None
    if candidates is not None and 'reasoning_tokens' in result:
        result['output_tokens'] = _sum([candidates, result['reasoning_tokens']])

    # Google total includes separately reported native-tool prompt tokens.
    # Without that bucket, total - the ordinary prompt is not proven output.
    full_prompt_known = False
    if 'prompt_tokens' in result and tool_input is not None:
        result['prompt_tokens'] = _sum([result['prompt_tokens'], tool_input])
        full_prompt_known = True
    if 'total_tokens' in result and 'output_tokens' in result:
        aggregate = _count(result['total_tokens'] - result['output_tokens'], 'aggregate prompt')
        if 'prompt_tokens' in result:
            if aggregate < result['prompt_tokens'] or (full_prompt_known and aggregate != result['prompt_tokens']):
                raise ValueError('Google input counters disagree with total tokens')
        result['prompt_tokens'] = aggregate
        full_prompt_known = True
    if full_prompt_known:
        if 'cache_read_tokens' in result:
            result['uncached_input_tokens'] = _count(result['prompt_tokens'] - result['cache_read_tokens'], 'uncached input')
        if 'output_tokens' not in result and 'total_tokens' in result:
            result['output_tokens'] = _count(result['total_tokens'] - result['prompt_tokens'], 'output tokens')
    if candidates is not None and 'output_tokens' in result and candidates > result['output_tokens']:
        raise ValueError('Google candidate count exceeds output tokens')
    return _validate(result)


def usage_observation(event: dict, protocol: str) -> dict[str, int]:
    """Extract known counters from one provider event; missing fields stay absent.

    Recognized counters must be non-boolean, nonnegative JS-safe integers.
    Invalid objects/counters or conflicting counters raise ``ValueError``: the
    caller must mark this request's usage unknown, not merge an empty snapshot
    and retain older counts. This error need not fail the answer itself.

    OpenAI/Responses prompts include cache reads; Anthropic input is uncached.
    Gemini output includes thoughts only when both counts or an exact complete
    input/total prove it. A reported native-tool prompt count joins input.
    No private accumulator keys or estimated token counts are returned.
    """
    event = _object(event, 'event')
    if protocol == 'google':
        return _google(_object(event.get('usageMetadata'), 'usageMetadata'))
    if protocol not in {'openai_compatible', 'openai_responses', 'anthropic'}:
        raise ValueError('Unsupported usage protocol')
    envelopes = [_object(event.get('usage'), 'usage')]
    nested_name = 'response' if protocol == 'openai_responses' else 'message' if protocol == 'anthropic' else None
    if nested_name is not None:
        nested = _object(event.get(nested_name), nested_name)
        envelopes.append(_object(nested.get('usage'), f'{nested_name}.usage'))
    usage: dict = {}
    for envelope in envelopes:
        for key, value in envelope.items():
            if key in usage and usage[key] != value:
                raise ValueError('Conflicting usage envelopes')
            usage[key] = value
    if protocol != 'anthropic':
        return _openai(usage, protocol)
    result: dict[str, int] = {}
    _copy(usage, result, {
        'input_tokens': 'uncached_input_tokens', 'cache_read_input_tokens': 'cache_read_tokens',
        'cache_creation_input_tokens': 'cache_write_tokens', 'output_tokens': 'output_tokens',
    })
    return _validate(result)


def finalize_observation(observation: dict) -> dict[str, int]:
    """Return a detached final snapshot, deriving only proven request totals.

    Call once after merging all events of a request, not between snapshots:
    derived totals must not become stale when a later cumulative output arrives.
    Invalid/conflicting recognized counters raise ``ValueError``. Incomplete
    cache buckets remain absent. In particular, a Gemini ordinary prompt plus
    total alone does not prove output without its native-tool input accounting.
    """
    result = _validate(observation)
    if 'prompt_tokens' not in result:
        if 'total_tokens' in result and 'output_tokens' in result:
            result['prompt_tokens'] = _count(result['total_tokens'] - result['output_tokens'], 'prompt tokens')
        elif all(key in result for key in INPUT_BUCKETS):
            result['prompt_tokens'] = _sum([result[key] for key in INPUT_BUCKETS])
    if ('uncached_input_tokens' not in result and 'prompt_tokens' in result
            and 'cache_read_tokens' in result and 'cache_write_tokens' in result):
        result['uncached_input_tokens'] = _count(result['prompt_tokens'] - result['cache_read_tokens']
                                                - result['cache_write_tokens'], 'uncached input')
    subtotal = _sum([result[key] for key in INPUT_BUCKETS if key in result])
    complete_prompt = ('uncached_input_tokens' in result and 'prompt_tokens' in result
                       and subtotal == result['prompt_tokens'])
    if complete_prompt:
        if 'output_tokens' not in result and 'total_tokens' in result:
            result['output_tokens'] = _count(result['total_tokens'] - result['prompt_tokens'], 'output tokens')
        if 'total_tokens' not in result and 'output_tokens' in result:
            result['total_tokens'] = _sum([result['prompt_tokens'], result['output_tokens']])
    return _validate(result)


def deepseek_usage(observation: dict) -> dict | None:
    """Project exact known buckets to DeepSeek TokenUsage, or return ``None``.

    Both uncached input and total output must be known. Invalid or contradictory
    observations return ``None``; absent optional buckets are never filled in.
    The caller must have discarded a request after any earlier extraction error.
    """
    try:
        result = finalize_observation(observation)
    except ValueError:
        return None
    if 'uncached_input_tokens' not in result or 'output_tokens' not in result:
        return None
    names = {
        'uncached_input_tokens': 'inputTokens', 'output_tokens': 'outputTokens',
        'cache_read_tokens': 'cacheReadTokens', 'cache_write_tokens': 'cacheWriteTokens',
        'reasoning_tokens': 'reasoningTokens', 'total_tokens': 'totalTokens',
    }
    return {field: result[key] for key, field in names.items() if key in result}
