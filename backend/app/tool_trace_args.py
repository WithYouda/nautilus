"""Bounded public projection of selected tool arguments for the activity drawer."""
import math
import re

_IMAGE_FIELDS = {'tool', 'model', 'prompt', 'revised_prompt', 'size', 'output_format', 'quality',
                 'background', 'output_compression', 'moderation', 'action', 'n'}
_PRIVATE = re.compile(r'authorization|credential|password|passwd|cookie|api.?key|secret|token|base64|b64|^result$|^headers$', re.I)
_ENCODED = re.compile(r'data:[^,\s]*;base64,\S+|[A-Za-z0-9+/=_-]{100,}', re.I)
_CREDENTIAL = re.compile(r'\b(?:Bearer\s+[\w./+=-]+|sk-[\w-]{6,})', re.I)


def safe_call_args(values, *, image=False, allowed=None, secrets=()):
    remaining = 8192

    def project(value, depth):
        nonlocal remaining
        if remaining <= 0 or depth > 5:
            return None
        remaining -= 1
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if remaining <= 0 or len(result) >= 64:
                    break
                if isinstance(key, str) and len(key) <= 100 and not _PRIVATE.search(key):
                    safe = project(item, depth + 1)
                    if safe is not None:
                        result[key] = safe
            return result
        if isinstance(value, list):
            return [item for raw in value[:64] if (item := project(raw, depth + 1)) is not None]
        if isinstance(value, str):
            value = _CREDENTIAL.sub('[已隐藏]', _ENCODED.sub('[已隐藏]', value))
            for secret in secrets:
                if secret:
                    value = value.replace(secret, '[已隐藏]')
            value = value[:min(4096, max(0, remaining))]
            remaining -= len(value)
            return value
        if type(value) in (bool, int) or isinstance(value, float) and math.isfinite(value):
            return value
        return None

    fields = _IMAGE_FIELDS if image else allowed
    return project({key: value for key, value in values.items() if fields is None or key in fields}, 0)
