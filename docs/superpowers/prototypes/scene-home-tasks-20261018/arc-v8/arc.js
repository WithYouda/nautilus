(() => {
  const $ = s => document.querySelector(s);
  const phone=$('#phone'),fit=$('#fit'),home=$('#homeContent'),reading=$('#readingPlane');
  const entries=[...document.querySelectorAll('.home-entry')];
  const panels={record:$('#recordDetail'),tasks:$('#todayDetail'),mentor:$('#mentorDetail'),resume:$('#resumeView')};
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const center={x:206,y:457.5},focal=740;
  const orbit={x:330,y:460,rx:236,ry:286};
  const angles={record:-126,tasks:-162,resume:-198,mentor:-234};
  for(const el of entries){
    const angle=angles[el.dataset.open]*Math.PI/180;
    el.style.left=(orbit.x+orbit.rx*Math.cos(angle)-el.offsetWidth/2)+'px';
    el.style.top=(orbit.y+orbit.ry*Math.sin(angle)-el.offsetHeight/2)+'px';
  }
  const anchors=new Map(entries.map(el=>[el,{x:el.offsetLeft+el.offsetWidth/2,y:el.offsetTop+el.offsetHeight/2}]));
  const poses={home:{x:0,y:0,z:0,yaw:0,pitch:0},record:{x:-115,y:-65,z:65,yaw:-.09,pitch:-.045},tasks:{x:130,y:25,z:80,yaw:.10,pitch:.025},mentor:{x:-40,y:155,z:70,yaw:-.04,pitch:.105},resume:{x:-50,y:-145,z:200,yaw:-.035,pitch:.025}};
  let camera={...poses.home},mode='home',activePanel=null,exposure=0,detailAlpha=0,frame=0,speed=1;
  let lastTrigger=null,toastTimer;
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
  function arch(x,y,rx,ry){
    const points=[[x,y-ry],[850,y-ry],[850,y+ry],[x,y+ry]];
    for(let i=0;i<=40;i++){const angle=Math.PI/2+Math.PI*i/40;points.push([x+Math.cos(angle)*rx,y+Math.sin(angle)*ry]);}
    return points;
  }
  surface('#roomBack',[{x:-2300,y:-1700,z:1900},{x:2300,y:-1700,z:1900},{x:2300,y:500,z:1900},{x:-2300,y:500,z:1900}],'url(#wallTone)');
  screenSurface('#roomBack',arch(430,450,242,290),1510,'url(#windowTone)');
  screenSurface('#roomBack',arch(430,450,205,255),1500,'#EEDFE8',.42);
  screenSurface('#roomBack',[[157,563],[181,563],[596,37],[560,37]],1490,'#FFF8F1',.35);
  for(const [x,color] of [[-600,'#E8D9DD'],[600,'#DACBD5']]){
    surface('#roomBack',[{x,y:-1000,z:650},{x,y:-1000,z:1900},{x,y:330,z:1900},{x,y:330,z:650}],color);
  }
  surface('#roomFloor',[{x:-1500,y:330,z:2300},{x:1500,y:330,z:2300},{x:1500,y:330,z:450},{x:-1500,y:330,z:450}],'url(#floorTone)');
  const shadow=[];for(let i=0;i<40;i++){const angle=i*Math.PI/20;shadow.push({x:160+Math.cos(angle)*300,y:329,z:1000+Math.sin(angle)*300});}
  // The small painting keeps a clear silhouette; no detached floor shadow.
  const character=pointFromScreen(310,455,950),worldWidth=255*950/focal,worldHeight=worldWidth*950/685;
  surface('#roomFront',[{x:-900,y:343,z:850},{x:900,y:343,z:850},{x:900,y:343,z:550},{x:-900,y:343,z:550}],'url(#ledgeTone)');
  surface('#roomFront',[{x:-900,y:343,z:550},{x:900,y:343,z:550},{x:900,y:361,z:550},{x:-900,y:361,z:550}],'#D6C6CC');
  for(const [x,z,color] of [[-240,400,'#B39AA6'],[230,450,'#C2A9B6']]){
    surface('#roomFront',[{x,y:-800,z},{x:x+26,y:-800,z},{x:x+26,y:290,z},{x,y:290,z}],color,.80);
    surface('#roomFront',[{x:x+26,y:-800,z},{x:x+26,y:-800,z:z+55},{x:x+26,y:290,z:z+55},{x:x+26,y:290,z}],'#D6C6CC');
  }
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
    // At rest, keep the arc unbroken. Near surfaces become visible as the view moves.
    $('#roomFloor').style.opacity=.24*smooth(.06,.42,exposure);
    $('#roomFront').style.opacity=smooth(.06,.38,exposure);
    const handoff=mode==='resume'?detailAlpha:smooth(.48,1,exposure);
    $('#scene').style.filter=`blur(${(mode==='resume'?12:1.4)*handoff}px)`;
    for(const el of entries){
      const selected=el.dataset.open===mode;
      const fade=mode==='resume'&&selected?1-detailAlpha:1-smooth(.04,.48,exposure);
      el.style.opacity=fade;
      el.style.filter=`blur(${(selected?5:8)*smooth(.03,.42,exposure)}px)`;
      if(mode==='resume'&&selected){
        const a=anchors.get(el),t=smooth(0,.62,exposure);
        el.style.transform=`translate(${(center.x-a.x)*t}px,${(center.y-a.y)*t}px)`;
      }else el.style.transform='none';
    }
    $('.reading-light').style.opacity=(mode==='resume'?.22:.87)*handoff;
    $('.brand').style.opacity=1-.62*smooth(.20,.85,exposure);
    if(activePanel){
      activePanel.style.opacity=detailAlpha;
      activePanel.style.transform='none';
      activePanel.style.filter=mode==='resume'?`blur(${12*(1-detailAlpha)}px)`:'none';
    }
    phone.dataset.progress=exposure.toFixed(4);
  }
  for(const [name,panel] of Object.entries(panels))panel.dataset.mode=name;
  function finish(){
    frame=0;camera={...poses[mode]};exposure=mode==='home'?0:1;detailAlpha=exposure;
    if(mode==='home'){
      for(const panel of Object.values(panels)){panel.classList.remove('active','ready');panel.inert=true;panel.setAttribute('aria-hidden','true');}
      activePanel=null;home.inert=false;
      if(lastTrigger?.isConnected)lastTrigger.focus({preventScroll:true});
    }else{
      activePanel.classList.add('ready');activePanel.inert=false;activePanel.setAttribute('aria-hidden','false');
      activePanel.querySelector('[data-close]').focus({preventScroll:true});
    }
    document.querySelectorAll('[data-nav]').forEach(el=>el.classList.toggle('active',el.dataset.nav===(mode==='resume'?'学习室':'首页')));
    draw();
  }
  function setMode(next,origin){
    if(!(next in poses)||next===mode)return;
    if(origin)lastTrigger=origin;
    else if(next!=='home')lastTrigger=$(`[data-open="${next}"]`);
    cancelAnimationFrame(frame);frame=0;
    const from={...camera},to=poses[next],fromExposure=exposure,fromAlpha=detailAlpha;
    const previous=mode;mode=next;phone.dataset.mode=next;home.inert=true;
    for(const [name,panel] of Object.entries(panels)){
      panel.inert=true;panel.setAttribute('aria-hidden','true');panel.classList.remove('ready');
      if(next!=='home')panel.classList.toggle('active',name===next);
    }
    if(next!=='home'){activePanel=panels[next];detailAlpha=0;}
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
      detailAlpha=next==='home'?fromAlpha*(1-smooth(0,.46,t)):next==='resume'?smooth(.40,1,t):smooth(previous==='home'?.52:.24,1,t);
      draw();
      if(t<1)frame=requestAnimationFrame(tick);else finish();
    }
    frame=requestAnimationFrame(tick);
  }
  function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').classList.add('show');toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),2400);}
  document.querySelectorAll('[data-open]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.open,el)));
  document.querySelectorAll('[data-demo]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.demo)));
  document.querySelectorAll('[data-close]').forEach(el=>el.addEventListener('click',()=>setMode('home')));
  document.querySelector('[data-resume-task]').addEventListener('click',()=>setMode('resume',$('#continueBtn')));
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
  addEventListener('keydown',e=>{if(e.key==='Escape')setMode('home');if(e.altKey&&['1','2','3','4','5'].includes(e.key))setMode(['home','resume','tasks','record','mentor'][+e.key-1]);});
  reduced.addEventListener('change',()=>{if(reduced.matches&&frame){cancelAnimationFrame(frame);finish();}});
  addEventListener('resize',resize);resize();draw();phone.dataset.characterReady='static';
  $('[data-demo="home"]').classList.add('active');
  window.NautilusDemo={setMode,setRange,setSpeed:n=>{speed=Math.max(.25,Math.min(2,n));},getState:()=>({mode,progress:exposure,animating:!!frame,camera:{...camera}})};
})();
