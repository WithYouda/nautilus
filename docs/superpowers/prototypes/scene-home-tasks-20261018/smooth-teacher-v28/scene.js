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
  const paintings={home:$('#characterPainting'),rest:$('#restPainting'),teacher:$('#teacherPainting')};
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
    const ui=$(`[data-node="${name}"]`),lead=ui.querySelector('path'),coords=lead.getAttribute('d').match(/-?\d+(?:\.\d+)?(?:e[-+]?\d+)?/gi).map(Number);
    const leadPoints=Array.from({length:coords.length/2},(_,i)=>({x:coords[i*2],y:coords[i*2+1]}));
    const halo=ui.querySelector('.orbit-halo'),dot=ui.querySelector('.orbit-pin'),hit=ui.querySelector('.node-hit');hit.addEventListener('click',()=>setMode(name,el));
    return{name,s,el,panel,angle,pin,base,offset:{x:base.x-pin.x,y:base.y-pin.y},dest:{x:parseFloat(cs.left),y:parseFloat(cs.top)},track:$(`[data-track="${name}"]`),band:$(`#track-${name}`),ui,lead,leadPoints,halo,dot,hit};
  });
  let focusMode='record',mode='home',progress=0,frame=0,speed=1,activePanel=null,lastTrigger=null,pending=null,toastTimer;
  const moduleFor=name=>modules.find(m=>m.name===name);
  function cameraAt(p){
    const from=poses.home,to=poses[focusMode],dx=to.x-from.x,dy=to.y-from.y,dist=Math.hypot(dx,dy),bend=Math.min(28,dist*.16),v=1-p;
    const control={x:(from.x+to.x)/2-dy/(dist||1)*bend,y:(from.y+to.y)/2+dx/(dist||1)*bend};
    return{x:v*v*from.x+2*v*p*control.x+p*p*to.x,y:v*v*from.y+2*v*p*control.y+p*p*to.y,z:mix(from.z,to.z,p),yaw:mix(from.yaw,to.yaw,p),pitch:mix(from.pitch,to.pitch,p)};
  }
  function railView(p){
    const m=moduleFor(focusMode),end=circlePoint(m.s,m.angle+m.s.travel),target={x:m.dest.x-m.offset.x*endTextScale,y:m.dest.y-m.offset.y*endTextScale};
    return{scale:mix(1,m.s.scale,p),x:(target.x-(center.x+(end.x-center.x)*m.s.scale))*p+(focusMode==='tasks'?14*Math.sin(Math.PI*p):0),y:(target.y-(center.y+(end.y-center.y)*m.s.scale))*p};
  }
  const toScreen=(point,v)=>({x:center.x+(point.x-center.x)*v.scale+v.x,y:center.y+(point.y-center.y)*v.scale+v.y});
  function arcPath(s,view){const a=toScreen(circlePoint(s,s.start),view),b=toScreen(circlePoint(s,s.end),view),r=s.r*view.scale;return`M${a.x} ${a.y} A${r} ${r} 0 0 0 ${b.x} ${b.y}`}
  function setHomeEnabled(enabled){home.setAttribute('aria-hidden',String(!enabled));for(const m of modules){m.el.setAttribute('tabindex',enabled?'0':'-1');m.el.style.pointerEvents=enabled?'auto':'none'}}
  // Whole-picture registration keeps the flower and chin on shared trajectories.
  // No skeleton deformation or separately animated body parts.
  function headPoints(rect,teacher){
    const marks=teacher?[[489/1117,183/1408],[598/1117,553/1408]]:[[602/841,324/1870],[721/841,536/1870]];
    return marks.map(([u,v])=>({x:rect.x+u*rect.width,y:rect.y+v*rect.height}));
  }
  function alignHead(painting,from,to){
    const u={x:from[1].x-from[0].x,y:from[1].y-from[0].y},v={x:to[1].x-to[0].x,y:to[1].y-to[0].y};
    const d=u.x*u.x+u.y*u.y,a=(u.x*v.x+u.y*v.y)/d,b=(u.x*v.y-u.y*v.x)/d;
    painting.setAttribute('transform',`matrix(${a} ${b} ${-b} ${a} ${to[0].x-a*from[0].x+b*from[0].y} ${to[0].y-b*from[0].x-a*from[0].y})`);
  }
  function draw(){
    const p=progress,view=railView(p),camera=cameraAt(p),c=project(character,camera),width=worldWidth*c.scale;
    const x=c.x-width/2,y=c.y-worldHeight*c.scale/2,teacherWidth=width*teacherRatio;
    const rects={home:{x,y,width,height:width*aspect},rest:{x:x+restOffset.x*width,y:y+restOffset.y*width,width,height:width*aspect},teacher:{x:x+.79*width-.56*teacherWidth,y:y+.245*width*aspect-.29*teacherWidth*teacherAspect,width:teacherWidth,height:teacherWidth*teacherAspect}};
    const isTeacher=focusMode==='mentor',poseMix=isTeacher?smooth(.18,.52,p):smooth(.12,.40,p);
    for(const [name,painting] of Object.entries(paintings)){
      for(const [key,value] of Object.entries(rects[name]))painting.setAttribute(key,value);
      painting.removeAttribute('transform');
      painting.style.mixBlendMode=isTeacher?'plus-lighter':'normal';
      painting.setAttribute('opacity',name==='home'?1-poseMix:(name==='teacher')===isTeacher?poseMix:0);
    }
    if(isTeacher&&p>0&&p<.94){
      const from=headPoints(rects.home,false),to=headPoints(rects.teacher,true),settle=smooth(.40,.94,p);
      const shared=from.map((point,i)=>({x:mix(point.x,to[i].x,settle),y:mix(point.y,to[i].y,settle)}));
      // Only the arriving whole picture adjusts; the departing long skirt stays stable.
      alignHead(paintings.teacher,to,shared);
    }
    for(const m of modules){
      const selected=!!activePanel&&m.name===focusMode,pin=toScreen(circlePoint(m.s,m.angle+(selected?m.s.travel*p:0)),view),contentScale=selected?mix(1,endTextScale,p):view.scale;
      const pos={x:pin.x+m.offset.x*contentScale,y:pin.y+m.offset.y*contentScale},alpha=selected?1:1-smooth(0,.32,p),handoff=selected?smooth(.46,.72,p):0,body=selected?smooth(.72,1,p):0;
      m.el.setAttribute('transform',`translate(${pos.x} ${pos.y}) scale(${contentScale}) translate(${-m.base.x} ${-m.base.y})`);m.el.style.opacity=alpha;
      for(const child of m.el.children)child.style.opacity=child.classList.contains('heading')?'1':selected?String(1-handoff):'1';
      m.band.setAttribute('d',arcPath(m.s,view));m.track.style.opacity=selected?mix(1,.20,smooth(.25,1,p)):1-smooth(.1,.58,p);
      m.ui.style.opacity=alpha;m.hit.style.pointerEvents=mode==='home'&&!frame&&!activePanel?'all':'none';
      for(const node of [m.halo,m.dot,m.hit]){node.setAttribute('cx',pin.x);node.setAttribute('cy',pin.y)}
      m.lead.setAttribute('d',m.leadPoints.map((q,i)=>(i?'L':'M')+(pos.x+(q.x-m.base.x)*contentScale)+' '+(pos.y+(q.y-m.base.y)*contentScale)).join(' '));
      if(selected){const panelScale=contentScale/endTextScale;m.panel.style.transform=`translate(${pos.x-m.dest.x}px,${pos.y-m.dest.y}px) scale(${panelScale})`;m.panel.style.opacity='1';m.panel.style.setProperty('--body-alpha',body)}
      m.ui.dataset.angle=String(m.angle+(selected?m.s.travel*p:0));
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
  function setMode(next,origin){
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
    const full=focusMode==='mentor'?(target===0?900:1080):focusMode==='resume'?680:target===0?650:820,duration=full*Math.max(.25,Math.abs(target-from))/speed,began=performance.now();
    function tick(now){const t=clamp((now-began)/duration);progress=mix(from,target,ease(t));draw();if(t<1)frame=requestAnimationFrame(tick);else finish(target)}
    draw();frame=requestAnimationFrame(tick);
  }
  function resize(){const s=innerWidth>760?Math.min(innerHeight/940,1.1):Math.min(innerWidth/412,innerHeight/915,1.3);fit.style.width=412*s+'px';fit.style.height=915*s+'px';phone.style.transform=`scale(${s})`}
  function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').classList.add('show');toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),2400)}
  document.querySelectorAll('[data-open]').forEach(el=>{el.addEventListener('click',()=>setMode(el.dataset.open,el));el.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();setMode(el.dataset.open,el)}})});
  document.querySelectorAll('[data-demo]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.demo)));
  document.querySelectorAll('[data-close]').forEach(el=>el.addEventListener('click',()=>setMode('home')));
  $('[data-resume-task]').addEventListener('click',()=>setMode('resume'));
  document.querySelectorAll('[data-action]').forEach(el=>el.addEventListener('click',()=>toast('演示：'+el.dataset.action)));
  document.querySelectorAll('[data-nav]').forEach(el=>el.addEventListener('click',()=>el.dataset.nav==='首页'?setMode('home'):toast('演示：'+el.dataset.nav+'入口保留')));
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
  window.NautilusDemo={setMode,setRange,setSpeed:n=>{speed=Math.max(.25,Math.min(2,n))},getState:()=>({mode,focusMode,progress,animating:!!frame,pending:pending?.name||null,camera:cameraAt(progress),railView:railView(progress)})};
})();
