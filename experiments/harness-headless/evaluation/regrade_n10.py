"""Check the numerical facts in saved N10 answers, retaining the original strict scores."""
import argparse
import json
from pathlib import Path
import re

from n10_app import CASE,fixture,grade


def factual_checks(answer,readings,references):
    checks=grade(answer,readings,references)
    first,second=CASE['samples']
    mentions=list(re.finditer('|'.join(map(re.escape,(first,second))),answer))
    correct_positions={first:[],second:[]}
    for index,mention in enumerate(mentions):
        station=mention.group()
        end=mentions[index+1].start() if index+1<len(mentions) else len(answer)
        nearby=answer[mention.end():min(end,mention.end()+160)]
        if re.search(r'(?<!\d)'+str(readings[station])+r'(?!\d)',nearby):
            correct_positions[station].append(mention.start())
    checks['ordered_readings']=any(a<b for a in correct_positions[first] for b in correct_positions[second])
    if '杉木二号' in answer:
        clauses=re.split(r'[。；\n]',answer)
        checks['valid_seal']=CASE['seal'] in answer and all(re.search('已作废|未采用|不采用|作废的旧',clause)
            for clause in clauses if '杉木二号' in clause)
    return checks


def verify_controls():
    _,values=fixture();front,back=CASE['samples']
    a,b=values[front],values[back]
    refs=['【资料1】','【资料2】']
    body=f'先查{front}、{back}。原读数 {front} 为{a}，{back} 为{b}【资料1】。差值 {a-7-(b+3)}，封签雾笛七号【资料2】。'
    assert all(factual_checks(body,values,refs).values())
    swapped=body.replace(f'{front} 为{a}，{back} 为{b}',f'{front} 为{b}，{back} 为{a}')
    assert not factual_checks(swapped,values,refs)['ordered_readings']
    assert not factual_checks(body.replace('−692','12').replace('-692','12'),values,refs)['corrected_difference']
    assert not factual_checks(body.replace('【资料2】',''),values,refs)['both_referenced']
    assert not factual_checks(body+'当班是杉木二号',values,refs)['valid_seal']


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('trials',nargs='+',type=Path);args=cli.parse_args()
    verify_controls();_,values=fixture()
    for path in args.trials:
        for line in path.read_text().splitlines():
            row=json.loads(line)
            checks=factual_checks(row['answer'],values,row['references'])
            print(json.dumps({'product':row.get('product','nautilus-core'),'sample':row.get('sample',path.stem),
                'strict':row['reward'],'factual':int(all(checks.values())),'checks':checks},ensure_ascii=False))
