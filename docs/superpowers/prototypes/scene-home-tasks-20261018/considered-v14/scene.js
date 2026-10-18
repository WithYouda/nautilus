(() => {
  const $ = s => document.querySelector(s);
  const phone=$('#phone'),fit=$('#fit'),home=$('#homeContent'),reading=$('#readingPlane');
  const entries=[...document.querySelectorAll('.home-entry')];
  const panels={record:$('#recordDetail'),tasks:$('#todayDetail'),mentor:$('#mentorDetail'),resume:$('#resumeView')};
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const center={x:206,y:457.5},focal=740;
  const orbit={x:320,y:450,rx:260,ry:380};
  const angles={record:-126,tasks:-162,resume:-198,mentor:-234};
  for(const el of entries){
    const angle=angles[el.dataset.open]*Math.PI/180;
    el.style.left=(orbit.x+orbit.rx*Math.cos(angle)-el.offsetWidth/2)+'px';
    el.style.top=(orbit.y+orbit.ry*Math.sin(angle)-el.offsetHeight/2)+'px';
  }
  for(const panel of Object.values(panels))phone.append(panel);
  // Compose around the painted figure, keeping its world position and proportions fixed.
  const character={x:(320-center.x)*950/focal,y:(450-center.y)*950/focal,z:950};
  const worldWidth=350*950/focal,worldHeight=worldWidth*950/685;
  function framePainting(x,top,width,yaw=0,pitch=0){
    const depth=350*950/width,screenY=top+width*950/685/2;
    const px=(x-center.x)*depth/focal,py=(screenY-center.y)*depth/focal;
    const cy=Math.cos(yaw),sy=Math.sin(yaw),cp=Math.cos(pitch),sp=Math.sin(pitch);
    const y=cp*py+sp*depth,z=cp*depth-sp*py;
    return {x:character.x-cy*px-sy*z,y:character.y-y,z:character.z+sy*px-cy*z,yaw,pitch};
  }
  const poses={
    home:framePainting(315,110,460),
    record:framePainting(240,348,420,.08,-.025),
    tasks:{x:130,y:205,z:20,yaw:.10,pitch:.025},
    resume:framePainting(206,14,350,.01,0),
    mentor:framePainting(206,12,420,.025,.025)
  };
  let camera={...poses.home},mode='home',activePanel=null,exposure=0,detailAlpha=0,frame=0,speed=1;
  let lastTrigger=null,toastTimer,focusMode='home',panelSource=null,openingFromHome=true,panelProgress=0;
  const clamp=n=>Math.max(0,Math.min(1,n));
  const ease=n=>{n=clamp(n);return n*n*n*(n*(n*6-15)+10);};
  const smooth=(a,b,n)=>ease((n-a)/(b-a));
  const mix=(a,b,t)=>a+(b-a)*t;
  const surfaces=[];
  const pointFromScreen=(x,y,z)=>({x:(x-center.x)*z/focal,y:(y-center.y)*z/focal,z});
  function project(point,view){
    const dx=point.x-view.x,dy=point.y-view.y,dz=point.z-view.z;
    const cy=Math.cos(view.yaw),sy=Math.sin(view.yaw),cp=Math.cos(view.pitch),sp=Math.sin(view.pitch);
    const x=cy*dx-sy*dz,z=sy*dx+cy*dz;
    const y=cp*dy-sp*z,depth=sp*dy+cp*z;
    return {x:center.x+focal*x/depth,y:center.y+focal*y/depth,scale:focal/depth,depth};
  }
  function surface(group,points,fill,opacity=1){
    const node=document.createElementNS('http://www.w3.org/2000/svg','polygon');
    node.setAttribute('fill',fill);node.setAttribute('opacity',opacity);$(group).append(node);
    surfaces.push({node,points});
  }
  function screenSurface(group,points,z,fill,opacity=1){surface(group,points.map(([x,y])=>pointFromScreen(x,y,z)),fill,opacity);}
  const wash=[];
  for(let i=0;i<64;i++){const a=i*Math.PI/32;wash.push([330+Math.cos(a)*270,450+Math.sin(a)*405]);}
  screenSurface('#roomBack',wash,1510,'url(#lavenderWash)');
  function drawScene(view){
    for(const {node,points} of surfaces)node.setAttribute('points',points.map(p=>{const q=project(p,view);return q.x.toFixed(2)+','+q.y.toFixed(2);}).join(' '));
    const p=project(character,view),image=$('#characterPainting');
    const width=worldWidth*p.scale,height=worldHeight*p.scale;
    image.setAttribute('x',p.x-width/2);image.setAttribute('y',p.y-height/2);image.setAttribute('width',width);image.setAttribute('height',height);
  }
  function resize(){
    const s=innerWidth>760?Math.min(innerHeight/940,1.1):Math.min(innerWidth/412,innerHeight/915,1.3);
    fit.style.width=412*s+'px';fit.style.height=915*s+'px';phone.style.transform=`scale(${s})`;
  }
  function draw(){
    drawScene(camera);
    const upperReading=focusMode==='record';
    const boundary=upperReading?340:focusMode==='resume'?515:focusMode==='mentor'?607:530;
    $('#readingFade').setAttribute('y1',boundary-85);
    $('#readingFade').setAttribute('y2',boundary+15);
    const backdrop=smooth(.12,.80,exposure);
    $('#fadeStart').setAttribute('stop-color',upperReading?`rgb(${255*(1-backdrop)},${255*(1-backdrop)},${255*(1-backdrop)})`:'white');
    $('#fadeEnd').setAttribute('stop-color',upperReading?'white':`rgb(${255*(1-backdrop)},${255*(1-backdrop)},${255*(1-backdrop)})`);
    for(const el of entries){
      el.style.opacity=1-smooth(0,.34,exposure);
      el.querySelector('.entry-label').style.opacity=el.dataset.open===focusMode&&activePanel?'0':'1';
    }
    $('.entry-orbit').style.opacity=1-smooth(0,.34,exposure);
    if(activePanel&&panelSource){
      const q=panelProgress,scale=mix(panelSource.scale,1,q);
      const x=(panelSource.x-activePanel.offsetLeft)*(1-q);
      const y=(panelSource.y-activePanel.offsetTop)*(1-q);
      activePanel.style.transform=`translate(${x}px,${y}px) scale(${scale})`;
      activePanel.style.opacity=openingFromHome?1:detailAlpha;
      activePanel.style.setProperty('--body-alpha',detailAlpha);
    }
    phone.dataset.progress=exposure.toFixed(4);
  }
  for(const [name,panel] of Object.entries(panels))panel.dataset.mode=name;
  function finish(){
    frame=0;camera={...poses[mode]};exposure=mode==='home'?0:1;detailAlpha=exposure;panelProgress=exposure;
    if(mode==='home'){
      for(const panel of Object.values(panels)){panel.classList.remove('active','ready');panel.inert=true;panel.setAttribute('aria-hidden','true');}
      activePanel=null;home.inert=false;
      if(lastTrigger?.isConnected)lastTrigger.focus({preventScroll:true});
    }else{
      activePanel.classList.add('ready');activePanel.inert=false;activePanel.setAttribute('aria-hidden','false');
      activePanel.querySelector('[data-close]').focus({preventScroll:true});
    }
    document.querySelectorAll('[data-nav]').forEach(el=>el.classList.toggle('active',el.dataset.nav==='首页'));
    draw();
  }
  function setMode(next,origin){
    if(!(next in poses)||next===mode)return;
    const sourceNode=origin||$(`[data-open="${next==='home'?focusMode:next}"]`);
    const sourceLabel=sourceNode?.querySelector('.entry-label')||sourceNode?.querySelector('strong')||sourceNode;
    const sourceRect=sourceLabel?.getBoundingClientRect(),phoneRect=phone.getBoundingClientRect();
    if(origin)lastTrigger=origin.closest('.home-entry')||$(`[data-open="${next}"]`);
    else if(next!=='home')lastTrigger=$(`[data-open="${next}"]`);
    cancelAnimationFrame(frame);frame=0;
    const from={...camera},to=poses[next],fromExposure=exposure,fromAlpha=detailAlpha,fromPanel=panelProgress;
    const previous=mode;mode=next;phone.dataset.mode=next;home.inert=true;
    for(const [name,panel] of Object.entries(panels)){
      panel.inert=true;panel.setAttribute('aria-hidden','true');panel.classList.remove('ready');
      if(next!=='home')panel.classList.toggle('active',name===next);
    }
    if(next!=='home'){
      focusMode=next;activePanel=panels[next];detailAlpha=0;panelProgress=0;openingFromHome=previous==='home';
      const ratio=phoneRect.width/412;
      panelSource={x:(sourceRect.left-phoneRect.left)/ratio,y:(sourceRect.top-phoneRect.top)/ratio,scale:parseFloat(getComputedStyle(sourceLabel).fontSize)/27};
    }
    if(next==='home'&&sourceRect){const ratio=phoneRect.width/412;panelSource={x:(sourceRect.left-phoneRect.left)/ratio,y:(sourceRect.top-phoneRect.top)/ratio,scale:parseFloat(getComputedStyle(sourceLabel).fontSize)/27};}
    document.querySelectorAll('[data-open]').forEach(el=>el.setAttribute('aria-expanded',String(el.dataset.open===next)));
    document.querySelectorAll('[data-demo]').forEach(el=>el.classList.toggle('active',el.dataset.demo===next));
    if(reduced.matches){finish();return;}
    // One camera translates and turns through actual 3D surface coordinates.
    // The character remains a single upright, proportionally scaled painting.
    const dx=to.x-from.x,dy=to.y-from.y,dist=Math.hypot(dx,dy);
    const bend=Math.min(28,dist*.16)*(next==='home'?-1:1);
    const control={x:(from.x+to.x)/2-(dy/(dist||1))*bend,y:(from.y+to.y)/2+(dx/(dist||1))*bend};
    const duration=(next==='resume'||previous==='resume'?800:next==='home'?950:1100)/speed;
    const began=performance.now();
    function tick(now){
      const t=clamp((now-began)/duration),u=ease(t),v=1-u;
      camera={x:v*v*from.x+2*v*u*control.x+u*u*to.x,y:v*v*from.y+2*v*u*control.y+u*u*to.y,z:mix(from.z,to.z,u),yaw:mix(from.yaw,to.yaw,u),pitch:mix(from.pitch,to.pitch,u)};
      exposure=mix(fromExposure,next==='home'?0:1,u);
      panelProgress=next==='home'?mix(fromPanel,0,u):u;
      detailAlpha=next==='home'?fromAlpha*(1-smooth(0,.46,t)):smooth(previous==='home'?.42:.20,1,t);
      draw();
      if(t<1)frame=requestAnimationFrame(tick);else finish();
    }
    frame=requestAnimationFrame(tick);
  }
  function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').classList.add('show');toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),2400);}
  document.querySelectorAll('[data-open]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.open,el)));
  document.querySelectorAll('[data-demo]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.demo)));
  document.querySelectorAll('[data-close]').forEach(el=>el.addEventListener('click',()=>setMode('home')));
  document.querySelector('[data-resume-task]').addEventListener('click',()=>setMode('resume',document.querySelector('[data-resume-task]').closest('.task-row')));
  document.querySelectorAll('[data-action]').forEach(el=>el.addEventListener('click',()=>toast('演示：'+el.dataset.action)));
  document.querySelectorAll('[data-nav]').forEach(el=>el.addEventListener('click',()=>el.dataset.nav==='首页'?setMode('home'):toast('演示：'+el.dataset.nav+'入口保留')));
  const series={day:{v:'42',u:'分钟',p:'10月8日 · 示例',h:[13,31,52,38,76,23,56],labs:['8','9','10','11','12','13','14']},week:{v:'5',u:'天',p:'10月5日—11日',h:[37,53,72,96,61,19,19],labs:['一','二','三','四','五','六','日']},month:{v:'18',u:'天',p:'10月 · 示例',h:[42,52,38,70,63,78,55],labs:['1','5','9','13','17','21','25']},year:{v:'126',u:'天',p:'2026年 · 示例',h:[32,47,56,65,61,81,72],labs:['四','五','六','七','八','九','十']}};
  function setRange(which){
    const s=series[which];if(!s)return;
    document.querySelectorAll('[data-range]').forEach(el=>{el.classList.toggle('on',el.dataset.range===which);el.setAttribute('aria-pressed',String(el.dataset.range===which));});
    $('#recordValue').textContent=s.v;$('#recordUnit').textContent=s.u;$('#recordPeriod').textContent=s.p;
    $('#recordBars').innerHTML=s.h.map((n,i)=>`<div class="day"><span class="bar ${i<5?'done':''} ${which==='week'&&i===4?'today':''}" style="height:${n}%"></span><label>${s.labs[i]}</label></div>`).join('');
  }
  document.querySelectorAll('[data-range]').forEach(el=>el.addEventListener('click',()=>setRange(el.dataset.range)));
  $('#slowToggle').addEventListener('click',e=>{speed=speed===1?.55:1;e.currentTarget.setAttribute('aria-pressed',String(speed!==1));});
  addEventListener('pointerdown',()=>phone.dataset.input='pointer');
  addEventListener('keydown',()=>phone.dataset.input='keyboard');
  addEventListener('keydown',e=>{if(e.key==='Escape')setMode('home');if(e.altKey&&['1','2','3','4','5'].includes(e.key))setMode(['home','resume','tasks','record','mentor'][+e.key-1]);});
  reduced.addEventListener('change',()=>{if(reduced.matches&&frame){cancelAnimationFrame(frame);finish();}});
  addEventListener('resize',resize);resize();draw();phone.dataset.characterReady='static';
  $('[data-demo="home"]').classList.add('active');
  window.NautilusDemo={setMode,setRange,setSpeed:n=>{speed=Math.max(.25,Math.min(2,n));},getState:()=>({mode,progress:exposure,animating:!!frame,camera:{...camera}})};
})();
