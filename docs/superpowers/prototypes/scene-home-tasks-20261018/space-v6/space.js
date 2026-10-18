(() => {
  const $ = s => document.querySelector(s);
  const phone=$('#phone'),fit=$('#fit'),home=$('#homeContent'),reading=$('#readingPlane');
  const entries=[...document.querySelectorAll('.home-entry')];
  const layers=[...document.querySelectorAll('.world-layer')];
  const panels={record:$('#recordDetail'),tasks:$('#todayDetail'),mentor:$('#mentorDetail')};
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const center={x:206,y:457.5},focal=1000,entryDepth=600;
  const anchors=new Map(entries.map(el=>[el,{x:el.offsetLeft+el.offsetWidth/2,y:el.offsetTop+el.offsetHeight/2}]));
  const poses={home:{x:0,y:0,z:0}};
  for(const [name,z] of [['record',190],['tasks',220],['mentor',165]]){
    const anchor=anchors.get($(`[data-open="${name}"]`));
    poses[name]={x:(anchor.x-center.x)*entryDepth/focal,y:(anchor.y-center.y)*entryDepth/focal,z};
  }
  let camera={...poses.home},mode='home',activePanel=null,exposure=0,detailAlpha=0,frame=0,speed=1;
  let lastTrigger=null,toastTimer;
  const clamp=n=>Math.max(0,Math.min(1,n));
  const ease=n=>{n=clamp(n);return n*n*n*(n*(n*6-15)+10);};
  const smooth=(a,b,n)=>ease((n-a)/(b-a));
  const mix=(a,b,t)=>a+(b-a)*t;
  function resize(){
    const s=innerWidth>760?Math.min(innerHeight/940,1.1):Math.min(innerWidth/412,innerHeight/915,1.3);
    fit.style.width=412*s+'px';fit.style.height=915*s+'px';phone.style.transform=`scale(${s})`;
  }
  function draw(){
    for(const el of layers){
      const d=Number(el.dataset.depth),s=d/(d-camera.z);
      el.style.transform=`translate(${-camera.x*focal/(d-camera.z)}px,${-camera.y*focal/(d-camera.z)}px) scale(${s})`;
      el.style.filter=`blur(${(d>1000?2.4:1.5)*smooth(.35,.95,exposure)}px)`;
    }
    const s=entryDepth/(entryDepth-camera.z),factor=focal/(entryDepth-camera.z);
    for(const el of entries){
      const a=anchors.get(el);
      const tx=(a.x-center.x)*(s-1)-camera.x*factor;
      const ty=(a.y-center.y)*(s-1)-camera.y*factor;
      el.style.transform=`translate(${tx}px,${ty}px) scale(${s})`;
      el.style.opacity=1-smooth(.035,.48,exposure);
    }
    $('.reading-light').style.opacity=.90*smooth(.18,.90,exposure);
    $('.brand').style.opacity=1-.62*smooth(.16,.80,exposure);
    if(activePanel){
      activePanel.style.opacity=detailAlpha;
      const pose=poses[activePanel.dataset.mode];
      const dx=Math.sign(pose.x)*13*(1-detailAlpha),dy=Math.sign(pose.y)*13*(1-detailAlpha);
      activePanel.style.transform=`translate(${dx}px,${dy}px)`;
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
    // Every plane uses the same camera. A curved XY track and depth projection
    // create direction and parallax without deforming the character image.
    const dx=to.x-from.x,dy=to.y-from.y,dist=Math.hypot(dx,dy);
    const bend=Math.min(28,dist*.16)*(next==='home'?-1:1);
    const control={x:(from.x+to.x)/2-(dy/(dist||1))*bend,y:(from.y+to.y)/2+(dx/(dist||1))*bend};
    const duration=(next==='home'?1050:1250)/speed*Math.max(.3,Math.min(1,Math.hypot(dx,dy,to.z-from.z)/220));
    const began=performance.now();
    function tick(now){
      const t=clamp((now-began)/duration),u=ease(t),v=1-u;
      camera={x:v*v*from.x+2*v*u*control.x+u*u*to.x,y:v*v*from.y+2*v*u*control.y+u*u*to.y,z:mix(from.z,to.z,u)};
      exposure=mix(fromExposure,next==='home'?0:1,u);
      detailAlpha=next==='home'?fromAlpha*(1-smooth(0,.46,t)):smooth(previous==='home'?.38:.24,.88,t);
      draw();
      if(t<1)frame=requestAnimationFrame(tick);else finish();
    }
    frame=requestAnimationFrame(tick);
  }
  function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').classList.add('show');toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),2400);}
  document.querySelectorAll('[data-open]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.open,el)));
  document.querySelectorAll('[data-demo]').forEach(el=>el.addEventListener('click',()=>setMode(el.dataset.demo)));
  document.querySelectorAll('[data-close]').forEach(el=>el.addEventListener('click',()=>setMode('home')));
  $('#continueBtn').addEventListener('click',()=>toast('演示：继续学习《列表与切片》'));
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
  addEventListener('keydown',e=>{if(e.key==='Escape')setMode('home');if(e.altKey&&['1','2','3','4'].includes(e.key))setMode(['home','record','tasks','mentor'][+e.key-1]);});
  reduced.addEventListener('change',()=>{if(reduced.matches&&frame){cancelAnimationFrame(frame);finish();}});
  addEventListener('resize',resize);resize();draw();phone.dataset.characterReady='static';
  $('[data-demo="home"]').classList.add('active');
  window.NautilusDemo={setMode,setRange,setSpeed:n=>{speed=Math.max(.25,Math.min(2,n));},getState:()=>({mode,progress:exposure,animating:!!frame,camera:{...camera}})};
})();
