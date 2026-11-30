"""Admit MCP inputs by the learner-selected educational operation and its declared schema."""
import math
import re


ROLES = {
    'search_notes': '检索外部笔记', 'read_note': '读取外部笔记', 'create_note': '创建外部笔记',
    'dictionary': '查词与翻译', 'unit_conversion': '单位换算', 'study_calculation': '学习计算',
    'literature_search': '检索文献', 'reference_search': '检索参考资料',
}
# Bind the remote's own property names. Do not relay endpoints, file paths,
# expressions, programs, nested free-form objects, or generic tool arguments.
FIELDS = {
    'search_notes': ('query', 'query'),
    'read_note': ('id', 'id'),
    'create_note': ('title content', 'title content'),
    'dictionary': ('word term phrase text lemma headword source target language lang sourcelanguage targetlanguage '
                   'sourcelang targetlang fromlang tolang locale partofspeech examples', 'word term phrase text lemma headword'),
    'unit_conversion': ('value amount quantity number from to sourceunit targetunit fromunit tounit inputunit outputunit '
                        'unit units precision decimals', 'value amount quantity number'),
    'study_calculation': ('value values number numbers operands a b x y n k numerator denominator base exponent '
                          'coefficient coefficients operation precision decimals', 'value values number numbers operands a x n numerator base coefficients'),
    'literature_search': ('query keywords keyword title author authors doi isbn issn pmid arxivid subject topic year '
                          'fromyear toyear startyear endyear language limit offset page pagesize sort', 'query keywords keyword title author authors doi isbn pmid arxivid topic subject'),
    'reference_search': ('query keywords keyword term subject topic title author collection category language locale '
                         'limit offset page pagesize sort', 'query keywords keyword term subject topic title author'),
}
NAME = re.compile(r'[A-Za-z0-9_.-]{1,128}\Z')
UNSAFE_NAME = re.compile(r'(?:^|[^a-z0-9])(?:shell|bash|powershell|exec|execute|eval|run|command|terminal|script|scan|exploit|deploy|system|browser|fetch|proxy|upload|download|delete|remove|purge)(?:$|[^a-z0-9])')
META = {'title', 'description', 'default', 'examples', '$schema'}


def normalize(key):
    return key.lower().replace('_', '').replace('-', '')


def bounded(rule, key, *, element=False):
    if not isinstance(rule, dict):
        raise ValueError()
    kind = rule.get('type')
    allowed = {'string': {'minLength', 'maxLength'}, 'number': {'minimum', 'maximum'},
               'integer': {'minimum', 'maximum'}, 'boolean': set(), 'array': {'minItems', 'maxItems', 'items'}}
    if not isinstance(kind, str) or kind not in allowed or set(rule) - META - {'type', 'enum'} - allowed[kind]:
        raise ValueError()
    result = {'type': kind}
    def limits(lo, hi, minimum, maximum):
        numbers = (rule.get(lo, minimum), rule.get(hi, maximum))
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in numbers):
            raise ValueError()
        if (kind != 'number' and kind != 'integer') and any(type(n) is not int for n in numbers):
            raise ValueError()
        result[lo], result[hi] = max(minimum, numbers[0]), min(maximum, numbers[1])
        if result[lo] > result[hi]:
            raise ValueError()
    if kind == 'string':
        limits('minLength', 'maxLength', 0, 8000 if key == 'content' else 2000)
    elif kind in ('integer', 'number'):
        limits('minimum', 'maximum', -1e15, 1e15)
    elif kind == 'array':
        if element or 'enum' in rule:
            raise ValueError()
        limits('minItems', 'maxItems', 0, 50)
        result['items'] = bounded(rule.get('items'), key, element=True)
    if 'enum' in rule:
        options = rule['enum']
        if not isinstance(options, list) or not 0 < len(options) <= 64 or any(not valid(result, v) for v in options):
            raise ValueError()
        result['enum'] = options
    return result


def valid(rule, value):
    t = rule['type']
    if 'enum' in rule and value not in rule['enum']:
        return False
    if t == 'boolean':
        return type(value) is bool
    if t == 'string':
        return isinstance(value, str) and '\x00' not in value and rule['minLength'] <= len(value) <= rule['maxLength']
    if t in ('integer', 'number'):
        allowed = (int,) if t == 'integer' else (float, int)
        return type(value) in allowed and rule['minimum'] <= value <= rule['maximum'] and math.isfinite(value)
    return isinstance(value, list) and rule['minItems'] <= len(value) <= rule['maxItems'] and all(valid(rule['items'], v) for v in value)


def admit(tool, role):
    name = tool.get('name')
    annotations = tool.get('annotations', {})
    if (not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(annotations, dict)
            or UNSAFE_NAME.search(re.sub(r'([a-z])([A-Z])', r'\1_\2', name).lower().replace('_', '-'))
            or annotations.get('destructiveHint') is True or (role != 'create_note' and annotations.get('readOnlyHint') is False)):
        return None
    schema = tool.get('inputSchema')
    if (not isinstance(schema, dict) or schema.get('type') != 'object'
            or set(schema) - META - {'type', 'properties', 'required', 'additionalProperties'}
            or type(schema.get('additionalProperties', False)) is not bool):
        return None
    props, required = schema.get('properties'), schema.get('required', [])
    if not isinstance(props, dict) or not props or not isinstance(required, list):
        return None
    if any(not isinstance(key, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', key) for key in props):
        return None
    names = {normalize(k) for k in props}
    allowed, primary = (set(s.split()) for s in FIELDS[role])
    if names - allowed or not names.intersection(primary) or not all(isinstance(k, str) and k in props for k in required):
        return None
    if role in {'search_notes', 'read_note', 'create_note'} and (set(props) != primary or any(
            not isinstance(p, dict) or p.get('type') != 'string' for p in props.values())):
        return None
    try:
        fields = {key: bounded(rule, normalize(key)) for key, rule in props.items()}
    except (ValueError, OverflowError):
        return None
    if role == 'study_calculation':
        for key, rule in fields.items():
            if normalize(key) == 'operation':
                if rule.get('type') != 'string' or not rule.get('enum') or any(
                        v not in ('add','subtract','multiply','divide','sum','mean','median','min','max','sqrt','power','gcd','lcm','variance') for v in rule['enum']):
                    return None
            elif rule['type'] not in ('number','integer') and not (
                    rule['type'] == 'array' and rule['items']['type'] in ('integer','number')):
                return None
    if role in {'search_notes', 'read_note', 'create_note'}:
        for rule in fields.values():
            rule['minLength'] = max(1, rule['minLength'])
        required = list(props)
    return {'type': 'object', 'properties': fields, 'required': sorted(set(required)), 'additionalProperties': False}


def arguments(schema, args):
    return (isinstance(args, dict) and not args.keys() - schema['properties'].keys()
            and set(schema['required']).issubset(args) and all(valid(schema['properties'][k], v) for k, v in args.items()))
