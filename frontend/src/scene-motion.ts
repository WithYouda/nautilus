/** v48 choreography: camera, rail travel, complementary circular cuts and foreground band.
 * Draw only the artwork on a bounded canvas; real controls remain ordinary HTML.
 */
export type ScenePanel = 'records' | 'today' | 'resume' | 'teacher';
type Point = { x: number; y: number };
type Rect = Point & { width: number; height: number };
const clamp = (n: number) => Math.max(0, Math.min(1, n));
const mix = (a: number, b: number, t: number) => a + (b-a)*t;
const ease = (n: number) => { n=clamp(n);return n*n*n*(n*(n*6-15)+10); };
const smooth = (a:number,b:number,n:number) => ease((n-a)/(b-a));
const original = [
  { name:'records',cx:493.23,cy:317.83,r:323.7,start:-1.26,end:.98,nodeY:72,width:9,travel:-.22,scale:1.02,headingY:80,lift:0 },
  { name:'today',cx:486,cy:266,r:439,start:-.93,end:1.02,nodeY:248,width:2.8,travel:.70,scale:.92,headingY:270,lift:35 },
  { name:'resume',cx:546.72,cy:215.79,r:536.54,start:-.72,end:1.13,nodeY:450,width:4.4,travel:.32,scale:.91,headingY:478,lift:36 },
  { name:'teacher',cx:507.18,cy:332.87,r:479.98,start:.18,end:1.78,nodeY:653,width:7,travel:-.25,scale:.95,headingY:686,lift:38 },
] as const;
const imageFiles={ home:'standing.png',rest:'rest-complete.png',today:'today-invite.png',reading:'resume-reading-airy.png',teacher:'teacher-book.png' };
type Painting = keyof typeof imageFiles;
const pictures = new Map<Painting, Promise<ImageBitmap>>();
function loadPicture(name:Painting){
  const existing=pictures.get(name);
  if(existing)return existing;
  const decoded=(async()=>{
    const img=new Image();img.src='/home/'+imageFiles[name];await img.decode();
    const width=Math.min(img.naturalWidth,1000),height=Math.round(img.naturalHeight*width/img.naturalWidth);
    const buffer=document.createElement('canvas');buffer.width=width;buffer.height=height;
    const ctx=buffer.getContext('2d')!;ctx.filter='saturate(.78) contrast(.93) brightness(1.02)';ctx.drawImage(img,0,0,width,height);
    return createImageBitmap(buffer);
  })().catch(error=>{pictures.delete(name);throw error});
  pictures.set(name,decoded);return decoded;
}
if(typeof window!=='undefined'){void loadPicture('home').catch(()=>{});}
export function createSceneMotion(root:HTMLElement, canvas:HTMLCanvasElement, onArtworkReady?:()=>void) {
  const renderState={progress:0,radius:0,band:0};
  Object.assign(root,{sceneMotionState:renderState});
  const ctx=canvas.getContext('2d',{alpha:false})!;
  const modules=Array.from(root.querySelectorAll<HTMLElement>('.scene-module'));
  const headings=modules.map(m=>m.querySelector<HTMLElement>('.scene-title')!);
  const bodies=modules.map(m=>Array.from(m.children).filter(e=>!e.classList.contains('scene-title')) as HTMLElement[]);
  const hits=Array.from(root.querySelectorAll<HTMLElement>('[data-motion-node]'));
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  let serial=0,compositing=false;let animations:Animation[]=[];
  const imgs:Partial<Record<Painting,ImageBitmap>>={};
  let frame=0, progress=0, focus:ScenePanel='records', alive=true;
  let width=412,height=915,recordsExtra=0,sx=1,ky=1,dpr=1,panel:HTMLElement|null=null;
  let bases:Point[]=[],dest={x:32,y:32},readingLift=0;
  async function prepare(name:Painting){try{const bitmap=await loadPicture(name);if(alive){imgs[name]=bitmap;draw();if(name==='home'){root.dataset.artworkReady='true';onArtworkReady?.();}}}catch{if(alive&&name==='home')onArtworkReady?.();/* Keep the controls usable when an illustration cannot be decoded. */}}
  void prepare('home');
  const center={x:206,y:457.5},focal=740,aspect=742.64/334;
  function framePainting(x:number,top:number,w:number){
    const depth=334*950/w;return{x:-(x-center.x)*depth/focal,y:-(top+w*aspect/2-center.y)*depth/focal,z:950-depth};
  }
  const restOffset={x:.238,y:.012};
  const centeredRest=(top:number,w:number)=>framePainting(center.x-(.56+restOffset.x-.5)*w,top-restOffset.y*w,w);
  const teacherWidth=380,referenceWidth=teacherWidth/1.15;
  const poses={home:framePainting(270,80,334),records:centeredRest(335,300),today:centeredRest(-30,230),resume:centeredRest(-30,225),teacher:framePainting(center.x+.02*teacherWidth-(.79-.5)*referenceWidth,70+.29*teacherWidth*(1408/1117)-.245*referenceWidth*aspect,referenceWidth)};
  const point=(s:typeof original[number],a:number)=>({x:s.cx-s.r*Math.cos(a),y:s.cy*ky+s.r*Math.sin(a)});
  // Keep each node and its lead attached when a short viewport lifts the module.
  const angle=(s:typeof original[number])=>{const base=bases[original.indexOf(s)];return Math.asin(((base?.y??s.headingY*ky)+(s.nodeY-s.headingY-s.cy)*ky)/s.r);};
  function railView(p:number){
    const index=original.findIndex(s=>s.name===focus),s=original[index],pin=point(s,angle(s)),base=bases[index];
    const end=point(s,angle(s)+s.travel),target={x:dest.x-(base.x-pin.x)*.90,y:dest.y+s.lift*ky-(base.y-pin.y)*.90};
    return {scale:mix(1,s.scale,p),x:(target.x-(center.x+(end.x-center.x)*s.scale))*p+(focus==='today'?14*Math.sin(Math.PI*p):0),y:(target.y-(center.y*ky+(end.y-center.y*ky)*s.scale))*p};
  }
  const screen=(p:Point,v:ReturnType<typeof railView>)=>({x:center.x+(p.x-center.x)*v.scale+v.x,y:center.y*ky+(p.y-center.y*ky)*v.scale+v.y});
  function rectangles(p:number):Record<Painting,Rect>{
    const from=poses.home,to=poses[focus],dx=to.x-from.x,dy=to.y-from.y,dist=Math.hypot(dx,dy),bend=Math.min(28,dist*.16),v=1-p;
    const control={x:(from.x+to.x)/2-dy/(dist||1)*bend,y:(from.y+to.y)/2+dx/(dist||1)*bend};
    const camera={x:v*v*from.x+2*v*p*control.x+p*p*to.x,y:v*v*from.y+2*v*p*control.y+p*p*to.y,z:mix(from.z,to.z,p)};
    const scale=focal/(950-camera.z),w=334*950/focal*scale,x=center.x-camera.x*scale-w/2,y=center.y-camera.y*scale-w*aspect/2,tw=w*1.15;
    const home={x,y,width:w,height:w*aspect},rest={x:x+restOffset.x*w,y:y+restOffset.y*w,width:w,height:w*aspect};
    const todayW=w*460/230,readingW=w*400/225;
    const result={home,rest,teacher:{x:x+.79*w-.56*tw,y:y+.245*w*aspect-.29*tw*1408/1117,width:tw,height:tw*1408/1117},today:{x:rest.x+.56*w-.55*todayW-163*w/230,y:rest.y+190*w/230,width:todayW,height:todayW*1.5},reading:{x:rest.x+.56*w-.55*readingW+104*w/225,y:rest.y+450*w/225,width:readingW,height:readingW*1.5}};
    if(focus==='teacher'){for(const name of ['home','teacher'] as const){const r=result[name],factor=name==='home'?1+.04*smooth(0,.5,progress):.96+.04*smooth(.5,1,progress);r.x-=r.width*(factor-1)*.54;r.y-=r.height*(factor-1)*.25;r.width*=factor;r.height*=factor;}}
    for(const r of Object.values(result)) r.y*=ky;
    result.reading.y+=readingLift*p;
    return result;
  }
  function paint(name:Painting,r:Rect,alpha=1){
    const img=imgs[name];if(!img||alpha<=0)return;
    ctx.save();ctx.globalAlpha=alpha;
    if(name==='today'||name==='reading'){ctx.beginPath();ctx.rect(r.x,r.y,r.width,r.width*(name==='today'?670/460:410/400));ctx.clip();}
    ctx.drawImage(img,r.x,r.y,r.width,r.height);ctx.restore();
  }
  function draw(){
    if(!alive||!bases.length)return;
    const p=progress,teacher=focus==='teacher',tp=teacher?1-(1-p)**2:p,fp=teacher?p*p*(3-2*p):p;
    const view=railView(tp),background=railView(teacher?p*p:p),rects=rectangles(fp);
    ctx.setTransform(dpr*sx,0,0,dpr*sx,0,0);ctx.fillStyle='#fff';ctx.fillRect(0,0,412,(height+recordsExtra)/sx);
    original.forEach((s,i)=>{
      const selected=!!panel&&s.name===focus,rv=selected?view:background,c=screen({x:s.cx,y:s.cy*ky},rv);
      ctx.save();ctx.globalAlpha=selected?mix(1,.20,smooth(.25,1,p)):1-smooth(.1,teacher?.72:.58,p);
      ctx.strokeStyle='#E9E9E9';ctx.lineWidth=s.width+(teacher&&selected?2*Math.sin(Math.PI*clamp(p/.3)):0);
      ctx.beginPath();ctx.arc(c.x,c.y,s.r*rv.scale,Math.PI-s.start,Math.PI-s.end,true);ctx.stroke();ctx.restore();
    });
    const incoming:Painting=focus==='today'?'today':focus==='resume'?'reading':'teacher';
    if(focus==='records') { const blend=smooth(.12,.40,p);paint('home',rects.home,1-blend);paint('rest',rects.rest,blend); }
    else if(p===0)paint('home',rects.home);
    else if(p===1)paint(incoming,rects[incoming]);
    else {
      const rail=original.find(s=>s.name===focus)!,pivot=screen({x:rail.cx,y:rail.cy*ky},view),sweep=clamp((p-.12)/.72);
      const corners=Math.max(...[[0,0],[412,0],[0,height/sx],[412,height/sx]].map(([x,y])=>Math.hypot(x-pivot.x,y-pivot.y)))+24;
      const reach=focus==='teacher'?Math.max(1000,corners):corners;
      const radius=reach*sweep,band=82*Math.sin(Math.PI*sweep)**.6,outer=radius+band/2,inner=Math.max(0,radius-band/2);
      ctx.save();ctx.beginPath();ctx.rect(0,0,412,height/sx);ctx.moveTo(pivot.x+outer,pivot.y);ctx.arc(pivot.x,pivot.y,outer,0,Math.PI*2);ctx.clip('evenodd');paint('home',rects.home);ctx.restore();
      ctx.save();ctx.beginPath();ctx.arc(pivot.x,pivot.y,inner,0,Math.PI*2);ctx.clip();paint(incoming,rects[incoming]);ctx.restore();
      if(sweep>0&&sweep<1){
        ctx.beginPath();ctx.arc(pivot.x,pivot.y,outer,0,Math.PI*2);ctx.moveTo(pivot.x+inner,pivot.y);ctx.arc(pivot.x,pivot.y,inner,0,Math.PI*2,true);
        ctx.fillStyle='#FFFFFF';ctx.fill('evenodd');ctx.strokeStyle='#DADADA';ctx.lineWidth=.8;ctx.stroke();
      }
      renderState.radius=radius;renderState.band=band;
    }
    original.forEach((s,i)=>{
      const selected=!!panel&&s.name===focus,mp=selected?tp:p,rv=selected?view:background,pin=screen(point(s,angle(s)+(selected?s.travel*mp:0)),rv),base=bases[i],startPin=point(s,angle(s));
      const cs=selected?mix(1,.90,mp):rv.scale;
      const pos={x:pin.x+(base.x-startPin.x)*cs,y:pin.y+(base.y-startPin.y)*cs-(selected?s.lift*ky*mp:0)};
      const alpha=selected?1:1-smooth(0,.32,p),handoff=selected?smooth(teacher?.22:s.name==='today'?.24:.46,teacher?.46:s.name==='today'?.44:.72,p):0;
      const hs=selected?mix(1,(s.name==='today'?1.18:1.22)/.90,mp):1;
      if(!compositing){
        modules[i].style.transform=`translate3d(${(pos.x-base.x)*sx}px,${(pos.y-base.y)*sx}px,0) scale(${cs})`;
        modules[i].style.opacity=String(alpha);headings[i].style.transform=`translateX(${selected&&s.name==='today'?(176-174*1.18)/2/.90*mp*sx:0}px) scale(${hs})`;
        for(const el of bodies[i])el.style.opacity=selected?String(1-handoff):'1';
      }
      headings[i].querySelector('text')?.setAttribute('transform',`translate(${14+(selected&&s.name==='today'?12*mp:0)} 40) skewX(-10)`);
      ctx.save();ctx.globalAlpha=selected?1-smooth(0,.12,p):alpha;
      ctx.strokeStyle='#D73520';ctx.lineWidth=1.2;ctx.beginPath();ctx.moveTo(pin.x,pin.y);
      const leads=[[[230,108],[220,108]],[[28,266],[28,302],[35,302]],[[28,470],[28,510],[35,510]],[[174,669],[174,715],[160,715]]][i];
      for(const [x,y]of leads)ctx.lineTo(pos.x+(x-42)*cs,pos.y+(y-s.headingY)*ky*cs);ctx.stroke();
      ctx.beginPath();ctx.arc(pin.x,pin.y,10,0,Math.PI*2);ctx.fillStyle='#FFF';ctx.fill();ctx.lineWidth=.8;ctx.stroke();ctx.beginPath();ctx.arc(pin.x,pin.y,4.7,0,Math.PI*2);ctx.fillStyle='#D73520';ctx.fill();ctx.restore();
      if(hits[i]&&p===0){hits[i].style.left=`${pin.x*sx-22}px`;hits[i].style.top=`${pin.y*sx-22}px`;}
      if(selected&&panel&&!compositing){
        panel.style.transform=`translate3d(${(pos.x-dest.x)*sx}px,${(pos.y-dest.y)*sx}px,0) scale(${cs/.90})`;
        panel.style.setProperty('--body-alpha',String(smooth(teacher?.54:.72,teacher?.90:1,p)));
      }
    });
    renderState.progress=p;if(p===0||p===1)root.dataset.motionProgress=p.toFixed(5);
  }
  function measure(){
    if(!root.clientWidth||!root.clientHeight)return;
    width=root.clientWidth;height=root.clientHeight;sx=width/412;ky=height/sx/915;dpr=Math.min(devicePixelRatio||1,2);
    root.style.setProperty('--scene-unit',`${sx}px`);
    recordsExtra=focus==='records'&&panel?(panel.querySelector<HTMLElement>('.stats-calendar-expand')?.offsetHeight??0):0;
    canvas.style.height=`${height+recordsExtra}px`;
    root.style.overflowY=recordsExtra>1?'auto':'hidden';
    if(!panel?.querySelector('.statistics-calendar[data-open=true]'))root.scrollTop=0;
    const pixelsWide=Math.round(width*dpr),pixelsHigh=Math.round((height+recordsExtra)*dpr);
    if(canvas.width!==pixelsWide||canvas.height!==pixelsHigh){canvas.width=pixelsWide;canvas.height=pixelsHigh;}
    bases=modules.map((el,i)=>{
      // Raise the stack while opening each successive gap by eight design pixels.
      const desired=(original[i].headingY-36+i*8)/915*height;
      const top=i===3?Math.min(desired,height-84-el.offsetHeight):desired;
      el.style.top=`${top}px`;return{x:el.offsetLeft/sx,y:top/sx};
    });
    if(panel){
      dest={x:panel.offsetLeft/sx,y:panel.offsetTop/sx};
      if(focus==='records')poses.records=centeredRest(Math.max(335,(panel.offsetTop+panel.scrollHeight)/sx/ky-25),300);
      const reading=panel.querySelector<HTMLElement>('.resume-preview');
      let bottom=reading?.offsetHeight??0;let parent:HTMLElement|null=reading;while(parent&&parent!==root){bottom+=parent.offsetTop;parent=parent.offsetParent as HTMLElement|null;}
      readingLift=reading?Math.max(0,bottom/sx-(420*ky+20)):0;
    }else readingLift=0;
    draw();
  }
  const observer=new ResizeObserver(measure);observer.observe(root);measure();
  function uiFrames(p:number) {
    const teacher=focus==='teacher',tp=teacher?1-(1-p)**2:p,view=railView(tp),bg=railView(teacher?p*p:p);
    const values=new Map<HTMLElement,Keyframe>();
    original.forEach((s,i)=>{
      const selected=!!panel&&s.name===focus,mp=selected?tp:p,rv=selected?view:bg,pin=screen(point(s,angle(s)+(selected?s.travel*mp:0)),rv),base=bases[i],startPin=point(s,angle(s)),cs=selected?mix(1,.90,mp):rv.scale;
      const pos={x:pin.x+(base.x-startPin.x)*cs,y:pin.y+(base.y-startPin.y)*cs-(selected?s.lift*ky*mp:0)};
      const handoff=selected?smooth(teacher?.22:s.name==='today'?.24:.46,teacher?.46:s.name==='today'?.44:.72,p):0;
      values.set(modules[i],{transform:`translate3d(${(pos.x-base.x)*sx}px,${(pos.y-base.y)*sx}px,0) scale(${cs})`,opacity:selected?1:1-smooth(0,.32,p)});
      values.set(headings[i],{transform:`translateX(${selected&&s.name==='today'?(176-174*1.18)/2/.90*mp*sx:0}px) scale(${selected?mix(1,(s.name==='today'?1.18:1.22)/.90,mp):1})`});
      if(selected)for(const el of bodies[i])values.set(el,{opacity:1-handoff});
      if(selected&&panel){
        values.set(panel,{transform:`translate3d(${(pos.x-dest.x)*sx}px,${(pos.y-dest.y)*sx}px,0) scale(${cs/.90})`});
        const alpha=smooth(teacher?.54:.72,teacher?.90:1,p);
        for(const el of Array.from(panel.children) as HTMLElement[])if(el.tagName!=='HEADER')values.set(el,{opacity:alpha});
        const close=panel.querySelector<HTMLElement>('.scene-close');if(close)values.set(close,{opacity:alpha});
      }
    });return values;
  }
  function animate(target:number,done?:()=>void){
    cancelAnimationFrame(frame);for(const animation of animations)animation.cancel();animations=[];
    const from=progress,duration=(focus==='teacher'?800:focus==='resume'?680:target===0?650:820)*Math.max(.25,Math.abs(target-from));
    if(reduced.matches){compositing=false;progress=target;draw();root.dataset.motion='false';done?.();return;}
    const tracks=new Map<HTMLElement,Keyframe[]>();
    for(let step=0;step<=40;step++)for(const [el,value]of uiFrames(mix(from,target,ease(step/40)))){if(!tracks.has(el))tracks.set(el,[]);tracks.get(el)!.push({...value,offset:step/40});}
    const begun=performance.now();
    for(const [el,keyframes]of tracks){const a=el.animate(keyframes,{duration,fill:'both',easing:'linear'});a.startTime=begun;animations.push(a);}
    compositing=true;root.dataset.motion='true';
    function tick(now:number){const t=clamp((now-begun)/duration);progress=mix(from,target,ease(t));draw();if(t<1)frame=requestAnimationFrame(tick);else{frame=0;compositing=false;draw();for(const a of animations)a.cancel();animations=[];root.dataset.motion='false';done?.();}}
    frame=requestAnimationFrame(tick);
  }
  return {
    async open(name:ScenePanel,element:HTMLElement){const token=++serial;focus=name;panel=element;observer.observe(element);measure();await prepare(name==='records'?'rest':name==='resume'?'reading':name);if(!alive||token!==serial)return;animate(1,()=>element.focus({preventScroll:true}));},
    close(done:()=>void){serial++;animate(0,()=>{if(panel)observer.unobserve(panel);panel=null;measure();done();});},
    reset(){serial++;cancelAnimationFrame(frame);for(const a of animations)a.cancel();animations=[];compositing=false;if(panel)observer.unobserve(panel);panel=null;progress=0;root.dataset.motion='false';},
    refresh:measure,
    destroy(){alive=false;cancelAnimationFrame(frame);for(const a of animations)a.cancel();observer.disconnect();},
  };
}
