"""Normalize only provider-reported counters; absent counters remain unknown."""

def _object(value):
    return value if isinstance(value, dict) else {}


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def usage_fields(event, protocol):
    event = _object(event)
    if protocol == 'google':
        usage = _object(event.get('usageMetadata'))
        output = _count(usage.get('candidatesTokenCount'))
        thought = _count(usage.get('thoughtsTokenCount'))
        values = {'input_tokens': usage.get('promptTokenCount'), 'cached_tokens': usage.get('cachedContentTokenCount'),
                  'output_tokens': output + (thought or 0) if output is not None else None}
    elif protocol == 'anthropic':
        usage = _object(event.get('usage')) or _object(_object(event.get('message')).get('usage'))
        input_count = _count(usage.get('input_tokens'))
        cache = _count(usage.get('cache_read_input_tokens'))
        created = _count(usage.get('cache_creation_input_tokens'))
        values = {'input_tokens': input_count + (cache or 0) + (created or 0) if input_count is not None else None,
                  'cached_tokens': cache, 'output_tokens': usage.get('output_tokens')}
    else:
        usage = _object(event.get('usage')) or _object(_object(event.get('response')).get('usage'))
        responses = protocol == 'openai_responses'
        details = _object(usage.get('input_tokens_details' if responses else 'prompt_tokens_details'))
        values = {'input_tokens': usage.get('input_tokens' if responses else 'prompt_tokens'),
                  'output_tokens': usage.get('output_tokens' if responses else 'completion_tokens'),
                  'cached_tokens': details.get('cached_tokens', usage.get('prompt_cache_hit_tokens'))}
    return {key: value for key, raw in values.items() if (value := _count(raw)) is not None}
