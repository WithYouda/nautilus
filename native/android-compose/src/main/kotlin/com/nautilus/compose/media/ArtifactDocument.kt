package com.nautilus.compose.media

import com.google.gson.Gson
import com.google.gson.GsonBuilder
import com.google.gson.JsonObject
import com.google.gson.Strictness

class InteractiveArtifact internal constructor(
    val title: String, val code: String, internal val spec: JsonObject, internal val height: Int,
)

/** Classifies a completed Markdown fence. The caller matches it to the published definition. */
fun parseInteractiveArtifactBlock(language: String, code: String): InteractiveArtifact? {
    if (language !in setOf("nautilus-ui", "open-generative-ui") || code.length > 256_000 ||
        code.toByteArray().size > 256_000) return null
    return try {
        val spec = GsonBuilder().setStrictness(Strictness.STRICT).create()
            .fromJson(code, JsonObject::class.java) ?: return null
        when (spec["version"]?.toString()) {
            "1" -> {
                if (code.toByteArray().size > 48_000 ||
                    listOf("title", "description", "prediction", "explanation").any {
                        spec[it]?.let { v -> v.isJsonPrimitive && v.asJsonPrimitive.isString && v.asString.isNotBlank() } != true
                    } || listOf("parameters", "derived", "panels").any { spec[it]?.isJsonArray != true } ||
                    spec["panels"].asJsonArray.size() !in 1..8) return null
                InteractiveArtifact(spec["title"].asString, code, spec, 420)
            }
            "2" -> {
                if (spec.keySet() != setOf("version","initialHeight","html","css","jsFunctions","jsExpressions") ||
                    listOf("html","css","jsFunctions").any { !spec[it].isJsonPrimitive || !spec[it].asJsonPrimitive.isString } ||
                    !spec["initialHeight"].isJsonPrimitive || !spec["initialHeight"].asJsonPrimitive.isNumber ||
                    spec["initialHeight"].asDouble !in 50.0..4000.0 || !spec["jsExpressions"].isJsonArray ||
                    spec["jsExpressions"].asJsonArray.size() > 64 ||
                    spec["jsExpressions"].asJsonArray.any { !it.isJsonPrimitive || !it.asJsonPrimitive.isString }) return null
                val html = spec["html"].asString.takeIf { it.isNotBlank() } ?: return null
                val heading = Regex("""<(title|h1|h2)\b[^>]*>(.*?)</\1\s*>""", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
                    .find(html)?.groupValues?.get(2)?.replace(Regex("<[^>]+>"), "")?.trim()?.take(200)
                val title = heading?.takeIf { it.isNotEmpty() }?.let { org.commonmark.internal.util.Escaping.unescapeString(it) }
                InteractiveArtifact(title ?: "交互作品", code, spec, spec["initialHeight"].asInt)
            }
            else -> null
        }
    } catch (_: RuntimeException) { null }
}

internal fun allowsArtifactResource(url: String): Boolean =
    url.startsWith("data:", ignoreCase = true) || url.startsWith("blob:null/")

private fun attribute(value: String) = value.replace("&","&amp;").replace("\"","&quot;").replace("<","&lt;").replace(">","&gt;")

internal fun artifactDocument(artifact: InteractiveArtifact, modules: Map<String, String>): String {
    val policy = "default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; img-src data: blob:; " +
        "font-src data:; media-src data: blob:; connect-src 'none'; worker-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'"
    val spec = artifact.spec
    val body = if (spec["version"].asInt == 2) {
        val libraries = if (modules.isEmpty()) "" else """
            <script>
            const imports = Object.fromEntries(Object.entries(${Gson().toJson(modules)}).map(([name, source]) =>
              [name, URL.createObjectURL(new Blob([source], {type:'text/javascript'}))]));
            const map = document.createElement('script');
            map.type = 'importmap';
            map.textContent = JSON.stringify({imports});
            document.head.appendChild(map);
            </script>
        """.trimIndent()
        val expressions = spec["jsExpressions"].asJsonArray.joinToString("\n;\n") { it.asString }
        """$libraries<style>${spec["css"].asString}</style></head><body>${spec["html"].asString}
            <script>${spec["jsFunctions"].asString}</script><script>$expressions</script>"""
    } else "</head><body><main></main><script>const spec = ${Gson().toJson(spec)};\n$lessonRenderer</script>"

    val child = """<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="$policy">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <style>:root{color-scheme:light;background:Canvas}body{font:16px system-ui;color:#20394a}input,button{font:inherit}input[type=range]{max-width:100%}</style>
        <script>
        for (const name of ['RTCPeerConnection','webkitRTCPeerConnection'])
          Object.defineProperty(window,name,{value:undefined,configurable:false});
        let state=null;
        window.nautilusState=Object.freeze({read:()=>structuredClone(state),write:value=>{state=structuredClone(value)}});
        </script>$body
        <script>
        (() => {
          let frame = 0, previous = 0, down, tap;
          function measure() {
            frame = 0;
            const body = document.body, rect = body.getBoundingClientRect();
            const extent = rect.top + scrollY + Math.max(body.scrollHeight, rect.height) +
              (parseFloat(getComputedStyle(body).marginBottom) || 0);
            const height = Math.min(3000, Math.max(120, Math.ceil(extent)));
            if (height !== previous) {
              previous = height;
              parent.postMessage({type:'nautilus-artifact-height', height}, '*');
            }
          }
          function schedule() { if (!frame) frame = requestAnimationFrame(measure); }
          new ResizeObserver(schedule).observe(document.body);
          new MutationObserver(schedule).observe(document.body, {subtree:true, attributes:true, childList:true, characterData:true});
          addEventListener('load', schedule, true);
          schedule();
          const controls = 'button,input,select,textarea,a,label,[role=button],[role=slider]';
          addEventListener('pointerdown', e => {
            down = e.isTrusted && e.isPrimary && !e.composedPath().some(n => n.matches?.(controls)) ?
              [e.clientX, e.clientY, performance.now()] : null;
            if (!down) tap = null;
          }, true);
          addEventListener('pointercancel', () => { down = tap = null; }, true);
          addEventListener('pointerup', e => {
            const now = performance.now();
            if (!down || !e.isTrusted || now-down[2] > 350 ||
                Math.hypot(e.clientX-down[0],e.clientY-down[1]) > 12) { down = tap = null; return; }
            if (tap && now-tap[2] < 330 && Math.hypot(e.clientX-tap[0],e.clientY-tap[1]) < 32) {
              parent.postMessage({type:'nautilus-artifact-double-tap'}, '*'); tap = null;
            } else tap = [e.clientX,e.clientY,now];
            down = null;
          }, true);
        })();
        </script></body></html>"""
    return """<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
        <style>html,body,iframe{margin:0;border:0;width:100%;height:100%;display:block;background:transparent}</style>
        <iframe sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="${attribute(child)}"></iframe>
        <script>
        const child = document.querySelector('iframe');
        addEventListener('message', ({source,origin,data}) => {
          if (source !== child.contentWindow || origin !== 'null' || !data) return;
          if (data.type === 'nautilus-artifact-height' && Number.isInteger(data.height) && data.height >= 120 && data.height <= 3000)
            NautilusArtifact.reportHeight(data.height);
          if (data.type === 'nautilus-artifact-double-tap') NautilusArtifact.onDoubleTap();
        });
        </script>"""
}

// V1 is a declarative format. Write its labels with textContent and evaluate only its defined operators.
private val lessonRenderer = """
    const root = document.querySelector('main');
    function add(parent, tag, text='') {
      const node = document.createElement(tag);
      node.textContent = text;
      parent.appendChild(node);
      return node;
    }
    const values = Object.create(null), selections = Object.create(null);
    function evaluate(e) {
      if (typeof e === 'number') return e;
      if (typeof e === 'string') return values[e];
      const [op,...terms] = e, a = terms.map(evaluate);
      if (!a.every(Number.isFinite)) return NaN;
      switch(op) {
        case 'add': return a.reduce((x,y)=>x+y,0);
        case 'sub': return a[0]-a[1];
        case 'mul': return a.reduce((x,y)=>x*y,1);
        case 'div': return a[0]/a[1];
        case 'ln': return Math.log(a[0]);
        default: return ['pow','abs','max','min','sqrt','exp','sin','cos'].includes(op) ? Math[op](...a) : NaN;
      }
    }
    const format = (n,d=2) => Number.isFinite(n) ? Number(n.toFixed(d)).toLocaleString('zh-CN') : '不可计算';
    add(root,'p',spec.description);
    add(root,'label',spec.prediction).appendChild(document.createElement('textarea'));
    for (const p of spec.parameters) {
      const row=add(root,'p'), label=add(row,'label',p.label+' ');
      const input=add(label,'input'), output=add(row,'output');
      input.type='range'; input.min=p.min; input.max=p.max; input.step=p.step; input.value=p.initial;
      values[p.id]=p.initial; output.value=p.initial+(p.unit||'');
      input.oninput=()=>{ values[p.id]=+input.value; output.value=input.value+(p.unit||''); draw(); };
    }
    const panels=add(root,'section');
    function draw() {
      panels.replaceChildren();
      for(const d of spec.derived) values[d.id]=evaluate(d.expression);
      for(const p of spec.panels) {
        const group=add(panels,'section'); add(group,'h3',p.title);
        if(p.type==='metric') add(group,'output',format(evaluate(p.expression),p.digits)+(p.unit||''));
        if(p.type==='bars') {
          const numbers=p.items.map(i=>evaluate(i.expression)), finite=numbers.filter(Number.isFinite);
          const low=Math.min(0,...finite), high=Math.max(0,p.unit==='%'?100:0,...finite);
          p.items.forEach((item,i)=>{
            const row=add(group,'div',item.label+' '+format(numbers[i])+(p.unit||''));
            const track=add(row,'div'), bar=add(track,'div'), span=(high-low)||1;
            track.style.background='#edf1f5'; bar.style.background='#275c80'; bar.style.height='8px';
            bar.style.marginLeft=100*(Math.min(numbers[i],0)-low)/span+'%';
            bar.style.width=100*Math.abs(numbers[i])/span+'%';
          });
        }
        if(p.type==='steps') {
          const n=selections[p.id]||0, item=p.items[n];
          add(group,'b',item.title); add(group,'p',item.text);
          if(item.values) item.values.forEach((v,i)=>add(group,item.highlight?.includes(i)?'mark':'span',v+' '));
          const prev=add(group,'button','上一步'), next=add(group,'button','下一步');
          prev.disabled=n===0; next.disabled=n===p.items.length-1;
          prev.onclick=()=>{selections[p.id]=n-1;draw()}; next.onclick=()=>{selections[p.id]=n+1;draw()};
        }
        if(p.type==='choice') {
          add(group,'p',p.question);
          p.options.forEach((o,i)=>{ add(group,'button',o.label).onclick=()=>{selections[p.id]=i;draw()}; });
          if(p.id in selections) add(group,'p',p.options[selections[p.id]].feedback);
        }
        if(p.type==='curve') {
          const prior=values.x;
          const curves=p.series.map(s=>Array.from({length:81},(_,i)=>{
            values.x=p.x_min+(p.x_max-p.x_min)*i/80;return evaluate(s.expression);
          }));
          values.x=prior;
          const ys=curves.flat().filter(Number.isFinite), low=Math.min(0,...ys), span=Math.max(0,...ys)-low||1;
          const c=add(group,'canvas'); c.width=600; c.height=200; c.style.width='100%';
          const ctx=c.getContext('2d');
          curves.forEach((points,k)=>{ctx.beginPath();ctx.strokeStyle=['#275c80','#c64430','#69549c','#367b5b'][k];
            let gap=true;points.forEach((v,i)=>{if(!Number.isFinite(v)){gap=true;return}
              const x=i*7.5,y=195-190*(v-low)/span; if(gap)ctx.moveTo(x,y);else ctx.lineTo(x,y);gap=false;});ctx.stroke();
          });
          add(group,'small',p.x_label+' · '+p.y_label+' · '+p.series.map(s=>s.label).join(' / '));
        }
      }
    }
    draw();add(root,'label',spec.explanation).appendChild(document.createElement('textarea'));
""".trimIndent()
