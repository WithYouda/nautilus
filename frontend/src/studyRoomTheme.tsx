import { createContext, createElement, useContext, useEffect, useLayoutEffect, useState, type ReactNode } from 'react';
import { modelBrand } from './modelBrand';

export const fonts = [
  {id:'editorial-serif', name:'书卷衬线', stack:'"Source Serif 4", "Noto Serif SC", "Noto Serif CJK SC", "Songti SC", "Study Serif", serif'},
  {id:'lxgw-wenkai', name:'清雅文楷', stack:'"LXGW WenKai", "Kaiti SC", "KaiTi", "Study WenKai", serif'},
  {id:'modern-sans', name:'现代无衬', stack:'"Noto Sans SC", "Noto Sans CJK SC", "PingFang SC", system-ui, sans-serif'},
  {id:'classic-editorial', name:'典籍仿宋', stack:'STFangsong, FangSong, "Study Fangsong", serif'},
] as const;
export const tints = [
  {id:'warm-paper', name:'暖宣米灰', top:'243,236,225', bottom:'232,239,246'},
  {id:'pure-frost', name:'素白冰瓷', top:'255,255,255', bottom:'244,248,252'},
  {id:'mist-blue', name:'晴雾微蓝', top:'226,239,252', bottom:'238,244,252'},
  {id:'rose-ash', name:'微暖樱灰', top:'249,236,234', bottom:'238,240,248'},
] as const;
export const animations = [
  ['claude','Claude','经典星芒绽放'],['openai','OpenAI','折片成结'],['deepseek','DeepSeek','鲸尾轮播'],
  ['gemini','Gemini','四星聚光'],['qwen','通义千问','绳结'],['grok','Grok','交锋'],
  ['kimi','Kimi','月相'],['nautilus','学海无涯','红蓝双刃棱镜'],
] as const;
type Id<T extends readonly {id:string}[]> = T[number]['id'];
export type MotionId = typeof animations[number][0];
export interface RoomTheme {
  fontId:Id<typeof fonts>; size:number; track:number; leading:number; tint:Id<typeof tints>; transparency:number; frost:number;
  glow:'G1'|'G3'|'off'; animation:'auto'|MotionId; deleteSpeed:number;
}
const defaults: RoomTheme = {fontId:'editorial-serif',size:16,track:0,leading:1.78,tint:'warm-paper',transparency:78,frost:35,glow:'G3',animation:'auto',deleteSpeed:1.5};
function readTheme(key:string):RoomTheme {
  const values={...defaults};
  try {
    const raw=JSON.parse(localStorage.getItem(key)||'{}');
    if(fonts.some(f=>f.id===raw.fontId))values.fontId=raw.fontId;
    if(tints.some(t=>t.id===raw.tint))values.tint=raw.tint;
    if(['G1','G3','off'].includes(raw.glow))values.glow=raw.glow;
    if(animations.some(a=>a[0]===raw.animation))values.animation=raw.animation;
    for(const [name,min,max] of [['size',13,22],['track',-.4,1.6],['leading',1.4,2.25],['transparency',45,92],['frost',0,100],['deleteSpeed',.5,3]] as const){
      if(Number.isFinite(raw[name]))values[name]=Math.min(max,Math.max(min,raw[name]));
    }
  } catch { /* Unavailable storage uses this session's preferences. */ }
  return values;
}
const ThemeContext=createContext({value:defaults,update:(_patch:Partial<RoomTheme>)=>{},reset:()=>{}});
export function useStudyRoomTheme(){return useContext(ThemeContext).value;}
export function useStudyThemeControls(){return useContext(ThemeContext);}
export function StudyRoomThemeProvider({owner,children}:{owner:string;children:ReactNode}){
  const key='nautilus.study-room.theme.v1:'+owner;
  const [value,setValue]=useState(()=>readTheme(key));
  const update=(patch:Partial<RoomTheme>)=>setValue(prev=>({...prev,...patch}));
  useLayoutEffect(()=>{
    const font=fonts.find(f=>f.id===value.fontId)!, tint=tints.find(t=>t.id===value.tint)!;
    const style=document.documentElement.style;
    const vars={'--read-font':font.stack,'--read-size':value.size+'px','--read-track':value.track+'px','--read-leading':String(value.leading),
      '--glass-rgb-top':tint.top,'--glass-rgb-bot':tint.bottom,'--glass-alpha':String((100-value.transparency)/100),'--glass-blur':Math.round(2+value.frost/5)+'px','--study-delete-speed':String(value.deleteSpeed)};
    for(const [name,v] of Object.entries(vars))style.setProperty(name,v);
    return ()=>Object.keys(vars).forEach(name=>style.removeProperty(name));
  },[value]);
  useEffect(()=>{try{localStorage.setItem(key,JSON.stringify(value));}catch{/* The live controls remain usable. */}},[key,value]);
  return <ThemeContext.Provider value={{value,update,reset:()=>setValue({...defaults})}}>{children}</ThemeContext.Provider>;
}
export function motionFor(model?:string|null):MotionId {
  const id=(modelBrand(model)||model||'').replace(/-color$/,'').toLowerCase();
  return animations.find(a=>a[0]===id)?.[0]||'nautilus';
}
export function ThinkingGlyph({model,playing=true,className='',fixed}:{model?:string|null;playing?:boolean;className?:string;fixed?:MotionId}){
  const {animation}=useStudyRoomTheme();
  const motion=fixed || (animation==='auto'?motionFor(model):animation);
  useEffect(()=>{void import('./study-thinking-motion.js');},[]);
  return createElement('thinking-glyph',{key:motion+String(playing),'data-model':motion,...(playing?{playing:''}:{}),'aria-hidden':true,className:'study-thinking-glyph '+className});
}
