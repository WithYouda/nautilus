(() => {
  const $ = s => document.querySelector(s);
  const phone = $('#phone'), fit = $('#fit'), portal = $('#todayPortal');
  const trigger = $('#todayTrigger'), detail = $('#todayDetail');
  const rig = $('#characterRig');
  let painting = null;
  const shade = $('#shade'), world = $('.scene-world');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const far = document.createElement('div'), desk = document.createElement('div');
  far.className = 'far-plane'; desk.className = 'desk-plane';
  for (const s of ['.window-wash','.back-architecture','.room-shadow']) far.append($(s));
  for (const s of ['.desk','.open-book','.brush-mark']) desk.append($(s));
  world.prepend(far, desk);
  const start = {x:241,y:386,w:155,h:92};
  const end = {x:20,y:242.5,w:372,h:430};
  const center = {x:206,y:457.5};
  let progress = 0, target = 0, frame = 0, speed = 1, mode = 'home', pendingMode = null;
  let toastTimer, lastTrigger = trigger;
  const clamp = x => Math.max(0,Math.min(1,x));
  const smooth = (a,b,x) => { const u=clamp((x-a)/(b-a)); return u*u*u*(u*(u*6-15)+10); };
  const mix = (a,b,t) => a+(b-a)*t;
  function resize(){
    const wide=innerWidth>760;
    const s=wide?Math.min(innerHeight/940,1.1):Math.min(innerWidth/412,innerHeight/915,1.3);
    fit.style.width=412*s+'px';fit.style.height=915*s+'px';phone.style.transform=`scale(${s})`;
    center.x=phone.clientWidth/2;center.y=phone.clientHeight/2;
    end.x=center.x-end.w/2;end.y=center.y-end.h/2;
    phone.style.setProperty('--card-left',end.x+'px');phone.style.setProperty('--card-top',end.y+'px');
    phone.style.setProperty('--card-rest-x',(start.x-end.x)+'px');phone.style.setProperty('--card-rest-y',(start.y-end.y)+'px');
  }
  function markMode(m){
    mode=m; phone.dataset.mode=m;
    document.querySelectorAll('[data-demo]').forEach(b=>b.classList.toggle('active',b.dataset.demo===m));
    document.querySelectorAll('[data-open]').forEach(b=>b.setAttribute('aria-expanded',String(b.dataset.open===m)));
  }
  const rows=[...detail.querySelectorAll('.task-row,.finished-line')];
  const floating=[...document.querySelectorAll('.hud .floating')];
  function render(p){
    const look=smooth(.035,.33,p), lean=smooth(.12,.55,p), trail=smooth(.22,.68,p);
    const camera=smooth(.035,.90,p), open=smooth(.19,.94,p);
    if(painting)painting.draw(look,lean,trail);
    // One virtual camera: truck toward the selected card and dolly forward.
    // Depths control parallax, rather than separate arbitrary XY motions.
    const focalLength=800,cardDepth=500,z=112*camera;
    const sourceCenter={x:start.x+start.w/2,y:start.y+start.h/2};
    const truckX=(sourceCenter.x-center.x)*cardDepth/focalLength*camera;
    const truckY=(sourceCenter.y-center.y)*cardDepth/focalLength*camera;
    for(const [layer,depth] of [[far,1500],[rig,900],[desk,600]]){
      const scale=depth/(depth-z),factor=focalLength/(depth-z);
      layer.style.transform=`translate(${-truckX*factor}px,${-truckY*factor}px) scale(${scale})`;
    }
    // The card initially follows the same projection, then expands without stretching its text.
    const cardScale=cardDepth/(cardDepth-z),cardFactor=focalLength/(cardDepth-z);
    const cx=center.x+(sourceCenter.x-center.x)*cardScale-truckX*cardFactor;
    const cy=center.y+(sourceCenter.y-center.y)*cardScale-truckY*cardFactor;
    const w=mix(start.w*cardScale,end.w,open),h=mix(start.h*cardScale,end.h,open);
    const sx=w/end.w,sy=h/end.h;
    const x=cx-w/2,y=cy-h/2;
    portal.style.transform=`translate(${x-end.x}px,${y-end.y}px) scale(${sx},${sy})`;
    const radius=mix(17,27,open);
    portal.style.borderRadius=`${radius/sx}px / ${radius/sy}px`;
    trigger.style.transform=`scale(${1/sx},${1/sy})`;
    trigger.style.opacity=1-smooth(.28,.43,p);
    detail.style.opacity=smooth(.25,.58,p);
    detail.style.transform=`scale(${1/sx},${1/sy}) translateY(${6*(1-open)}px)`;
    for(const row of rows)row.style.opacity=smooth(.40,.77,p);
    const retreat=smooth(.08,.44,p);
    for(const el of floating){
      el.style.opacity=1-retreat;el.style.transform=`translateY(${5*retreat}px)`;
      el.style.pointerEvents=p===0?'':'none';el.inert=p>0;
    }
    const focus=smooth(.20,.76,p);
    far.style.filter=`blur(${4.5*focus}px)`;
    rig.style.filter=`blur(${2.4*focus}px)`;
    desk.style.filter=`blur(${1.5*focus}px)`;
    $('.brand').style.opacity=1-.60*focus;
    shade.style.opacity=.66*focus;
    phone.dataset.progress=p.toFixed(4);
  }
  function finish(){
    frame=0;
    if(target===1){
      progress=1;phone.classList.add('tasks-open');detail.inert=false;detail.setAttribute('aria-hidden','false');
      trigger.inert=true;trigger.setAttribute('aria-expanded','true');
      detail.querySelector('[data-close]').focus({preventScroll:true});
    }else{
      progress=0;phone.classList.remove('tasks-motion','tasks-open');markMode('home');
      detail.inert=true;detail.setAttribute('aria-hidden','true');trigger.inert=false;trigger.setAttribute('aria-expanded','false');
      for(const el of [far,desk,rig,portal,trigger,detail,shade,$('.brand'),...floating])el.removeAttribute('style');
      document.querySelectorAll('.hud .floating').forEach(el=>{el.inert=false;});
      phone.dataset.progress='0';
      if(painting)painting.draw(0,0,0);
      if(pendingMode){const next=pendingMode;pendingMode=null;setMode(next);}
      else if(lastTrigger?.isConnected)lastTrigger.focus({preventScroll:true});
    }
  }
  function animateTasks(open, origin){
    if(origin)lastTrigger=origin;
    const next=open?1:0;
    if(next===target && (frame || progress===next))return;
    cancelAnimationFrame(frame);frame=0;target=next;
    document.querySelectorAll('.detail-panel').forEach(p=>p.classList.remove('active'));
    if(open){markMode('tasks');phone.classList.add('tasks-motion');}
    phone.classList.remove('tasks-open');detail.inert=true;detail.setAttribute('aria-hidden','true');trigger.inert=true;
    const from=progress;
    if(reduced.matches){progress=target;render(progress);finish();return;}
    const duration=(open?1000:850)*Math.abs(target-from)/speed;
    const began=performance.now();
    function tick(now){
      const t=clamp((now-began)/duration);progress=mix(from,target,t);render(progress);
      if(t<1)frame=requestAnimationFrame(tick);else finish();
    }
    frame=requestAnimationFrame(tick);
  }
  function setMode(m, origin){
    if(!['home','record','tasks','mentor'].includes(m))return;
    if(m==='tasks'){pendingMode=null;if(!phone.classList.contains('tasks-motion')){markMode('home');}animateTasks(true,origin);return;}
    if(progress>0 || frame){pendingMode=m==='home'?null:m;animateTasks(false);return;}
    for(const el of [rig,far,desk])el.removeAttribute('style');
    if(painting)painting.draw(0,0,0);
    markMode(m);
    document.querySelectorAll('.detail-panel').forEach(p=>p.classList.toggle('active',p.classList.contains('panel-'+m)));
  }
  function toast(msg){clearTimeout(toastTimer);$('#toast').textContent=msg;$('#toast').classList.add('show');toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),2500);}
  trigger.addEventListener('click',()=>setMode('tasks',trigger));
  document.querySelectorAll('[data-open]').forEach(b=>b.addEventListener('click',()=>setMode(b.dataset.open,b)));
  document.querySelectorAll('[data-demo]').forEach(b=>b.addEventListener('click',()=>setMode(b.dataset.demo,b)));
  document.querySelectorAll('[data-close]').forEach(b=>b.addEventListener('click',()=>setMode('home')));
  shade.addEventListener('click',()=>setMode('home'));$('#reset').addEventListener('click',()=>setMode('home'));
  $('#continueBtn').addEventListener('click',()=>toast('演示：继续学习《列表与切片》'));
  document.querySelectorAll('[data-action]').forEach(b=>b.addEventListener('click',()=>toast('演示：'+b.dataset.action)));
  document.querySelectorAll('[data-nav]').forEach(b=>b.addEventListener('click',()=>b.dataset.nav==='首页'?setMode('home'):toast('演示范围仅为首页四状态 · '+b.dataset.nav+'入口保留')));
  const series={day:{v:'42',u:'分钟',p:'10月8日 · 示例',h:[13,31,52,38,76,23,56],labs:['8','9','10','11','12','13','14']},week:{v:'5',u:'天',p:'10月5日—11日',h:[37,53,72,96,61,19,19],labs:['一','二','三','四','五','六','日']},month:{v:'18',u:'天',p:'10月 · 示例',h:[42,52,38,70,63,78,55],labs:['1','5','9','13','17','21','25']},year:{v:'126',u:'天',p:'2026年 · 示例',h:[32,47,56,65,61,81,72],labs:['四','五','六','七','八','九','十']}};
  function setRange(which){const s=series[which];if(!s)return;document.querySelectorAll('[data-range]').forEach(b=>{b.classList.toggle('on',b.dataset.range===which);b.setAttribute('aria-pressed',String(b.dataset.range===which));});$('#recordValue').textContent=s.v;$('#recordUnit').textContent=s.u;$('#recordPeriod').textContent=s.p;$('#recordBars').innerHTML=s.h.map((n,i)=>`<div class="day"><span class="bar ${i<5?'done':''} ${which==='week'&&i===4?'today':''}" style="height:${n}%"></span><label>${s.labs[i]}</label></div>`).join('');}
  document.querySelectorAll('[data-range]').forEach(b=>b.addEventListener('click',()=>setRange(b.dataset.range)));
  $('#slowToggle').addEventListener('click',e=>{speed=speed===1?.55:1;e.currentTarget.setAttribute('aria-pressed',String(speed!==1));});
  addEventListener('keydown',e=>{if(e.key==='Escape')setMode('home');if(e.altKey&&['1','2','3','4'].includes(e.key))setMode(['home','record','tasks','mentor'][+e.key-1]);});
  reduced.addEventListener('change',()=>{if(reduced.matches&&frame){cancelAnimationFrame(frame);progress=target;render(progress);finish();}});
  addEventListener('resize',()=>{resize();if(phone.classList.contains('tasks-motion'))render(progress);});
  resize();markMode('home');render(0);
  createCharacterPainting($('#characterPainting'),$('#characterFallback')).then(result=>{
    painting=result;phone.dataset.characterReady=result?'animated':'static';
    if(mode==='home'||mode==='tasks')render(progress);
  }).catch(()=>{
    phone.dataset.characterReady='static';
    $('#characterPainting').style.visibility='hidden';$('#characterFallback').hidden=false;
    document.querySelector('.guide .minor').textContent='人物动作暂时无法显示，已保留静态画面。';
  });
  window.NautilusDemo={setMode,setRange,setSpeed:n=>{speed=Math.max(.25,Math.min(2,n));},getState:()=>({mode,progress,target,animating:!!frame})};
})();
