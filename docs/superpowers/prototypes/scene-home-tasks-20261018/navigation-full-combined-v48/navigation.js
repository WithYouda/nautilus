(() => {
  const nav=document.querySelector('#navigation'),kind=new URLSearchParams(location.search).get('nav')||'combined';
  if(kind==='original')return;
  const ns='http://www.w3.org/2000/svg',shape=(name,attrs)=>{const el=document.createElementNS(ns,name);for(const[k,v]of Object.entries(attrs))el.setAttribute(k,v);return el};
  nav.dataset.navStyle=kind;
  nav.querySelector(':scope > rect').remove();
  const background=(kind==='cut'||kind==='combined')?shape('path',{d:'M22 842H402V890L390 902H10V854Z',fill:'#FFFEFC',stroke:'#DED2C7','stroke-width':'.8'}):shape('rect',{x:0,y:834,width:412,height:81,fill:'#FFFCF8'});
  nav.prepend(background);
  nav.querySelectorAll('.nav-item').forEach((item,i)=>{
    const cx=52+77*i,icon=item.querySelector(':scope > g'),label=item.querySelector(':scope > text');
    const active=kind==='cut'?shape('path',{d:`M${cx-13} 897H${cx+15}L${cx+12} 900H${cx-16}Z`,fill:'#C63220'}):shape('path',{d:`M${cx-21} 846H${cx+29}V891L${cx+21} 899H${cx-29}V854Z`,fill:'#F5E6DC'});
    active.classList.add('nav-selection');active.setAttribute('pointer-events','none');item.prepend(active);
    if(kind==='combined'){
      const underline=shape('path',{d:`M${cx-13} 897H${cx+15}L${cx+12} 900H${cx-16}Z`,fill:'#C63220','pointer-events':'none'});
      underline.classList.add('nav-selection','nav-underline');item.append(underline);
    }
    icon.classList.add('nav-icon');icon.setAttribute('transform',`translate(${cx-10.5} 849) scale(1.05)`);icon.setAttribute('stroke-linejoin','miter');
    label.classList.add('nav-label');label.setAttribute('y','891');
  });
})();
