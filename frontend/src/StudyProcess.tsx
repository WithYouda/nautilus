import { useId, useState, type ReactNode } from 'react';
import { BookOpen, ChartNoAxesCombined, ChevronDown, ChevronRight, Clock3, CodeXml, Cpu, Image, MessageCircleQuestion, Search, Wrench } from 'lucide-react';
import type { ProcessPart } from './AssistantResponse';
import { ThinkingGlyph } from './studyRoomTheme';
import { modelBrand } from './modelBrand';
import ComposerDrawer from './ComposerDrawer';
import LearningMarkdown from './LearningMarkdown';
import type { SearchTrace } from './SearchResults';
import StudySearchSources, { StudySourceList } from './StudySearchSources';

const statusLabel: Record<ProcessPart['status'], string> = { running:'进行中', succeeded:'已完成', failed:'失败', canceled:'已取消', interrupted:'已中断' };
export function studyClock(ms: number) { return (Math.max(0,ms)/1000).toFixed(1)+' 秒'; }

export function StudyProcessHead({ model, phase, time, children }: {
  model?: string | null; phase: 'thinking' | 'tool' | 'waiting' | 'done'; time?: number; children: ReactNode;
}) {
  const [open, setOpen] = useState(true);
  const id = useId();
  const text = {thinking:'正在思考', tool:'调用工具', waiting:'等待回复', done:time === undefined ? '过程记录' : '思考了'}[phase];
  return <section className={'study-process'+(open?'':' is-closed')} aria-label="回答过程">
    <button type="button" className="study-process-head" data-phase={phase} aria-controls={id} aria-expanded={open} onClick={() => setOpen(!open)}>
      <ThinkingGlyph model={model} playing={phase!=='done'}/><span>{text}</span>
      <time aria-label={time===undefined ? '思考时间未记录' : '累计思考 '+studyClock(time)}>{time===undefined?'—':studyClock(time)}</time>
      <ChevronDown size={13}/></button>
    <div id={id} className="study-process-wrap" inert={!open}><div><div className="study-steps">{children}</div></div></div>
  </section>;
}

export function StudyThought({ part, model, active, elapsed }: { part: ProcessPart; model?: string | null; active:boolean; elapsed?:number }) {
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? active;
  const brand = modelBrand(model);
  return <div className="study-step">
    <button type="button" className="study-step-action" aria-expanded={open} onClick={() => setChosen(!open)}>
      <span className="study-step-axis">{brand ? <img src={'/model-icons/'+brand+'.svg'} alt=""/> : <Cpu size={15}/>}</span>
      <span>{active?'正在思考':elapsed===undefined?'思考摘要':'思考了 '+studyClock(elapsed)}</span><ChevronDown className="study-step-arrow" size={13}/>
    </button>
    {open && part.text && <div className="study-thought ai-markdown"><LearningMarkdown>{part.text}</LearningMarkdown></div>}
  </div>;
}

const icons = {get_time_info:Clock3, generate_image:Image, ask_user:MessageCircleQuestion, eval_javascript:CodeXml, chart_display:ChartNoAxesCombined};
export function StudyTool({ part, active, detail }: {part:ProcessPart; active:boolean; detail?:ReactNode}) {
  const [open, setOpen] = useState(false);
  const name = part.name || '';
  const isSearch = ['native_search','search_web','scrape_web'].includes(name);
  const result = isSearch ? part.result as SearchTrace | undefined : undefined;
  const hits = result?.items || [];
  const query = part.query || result?.query;
  const title = isSearch ? (name==='scrape_web'?'读取网页':'搜索网页') + (query?'：'+query:'') :
    part.label || ({generate_image:'生成图片', search_knowledge_base:'检索本地知识库', read_knowledge_note:'读取知识库笔记'}[name]) || '调用工具';
  const status = part.status==='running' && !active ? 'interrupted' : part.status;
  const Icon = isSearch ? Search : icons[name as keyof typeof icons] || (detail ? BookOpen : Wrench);
  const answer = [...(part.answer?.selections ?? []), part.answer?.text].filter(Boolean).join('\n');
  return <div className="study-step">
    <button type="button" className="study-step-action" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(true)}>
      <span className="study-step-axis"><Icon size={15}/></span><span>{title}</span>
      {isSearch && result && status==='succeeded' ? <small>{hits.length} 条结果</small> : status!=='succeeded' && <small>{active&&name==='ask_user'?'等你回答':statusLabel[status]}</small>}
      <ChevronRight className="study-step-arrow" size={13}/>
    </button>
    {hits.length>0 && <StudySearchSources hits={hits}/>}
    {status==='failed' && part.message && <p className="study-step-error">{part.message}</p>}
    {answer && <div className="study-question-receipt">{part.question && <p>{part.question}</p>}<p>你的回答：{answer}</p></div>}
    <ComposerDrawer open={open} title={isSearch?'搜索结果':'工具详情'} onClose={() => setOpen(false)} className="study-tool-sheet">
      <h3>{isSearch?'搜索结果':title}</h3>{isSearch && <div className="study-result-query">{query || part.url || '网页'} {result && <small>{hits.length} 个网页</small>}</div>}
      {detail || <>
        {isSearch && <StudySourceList hits={hits}/>}
        {result?.answer && <p>{result.answer}</p>}{!part.message && result?.message && <p>{result.message}</p>}
        {part.message && <p>{part.message}</p>}{!isSearch && !part.message && <p>{statusLabel[status]}</p>}
        {isSearch && !hits.length && !result?.answer && !part.message && <p>{status==='succeeded'?(result?'没有找到网页':'已完成检索'):statusLabel[status]}</p>}
        {answer && <p className="study-question-receipt">{answer}</p>}
      </>}
    </ComposerDrawer>
  </div>;
}
