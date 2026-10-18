(() => {
  const $ = s => document.querySelector(s);
  const phone = $('#phone'), fit = $('#fit'), portal = $('#todayPortal');
  const trigger = $('#todayTrigger'), detail = $('#todayDetail');
  const rig = $('#characterRig'), arm = $('#armPivot'), hand = $('#handAnchor');
  const shade = $('#shade'), world = $('.scene-world');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const far = document.createElement('div'), desk = document.createElement('div');
  far.className = 'far-plane'; desk.className = 'desk-plane';
  for (const s of ['.window-wash','.back-architecture','.room-shadow']) far.append($(s));
  for (const s of ['.desk','.open-book','.brush-mark']) desk.append($(s));
  world.prepend(far, desk);
  const start = {x:241,y:386,w:155,h:92};
  const end = {x:20,y:386,w:372,h:430};
  let progress = 0, target = 0, frame = 0, speed = 1, mode = 'home', pendingMode = null;
  let toastTimer, lastTrigger = trigger;
  const clamp = x => Math.max(0,Math.min(1,x));
  const smooth = (a,b,x) => { const u=clamp((x-a)/(b-a)); return u*u*(3-2*u); };
  const mix = (a,b,t) => a+(b-a)*t;
  function curve(points,p) {
    for(let i=1;i<points.length;i++) if(p<=points[i][0]) {
      const [a,va]=points[i-1],[b,vb]=points[i]; return mix(va,vb,smooth(a,b,p));
    }
    return points[points.length-1][1];
  }
  function resize(){
    const wide=innerWidth>760;
    const s=wide?Math.min(innerHeight/940,1.1):Math.min(innerWidth/412,innerHeight/915,1.3);
    fit.style.width=412*s+'px';fit.style.height=915*s+'px';phone.style.transform=`scale(${s})`;
  }
  function markMode(m){
    mode=m; phone.dataset.mode=m;
    document.querySelectorAll('[data-demo]').forEach(b=>b.classList.toggle('active',b.dataset.demo===m));
    document.querySelectorAll('[data-open]').forEach(b=>b.setAttribute('aria-expanded',String(b.dataset.open===m)));
  }
  function render(p){
    const camera=smooth(.24,.92,p), body=smooth(.06,.34,p);
    const relax=smooth(.63,1,p), open=smooth(.40,.94,p);
    // Shared timing, different distances: window barely drifts, desk approaches, arm leads.
    far.style.transform=`translate(${-6*camera}px,${-14*camera}px) scale(${1+.026*camera})`;
    desk.style.transform=`translate(${-32*camera+5*Math.sin(Math.PI*camera)}px,${-50*smooth(.30,.93,p)}px) scale(${1+.10*camera})`;
    rig.style.transform=`translate(${-14*camera+8*Math.sin(Math.PI*camera)}px,${-30*camera}px) rotate(${1.6*body-.65*relax}deg) scale(${1+.06*camera})`;
    arm.style.transform=`rotate(${curve([[0,84],[.10,83],[.29,60],[.40,68],[.73,78],[1,76]],p)}deg)`;
    const rect=phone.getBoundingClientRect(), scale=rect.width/412;
    const palm=hand.getBoundingClientRect();
    const grip={x:(palm.x-rect.x)/scale-8,y:(palm.y-rect.y)/scale-start.h+1};
    const follow=smooth(.27,.33,p)*(1-smooth(.40,.62,p));
    // The same surface stays visible from summary to detail. The first motion follows the hand.
    const fromX=mix(start.x,grip.x,follow), fromY=mix(start.y,grip.y,follow);
    const x=mix(fromX,end.x,open), y=mix(fromY,end.y,open);
    const w=mix(start.w,end.w,open), h=mix(start.h,end.h,open);
    portal.style.left=x+'px';portal.style.top=y+'px';portal.style.width=w+'px';portal.style.height=h+'px';
    const tilt=curve([[0,0],[.12,-1.6],[.29,0],[.40,-3.3],[.73,.25],[1,0]],p);
    const press=1-.018*Math.sin(Math.PI*smooth(0,.15,p));
    portal.style.transform=`rotate(${tilt}deg) scale(${p<.15?press:1})`;
    portal.style.borderRadius=mix(17,27,open)+'px';
    portal.style.boxShadow=`0 ${mix(8,16,open)}px ${mix(26,42,open)}px #1E405921`;
    trigger.style.opacity=1-smooth(.41,.59,p);
    detail.style.opacity=smooth(.49,.76,p);
    for(const row of detail.querySelectorAll('.task-row,.finished-line'))row.style.opacity=smooth(.60,.90,p);
    detail.style.transform=`translateY(${10*(1-open)}px)`;
    detail.style.width=(end.w-2)+'px';
    const retreat=smooth(.18,.53,p);
    for(const el of document.querySelectorAll('.hud .floating')){
      el.style.opacity=1-retreat;el.style.transform=`translateY(${8*retreat}px)`;
      el.style.pointerEvents=p===0?'':'none';
      el.inert=p>0;
    }
    shade.style.opacity=.42*camera;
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
      for(const el of [far,desk,rig,arm,portal,trigger,detail,shade,...document.querySelectorAll('.hud .floating')])el.removeAttribute('style');
      document.querySelectorAll('.hud .floating').forEach(el=>{el.inert=false;});
      phone.dataset.progress='0';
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
    const duration=(open?1280:1000)*Math.abs(target-from)/speed;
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
  resize();markMode('home');
  window.NautilusDemo={setMode,setRange,setSpeed:n=>{speed=Math.max(.25,Math.min(2,n));},getState:()=>({mode,progress,target,animating:!!frame})};
})();
