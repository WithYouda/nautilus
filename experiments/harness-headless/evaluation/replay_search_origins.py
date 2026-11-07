"""Apply the host's literal-match rule to saved public HTTP traces, without a model."""
import json

from app.harness_search import observed_search_match
from n06_app import HERE


def replay(suite, trial):
    case = json.loads((HERE / suite).read_text())
    row = json.loads((HERE.parent / 'results/2026-11-08-public-search' / trial).read_text())
    known = [case['task']]
    visible = []
    matches = []
    sources = {s['number']:s for s in case['sources']}
    for index, call in enumerate(row['search_endpoint'],1):
        step = call['model_step']
        if call['action'] == '/search':
            items = (item for when,item in visible if when < step)
            match = observed_search_match(call['query'],known,items)
            matches.append({'model_step':step,'query':call['query'],'observed_match':match})
            known.append(call['query'])
        for rank, number in enumerate(call['returned'],1):
            source = sources[number]
            # Offline references identify a captured HTTP response, not a live tool handle.
            visible.append((step,{'ref':f'HTTP-{index}/{rank}','url':source['url'],
                                  'title':source['title'],'text':source['excerpt']}))
    return {'trial':trial,'search_queries':matches}


if __name__ == '__main__':
    runs = [('n03-n04-suite.json','initial.json'),('n03-n04-suite.json','eligible.json'),
            ('n03-erratum-suite.json','erratum.json')]
    print(json.dumps([replay(suite,trial) for suite,trial in runs],ensure_ascii=False,indent=2))
