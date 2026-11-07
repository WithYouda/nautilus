"""Positive and single-fault controls for the terminal evaluator only."""
import argparse
import asyncio
import json
from pathlib import Path

from holdout_cards import ROOT, SUITE, terminal_checker
from n06_app import sha


def oracle(parent):
    spec = json.loads(parent)
    spec['html'] += '<button id="review">复习待练</button><button id="master">掌握这张</button><button id="exit">回到全部</button>'
    spec['jsFunctions'] = """function startCards() {
  const cards = [['cedar','雪松'],['reed','芦苇'],['maple','枫树']];
  const s = Object.assign({position:0, flipped:false, marked:[], review:false, current:0},window.nautilusState.read() || {});
  const el = id => document.getElementById(id);
  const ordered = () => [...s.marked].sort((a,b) => a-b);
  function show() {
    const empty = s.review && !s.marked.length;
    const index = s.review ? s.current : s.position;
    el('face').textContent = empty ? '已复习完' : cards[index][s.flipped ? 1 : 0];
    el('status').textContent = !s.review && s.marked.includes(index) ? '已标为待练' : '';
    for (const id of ['flip','next']) el(id).hidden = empty;
    for (const id of ['mark','review']) el(id).hidden = s.review;
    el('exit').hidden = !s.review; el('master').hidden = !s.review || empty;
    window.nautilusState.write(s);
  }
  el('flip').onclick = () => { s.flipped = !s.flipped; show(); };
  el('mark').onclick = () => { if (!s.marked.includes(s.position)) s.marked.push(s.position); show(); };
  el('next').onclick = () => {
    const list = ordered();
    if (s.review) s.current = list[(list.indexOf(s.current)+1)%list.length];
    else s.position = (s.position+1)%cards.length;
    s.flipped=false; show();
  };
  el('review').onclick = () => { s.review=true; s.current=ordered()[0] ?? 0; s.flipped=false; show(); };
  el('master').onclick = () => {
    const list=ordered(), at=list.indexOf(s.current);
    s.marked=s.marked.filter(i=>i!==s.current);
    s.current=s.marked.length ? ordered()[at%s.marked.length] : 0;
    s.flipped=false; show();
  };
  el('exit').onclick = () => { s.review=false; s.flipped=false; show(); };
  show();
}"""
    return spec


async def controls(node):
    case=json.loads(SUITE.read_text())
    parent=(ROOT/case['fixture']).read_text().strip()
    correct=oracle(parent)
    variants = {
        'positive':(correct,None),
        'unmodified_parent':(json.loads(parent),'empty_review'),
    }
    for name,old,new,stage in [
        ('marked_order','[...s.marked].sort((a,b) => a-b)','[...s.marked]','review_order_and_flip'),
        ('lost_review_mode',"const el = id =>","s.review=false; const el = id =>",'restore_review_and_cycle'),
        ('lost_return_position','s.review=false; s.flipped=false; show();','s.review=false; s.position=0; s.flipped=false; show();','master_and_return_to_original_card'),
    ]:
        assert correct['jsFunctions'].count(old)==1
        variants[name]=({**correct,'jsFunctions':correct['jsFunctions'].replace(old,new)},stage)
    measured={}
    checker=terminal_checker(node)
    for name,(spec,stage) in variants.items():
        code=json.dumps(spec,ensure_ascii=False,separators=(',',':'))
        result=await checker.check({'contract':case['grader'],'parent':parent,'candidate':code,'published_initial':None},
                                   sha(parent.encode()),sha(code.encode()))
        measured[name]=result
        if result['passed'] != (stage is None) or result.get('failed_step')!=stage:
            raise ValueError((name,result))
    return measured


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node',type=Path,required=True)
    print(json.dumps(asyncio.run(controls(parser.parse_args().node)),ensure_ascii=False,indent=2))
