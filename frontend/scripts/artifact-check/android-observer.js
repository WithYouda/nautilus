// Runs only in the private checker's trusted top page. The active work stays opaque.
(() => {
  if (window !== window.top) return;
  // Verifier drafts need to survive document reload only within this verification.
  const memory = window.sessionStorage;
  Object.defineProperty(window, 'localStorage', { get: () => memory });
  let mirror;
  const live = () => document.querySelector('#root iframe[data-executed=true]') ?? document.querySelector('#root iframe');
  // Install the read endpoint before candidate scripts. The port remains in this
  // closure and the top host. Candidate messages never supply a verdict.
  function connectObserver() {
    const channel = new MessageChannel();
    const port = channel.port1, send = port.postMessage.bind(port);
    const readState = window.nautilusState.read;
    const query = Document.prototype.querySelectorAll.bind(document);
    const get = (proto, key) => Function.prototype.call.bind(Object.getOwnPropertyDescriptor(proto, key).get);
    const listSize = get(NodeList.prototype, 'length'), item = Function.prototype.call.bind(NodeList.prototype.item);
    const id = get(Element.prototype, 'id'), tagName = get(Element.prototype, 'localName');
    const attr = Function.prototype.call.bind(Element.prototype.getAttribute);
    const data = get(MessageEvent.prototype, 'data'), active = get(Document.prototype, 'activeElement');
    const put = Object.defineProperty;
    const bounds = Function.prototype.call.bind(Element.prototype.getBoundingClientRect);
    const scroll = Function.prototype.call.bind(Element.prototype.scrollIntoView);
    const contains = Function.prototype.call.bind(Node.prototype.contains);
    const hit = Document.prototype.elementFromPoint.bind(document);
    const computed = window.getComputedStyle.bind(window);
    const styleValue = Function.prototype.call.bind(CSSStyleDeclaration.prototype.getPropertyValue);
    const rectX = get(DOMRectReadOnly.prototype, 'x'), rectY = get(DOMRectReadOnly.prototype, 'y');
    const rectW = get(DOMRectReadOnly.prototype, 'width'), rectH = get(DOMRectReadOnly.prototype, 'height');
    const textOf = get(Node.prototype, 'textContent'), innerText = get(HTMLElement.prototype, 'innerText');
    const trim = Function.prototype.call.bind(String.prototype.trim);
    const input = get(HTMLInputElement.prototype, 'value'), checked = get(HTMLInputElement.prototype, 'checked');
    const inputType = get(HTMLInputElement.prototype, 'type');
    const setInput = Function.prototype.call.bind(Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set);
    const focus = Function.prototype.call.bind(HTMLElement.prototype.focus);
    const matchesSelector = Function.prototype.call.bind(Element.prototype.matches);
    const dispatch = Function.prototype.call.bind(EventTarget.prototype.dispatchEvent);
    const DOMEvent = Event;
    const textarea = get(HTMLTextAreaElement.prototype, 'value'), select = get(HTMLSelectElement.prototype, 'value');
    let intendedTarget, touchSerial = 0;
    const eventTarget = get(Event.prototype, 'target');
    window.addEventListener('click', event => {
      if (!event.isTrusted) return;
      const el = eventTarget(event);
      send({touch:{serial:++touchSerial, intended:!!intendedTarget &&
        (intendedTarget === el || contains(intendedTarget, el))}});
    }, true);
    const errorMessage = get(ErrorEvent.prototype, 'message');
    const filename = get(ErrorEvent.prototype, 'filename'), lineno = get(ErrorEvent.prototype, 'lineno');
    const colno = get(ErrorEvent.prototype, 'colno');
    window.addEventListener('error', event => {
      if (!event.isTrusted || !(event instanceof ErrorEvent)) return;
      const url = filename(event);
      const point = url.length < 128 && url.startsWith('nautilus-check://original/')
        ? {filename: url, line: lineno(event), column: colno(event)} : {};
      send({runtimeError: errorMessage(event).slice(0, 400), ...point});
    }, true);
    window.addEventListener('unhandledrejection', event => {
      if (event.isTrusted) send({runtimeError: '作品的异步操作失败'});
    }, true);
    function layout(selector) {
      const nodes = query(selector);
      if (listSize(nodes) !== 1) return null;
      const el = item(nodes,0), style = computed(el);
      if (styleValue(style,'visibility') !== 'visible') return null;
      const r = bounds(el);
      return {x:rectX(r),width:rectW(r),height:rectH(r)};
    }
    port.onmessage = event => {
      const { key, selector, first, rangeValue, relativeTo } = data(event);
      // The private verifier requests a bounded observation using DOM intrinsics
      // captured before the work runs. Only the parent chooses the assertion.
      const observation = data(event).observation;
      if (observation === 'rendered') {
        const bodies = query('body');
        const body = item(bodies, 0);
        let rendered = !!body && rectH(bounds(body)) > 0 && !!trim(innerText(body));
        const graphics = query('button,input,textarea,select,canvas,svg,img');
        for (let i = 0; !rendered && i < listSize(graphics); i++) {
          const el = item(graphics, i), rect = bounds(el);
          rendered = rectW(rect) > 0 && rectH(rect) > 0 && styleValue(computed(el),'visibility') === 'visible';
        }
        send({key, rendered});
        return;
      }
      if (observation === 'element') {
        const nodes = query(selector), count = listSize(nodes);
        if (!count || (!first && count !== 1)) { send({key, node: {count}}); return; }
        const el = item(nodes, 0), rect = bounds(el), tag = tagName(el);
        const controls = query('input:not([type=file]):not([type=password]),textarea,select');
        let controlIndex = -1;
        for (let i = 0; i < listSize(controls); i++) if (item(controls, i) === el) { controlIndex = i; break; }
        send({key, node: {count, id:id(el), name:attr(el,'name') || '', tag,
          type:tag === 'input' ? inputType(el) : null, controlIndex, text:trim(textOf(el) || ''),
          visible:rectW(rect)>0 && rectH(rect)>0 && styleValue(computed(el),'visibility')==='visible',
          enabled:!matchesSelector(el, ':disabled')}});
        return;
      }
      if (relativeTo) {
        send({key,rects:[layout(selector),layout(relativeTo)]});
        return;
      }
      const nodes = query('input:not([type=file]):not([type=password]),textarea,select');
      const fields = [];
      let focused = -1;
      for (let i = 0; i < listSize(nodes); i++) {
        const el = item(nodes, i), tag = tagName(el);
        put(fields, i, {value: [id(el), attr(el, 'name') || '',
          tag === 'input' ? input(el) : tag === 'select' ? select(el) : textarea(el), tag === 'input' ? checked(el) : null],
          configurable: true, enumerable: true});
        if (active(document) === el) focused = i;
      }
      let target = null, rangeFilled = false;
      if (selector) {
        const matches = query(selector);
        if (listSize(matches) === 1 || (first && listSize(matches) > 0)) {
          const el = item(matches, 0);
          const previouslyObserved = intendedTarget === el;
          intendedTarget = el;
          scroll(el, {block: 'center', inline: 'nearest', behavior: 'instant'});
          const rect = bounds(el), x = rectX(rect) + rectW(rect) / 2, y = rectY(rect) + rectH(rect) / 2;
          const hitNode = hit(x, y);
          if (hitNode === el || contains(el, hitNode)) target = {x, y, id: id(el), tag: tagName(el)};
          // Range fill follows Playwright's injected fill implementation (Apache-2.0).
          // The native binding requests this only after checking the hit point in the host.
          if (typeof rangeValue === 'string' && target && previouslyObserved &&
              tagName(el) === 'input' && inputType(el) === 'range' && !matchesSelector(el, ':disabled')) {
            focus(el);
            if (active(document) === el && inputType(el) === 'range' && !matchesSelector(el, ':disabled')) {
              setInput(el, rangeValue);
              if (input(el) === rangeValue) {
                dispatch(el, new DOMEvent('input', {bubbles:true, composed:true}));
                dispatch(el, new DOMEvent('change', {bubbles:true}));
                rangeFilled = true;
              }
            }
          }
        }
      }
      send({ key, state: readState(), controls: fields, focused, target, touchSerial, rangeFilled });
    };
    window.parent.postMessage({ type: 'nautilus-check-channel' }, '*', [channel.port2]);
  }
  window.checkerHead = '<script>(' + connectObserver.toString() + ')()</script>';
  const ports = new WeakMap(), errors = new WeakMap(), touches = new WeakMap();
  window.checkerTouchReceipt = () => touches.get(live()?.contentWindow) ?? null;
  window.checkerRuntimeError = () => errors.get(live()?.contentWindow)?.message ?? null;
  window.checkerRuntimeLocation = message => {
    const error = errors.get(live()?.contentWindow);
    return error && error.message.includes(message) ? error.location : null;
  };
  window.addEventListener('message', event => {
    const source = event.source;
    if (!source || ![...document.querySelectorAll('#root iframe')].some(f => f.contentWindow === source) ||
        event.origin !== 'null' || !event.ports[0] ||
        event.data?.type !== 'nautilus-check-channel' || ports.has(source)) return;
    const port = event.ports[0];
    ports.set(source, port);
    port.onmessage = reply => {
      if (live()?.contentWindow !== source) return;
      if (typeof reply.data?.runtimeError === 'string') {
        const {runtimeError, filename, line, column} = reply.data;
        errors.set(source, {message:runtimeError, location:window.sourceLocation?.(filename, line, column) ?? null});
      }
      else if (reply.data?.touch) touches.set(source, reply.data.touch);
      else window.measuredState = reply.data;
    };
  });
  window.measureLogicalState = (key, selector = null, first = false, rangeValue = null, relativeTo = null, observation = null) => {
    const port = ports.get(live()?.contentWindow);
    if (port) port.postMessage({key, selector, first, rangeValue, relativeTo, observation});
    return !!port;
  };
  window.checkerResetMirror = () => { mirror?.remove(); mirror = null; };
  window.checkerSnapshot = (html, styles) => {
    mirror?.remove();
    const source = live();
    if (!source) throw Error('作品未载入');
    mirror = document.createElement('iframe');
    mirror.setAttribute('sandbox', 'allow-same-origin'); // Scripts are disabled even for inline handlers.
    Object.assign(mirror.style, { position: 'fixed', left: '-20000px', top: '0', border: '0',
      width: source.clientWidth + 'px', height: source.clientHeight + 'px', pointerEvents: 'none' });
    document.body.appendChild(mirror);
    const doc = mirror.contentDocument;
    doc.open();
    doc.write('<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; frame-src \'none\'; form-action \'none\'; base-uri \'none\'">' + html);
    doc.close();
    for (const link of doc.querySelectorAll('link[rel~=stylesheet]')) {
      const style = doc.createElement('style');
      style.textContent = styles[link.getAttribute('href')] ?? '';
      link.replaceWith(style);
    }
    return true;
  };
  window.checkerObserve = (selector, first = false) => {
    const doc = mirror.contentDocument;
    const nodes = doc.querySelectorAll(selector);
    if (!nodes.length || (!first && nodes.length !== 1)) return { count: nodes.length };
    const el = nodes[0], rect = el.getBoundingClientRect(), css = mirror.contentWindow.getComputedStyle(el);
    const visible = rect.width > 0 && rect.height > 0 && css.visibility === 'visible';
    return { count: nodes.length, visible, enabled: !el.matches(':disabled'),
      text: el.textContent.trim(), tag: el.localName, type: el.type, id: el.id, name: el.getAttribute('name') || '',
      marker: [el.textContent.trim(), el.getAttribute('aria-label'), el.getAttribute('aria-pressed'),
        el.getAttribute('aria-selected'), el.getAttribute('class'), el.getAttribute('style'),
        el.querySelector('img')?.getAttribute('alt') ?? null, el.querySelector('svg')?.innerHTML ?? null] };
  };
  window.checkerTouchPoint = (x, y) => {
    const frame = live(), rect = frame.getBoundingClientRect();
    let py = rect.y + frame.clientTop + y;
    if (py < 0 || py >= innerHeight) window.scrollBy(0, py - innerHeight / 2);
    const next = frame.getBoundingClientRect(), px = next.x + frame.clientLeft + x;
    py = next.y + frame.clientTop + y;
    return document.elementFromPoint(px, py) === frame ? [px / innerWidth, py / innerWidth] : null;
  };
  window.checkerRendered = () => {
    const body = mirror.contentDocument.body;
    if (!body) return false;
    return (body.getBoundingClientRect().height > 0 && !!body.innerText.trim()) ||
      [...body.querySelectorAll('button,input,textarea,select,canvas,svg,img')].some(el => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && mirror.contentWindow.getComputedStyle(el).visibility === 'visible';
      });
  };
  window.checkerControlIndex = selector => {
    const doc = mirror.contentDocument, el = doc.querySelector(selector);
    const controls = [...doc.querySelectorAll('input:not([type=file]):not([type=password]),textarea,select')];
    return controls.indexOf(el);
  };
})();
