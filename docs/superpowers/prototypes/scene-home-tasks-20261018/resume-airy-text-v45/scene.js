(() => {
  const $=s=>document.querySelector(s),phone=$('#phone'),fit=$('#fit'),home=$('#homeContent');
  const panels={record:$('#recordDetail'),tasks:$('#todayDetail'),resume:$('#resumeView'),mentor:$('#mentorDetail')};
  const reduced=matchMedia('(prefers-reduced-motion: reduce)'),center={x:206,y:457.5},focal=740;
  const clamp=n=>Math.max(0,Math.min(1,n)),mix=(a,b,t)=>a+(b-a)*t;
  const ease=n=>{n=clamp(n);return n*n*n*(n*(n*6-15)+10)},smooth=(a,b,n)=>ease((n-a)/(b-a));
  const design={"stage": [412, 915], "tracks": [{"id": "record", "cx": 493.23, "cy": 317.83, "r": 323.7, "start": -1.26, "end": 0.98, "nodeY": 72, "width": 9, "nodeX": 282.63726247090096}, {"id": "tasks", "cx": 486, "cy": 266, "r": 439, "start": -0.93, "end": 1.02, "nodeY": 248, "width": 2.8, "nodeX": 47.369175729748804}, {"id": "resume", "cx": 546.72, "cy": 215.79, "r": 536.54, "start": -0.72, "end": 1.13, "nodeY": 450, "width": 4.4, "nodeX": 63.99767039425251}, {"id": "mentor", "cx": 507.18, "cy": 332.87, "r": 479.98, "start": 0.18, "end": 1.78, "nodeY": 653, "width": 7, "nodeX": 149.55228365239924}], "button": {"x": 42, "width": 138, "height": 32}, "titleOriginX": 56, "bodyX": 51, "figure": {"x": 103, "y": 80, "width": 334, "height": 742.64, "saturation": 0.9, "contrast": 0.93, "brightness": 1.02, "opacity": 1}, "modules": {"record": {"headingY": 80, "buttonOffset": 106, "buttonY": 186}, "tasks": {"headingY": 270, "buttonOffset": 124, "buttonY": 394}, "resume": {"headingY": 478, "buttonOffset": 124, "buttonY": 602}, "mentor": {"headingY": 686, "buttonOffset": 96, "buttonY": 782}}, "moduleGap": 52};
  const character={x:0,y:0,z:950},aspect=design.figure.height/design.figure.width;
  const worldWidth=334*950/focal,worldHeight=worldWidth*aspect;
  function framePainting(x,top,width,yaw=0,pitch=0){
    const depth=334*950/width,screenY=top+width*aspect/2,px=(x-center.x)*depth/focal,py=(screenY-center.y)*depth/focal;
    const cy=Math.cos(yaw),sy=Math.sin(yaw),cp=Math.cos(pitch),sp=Math.sin(pitch),y=cp*py+sp*depth,z=cp*depth-sp*py;
    return{x:character.x-cy*px-sy*z,y:character.y-y,z:character.z+sy*px-cy*z,yaw,pitch};
  }
  // Register the completed resting image to the original head/neck position.
  // The body axis, rather than the transparent image box, lands at screen center.
  const restOffset={x:.238,y:.012},restAxis=.56,teacherAspect=1408/1117,teacherRatio=1.15;
  const paintings={home:$('#characterPainting'),rest:$('#restPainting'),teacher:$('#teacherPainting'),today:$('#todayPainting'),reading:$('#readingPainting')};
  function centeredRest(top,width){return framePainting(center.x-(restAxis+restOffset.x-.5)*width,top-restOffset.y*width,width)}
  function centeredTeacher(top,width){
    const refWidth=width/teacherRatio,headX=center.x+(.56-.54)*width,headY=top+.29*width*teacherAspect;
    return framePainting(headX-(.79-.5)*refWidth,headY-.245*refWidth*aspect,refWidth);
  }
  const poses={home:framePainting(270,80,334),record:centeredRest(335,300),tasks:centeredRest(-30,230),resume:centeredRest(-30,225),mentor:centeredTeacher(70,380)};
  function project(point,view){
    const dx=point.x-view.x,dy=point.y-view.y,dz=point.z-view.z,cy=Math.cos(view.yaw),sy=Math.sin(view.yaw),cp=Math.cos(view.pitch),sp=Math.sin(view.pitch);
    const x=cy*dx-sy*dz,z=sy*dx+cy*dz,y=cp*dy-sp*z,depth=sp*dy+cp*z;
    return{x:center.x+focal*x/depth,y:center.y+focal*y/depth,scale:focal/depth};
  }
  const motion={record:{travel:-.22,scale:1.02},tasks:{travel:.70,scale:.92},resume:{travel:.32,scale:.91},mentor:{travel:-.25,scale:.95}};
  const circlePoint=(s,a)=>({x:s.cx-s.r*Math.cos(a),y:s.cy+s.r*Math.sin(a)}),endTextScale=.90;
  const modules=design.tracks.map(track=>{
    const name=track.id,s={...track,...motion[name]},el=$(`[data-open="${name}"]`),panel=panels[name];phone.append(panel);panel.dataset.mode=name;
    const angle=Math.asin((s.nodeY-s.cy)/s.r),pin=circlePoint(s,angle),cs=getComputedStyle(panel),base={x:42,y:design.modules[name].headingY};
    const heading=el.querySelector('.heading'),headingBase=heading.getAttribute('transform');
    const ui=$(`[data-node="${name}"]`),lead=ui.querySelector('path'),coords=lead.getAttribute('d').match(/-?\d+(?:\.\d+)?(?:e[-+]?\d+)?/gi).map(Number);
    const leadPoints=Array.from({length:coords.length/2},(_,i)=>({x:coords[i*2],y:coords[i*2+1]}));
    const halo=ui.querySelector('.orbit-halo'),dot=ui.querySelector('.orbit-pin'),hit=ui.querySelector('.node-hit');hit.addEventListener('click',()=>setMode(name,el));
    return{name,s,el,panel,heading,headingBase,angle,pin,base,offset:{x:base.x-pin.x,y:base.y-pin.y},dest:{x:parseFloat(cs.left),y:parseFloat(cs.top)},track:$(`[data-track="${name}"]`),band:$(`#track-${name}`),ui,lead,leadPoints,halo,dot,hit};
  });
  let focusMode='record',mode='home',progress=0,frame=0,speed=1,activePanel=null,lastTrigger=null,pending=null,toastTimer;
  const moduleFor=name=>modules.find(m=>m.name===name);
  const detailLift={record:0,tasks:35,resume:36,mentor:38},detailTitleScale=1.22;
  function cameraAt(p){
    const from=poses.home,to=poses[focusMode],dx=to.x-from.x,dy=to.y-from.y,dist=Math.hypot(dx,dy),bend=Math.min(28,dist*.16),v=1-p;
    const control={x:(from.x+to.x)/2-dy/(dist||1)*bend,y:(from.y+to.y)/2+dx/(dist||1)*bend};
    return{x:v*v*from.x+2*v*p*control.x+p*p*to.x,y:v*v*from.y+2*v*p*control.y+p*p*to.y,z:mix(from.z,to.z,p),yaw:mix(from.yaw,to.yaw,p),pitch:mix(from.pitch,to.pitch,p)};
  }
  function railView(p){
    const m=moduleFor(focusMode),end=circlePoint(m.s,m.angle+m.s.travel),target={x:m.dest.x-m.offset.x*endTextScale,y:m.dest.y+detailLift[m.name]-m.offset.y*endTextScale};
    return{scale:mix(1,m.s.scale,p),x:(target.x-(center.x+(end.x-center.x)*m.s.scale))*p+(focusMode==='tasks'?14*Math.sin(Math.PI*p):0),y:(target.y-(center.y+(end.y-center.y)*m.s.scale))*p};
  }
  const toScreen=(point,v)=>({x:center.x+(point.x-center.x)*v.scale+v.x,y:center.y+(point.y-center.y)*v.scale+v.y});
  function arcPath(s,view){const a=toScreen(circlePoint(s,s.start),view),b=toScreen(circlePoint(s,s.end),view),r=s.r*view.scale;return`M${a.x} ${a.y} A${r} ${r} 0 0 0 ${b.x} ${b.y}`}
  function setHomeEnabled(enabled){$('[data-enter-room]').setAttribute('tabindex',enabled?'0':'-1');home.setAttribute('aria-hidden',String(!enabled));for(const m of modules){m.el.setAttribute('tabindex',enabled?'0':'-1');m.el.style.pointerEvents=enabled?'auto':'none'}}
  const foreground=$('#poseForeground'),outgoing=$('#outgoingPose'),incoming=$('#incomingPose');
  const cut=$('#outgoingCut'),reveal=$('#incomingReveal'),surface=$('#pageSurface'),shadow=$('#pageShadow');
  function ringPath(cx,cy,outer,inner){
    const circle=r=>`M${cx+r} ${cy} A${r} ${r} 0 1 0 ${cx-r} ${cy} A${r} ${r} 0 1 0 ${cx+r} ${cy}Z`;
    return circle(outer)+(inner>0?circle(inner):'');
  }
  function draw(){
    const p=progress,isTeacher=focusMode==='mentor',detailPose={mentor:'teacher',tasks:'today',resume:'reading'}[focusMode],titleP=isTeacher?1-(1-p)**2:p;
    const figureP=isTeacher?p*p*(3-2*p):p,backgroundP=isTeacher?p*p:p;
    const view=railView(titleP),backgroundView=railView(backgroundP),camera=cameraAt(figureP),c=project(character,camera),width=worldWidth*c.scale;
    const x=c.x-width/2,y=c.y-worldHeight*c.scale/2,teacherWidth=width*teacherRatio;
    const rects={home:{x,y,width,height:width*aspect},rest:{x:x+restOffset.x*width,y:y+restOffset.y*width,width,height:width*aspect},teacher:{x:x+.79*width-.56*teacherWidth,y:y+.245*width*aspect-.29*teacherWidth*teacherAspect,width:teacherWidth,height:teacherWidth*teacherAspect}};
    // Preserve the camera path; today settles left of the content it introduces.
    for(const [name,baseWidth,top,targetWidth] of [['today',230,160,460],['reading',225,420,400]]){
      const poseWidth=width*targetWidth/baseWidth;
      rects[name]={x:rects.rest.x+.56*width-.55*poseWidth,y:rects.rest.y+(top+30)*width/baseWidth,width:poseWidth,height:poseWidth*1.5};
    }
    // Move the existing gesture beside its task, without changing the source pose.
    rects.today.x-=163*width/230;
    rects.reading.x+=104*width/225;
    const readingRect=rects.reading;
    for(const [key,value] of Object.entries({...readingRect,height:readingRect.width*410/400}))$('#readingCropBounds').setAttribute(key,value);
    const todayRect=rects.today;
    for(const [key,value] of Object.entries({...todayRect,height:todayRect.width*670/460}))$('#todayCropBounds').setAttribute(key,value);
    const poseMix=smooth(.12,.40,p),wiping=!!detailPose&&p>0&&p<1;
    if(isTeacher){
      for(const name of ['home','teacher']){
        const r=rects[name],scale=name==='home'?1+.04*smooth(0,.5,p):.96+.04*smooth(.5,1,p);
        r.x-=r.width*(scale-1)*.54;r.y-=r.height*(scale-1)*.25;r.width*=scale;r.height*=scale;
      }
    }
    for(const [name,painting] of Object.entries(paintings)){
      for(const [key,value] of Object.entries(rects[name]))painting.setAttribute(key,value);
      const alpha=detailPose?((name==='home'||name===detailPose)?(wiping?1:name==='home'?(p===0?1:0):(p===1?1:0)):0):(name==='home'?1-poseMix:name==='rest'?poseMix:0);
      painting.setAttribute('opacity',alpha);
    }
    let showForeground=wiping;
    if(wiping){
      // The foreground shares the selected rail's circle center. Its narrow band
      // separates complementary image masks, so uncovered scenery stays visible.
      const rail=moduleFor(focusMode).s,pivot=toScreen({x:rail.cx,y:rail.cy},view),sweep=clamp((p-.12)/.72);
      // The today and resume layouts move the wipe center above the stage.
      // Reach every visible corner before ending the wipe, including its shadow.
      const reach=(focusMode==='tasks'||focusMode==='resume')?Math.max(...[[0,0],[design.stage[0],0],[0,design.stage[1]],design.stage].map(([x,y])=>Math.hypot(x-pivot.x,y-pivot.y)))+24:1000;
      const radius=reach*sweep,band=82*Math.sin(Math.PI*sweep)**.6,outer=radius+band/2,inner=Math.max(0,radius-band/2);
      if(focusMode==='tasks'||focusMode==='resume')showForeground=sweep>0&&sweep<1;
      for(const [circle,r] of [[cut,outer],[reveal,inner]]){circle.setAttribute('cx',pivot.x);circle.setAttribute('cy',pivot.y);circle.setAttribute('r',r)}
      const d=ringPath(pivot.x,pivot.y,Math.max(.001,outer),inner);surface.setAttribute('d',d);shadow.setAttribute('d',d);
      foreground.dataset.radius=radius;foreground.dataset.band=band;
      outgoing.setAttribute('mask','url(#outgoingMask)');incoming.setAttribute('mask','url(#incomingMask)');
    }else{
      outgoing.removeAttribute('mask');incoming.removeAttribute('mask');
      surface.removeAttribute('d');shadow.removeAttribute('d');
      cut.setAttribute('r',0);reveal.setAttribute('r',0);
    }
    // Non-pose journeys (including record) never paint a foreground surface.
    foreground.style.display=showForeground?'':'none';
    foreground.setAttribute('visibility',showForeground?'visible':'hidden');
    for(const m of modules){
      const selected=!!activePanel&&m.name===focusMode,moduleP=selected?titleP:p,rail=selected?view:backgroundView;
      const pin=toScreen(circlePoint(m.s,m.angle+(selected?m.s.travel*moduleP:0)),rail),contentScale=selected?mix(1,endTextScale,moduleP):rail.scale;
      const pos={x:pin.x+m.offset.x*contentScale,y:pin.y+m.offset.y*contentScale-(selected?detailLift[m.name]*moduleP:0)},alpha=selected?1:1-smooth(0,.32,p),handoff=selected?(isTeacher?smooth(.22,.46,p):m.name==='tasks'?smooth(.24,.44,p):smooth(.46,.72,p)):0,body=selected?(isTeacher?smooth(.54,.90,p):smooth(.72,1,p)):0;
      m.el.setAttribute('transform',`translate(${pos.x} ${pos.y}) scale(${contentScale}) translate(${-m.base.x} ${-m.base.y})`);m.el.style.opacity=alpha;
      for(const child of m.el.children)child.style.opacity=child.classList.contains('heading')?'1':selected?String(1-handoff):'1';
      m.band.setAttribute('d',arcPath(m.s,rail));m.track.style.opacity=selected?mix(1,.20,smooth(.25,1,p)):1-smooth(.1,isTeacher?.72:.58,p);
      const response=isTeacher&&selected?Math.sin(Math.PI*clamp(p/.30)):0;m.band.setAttribute('stroke-width',m.s.width+2*response);m.halo.setAttribute('r',10+2*response);
      // Today's title and summary belong to the same content column.
      const titleScale=m.name==='tasks'?1.18:detailTitleScale,titleShift=selected&&m.name==='tasks'?(176-174*titleScale)/2/endTextScale*moduleP:0;
      m.heading.setAttribute('transform',m.headingBase+` translate(${titleShift} 0) scale(${selected?mix(1,titleScale/endTextScale,moduleP):1})`);
      if(m.name==='tasks')m.heading.querySelector('.heading-label').setAttribute('transform',`translate(${14+(selected?12*moduleP:0)} 40) skewX(-10)`);
      m.ui.style.opacity=selected?1-smooth(0,.12,p):alpha;m.hit.style.pointerEvents=mode==='home'&&!frame&&!activePanel?'all':'none';
      for(const node of [m.halo,m.dot,m.hit]){node.setAttribute('cx',pin.x);node.setAttribute('cy',pin.y)}
      m.lead.setAttribute('d',m.leadPoints.map((q,i)=>(i?'L':'M')+(pos.x+(q.x-m.base.x)*contentScale)+' '+(pos.y+(q.y-m.base.y)*contentScale)).join(' '));
      if(selected){const panelScale=contentScale/endTextScale;m.panel.style.transform=`translate(${pos.x-m.dest.x}px,${pos.y-m.dest.y}px) scale(${panelScale})`;m.panel.style.opacity='1';m.panel.style.setProperty('--body-alpha',body);if(m.name==='tasks')m.panel.style.setProperty('--task-lead-alpha',smooth(.56,.90,p))}
      m.ui.dataset.angle=String(m.angle+(selected?m.s.travel*moduleP:0));
    }
    phone.dataset.progress=p.toFixed(5);
  }
  function finish(target){
    frame=0;progress=target;phone.dataset.motion='false';
    if(target===0){
      for(const panel of Object.values(panels)){panel.classList.remove('active','ready');panel.inert=true;panel.setAttribute('aria-hidden','true')}
      activePanel=null;mode='home';setHomeEnabled(true);draw();
      if(pending){const next=pending;pending=null;setMode(next.name,next.origin);return}
      lastTrigger?.focus({preventScroll:true});
    }else{activePanel.classList.add('ready');activePanel.inert=false;activePanel.setAttribute('aria-hidden','false');draw();activePanel.querySelector('[data-close]').focus({preventScroll:true})}
    phone.dataset.mode=mode;
  }
  const room=$('#learningRoom');
  function enterRoom(){
    cancelAnimationFrame(frame);frame=0;pending=null;progress=0;activePanel=null;mode='learning-room';
    for(const panel of Object.values(panels)){panel.classList.remove('active','ready');panel.inert=true;panel.setAttribute('aria-hidden','true')}
    document.querySelectorAll('[data-open]').forEach(el=>el.setAttribute('aria-expanded','false'));
    document.querySelectorAll('[data-demo]').forEach(el=>el.classList.remove('active'));
    setHomeEnabled(false);draw();phone.dataset.mode=mode;phone.dataset.motion='false';
    room.hidden=false;room.inert=false;room.querySelector('[data-room-back]').focus({preventScroll:true});
  }
  function leaveRoom(){
    room.hidden=true;room.inert=true;mode='home';phone.dataset.mode=mode;setHomeEnabled(true);draw();
    $('[data-demo="home"]').classList.add('active');$('[data-enter-room]').focus({preventScroll:true});
  }
  function setMode(next,origin){
    if(next==='learning-room'){enterRoom();return}
    if(mode==='learning-room'){leaveRoom();if(next==='home')return}
    if(next!=='home'&&!(next in panels))return;
    if(next!=='home'&&activePanel&&focusMode!==next&&progress>0){pending={name:next,origin};startReturn();return}
    if(next==='home'){pending=null;startReturn();return}
    if(mode===next&&progress===1)return;
    cancelAnimationFrame(frame);frame=0;pending=null;
    focusMode=next;mode=next;activePanel=panels[next];setHomeEnabled(false);lastTrigger=origin?.closest('.home-entry')||moduleFor(next).el;
    for(const[name,panel]of Object.entries(panels)){panel.classList.toggle('active',name===next);panel.classList.remove('ready');panel.inert=true;panel.setAttribute('aria-hidden','true')}
    begin(1);
  }
  function startReturn(){if(!activePanel)return;if(progress===0){cancelAnimationFrame(frame);finish(0);return}mode='home';setHomeEnabled(false);activePanel.classList.remove('ready');activePanel.inert=true;activePanel.setAttribute('aria-hidden','true');begin(0)}
  function begin(target){
    cancelAnimationFrame(frame);const from=progress;phone.dataset.mode=mode;phone.dataset.motion='true';
    document.querySelectorAll('[data-open]').forEach(e=>e.setAttribute('aria-expanded',String(target===1&&e.dataset.open===focusMode)));
    document.querySelectorAll('[data-demo]').forEach(e=>e.classList.toggle('active',e.dataset.demo===mode));
    if(reduced.matches){finish(target);return}
    const full=focusMode==='mentor'?800:focusMode==='resume'?680:target===0?650:820,duration=full*Math.max(.25,Math.abs(target-from))/speed,began=performance.now();
    function tick(now){const t=clamp((now-began)/duration);progress=mix(from,target,ease(t));draw();if(t<1)frame=requestAnimationFrame(tick);else finish(target)}
    draw();frame=requestAnimationFrame(tick);
  }
  function resize(){const s=innerWidth>760?Math.min(innerHeight/940,1.1):Math.min(innerWidth/412,innerHeight/915,1.3);fit.style.width=412*s+'px';fit.style.height=915*s+'px';phone.style.transform=`scale(${s})`}
  function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').classList.add('show');toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),2400)}
  document.querySelectorAll('[data-open]').forEach(el=>{el.addEventListener('click',()=>setMode(el.dataset.open,el));el.addEventListener('keydown',e=>{if(e.target===el&&(e.key==='Enter'||e.key===' ')){e.preventDefault();setMode(el.dataset.open,el)}})});
  document.querySelectorAll('[data-enter-room]').forEach(el=>{el.addEventListener('click',e=>{e.stopPropagation();enterRoom()});if(el.tagName.toLowerCase()==='g')el.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();e.stopPropagation();enterRoom()}})});
  $('[data-room-back]').addEventListener('click',()=>setMode('home'));
  document.querySelectorAll('[data-demo]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.demo)));
  document.querySelectorAll('[data-close]').forEach(el=>el.addEventListener('click',()=>setMode('home')));
  $('[data-resume-task]').addEventListener('click',enterRoom);
  document.querySelectorAll('[data-action]').forEach(el=>el.addEventListener('click',()=>toast('演示：'+el.dataset.action)));
  document.querySelectorAll('[data-nav]').forEach(el=>el.addEventListener('click',()=>el.dataset.nav==='首页'?setMode('home'):el.dataset.nav==='学习室'?enterRoom():toast('演示：'+el.dataset.nav+'入口保留')));
  document.querySelectorAll('[data-nav]').forEach(el=>el.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();el.dispatchEvent(new MouseEvent('click',{bubbles:true}))}}));
  const series={day:{v:'42',u:'分钟',p:'10月8日 · 示例',h:[13,31,52,38,76,23,56],labs:['8','9','10','11','12','13','14']},week:{v:'5',u:'天',p:'10月5日—11日',h:[37,53,72,96,61,19,19],labs:['一','二','三','四','五','六','日']},month:{v:'18',u:'天',p:'10月 · 示例',h:[42,52,38,70,63,78,55],labs:['1','5','9','13','17','21','25']},year:{v:'126',u:'天',p:'2026年 · 示例',h:[32,47,56,65,61,81,72],labs:['四','五','六','七','八','九','十']}};
  function setRange(which){const s=series[which];if(!s)return;document.querySelectorAll('[data-range]').forEach(el=>{el.classList.toggle('on',el.dataset.range===which);el.setAttribute('aria-pressed',String(el.dataset.range===which))});$('#recordValue').textContent=s.v;$('#recordUnit').textContent=s.u;$('#recordPeriod').textContent=s.p;$('#recordBars').innerHTML=s.h.map((n,i)=>`<div class="day"><span class="bar ${i<5?'done':''} ${which==='week'&&i===4?'today':''}" style="height:${n}%"></span><label>${s.labs[i]}</label></div>`).join('')}
  document.querySelectorAll('[data-range]').forEach(el=>el.addEventListener('click',()=>setRange(el.dataset.range)));
  $('#slowToggle').addEventListener('click',e=>{speed=speed===1?.45:1;e.currentTarget.setAttribute('aria-pressed',String(speed!==1))});
  addEventListener('pointerdown',()=>phone.dataset.input='pointer');addEventListener('keydown',()=>phone.dataset.input='keyboard');
  addEventListener('keydown',e=>{if(e.key==='Escape')setMode('home');if(e.altKey&&['1','2','3','4','5'].includes(e.key))setMode(['home','resume','tasks','record','mentor'][+e.key-1])});
  reduced.addEventListener('change',()=>{if(reduced.matches&&frame){cancelAnimationFrame(frame);finish(mode==='home'?0:1)}});
  addEventListener('resize',resize);resize();draw();document.fonts.ready.then(draw);
  $('[data-demo="home"]').classList.add('active');phone.dataset.characterReady='poses';
  window.NautilusDemo={setMode,setRange,setSpeed:n=>{speed=Math.max(.25,Math.min(2,n))},getState:()=>({mode,focusMode,progress,animating:!!frame,pending:pending?.name||null,camera:cameraAt(focusMode==='mentor'?progress*progress*(3-2*progress):progress),railView:railView(focusMode==='mentor'?1-(1-progress)**2:progress)})};
  // Synthetic copy samples for this visual review only; no saved learning data.
  const copySamples={
    short:{position:'上次学到负数索引',paragraph:'我们接着看负数索引。索引 -1 表示最后一个元素，-2 表示倒数第二个元素。',code:'numbers = [10, 20, 30]\nnumbers[-1]  # 30'},
    long:{position:'上次学到切片边界',paragraph:'切片的结果由起点、终点和步长共同决定。起点会被包含，终点不会被包含；如果省略某个位置，Python 就会使用默认边界。先确定想保留哪些元素，再从左到右读切片表达式，这样更容易分清索引和切片的区别。',code:''},
    code:{position:'上次学到负数切片',paragraph:'把负数索引用到较长的学习记录列表中，取出最后两项，再对照原列表检查结果。',code:'recent_lessons = ["列表与切片", "字典与集合", "正则表达式"]\nlast_two_lessons = recent_lessons[-2:]\nprint(last_two_lessons)'}
  };
  const reviewParams=new URLSearchParams(location.search),sample=copySamples[reviewParams.get('sample')];
  if(sample){
    $('#resumeView .resume-heading>span').textContent='Python 基础 · '+sample.position;
    $('#resumeView .lesson-preview p').textContent=sample.paragraph;
    const pre=$('#resumeView .lesson-preview pre');pre.textContent=sample.code;pre.hidden=!sample.code;
    $('#learningRoom .room-heading p').textContent=sample.position;
    $('#learningRoom .room-lesson p').textContent=sample.paragraph;
    const roomPre=$('#learningRoom .room-lesson pre');roomPre.textContent=sample.code;roomPre.hidden=!sample.code;
    $('#module-resume .body:last-of-type').textContent='Python 基础 · '+sample.position.replace('上次学到','');
  }
  if(reviewParams.get('view')==='resume'){phone.dataset.input='pointer';document.fonts.ready.then(()=>setMode('resume'))}

})();
