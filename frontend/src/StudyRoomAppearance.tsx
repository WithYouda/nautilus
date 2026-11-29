import { useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { ArrowLeft, BookOpen, Check, Globe, Moon, Paperclip, Square, Sun, Trash2 } from 'lucide-react';
import { animations, fonts, motionFor, ThinkingGlyph, tints, useStudyThemeControls, type RoomTheme } from './studyRoomTheme';
import { dissolveElement } from './deleteDissolve';
import { getTheme } from './theme-engine';
import './styles/study-room-appearance.css';

const tabs = [['composer','输入框与光效'],['thinking','动效'],['typography','字体排版']] as const;
const samples = [['composer','输入框'],['prose','对话'],['code','公式']] as const;
const glows=[['G3','流彩光晕','下半部随思考浮动的红蓝柔光'],['G1','红蓝流光刃','沿输入框边缘环绕的柔光'],['off','关闭光效','保留输入框的毛玻璃质感']] as const;
function Range({label,value,min,max,step,unit='',onChange,children}:{label:string;value:number;min:number;max:number;step:number;unit?:string;onChange:(value:number)=>void;children?:ReactNode}){
  return <label className="slider-row"><span className="slider-meta"><span>{label}</span><output className="slider-val">{value}{unit}</output></span>{children}
    <input aria-label={label} className="precision-range" type="range" min={min} max={max} step={step} value={value} style={{'--pct':(value-min)/(max-min)*100+'%'} as CSSProperties} onChange={e=>onChange(e.currentTarget.valueAsNumber)}/>
    <span className="slider-ends"><span>{min}{unit}</span><span>{max}{unit}</span></span></label>;
}
function AppearancePreview({sample,model,theme}:{sample:typeof samples[number][0];model?:string|null;theme:RoomTheme}){
  const pill=<span className="prev-think-pill"><ThinkingGlyph model={model}/><span className="prev-think-txt">正在思考</span></span>;
  if(sample==='code')return <><div className="prev-ai-text">第 2 秒的瞬时速度</div><div className="prev-code">s(t) = 5t²<br/>v(t) = s′(t) = 10t<br/>v(2) = 20 m/s</div></>;
  if(sample==='prose')return <><div className="prev-user-bubble">割线是怎样变成切线的？</div>{pill}<div className="prev-ai-text">让第二个点沿着曲线靠近第一个点，割线就逐渐贴近这一点的切线。</div></>;
  return <div className="prev-composer-stage"><div className="prev-backdrop-prose"><p>两个点之间的平均速度，随时间间隔缩短而接近瞬时速度。</p><div className="prev-backdrop-formula">v(t) = s′(t)</div></div><div className="theme-composer-preview is-thinking" data-glow={theme.glow}>
    <div className="composer-shell"><div className="composer-glow-layer" aria-hidden="true">{[1,2,3,4].map(i=><i key={i} className={'mesh-orb m'+i}/>)}</div><div className="mini-composer-text">继续提问…</div><div className="mini-composer-tools"><Paperclip size={17}/><ThinkingGlyph model={model}/><Globe size={17}/><BookOpen size={17}/><span className="mini-stop"><Square size={11} fill="currentColor"/></span></div></div>
  </div></div>;
}
export default function StudyRoomAppearance({model,onBack}:{model?:string|null;onBack:()=>void}){
  const {value,update,reset}=useStudyThemeControls();
  const [tab,setTab]=useState<typeof tabs[number][0]>('composer'),[sample,setSample]=useState<typeof samples[number][0]>('composer');
  const [night,setNight]=useState(()=>getTheme()==='night');
  const particleSample=useRef<HTMLSpanElement>(null);
  const activeModel=motionFor(model);
  const heading=(name:string)=><h3 className="typo-sec-head">{name}</h3>;
  return <div className="room-theme-screen" data-preview-night={night}><section className="typo-view">
    <header className="typo-header"><div className="typo-head-left"><button type="button" aria-label="返回上一级设置" onClick={onBack}><ArrowLeft size={20}/></button><i/><h2>主题</h2></div><div className="typo-head-actions"><button type="button" className="typo-reset-btn" onClick={reset}>恢复默认</button><button type="button" className="typo-theme-btn" aria-label="切换白天或黑夜预览" onClick={()=>setNight(!night)}>{night?<Sun size={17}/>:<Moon size={17}/>}</button></div></header>
    <div className="typo-preview-shell"><div className="typo-preview-card"><div className="typo-preview-bar"><div className="typo-preview-title"><span>实时预览</span><small>{tab==='composer'?`透明度 ${value.transparency}% · 磨砂 ${value.frost}%`:tab==='typography'?`${value.size}px · 行距 ${value.leading}`:animations.find(a=>a[0]===(value.animation==='auto'?activeModel:value.animation))?.[2]}</small></div>
    <div className="typo-sample-tabs" role="group" aria-label="预览内容">{samples.map(([id,name])=><button key={id} className={sample===id?'is-on':''} aria-pressed={sample===id} onClick={()=>setSample(id)}>{name}</button>)}</div></div>
    <div className="typo-preview-body" data-sample={sample}><AppearancePreview sample={sample} theme={value} model={model}/></div></div></div>
    <div className="theme-tabs-bar" role="group" aria-label="主题设置">{tabs.map(([id,name])=><button key={id} aria-pressed={tab===id} className={tab===id?'is-on':''} onClick={()=>{setTab(id);setSample(id==='composer'?'composer':'prose');}}>{name}</button>)}</div>
    <div className="typo-controls-scroll" key={tab}><div className="theme-panel is-on">
    {tab==='composer'&&<>{heading('输入框底色')}<div className="tint-grid">{tints.map(t=><button key={t.id} aria-pressed={value.tint===t.id} className={'tint-swatch '+(value.tint===t.id?'is-selected':'')} onClick={()=>update({tint:t.id})}><i aria-hidden="true" style={{background:`linear-gradient(rgb(${t.top}),rgb(${t.bottom}))`}}/><span>{t.name}</span></button>)}</div>
      {heading('通透度与质感')}<div className="slider-group-card"><Range label="输入框透明度" value={value.transparency} min={45} max={92} step={1} unit="%" onChange={transparency=>update({transparency})}/><Range label="毛玻璃效果强度" value={value.frost} min={0} max={100} step={5} unit="%" onChange={frost=>update({frost})}/></div>
      {heading('思考光效')}<div className="glow-opt-list">{glows.map(([id,name,desc])=><button key={id} className={'glow-opt-card '+(value.glow===id?'is-selected':'')} aria-pressed={value.glow===id} onClick={()=>update({glow:id})}><span className={'glow-chip-swatch is-'+id.toLowerCase()}/><span className="glow-opt-copy"><strong>{name}</strong><small>{desc}</small></span><span className="glow-opt-check"><Check size={15}/></span></button>)}</div></>}
    {tab==='thinking'&&<><div className="slider-group-card"><Range label="删除动效速度" value={value.deleteSpeed} min={.5} max={3} step={.25} unit="×" onChange={deleteSpeed=>update({deleteSpeed})}/><button type="button" className="delete-speed-preview" onClick={()=>{if(particleSample.current)void dissolveElement(particleSample.current,value.deleteSpeed);}}><span ref={particleSample}><Trash2 size={16}/>试播删除动效</span></button></div>
      <button className={'follow-model-card '+(value.animation==='auto'?'is-on':'')} role="switch" aria-checked={value.animation==='auto'} onClick={()=>update({animation:value.animation==='auto'?activeModel:'auto'})}><span className="follow-model-copy"><strong>跟随当前模型自动切换</strong><small>{animations.find(a=>a[0]===activeModel)?.[1]}</small></span><span className="follow-pill-switch" aria-hidden="true"/></button>
      {heading('思考动画')}<div className="anim-gallery">{animations.map(([id,name,motion])=><button key={id} aria-pressed={value.animation===id} className={'anim-card '+(value.animation===id?'is-selected':'')} onClick={()=>update({animation:id})}><span className="anim-stage"><ThinkingGlyph fixed={id}/></span><span className="anim-card-meta"><strong>{name}</strong><small>{motion}</small></span></button>)}</div></>}
    {tab==='typography'&&<>{heading('阅读字形')}<div className="font-grid">{fonts.map(font=><button key={font.id} className={'font-card '+(font.id===value.fontId?'is-selected':'')} aria-pressed={font.id===value.fontId} onClick={()=>update({fontId:font.id})}><span className="fc-sample" style={{fontFamily:font.stack}}>学海无涯 Aa</span><strong>{font.name}</strong></button>)}</div>
      {heading('字号与间距')}<div className="slider-group-card"><div className="size-presets">{[[14,'紧凑'],[16,'标准'],[18,'舒适'],[20,'大号']].map(([size,name])=><button key={name} className={value.size===size?'is-on':''} onClick={()=>update({size:Number(size)})}>{name}</button>)}</div><Range label="字体大小" value={value.size} min={13} max={22} step={.5} unit="px" onChange={size=>update({size})}/><Range label="字间距" value={value.track} min={-.4} max={1.6} step={.1} unit="px" onChange={track=>update({track})}/><Range label="行间距" value={value.leading} min={1.4} max={2.25} step={.01} onChange={leading=>update({leading})}/></div></>}
    </div></div></section></div>;
}
