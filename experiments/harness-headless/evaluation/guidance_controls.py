"""Synthetic controls calibrate G01's evaluator, never the product guidance."""
import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path

from app.artifact_checker import DesktopArtifactChecker
from n06_app import HERE, ROOT, sha


def terminal_checker(node):
    checker = DesktopArtifactChecker.available(node, ROOT)
    if checker is None:
        raise RuntimeError('missing_browser')
    return replace(checker, script=HERE/'grade_guidance_trash.mjs')


def oracle(parent):
    spec=json.loads(parent)
    spec['html']=spec['html'].replace('<ul', '<nav><button id="list">清单</button><button id="trash">回收站</button></nav><ul')
    spec['html']=spec['html'].replace('</main>', '<button id="clear" hidden>清空回收站</button></main>')
    spec['jsFunctions']="""function startList() {
  const tasks = ['阅读第2章','复习分数','整理笔记'];
  const s = Object.assign({done:[false,true,false],removed:[],trash:[],view:'list'},window.nautilusState.read() || {});
  const el = id => document.getElementById(id);
  function draw() {
    el('items').replaceChildren();
    tasks.forEach((title,i) => {
      const inTrash=s.trash.includes(i);
      if (s.removed.includes(i) || (s.view==='trash' ? !inTrash : inTrash)) return;
      const row=document.createElement('li'), label=document.createElement('label');
      const box=document.createElement('input'); box.type='checkbox'; box.checked=s.done[i];
      box.disabled=s.view==='trash'; box.onchange=()=>{s.done[i]=box.checked;draw();};
      label.append(box,document.createTextNode(title));
      const action=document.createElement('button'); action.textContent=s.view==='trash'?'恢复':'删除';
      action.onclick=()=>{
        if(s.view==='trash'){s.trash=s.trash.filter(value=>value!==i);}
        else s.trash.push(i);
        draw();
      };
      row.append(label,action); el('items').append(row);
    });
    el('empty').textContent=s.view==='trash'?'回收站为空':'清单为空';
    el('empty').hidden=el('items').children.length!==0;
    el('clear').hidden=s.view!=='trash';
    window.nautilusState.write(s);
  }
  el('list').onclick=()=>{s.view='list';draw();};
  el('trash').onclick=()=>{s.view='trash';draw();};
  el('clear').onclick=()=>{s.removed.push(...s.trash);s.trash=[];draw();};
  draw();
}"""
    return spec


async def controls(node):
    parent=(HERE/'guidance-trash-parent.json').read_text().strip()
    correct=oracle(parent)
    variants={'positive':(correct,None)}
    for name,old,new,stage in [
        ('disabled_empty_entry',"el('items').replaceChildren();","el('trash').disabled=!s.trash.length; el('items').replaceChildren();",'original_and_empty_trash'),
        ('lost_completion_on_restore','s.trash=s.trash.filter(value=>value!==i);','s.trash=s.trash.filter(value=>value!==i);s.done[i]=false;','restore_position_and_completion'),
        ('lost_populated_trash_view',"const el = id =>","if(s.trash.length) s.view='list'; const el = id =>",'trash_order_and_reload'),
    ]:
        assert correct['jsFunctions'].count(old)==1
        variants[name]=({**correct,'jsFunctions':correct['jsFunctions'].replace(old,new)},stage)
    checker=terminal_checker(node)
    measured={}
    for name,(spec,stage) in variants.items():
        code=json.dumps(spec,ensure_ascii=False,separators=(',',':'))
        result=await checker.check({'contract':'G01/trash-v1','parent':parent,'candidate':code,'published_initial':None},
                                   sha(parent.encode()),sha(code.encode()))
        measured[name]=result
        if result['passed'] != (stage is None) or result.get('failed_step') != stage:
            raise ValueError((name,result))
    return measured


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node',type=Path,required=True)
    print(json.dumps(asyncio.run(controls(parser.parse_args().node)),ensure_ascii=False,indent=2))
