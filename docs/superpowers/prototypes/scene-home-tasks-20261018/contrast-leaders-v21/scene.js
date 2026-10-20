(() => {
  const $=s=>document.querySelector(s),NS='http://www.w3.org/2000/svg';
  const phone=$('#phone'),fit=$('#fit'),home=$('#homeContent');
  const panels={record:$('#recordDetail'),tasks:$('#todayDetail'),resume:$('#resumeView'),mentor:$('#mentorDetail')};
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const center={x:206,y:457.5},focal=740;
  const clamp=n=>Math.max(0,Math.min(1,n)),mix=(a,b,t)=>a+(b-a)*t;
  const ease=n=>{n=clamp(n);return n*n*n*(n*(n*6-15)+10)};
  const smooth=(a,b,n)=>ease((n-a)/(b-a));
  const character={x:(320-center.x)*950/focal,y:(450-center.y)*950/focal,z:950};
  const worldWidth=350*950/focal,worldHeight=worldWidth*950/685;
  function framePainting(x,top,width,yaw=0,pitch=0){
    const depth=350*950/width,screenY=top+width*950/685/2;
    const px=(x-center.x)*depth/focal,py=(screenY-center.y)*depth/focal;
    const cy=Math.cos(yaw),sy=Math.sin(yaw),cp=Math.cos(pitch),sp=Math.sin(pitch);
    const y=cp*py+sp*depth,z=cp*depth-sp*py;
    return {x:character.x-cy*px-sy*z,y:character.y-y,z:character.z+sy*px-cy*z,yaw,pitch};
  }
  const poses={home:framePainting(315,145,460),record:framePainting(240,348,420,.08,-.025),tasks:{x:130,y:205,z:20,yaw:.10,pitch:.025},resume:framePainting(206,14,350,.01,0),mentor:framePainting(206,12,420,.025,.025)};
  function project(point,view){
    const dx=point.x-view.x,dy=point.y-view.y,dz=point.z-view.z;
    const cy=Math.cos(view.yaw),sy=Math.sin(view.yaw),cp=Math.cos(view.pitch),sp=Math.sin(view.pitch);
    const x=cy*dx-sy*dz,z=sy*dx+cy*dz,y=cp*dy-sp*z,depth=sp*dy+cp*z;
    return {x:center.x+focal*x/depth,y:center.y+focal*y/depth,scale:focal/depth};
  }
  function homePoint(x,y,z){const depth=z-poses.home.z;return {x:poses.home.x+(x-center.x)*depth/focal,y:poses.home.y+(y-center.y)*depth/focal,z}}
  function svg(tag,parent,attrs={}){const el=document.createElementNS(NS,tag);for(const[k,v]of Object.entries(attrs))el.setAttribute(k,v);parent.append(el);return el}
  const diskPoints=Array.from({length:72},(_,i)=>{const a=i*Math.PI/36;return homePoint(351+163*Math.cos(a),249+163*Math.sin(a),1510)});
  const disk=svg('polygon',$('#roomBack'),{fill:'url(#lavenderWash)'});
  // Each visible track and its moving node share this same circle definition.
  const specs={
    record:{cx:493.23,cy:317.83,r:323.7,start:-1.26,end:.75,nodeY:72,travel:-.22,width:10,side:'right',scale:1.02},
    tasks:{cx:486,cy:266,r:439,start:-.93,end:1.02,nodeY:194,travel:.70,width:2.8,side:'left',scale:.92},
    resume:{cx:546.72,cy:215.79,r:536.54,start:-.72,end:1.13,nodeY:438,travel:.32,width:4.4,side:'left',scale:.91},
    mentor:{cx:464.18,cy:332.87,r:479.98,start:.18,end:1.78,nodeY:696,travel:-.25,width:8,side:'right',scale:.95}
  };
  const circlePoint=(s,a)=>({x:s.cx-s.r*Math.cos(a),y:s.cy+s.r*Math.sin(a)});
  const modules=Object.entries(specs).map(([name,s])=>{
    const el=$(`[data-open="${name}"]`),panel=panels[name];phone.append(panel);panel.dataset.mode=name;
    const angle=Math.asin((s.nodeY-s.cy)/s.r),pin=circlePoint(s,angle),cs=getComputedStyle(panel);
    const track=svg('g',$('#orbitTracks'),{'data-track':name});
    const band=svg('path',track,{class:'track-main','stroke-width':s.width});
    const edge=svg('path',track,{class:'track-edge'});
    const ui=svg('g',$('#orbitUi'),{'data-node':name});
    const lead=svg('path',ui),halo=svg('circle',ui,{class:'orbit-halo',r:10.5}),dot=svg('circle',ui,{class:'orbit-pin',r:5});
    const hit=svg('circle',ui,{r:22,fill:'transparent',stroke:'none'});hit.style.cursor='pointer';hit.style.pointerEvents='all';hit.addEventListener('click',()=>setMode(name,el));
    const cut=svg('rect',$('#railCuts'),{rx:5}),detailCut=svg('rect',$('#railCuts'),{rx:6});
    const textCuts=[...el.children].filter(e=>!e.classList.contains('primary-action')).map(e=>({el:e,mask:svg('rect',$('#railCuts'),{rx:2,fill:'#777',filter:'url(#textClearance)'})}));
    const base={x:el.offsetLeft,y:el.offsetTop,width:el.offsetWidth,height:el.offsetHeight,titleWidth:el.querySelector('.entry-label').offsetWidth};
    return {name,s,el,panel,angle,pin,base,offset:{x:base.x-pin.x,y:base.y-pin.y},dest:{x:parseFloat(cs.left),y:parseFloat(cs.top)},track,band,edge,ui,lead,halo,dot,hit,cut,detailCut,textCuts};
  });
  let focusMode='record',mode='home',progress=0,frame=0,speed=1,activePanel=null,lastTrigger=null,pending=null,toastTimer;
  const moduleFor=name=>modules.find(m=>m.name===name);
  function cameraAt(p){
    const from=poses.home,to=poses[focusMode],dx=to.x-from.x,dy=to.y-from.y,dist=Math.hypot(dx,dy),bend=Math.min(28,dist*.16);
    const control={x:(from.x+to.x)/2-dy/(dist||1)*bend,y:(from.y+to.y)/2+dx/(dist||1)*bend},v=1-p;
    // Give the traveling content a clear foreground corridor before the portrait settles.
    if(focusMode==='tasks')control.x=-100;if(focusMode==='resume')control.x=-65;
    return {x:v*v*from.x+2*v*p*control.x+p*p*to.x,y:v*v*from.y+2*v*p*control.y+p*p*to.y,z:mix(from.z,to.z,p),yaw:mix(from.yaw,to.yaw,p),pitch:mix(from.pitch,to.pitch,p)};
  }
  function railView(p){
    const m=moduleFor(focusMode),end=circlePoint(m.s,m.angle+m.s.travel),textScale=27/26;
    const target={x:m.dest.x-m.offset.x*textScale,y:m.dest.y-m.offset.y*textScale};
    return {scale:mix(1,m.s.scale,p),x:(target.x-(center.x+(end.x-center.x)*m.s.scale))*p+(focusMode==='tasks'?14*Math.sin(Math.PI*p):0),y:(target.y-(center.y+(end.y-center.y)*m.s.scale))*p};
  }
  const toScreen=(point,v)=>({x:center.x+(point.x-center.x)*v.scale+v.x,y:center.y+(point.y-center.y)*v.scale+v.y});
  function arcPath(s,view,rOffset=0){
    const path=[];for(let i=0;i<=110;i++){const a=mix(s.start,s.end,i/110),p=toScreen({x:s.cx-(s.r+rOffset)*Math.cos(a),y:s.cy+(s.r+rOffset)*Math.sin(a)},view);path.push((i?'L':'M')+p.x.toFixed(3)+' '+p.y.toFixed(3))}return path.join(' ');
  }
  function rect(el,x,y,w,h,opacity){for(const[k,v]of Object.entries({x,y,width:Math.max(0,w),height:Math.max(0,h),opacity}))el.setAttribute(k,v)}
  function draw(){
    const p=progress,view=railView(p),camera=cameraAt(p);
    disk.setAttribute('points',diskPoints.map(pt=>{const q=project(pt,camera);return q.x+','+q.y}).join(' '));
    const img=$('#characterPainting'),c=project(character,camera),width=worldWidth*c.scale;
    for(const[k,v]of Object.entries({x:c.x-width/2,y:c.y-worldHeight*c.scale/2,width,height:worldHeight*c.scale})){img.setAttribute(k,v);$('#figureOcclusion').setAttribute(k,v)}
    const upper=focusMode==='record',boundary=upper?340:focusMode==='resume'?515:focusMode==='mentor'?607:530,fade=smooth(.12,.8,p);
    $('#readingFade').setAttribute('y1',boundary-85);$('#readingFade').setAttribute('y2',boundary+15);
    $('#fadeStart').setAttribute('stop-color',upper?`rgb(${255*(1-fade)},${255*(1-fade)},${255*(1-fade)})`:'white');
    $('#fadeEnd').setAttribute('stop-color',upper?'white':`rgb(${255*(1-fade)},${255*(1-fade)},${255*(1-fade)})`);
    for(const m of modules){
      const selected=!!activePanel&&m.name===focusMode;
      const pin=toScreen(circlePoint(m.s,m.angle+(selected?m.s.travel*p:0)),view);
      const contentScale=selected?mix(1,27/26,p):view.scale;
      const pos={x:pin.x+m.offset.x*contentScale,y:pin.y+m.offset.y*contentScale};
      const alpha=selected?1:1-smooth(0,.32,p),handoff=selected?smooth(.46,.72,p):0,body=selected?smooth(.67,1,p):0;
      m.el.style.transform=`translate(${pos.x-m.base.x}px,${pos.y-m.base.y}px) scale(${contentScale})`;m.el.style.opacity=alpha;
      for(const child of m.el.children)child.style.opacity=selected?String(1-handoff):'1';
      m.band.setAttribute('d',arcPath(m.s,view));m.edge.setAttribute('d',arcPath(m.s,view,-(m.s.width/2+3)));
      m.track.style.opacity=selected?mix(.72,.18,smooth(.45,1,p)):1-smooth(.1,.58,p);
      m.ui.style.opacity=alpha;m.hit.style.pointerEvents=mode==='home'&&!frame?'all':'none';
      for(const node of [m.halo,m.dot,m.hit]){node.setAttribute('cx',pin.x);node.setAttribute('cy',pin.y)}
      const titleWidth=Math.max(m.base.titleWidth*contentScale,selected?m.panel.querySelector('.panel-title').offsetWidth*contentScale*26/27:0);
      const tip={x:m.s.side==='right'?pos.x+titleWidth+12:pos.x-12,y:pos.y+19.5*contentScale};
      if(m.s.side==='left'){
        // Keep the entire elbow outside the heading; the former inward elbow crossed its first glyph.
        const outerX=pos.x-18,aboveY=pos.y-14;
        m.lead.setAttribute('d',`M${pin.x} ${pin.y}L${outerX} ${aboveY}L${outerX} ${tip.y}L${tip.x} ${tip.y}`);
      }else{
        const outerX=tip.x+16;
        m.lead.setAttribute('d',`M${pin.x} ${pin.y}L${outerX} ${tip.y}L${tip.x} ${tip.y}`);
      }
      const action=m.el.querySelector('.primary-action');
      rect(m.cut,pos.x+action.offsetLeft*contentScale-3,pos.y+action.offsetTop*contentScale-3,action.offsetWidth*contentScale+6,action.offsetHeight*contentScale+6,alpha*(1-handoff));
      for(const t of m.textCuts)rect(t.mask,pos.x+t.el.offsetLeft*contentScale-2,pos.y+t.el.offsetTop*contentScale+3,t.el.offsetWidth*contentScale+4,(t.el.offsetHeight-6)*contentScale,alpha*(1-handoff));
      if(selected){
        const panelScale=contentScale*26/27;
        m.panel.style.transform=`translate(${pos.x-m.dest.x}px,${pos.y-m.dest.y}px) scale(${panelScale})`;
        m.panel.style.opacity='1';m.panel.style.setProperty('--body-alpha',body);m.panel.querySelector('.panel-title').style.opacity=handoff;
        rect(m.detailCut,pos.x-5,pos.y-4,m.panel.offsetWidth*panelScale+10,m.panel.offsetHeight*panelScale+8,body);
      }else m.detailCut.setAttribute('opacity','0');
      m.ui.dataset.angle=String(m.angle+(selected?m.s.travel*p:0));
    }
    phone.dataset.progress=p.toFixed(5);
  }
  function finish(target){
    frame=0;progress=target;phone.dataset.motion='false';
    if(target===0){
      for(const panel of Object.values(panels)){panel.classList.remove('active','ready');panel.inert=true;panel.setAttribute('aria-hidden','true')}
      activePanel=null;mode='home';home.inert=false;draw();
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
    focusMode=next;mode=next;activePanel=panels[next];home.inert=true;lastTrigger=origin?.closest('.home-entry')||moduleFor(next).el;
    for(const[name,panel]of Object.entries(panels)){panel.classList.toggle('active',name===next);panel.classList.remove('ready');panel.inert=true;panel.setAttribute('aria-hidden','true')}
    begin(1);
  }
  function startReturn(){if(!activePanel)return;if(progress===0){cancelAnimationFrame(frame);finish(0);return}mode='home';home.inert=true;activePanel.classList.remove('ready');activePanel.inert=true;activePanel.setAttribute('aria-hidden','true');begin(0)}
  function begin(target){
    cancelAnimationFrame(frame);const from=progress;phone.dataset.mode=mode;phone.dataset.motion='true';
    document.querySelectorAll('[data-open]').forEach(e=>e.setAttribute('aria-expanded',String(target===1&&e.dataset.open===focusMode)));
    document.querySelectorAll('[data-demo]').forEach(e=>e.classList.toggle('active',e.dataset.demo===mode));
    if(reduced.matches){finish(target);return}
    const full=focusMode==='resume'?680:target===0?650:820,duration=full*Math.max(.25,Math.abs(target-from))/speed,began=performance.now();
    function tick(now){const t=clamp((now-began)/duration);progress=mix(from,target,ease(t));draw();if(t<1)frame=requestAnimationFrame(tick);else finish(target)}
    draw();frame=requestAnimationFrame(tick);
  }
  function resize(){const s=innerWidth>760?Math.min(innerHeight/940,1.1):Math.min(innerWidth/412,innerHeight/915,1.3);fit.style.width=412*s+'px';fit.style.height=915*s+'px';phone.style.transform=`scale(${s})`}
  function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').classList.add('show');toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),2400)}
  document.querySelectorAll('[data-open]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.open,el)));
  document.querySelectorAll('[data-demo]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.demo)));
  document.querySelectorAll('[data-close]').forEach(el=>el.addEventListener('click',()=>setMode('home')));
  $('[data-resume-task]').addEventListener('click',()=>setMode('resume'));
  document.querySelectorAll('[data-action]').forEach(el=>el.addEventListener('click',()=>toast('演示：'+el.dataset.action)));
  document.querySelectorAll('[data-nav]').forEach(el=>el.addEventListener('click',()=>el.dataset.nav==='首页'?setMode('home'):toast('演示：'+el.dataset.nav+'入口保留')));
  const series={day:{v:'42',u:'分钟',p:'10月8日 · 示例',h:[13,31,52,38,76,23,56],labs:['8','9','10','11','12','13','14']},week:{v:'5',u:'天',p:'10月5日—11日',h:[37,53,72,96,61,19,19],labs:['一','二','三','四','五','六','日']},month:{v:'18',u:'天',p:'10月 · 示例',h:[42,52,38,70,63,78,55],labs:['1','5','9','13','17','21','25']},year:{v:'126',u:'天',p:'2026年 · 示例',h:[32,47,56,65,61,81,72],labs:['四','五','六','七','八','九','十']}};
  function setRange(which){const s=series[which];if(!s)return;document.querySelectorAll('[data-range]').forEach(el=>{el.classList.toggle('on',el.dataset.range===which);el.setAttribute('aria-pressed',String(el.dataset.range===which))});$('#recordValue').textContent=s.v;$('#recordUnit').textContent=s.u;$('#recordPeriod').textContent=s.p;$('#recordBars').innerHTML=s.h.map((n,i)=>`<div class="day"><span class="bar ${i<5?'done':''} ${which==='week'&&i===4?'today':''}" style="height:${n}%"></span><label>${s.labs[i]}</label></div>`).join('')}
  document.querySelectorAll('[data-range]').forEach(el=>el.addEventListener('click',()=>setRange(el.dataset.range)));
  $('#slowToggle').addEventListener('click',e=>{speed=speed===1?.45:1;e.currentTarget.setAttribute('aria-pressed',String(speed!==1))});
  addEventListener('pointerdown',()=>phone.dataset.input='pointer');addEventListener('keydown',()=>phone.dataset.input='keyboard');
  addEventListener('keydown',e=>{if(e.key==='Escape')setMode('home');if(e.altKey&&['1','2','3','4','5'].includes(e.key))setMode(['home','resume','tasks','record','mentor'][+e.key-1])});
  reduced.addEventListener('change',()=>{if(reduced.matches&&frame){cancelAnimationFrame(frame);finish(mode==='home'?0:1)}});
  addEventListener('resize',resize);resize();draw();document.fonts.ready.then(()=>{for(const m of modules)m.base.titleWidth=m.el.querySelector('.entry-label').offsetWidth;draw()});
  $('[data-demo="home"]').classList.add('active');phone.dataset.characterReady='static';
  window.NautilusDemo={setMode,setRange,setSpeed:n=>{speed=Math.max(.25,Math.min(2,n))},getState:()=>({mode,focusMode,progress,animating:!!frame,pending:pending?.name||null,camera:cameraAt(progress),railView:railView(progress)})};
})();
