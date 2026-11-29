// Rasterize the visible row so text, icons and their background dissolve together.
async function snapshotDeletedRow(element:HTMLElement, width:number, height:number, scale:number) {
  const clone = element.cloneNode(true) as HTMLElement;
  const originals = [element, ...element.querySelectorAll("*")];
  const copies = [clone, ...clone.querySelectorAll("*")];
  originals.forEach((node, i) => {
    const css = getComputedStyle(node);
    const copy = copies[i] as HTMLElement | SVGElement;
    for (const key of css) copy.style.setProperty(key, css.getPropertyValue(key));
    copy.style.animation = "none";
    copy.style.transition = "none";
    copy.removeAttribute("id");
  });
  Object.assign(clone.style, {position:"relative", inset:"auto", transform:"none", margin:"0", width:width+"px", height:height+"px"});
  // Render inherited paper beneath transparent rows, confined to their rounded silhouette.
  const paper = document.createElement("div");
  for (let parent = clone.style.backgroundColor === "rgba(0, 0, 0, 0)" ? element.parentElement : null; parent; parent = parent.parentElement) {
    const color = getComputedStyle(parent).backgroundColor;
    if (color !== "rgba(0, 0, 0, 0)" && color !== "transparent") { paper.style.backgroundColor = color; break; }
  }
  Object.assign(paper.style, {width:width+"px", height:height+"px", overflow:"hidden", borderRadius:clone.style.borderRadius});
  paper.append(clone);
  const bitmap = document.createElement("canvas");
  bitmap.width = Math.ceil(width * scale);
  bitmap.height = Math.ceil(height * scale);
  const markup = new XMLSerializer().serializeToString(paper);
  const source = new Image();
  source.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${bitmap.width}" height="${bitmap.height}" viewBox="0 0 ${width} ${height}"><foreignObject width="${width}" height="${height}">${markup}</foreignObject></svg>`);
  await source.decode();
  bitmap.getContext("2d", {willReadFrequently:true})!.drawImage(source, 0, 0);
  return bitmap;
}


export async function dissolveElement(row:HTMLElement, speed=Number(getComputedStyle(document.documentElement).getPropertyValue("--study-delete-speed")) || 1.5):Promise<void> {
  if (!row.isConnected || row.hasAttribute("data-dissolving")) return;
  row.dataset.dissolving = "";
  const previous={inert:row.inert, visibility:row.style.visibility, clip:row.style.clipPath};
  row.inert = true;
  speed = Math.max(0.5,Math.min(3,speed));
  const bounds = row.getBoundingClientRect();
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let overlay:HTMLCanvasElement|undefined;
  try {
    if (reduced.matches || document.hidden || !bounds.width || !bounds.height) return;
    const scale = Math.min(2, window.devicePixelRatio || 1);
    const bitmap = await snapshotDeletedRow(row, bounds.width, bounds.height, scale);
    if (!row.isConnected || document.hidden || reduced.matches) return;
    const {width, height} = bitmap;
    const pixels = bitmap.getContext("2d")!.getImageData(0, 0, width, height).data;
    const step = Math.max(2, Math.ceil(Math.sqrt(width * height / 12000)));
    const particles: {sx:number;sy:number;w:number;h:number;delay:number;life:number;vx:number;vy:number;ax:number;ay:number;phase:number}[] = [];
    for (let sy = 0; sy < height; sy += step) {
      for (let sx = 0; sx < width; sx += step) {
        const w = Math.min(step, width - sx), h = Math.min(step, height - sy);
        let visible = false;
        for (let y = sy; y < sy+h && !visible; y++) {
          for (let x = sx; x < sx+w; x++) if (pixels[4*(y*width+x)+3]) { visible = true; break; }
        }
        if (visible) particles.push({sx,sy,w,h,delay:520*sx/width+180*Math.random(),life:1100+300*Math.random(),
          vx:12+26*Math.random(),vy:-12+20*Math.random(),ax:35+50*Math.random(),ay:-38+26*Math.random(),phase:Math.random()*Math.PI*2});
      }
    }
    const pad = 180;
    const canvas=overlay=document.createElement("canvas");
    canvas.className = "delete-dust";
    canvas.setAttribute("aria-hidden","true");
    canvas.width = width + Math.ceil(2*pad*scale);
    canvas.height = height + Math.ceil(2*pad*scale);
    canvas.style.width = canvas.width/scale + "px";
    canvas.style.height = canvas.height/scale + "px";
    const ctx = canvas.getContext("2d")!;
    ctx.setTransform(scale,0,0,scale,0,0);
    const layer=row.closest("dialog[open]") || document.body;
    Object.assign(canvas.style,{position:"fixed",inset:"auto",left:"0",top:"0",pointerEvents:"none",zIndex:"2147483646"});
    function align() {
      const target=row.getBoundingClientRect();
      canvas.style.transform=`translate(${target.left-pad}px,${target.top-pad}px)`;
    }
    align();
    layer.append(canvas);
    await new Promise<void>(resolve => {
      const start = performance.now();
      let frame=0;
      function finish() {
        cancelAnimationFrame(frame);
        document.removeEventListener("visibilitychange", finish);
        reduced.removeEventListener("change", finish);
        resolve();
      }
      function draw(now:number) {
        const ms = Math.max(0, now-start) * speed;
        if (ms >= 2100 || !row.isConnected || !row.getClientRects().length) {finish(); return;}
        align();
        ctx.clearRect(0,0,canvas.width/scale,canvas.height/scale);
        // Keep the untouched portion native, including its translucent backdrop and font rasterization.
        const untouched = Math.min(width, Math.ceil((ms/520)*width/step)*step);
        ctx.globalAlpha = 1;
        if (untouched >= width) row.style.visibility = "hidden";
        else if (untouched > 0) row.style.clipPath = `inset(-32px -32px -32px ${untouched/scale}px)`;
        for (const p of particles) {
          if (p.sx >= untouched) continue;
          const age = Math.max(0, ms-p.delay);
          if (age >= p.life) continue;
          const u = age/p.life, t = age/1000, size = 1-.65*u;
          const dx = p.vx*t + p.ax*t*t, dy = p.vy*t + p.ay*t*t + Math.sin(5*t+p.phase)*7*t;
          ctx.globalAlpha = 1-Math.pow(u,1.6);
          ctx.drawImage(bitmap,p.sx,p.sy,p.w,p.h,pad+(p.sx+p.w*(1-size)/2)/scale+dx,pad+(p.sy+p.h*(1-size)/2)/scale+dy,p.w*size/scale,p.h*size/scale);
        }
        frame = requestAnimationFrame(draw);
      }
      document.addEventListener("visibilitychange", finish);
      reduced.addEventListener("change", finish);
      frame = requestAnimationFrame(draw);
    });
  } catch (error) {
    console.warn("Unable to draw deletion effect", error);
  } finally {
    overlay?.remove();
    row.style.visibility=previous.visibility;row.style.clipPath=previous.clip;row.inert=previous.inert;
    delete row.dataset.dissolving;
  }
}
