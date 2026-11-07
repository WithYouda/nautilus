"""Hand-calculable accounting for the isolated headless harness boundary."""
import copy

import pytest

from app.harness_usage import deepseek_usage, finalize_observation, usage_observation


@pytest.mark.parametrize('protocol,event', [
    ('openai_compatible', {'usage': {'prompt_tokens': 100, 'prompt_tokens_details': {'cached_tokens': 60}, 'completion_tokens': 20}}),
    ('openai_responses', {'response': {'usage': {'input_tokens': 100, 'input_tokens_details': {'cached_tokens': 60}, 'output_tokens': 20}}}),
])
def test_inclusive_prompt_is_not_counted_twice(protocol, event):
    observation = usage_observation(event, protocol)
    assert observation == {'prompt_tokens': 100, 'uncached_input_tokens': 40,
                           'cache_read_tokens': 60, 'output_tokens': 20}
    assert deepseek_usage(observation) == {'inputTokens': 40, 'cacheReadTokens': 60,
                                          'outputTokens': 20, 'totalTokens': 120}
    assert 'cache_write_tokens' not in finalize_observation(observation)


def test_deepseek_original_hit_miss_and_reasoning_counters():
    observation = usage_observation({'usage': {
        'prompt_tokens': 100, 'prompt_cache_hit_tokens': 60, 'prompt_cache_miss_tokens': 40,
        'prompt_tokens_details': {'cached_tokens': 60}, 'completion_tokens': 20,
        'completion_tokens_details': {'reasoning_tokens': 12}, 'total_tokens': 120,
    }}, 'openai_compatible')
    assert deepseek_usage(observation) == {'inputTokens': 40, 'cacheReadTokens': 60,
        'outputTokens': 20, 'reasoningTokens': 12, 'totalTokens': 120}


def test_anthropic_split_events_merge_snapshots_then_finalize():
    observation = {}
    for event in [
        {'message': {'usage': {'input_tokens': 10, 'cache_read_input_tokens': 60,
                              'cache_creation_input_tokens': 30, 'output_tokens': 0}}},
        {'usage': {'output_tokens': 8}},
        {'usage': {'output_tokens': 20}},
    ]:
        observation.update(usage_observation(event, 'anthropic'))
    assert observation == {'uncached_input_tokens': 10, 'cache_read_tokens': 60,
                           'cache_write_tokens': 30, 'output_tokens': 20}
    assert finalize_observation(observation) == {**observation, 'prompt_tokens': 100, 'total_tokens': 120}
    assert deepseek_usage(observation) == {'inputTokens': 10, 'cacheReadTokens': 60,
        'cacheWriteTokens': 30, 'outputTokens': 20, 'totalTokens': 120}


def test_anthropic_missing_cache_buckets_are_not_zero():
    observation = usage_observation({'usage': {'input_tokens': 10, 'output_tokens': 20}}, 'anthropic')
    assert finalize_observation(observation) == {'uncached_input_tokens': 10, 'output_tokens': 20}
    assert deepseek_usage(observation) == {'inputTokens': 10, 'outputTokens': 20}


def test_google_thoughts_belong_to_output_and_reported_total_proves_input():
    observation = usage_observation({'usageMetadata': {
        'promptTokenCount': 100, 'cachedContentTokenCount': 60,
        'candidatesTokenCount': 20, 'thoughtsTokenCount': 10, 'totalTokenCount': 130,
    }}, 'google')
    assert deepseek_usage(observation) == {'inputTokens': 40, 'cacheReadTokens': 60,
        'outputTokens': 30, 'reasoningTokens': 10, 'totalTokens': 130}


def test_google_explicit_native_tool_input_is_input_not_output():
    observation = usage_observation({'usageMetadata': {
        'promptTokenCount': 100, 'cachedContentTokenCount': 60, 'toolUsePromptTokenCount': 5,
        'candidatesTokenCount': 20, 'thoughtsTokenCount': 10, 'totalTokenCount': 135,
    }}, 'google')
    assert observation['prompt_tokens'] == 105
    assert deepseek_usage(observation) == {'inputTokens': 45, 'cacheReadTokens': 60,
        'outputTokens': 30, 'reasoningTokens': 10, 'totalTokens': 135}


def test_google_unknown_thought_and_native_tool_buckets_do_not_become_output():
    observation = usage_observation({'usageMetadata': {
        'promptTokenCount': 100, 'cachedContentTokenCount': 60,
        'candidatesTokenCount': 20, 'totalTokenCount': 135,
    }}, 'google')
    assert observation == {'prompt_tokens': 100, 'cache_read_tokens': 60, 'total_tokens': 135}
    assert finalize_observation(observation) == observation
    assert deepseek_usage(observation) is None


def test_google_thoughts_are_preserved_even_when_full_input_is_unknown():
    observation = usage_observation({'usageMetadata': {
        'promptTokenCount': 100, 'cachedContentTokenCount': 60,
        'candidatesTokenCount': 20, 'thoughtsTokenCount': 10,
    }}, 'google')
    assert observation == {'prompt_tokens': 100, 'cache_read_tokens': 60,
                           'output_tokens': 30, 'reasoning_tokens': 10}
    assert deepseek_usage(observation) is None


def test_google_exact_total_and_complete_input_can_prove_output_without_thought_count():
    observation = usage_observation({'usageMetadata': {
        'promptTokenCount': 100, 'cachedContentTokenCount': 60, 'toolUsePromptTokenCount': 0,
        'candidatesTokenCount': 20, 'totalTokenCount': 130,
    }}, 'google')
    assert deepseek_usage(observation) == {'inputTokens': 40, 'cacheReadTokens': 60,
                                          'outputTokens': 30, 'totalTokens': 130}
    assert 'reasoning_tokens' not in observation


def test_openai_exact_total_can_prove_output_and_cache_writes_are_disjoint():
    observation = usage_observation({'usage': {
        'input_tokens': 100, 'input_tokens_details': {'cached_tokens': 60, 'cache_write_tokens': 10},
        'total_tokens': 120,
    }}, 'openai_responses')
    assert deepseek_usage(observation) == {'inputTokens': 30, 'cacheReadTokens': 60,
        'cacheWriteTokens': 10, 'outputTokens': 20, 'totalTokens': 120}


@pytest.mark.parametrize('protocol,event,expected', [
    ('openai_compatible', {'usage': None}, {}),
    ('openai_responses', {'type': 'response.output_text.delta', 'delta': 'text'}, {}),
    ('anthropic', {'usage': {'output_tokens': 20}}, {'output_tokens': 20}),
    ('google', {'usageMetadata': {'thoughtsTokenCount': 10}}, {'reasoning_tokens': 10}),
    ('openai_compatible', {'usage': {'prompt_tokens': 100, 'completion_tokens': 20}}, {'prompt_tokens': 100, 'output_tokens': 20}),
])
def test_missing_counters_remain_unknown(protocol, event, expected):
    assert usage_observation(event, protocol) == expected
    assert deepseek_usage(expected) is None


@pytest.mark.parametrize('bad', [True, False, -1, 1.0, '10', None, 2**53])
def test_invalid_known_counter_requires_caller_to_discard_request_usage(bad):
    with pytest.raises(ValueError):
        usage_observation({'usage': {'prompt_tokens': bad}}, 'openai_compatible')
    assert deepseek_usage({'uncached_input_tokens': bad, 'output_tokens': 1}) is None


@pytest.mark.parametrize('event,protocol', [
    ({'usage': {'prompt_tokens': 100, 'prompt_cache_hit_tokens': 101}}, 'openai_compatible'),
    ({'usage': {'prompt_tokens': 100, 'prompt_cache_hit_tokens': 60, 'prompt_cache_miss_tokens': 41}}, 'openai_compatible'),
    ({'usage': {'prompt_tokens': 100, 'prompt_cache_hit_tokens': 60, 'prompt_tokens_details': {'cached_tokens': 59}}}, 'openai_compatible'),
    ({'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 121}}, 'openai_compatible'),
    ({'usage': {'completion_tokens': 20, 'completion_tokens_details': {'reasoning_tokens': 21}}}, 'openai_compatible'),
    ({'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'thoughtsTokenCount': 10, 'totalTokenCount': 129}}, 'google'),
    ({'usageMetadata': {'promptTokenCount': 100, 'toolUsePromptTokenCount': 5, 'candidatesTokenCount': 20, 'thoughtsTokenCount': 10, 'totalTokenCount': 130}}, 'google'),
    ({'usage': []}, 'anthropic'),
])
def test_contradictory_counters_are_rejected(event, protocol):
    with pytest.raises(ValueError):
        usage_observation(event, protocol)


def test_finalization_detects_cross_event_conflicts_and_overflow_without_mutating_input():
    observation = {'uncached_input_tokens': 40, 'cache_read_tokens': 60, 'cache_write_tokens': 10,
                   'prompt_tokens': 100, 'output_tokens': 20}
    original = copy.deepcopy(observation)
    with pytest.raises(ValueError):
        finalize_observation(observation)
    assert deepseek_usage(observation) is None
    assert observation == original
    assert deepseek_usage({'uncached_input_tokens': 2**53 - 1, 'cache_read_tokens': 1,
                           'cache_write_tokens': 0, 'output_tokens': 0}) is None


def test_explicit_zero_is_known_and_unknown_optional_fields_are_not_added():
    observation = usage_observation({'usage': {
        'prompt_tokens': 0, 'prompt_cache_miss_tokens': 0, 'completion_tokens': 0,
    }}, 'openai_compatible')
    assert deepseek_usage(observation) == {'inputTokens': 0, 'outputTokens': 0, 'totalTokens': 0}


def test_unsupported_protocol_is_not_interpreted_as_openai():
    with pytest.raises(ValueError):
        usage_observation({'usage': {'prompt_tokens': 100}}, 'unknown')
