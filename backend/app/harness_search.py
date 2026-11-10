"""Bind dependent public queries to sources actually returned in prior model steps."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import TYPE_CHECKING

from .search_adapters import SearchError

if TYPE_CHECKING:
    from .function_tools import ToolSession
    from .harness_window import ResultWindow


WEB_TOOLS = {'search_web', 'scrape_web'}
QUERY_TERMS = re.compile(r'"([^"]+)"|“([^”]+)”|([\w]+(?:[./-][\w]+)*)')
REQUEST_REF = re.compile(r'(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}:[1-9]\d*', re.I)


def search_schema(schema, *, version='3'):
    if schema['name'] != 'search_web':
        return schema
    params = schema['parameters']
    properties = {**params['properties'],
        'source_ref':{'type':'string','description':'The exact ref from a prior result used to derive this query.'},
        'source_term':{'type':'string','description':'The literal term from that source used in the new query.'}}
    if version == '4':
        properties.update({
            'source_ref':{'type':'string','description':
                '依赖先前工具结果形成查询时必填：复制实际结果条目的 ref（包括 /条目序号），不能用 lookup.request_ref。独立查询省略。'},
            'source_term':{'type':'string','description':
                '与 source_ref 同时填写：从该条目的 title/text/content/highlights 复制用于本次 query 的原词，query 中也须包含它。独立查询省略。'}})
        return {**schema, 'parameters':{**params,'properties':properties},
                'description':schema['description'] +
                ' 若查询依赖先前搜索或网页读取中才得知的编号、名称或词组，必须先单独完成前置查询、读到结果，'
                '再在后续步骤调用 search_web，并同时填写 source_ref 和 source_term；不能只把新词写进 query。'
                ' 例如，先前结果条目为 {"ref":"R:1/1","text":"The identifier is K-42."} 时，'
                '后续参数为 {"query":"K-42 official notice","source_ref":"R:1/1","source_term":"K-42"}。'
                ' 示例编号不能直接使用，须复制实际结果中的 ref 和原词。'
                ' 不依赖先前结果的查询省略这两个字段，可以并行调用；同一步调用不能互相作为依据。'
                ' ref 仅放在 source_ref，不得放进 query 或其他外发参数；只描述实际完成的查证顺序。'}
    return {**schema, 'parameters':{**params,'properties':properties},
            'description':schema['description'] + ' For dependent research, dispatch the prerequisite lookup alone. '
            'Wait for its result, then send the new query with source_ref and source_term. '
            'Calls in the same model step are independent. Describe only the sequence actually verified.'}


def public_parameters(args):
    return {key:value for key,value in args.items() if key not in ('source_ref','source_term')}


def text_fields(item):
    return [value.casefold() for value in (item.get('title'),item.get('text'),item.get('content'),
            *(item.get('highlights') or [])) if isinstance(value,str)]

def observed_search_match(query, prior_texts, items):
    # A literal overlap is evidence of order, not of the model's intent.
    # Limit automatic matches to quoted phrases or distinctive identifiers.
    terms = set()
    for first, second, word in QUERY_TERMS.findall(query.casefold()):
        term = (first or second or word).strip()
        if term and (first or second or len(term) >= 4 and any(c.isdigit() for c in term)):
            terms.add(term)
    if not terms:
        return None
    known = [text.casefold() for text in prior_texts]
    terms = {term for term in terms if not any(term in text for text in known)}
    if not terms:
        return None
    matches = {term:{} for term in terms}
    for item in items:
        for term in terms:
            if any(re.search(r'(?<![\w])'+re.escape(term)+r'(?![\w])', field) for field in text_fields(item)):
                matches[term][item['url']] = item['ref']
    for term in sorted(terms,key=lambda s:(-len(s),s)):
        if len(matches[term]) == 1:
            return {'term':term,'ref':next(iter(matches[term].values()))}
    return None


@dataclass
class SearchLookup:
    model_step: int
    ref: str
    batch_size: int
    readable_urls: set
    window: ResultWindow
    session: ToolSession
    source_ref: str | None
    source_term: str | None

    def metadata(self):
        return {'model_step':self.model_step, 'request_ref':self.ref, 'calls_in_step':self.batch_size}

    def verify(self, query, entry, previous_queries):
        if self.source_ref is None and self.source_term is None:
            known = [m['content'] for m in self.session.messages if isinstance(m.get('content'),str)]
            known.extend(previous_queries)
            match = observed_search_match(query, known, self.window.search_items(self.session))
            if match:
                entry['observed_match'] = match
            return
        term = (self.source_term or '').strip().casefold()
        if not self.source_ref or not term or term not in query.casefold():
            raise SearchError('请同时给出先前结果的来源编号和新查询中使用的原词。', 'invalid_source_dependency')
        item = self.window.search_source(self.session,self.source_ref)
        if item is None:
            raise SearchError('该来源不在本轮已返回的先前步骤中。请先完成并读取上一项检索。','invalid_source_dependency')
        if not any(term in value for value in text_fields(item)):
            raise SearchError('该来源中没有这段原词。请根据已经返回的资料修正查询。','invalid_source_dependency')
        entry['based_on'] = self.source_ref
        entry['source_term'] = self.source_term.strip()

    def check_public_parameters(self, params):
        encoded = json.dumps(params, ensure_ascii=False)
        if REQUEST_REF.search(encoded) or any(ref in encoded for ref in self.window.search_slots):
            raise SearchError('内部来源编号只能放在 source_ref；请在检索词中使用资料原词。','invalid_source_dependency')

    def result(self, body, entry):
        payload = json.loads(body)
        payload['lookup'] = self.metadata()
        if 'based_on' in entry:
            payload['lookup']['based_on'] = entry['based_on']
            payload['lookup']['source_term'] = entry['source_term']
        if 'observed_match' in entry:
            payload['lookup']['observed_match'] = entry['observed_match']
        for index,item in enumerate(payload.get('items',payload.get('pages',[])),1):
            item['ref'] = f'{self.ref}/{index}'
        return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
