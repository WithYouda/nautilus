const LOCKED_C1_PHYSICS = {
  baseY: 2.1,
  thickScale: 12,
  btnZ: 24,
  maxRx: 11.5,
  maxRy: 12.5,
  pressScale: 0.978,
  stiffness: 0.072,
  damping: 0.24,
  restO: 0.66,
  activeO: 1.0,
};
const RECORDS_PHYSICS = {
  baseY: 2.2,
  thickScale: 11,
  btnZ: 16,
  maxRx: 10.5,
  maxRy: 11.5,
  pressScale: 0.985,
  stiffness: 0.072,
  damping: 0.24,
  restO: 0.48,
  activeO: 0.72,
};

type StyledNode = HTMLElement | SVGElement;

// These are the controller's own values, kept independently of CSSOM serialization.
function springOutputs() {
  const inline = new Map<StyledNode, Map<string, string>>();
  const attrs = new Map<SVGElement, Map<string, { value: string; original: string | null }>>();
  function style(el: StyledNode | null, name: 'transform' | 'opacity' | 'transform-origin', value: string) {
    if (!el) return;
    let props = inline.get(el);
    if (!props) inline.set(el, (props = new Map()));
    if (props.get(name) === value) return;
    props.set(name, value);
    el.style.setProperty(name, value);
  }
  function attr(el: SVGElement | undefined, name: string, value: string) {
    if (!el) return;
    let props = attrs.get(el);
    if (!props) attrs.set(el, (props = new Map()));
    const prior = props.get(name);
    if (prior?.value === value) return;
    if (prior) prior.value = value;
    else props.set(name, { original: el.getAttribute(name), value });
    el.setAttribute(name, value);
  }
  function clear() {
    for (const [el, props] of inline) for (const name of props.keys()) el.style.removeProperty(name);
    for (const [el, props] of attrs) {
      for (const [name, { original }] of props) {
        if (original === null) el.removeAttribute(name);
        else el.setAttribute(name, original);
      }
    }
    inline.clear();
    attrs.clear();
  }
  return { style, attr, clear };
}

type Outputs = ReturnType<typeof springOutputs>;
type Point = { x: number; y: number };

function cacheProjector(host: HTMLElement) {
  const svg = host.querySelector<SVGSVGElement>('[data-proj-svg]');
  const rim = host.querySelector<SVGPolygonElement>('.rim-core');
  const rimSvg = rim?.ownerSVGElement;
  const unit = rim?.closest<HTMLElement>('.holo-unit');
  if (!svg || !rim || !rimSvg || !unit) return null;
  const roles = new Map(Array.from(svg.querySelectorAll<SVGElement>('[data-role]'), el => [el.dataset.role!, el]));
  return { svg, rim, rimSvg, unit, roles };
}
type Projector = NonNullable<ReturnType<typeof cacheProjector>>;

// Read the two live coordinate systems together, even if the previous viewport was a
// different size. Undo the button's current launch/hover pose and spring translation
// before caching the rim vertices. Both SVGs share the card perspective.
function readProjection(p: Projector, btnX: number, btnY: number) {
  const plane = p.svg.getScreenCTM(), world = p.rim.getScreenCTM();
  if (!plane || !world || p.rim.points.length !== 4) return null;
  const screen = getComputedStyle(p.svg), laser = getComputedStyle(p.rimSvg), unit = getComputedStyle(p.unit);
  const width = parseFloat(screen.width), height = parseFloat(screen.height);
  const rw = parseFloat(laser.width), rh = parseFloat(laser.height);
  if (!(width > 0 && height > 0 && rw > 0 && rh > 0)) return null;
  const view = p.svg.viewBox.baseVal, rimView = p.rimSvg.viewBox.baseVal;
  const [ox, oy] = unit.transformOrigin.split(' ').map(parseFloat);
  const motion = new DOMMatrix().translate(ox, oy)
    .multiply(unit.transform === 'none' ? new DOMMatrix() : new DOMMatrix(unit.transform)).translate(-ox, -oy);
  const rimScale = new DOMMatrix().scale(rw / rimView.width, rh / rimView.height).translate(-rimView.x, -rimView.y);
  const base = new DOMMatrix().translate(-btnX, -btnY)
    .scale(width / view.width, height / view.height).translate(-view.x, -view.y)
    .multiply(plane.inverse().multiply(world)).multiply(rimScale.inverse()).multiply(motion.inverse());
  const points = Array.from(p.rim.points, point => base.transformPoint(rimScale.transformPoint(point)));
  const pivot = base.transformPoint(new DOMPoint(ox, oy));
  const boot = p.unit.getAnimations().find(a => a instanceof CSSAnimation && a.animationName.includes('materialize'));
  const timing = boot?.effect?.getComputedTiming();
  const launch = timing && typeof timing.duration === 'number' && timing.duration > 0
    ? { start: Number(document.timeline.currentTime) - Number(timing.localTime) + (timing.delay ?? 0), duration: timing.duration }
    : null;
  return { width, height, points, pivot, launch };
}
type ProjectionGeometry = NonNullable<ReturnType<typeof readProjection>>;

// Same cubic-bezier(.18,.92,.28,1) used between the three materialization keys.
function launchEase(x: number) {
  let lo = 0, hi = 1;
  for (let i = 0; i < 12; i++) {
    const t = (lo + hi) / 2, u = 1 - t;
    if (3 * u * u * t * .18 + 3 * u * t * t * .28 + t * t * t < x) lo = t;
    else hi = t;
  }
  const t = (lo + hi) / 2, u = 1 - t;
  return 3 * u * u * t * .92 + 3 * u * t * t + t * t * t;
}

function projectedCorners(g: ProjectionGeometry, x: number, y: number, now: number): Point[] {
  const phase = g.launch ? Math.max(0, (now - g.launch.start) / g.launch.duration) : 1;
  if (phase >= 1) {
    // At idle the independent 3.6s CSS float travels 0..-1.8px. Its midpoint
    // keeps the live tips within 0.9px without waking JS just for that animation.
    return g.points.map(p => ({ x: p.x + x, y: p.y + y - .9 }));
  }
  const early = phase < .48;
  const progress = launchEase(early ? phase / .48 : (phase - .48) / .52);
  const sx = early ? .84 + .18 * progress : 1.02 - .02 * progress;
  const sy = early ? .24 + .80 * progress : 1.04 - .04 * progress;
  const lift = early ? 12 - 14 * progress : -2 + 2 * progress;
  return g.points.map(p => ({
    x: g.pivot.x + (p.x - g.pivot.x) * sx + x,
    y: g.pivot.y + (p.y - g.pivot.y) * sy + y + lift,
  }));
}

function drawProjection(p: Projector, g: ProjectionGeometry, points: Point[], maxEdgeX: number, out: Outputs) {
  const [tl, tr, br, bl] = points;
  const yE = g.height - 1.6, span = br.x - bl.x;
  const inset = Math.max(15, span * .18);
  const xER = Math.min(maxEdgeX - 3.5, br.x - inset);
  let xEL = Math.max(bl.x + inset, xER - Math.max(54, span * .6));
  if (xEL > xER - 34) xEL = Math.max(bl.x + 8, xER - 44);
  const xEM = (xEL + xER) / 2;
  const emitter = (t: number) => xEL + (xER - xEL) * t;
  const xy = (x: number, y: number) => x.toFixed(1) + ',' + y.toFixed(1);
  const set = (role: string, key: string, value: number | string) =>
    out.attr(p.roles.get(role), key, typeof value === 'number' ? value.toFixed(1) : value);
  const line = (role: string, x1: number, y1: number, x2: number, y2: number) => {
    set(role, 'x1', x1); set(role, 'y1', y1); set(role, 'x2', x2); set(role, 'y2', y2);
  };
  const filter = (role: string, left: number, top: number, right: number, bottom: number, pad: number) => {
    set(role, 'x', left - pad); set(role, 'y', top - pad);
    set(role, 'width', right - left + 2 * pad); set(role, 'height', bottom - top + 2 * pad);
  };
  out.attr(p.svg, 'viewBox', `0 0 ${g.width} ${g.height}`);
  const front = [xy(xEL, yE), xy(bl.x, bl.y), xy(br.x, br.y), xy(xER, yE)].join(' ');
  const rear = [xy(xEL, yE), xy(bl.x, bl.y), xy(tl.x, tl.y), xy(tr.x, tr.y), xy(br.x, br.y), xy(xER, yE)].join(' ');
  set('cone-soft', 'points', rear); set('cone-core', 'points', front); set('cone-clip-poly', 'points', front);
  out.style(p.roles.get('beam-group') ?? null, 'transform-origin', `${xEM.toFixed(1)}px ${yE.toFixed(1)}px`);
  line('ray-left', xEL, yE, bl.x, bl.y); line('ray-right', xER, yE, br.x, br.y);
  line('ray-tl', xEL, yE, tl.x, tl.y); line('ray-tr', xER, yE, tr.x, tr.y);
  for (const [i, t] of [.24, .5, .76].entries()) line('ray-s' + (i + 1), emitter(t), yE, bl.x + span * t, bl.y);
  set('card-spill', 'cx', xEM); set('card-spill', 'cy', yE - 3);
  for (const role of ['wave-1', 'wave-2', 'wave-3']) line(role, bl.x - 4, yE - 1, br.x + 4, yE - 1);
  for (const [i, t] of [.36, .66, .18].entries()) {
    set('photon-' + (i + 1), 'cx', emitter(t)); set('photon-' + (i + 1), 'cy', yE - 2);
  }
  line('e3-groove', xEL - 2, yE, xER + 2, yE);
  line('emitter-lens-l', xEL, yE - .3, xEM, yE - .3);
  line('emitter-lens-r', xEM, yE - .3, xER, yE - .3);
  line('e3-core', emitter(.18), yE - .3, emitter(.82), yE - .3);
  filter('filter-card-spill', xEM - 48, yE - 21, xEM + 48, yE + 15, 10.5);
  filter('filter-cone-soft', Math.min(xEL, ...points.map(pt => pt.x)), Math.min(yE, ...points.map(pt => pt.y)),
    Math.max(xER, ...points.map(pt => pt.x)), Math.max(yE, ...points.map(pt => pt.y)), 10.5);
  filter('filter-ray-left', Math.min(xEL, bl.x), Math.min(yE, bl.y), Math.max(xEL, bl.x), Math.max(yE, bl.y), 7.5);
  filter('filter-ray-right', Math.min(xER, br.x), Math.min(yE, br.y), Math.max(xER, br.x), Math.max(yE, br.y), 7.5);
}
const adjust = (v: number, fromMin: number, fromMax: number, toMin: number, toMax: number) =>
  toMin + ((toMax - toMin) * (v - fromMin)) / (fromMax - fromMin);
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const DEG2RAD = Math.PI / 180;

export function createHoloCardPhysics(sensorEl: HTMLElement, cardEl: HTMLElement, originPctX: number) {
  const controller = new AbortController();
  const { signal } = controller;
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const kind = cardEl.dataset.phys;
  const isRecords = kind === 'records';

  const cfg = isRecords ? RECORDS_PHYSICS : LOCKED_C1_PHYSICS;
  const hitPadEl = sensorEl.querySelector('.expanded-hit-pad, .set-expanded-hit-pad');
  const state: Record<string, number> = {
    rx: 0,
    ry: 0,
    px: 50,
    py: 50,
    bx: 50,
    by: 50,
    o: 0,
    ps: 1,
    shk: 1,
    vrx: 0,
    vry: 0,
    vpx: 0,
    vpy: 0,
    vbx: 0,
    vby: 0,
    vo: 0,
    vps: 0,
    vshk: 0,
  };
  const target: Record<string, number> = {
    rx: 0,
    ry: 0,
    px: 50,
    py: 50,
    bx: 50,
    by: 50,
    o: 0,
    ps: 1,
    shk: 1,
  };
  let rafId: number | null = null,
    isPointerInside = false,
    isPressed = false,
    activePointerId: number | null = null,
    pressDownX = 0,
    pressDownY = 0,
    pressDownTime = 0,
    didDragOrHold = false,
    suppressClickUntil = 0,
    pressOnTitleButton = false,
    capturedPointer = false,
    sweepToken = 0;

  const isExpanded = () =>
    isRecords ? sensorEl.classList.contains('is-active') : cardEl.classList.contains('is-selected');

  const outputs = springOutputs();
  const themeHost = cardEl.closest<HTMLElement>('[data-nautilus-theme]') ?? document.documentElement;
  let projector: Projector | null = null, geometry: ProjectionGeometry | null = null;
  let parallax: HTMLElement | null = null, umbra: SVGElement | null = null;
  let extrusion: Array<SVGElement | null> = [];
  let inks: HTMLElement[] = [], linear: { ink: HTMLElement; factor: number; travel: number[] }[] = [];
  let glare: HTMLElement | null = null, drawerSheen: HTMLElement | null = null, drawerGlare: HTMLElement | null = null;
  let drawerCoating: HTMLElement | null = null;
  let night = false, width = 0, height = 0, drawerWidth = 0, drawerHeight = 0;
  let btnX = 0, btnY = 0;
  let measured = false;
  let sensorRect: DOMRect | null = null;
  let sensorIsMoving = false;
  const stationarySensor = hitPadEl ?? sensorEl;

  function cacheMaterial() {
    night = themeHost.dataset.nautilusTheme === 'night';
    linear = [...inks.filter(el => el !== glare), ...(drawerSheen ? [drawerSheen] : [])].map(ink => {
      const css = getComputedStyle(ink);
      const size = Number(css.getPropertyValue('--mat-size'));
      return {
        ink,
        // CSS percentage positions are relative to (container - image). The
        // translate percentage below is relative to the oversized image itself.
        factor: (1 - size) / size,
        travel: css.getPropertyValue('--mat-travel').trim().split(/\s+/).map(Number),
      };
    });
  }
  function bindLeaves() {
    observer.disconnect();
    const drawer = cardEl.querySelector<HTMLElement>('.rec-drawer-bg');
    if (drawer && drawer !== drawerCoating?.parentElement) {
      drawerCoating?.remove();
      // Both original background images share a single opacity; their motion
      // differs, so paint them on separate leaves inside that same opacity group.
      drawerCoating = document.createElement('i');
      drawerCoating.className = 'drawer-coating';
      drawerGlare = document.createElement('i');
      drawerGlare.className = 'drawer-glare';
      drawerSheen = document.createElement('i');
      drawerSheen.className = 'drawer-sheen';
      drawerCoating.append(drawerGlare, drawerSheen);
      drawer.append(drawerCoating);
    } else if (!drawer) {
      drawerCoating?.remove();
      drawerCoating = drawerGlare = drawerSheen = null;
    }
    const host = cardEl.querySelector<HTMLElement>('[data-rec-drawer]') ?? cardEl;
    projector = cacheProjector(host);
    const nextParallax = host.querySelector<HTMLElement>('.holo-parallax-wrap');
    if (nextParallax !== parallax) btnX = btnY = 0;
    parallax = nextParallax;
    umbra = cardEl.querySelector('.shadow-umbra');
    extrusion = ['.thick-l3', '.thick-l2', '.thick-l1'].map(selector => cardEl.querySelector(selector));
    inks = Array.from(cardEl.querySelectorAll<HTMLElement>('.mat-ink'));
    glare = cardEl.querySelector('.mat-glare .mat-ink');
    geometry = null;
    observer.observe(cardEl);
    if (host !== cardEl) observer.observe(host);
    if (projector) observer.observe(projector.unit);
    if (drawerCoating) observer.observe(drawerCoating);
    measured = false;
  }

  function readGeometry() {
    // Called from a resize delivery with current layout, before updating any
    // transforms, viewBox or filter regions. No reads in the spring/drag loop.
    if (!measured) cacheMaterial();
    geometry = projector ? readProjection(projector, btnX, btnY) : null;
    const face = glare?.parentElement;
    if (face) {
      const css = getComputedStyle(face);
      width = parseFloat(css.width); height = parseFloat(css.height);
    }
    if (drawerCoating) {
      const css = getComputedStyle(drawerCoating);
      drawerWidth = parseFloat(css.width); drawerHeight = parseFloat(css.height);
    }
    sensorRect = stationarySensor.getBoundingClientRect();
    measured = true;
  }

  function moveGlare(el: HTMLElement | null, w: number, h: number, yPercent: number) {
    if (!el || !w || !h) return;
    const x = state.px * w / 100, y = yPercent * h / 100;
    // The original CSS circle ended at the farthest corner from the pointer.
    const r = Math.hypot(Math.max(x, w - x), Math.max(y, h - y));
    outputs.style(el, 'transform', `translate3d(${(x - r).toFixed(2)}px,${(y - r).toFixed(2)}px,0) scale(${(2 * r / w).toFixed(5)})`);
  }
  function paint(now = Number(document.timeline.currentTime)) {
    if (!measured) return;
    const sRx = Math.sin(state.rx * DEG2RAD), sRy = Math.sin(state.ry * DEG2RAD);
    outputs.style(cardEl, 'transform', `perspective(900px) rotateX(${state.rx.toFixed(2)}deg) rotateY(${state.ry.toFixed(2)}deg) scale(${state.ps.toFixed(4)})`);
    const ex = -sRy * cfg.thickScale, ey = cfg.baseY + sRx * cfg.thickScale;
    extrusion.forEach((el, i) => {
      const k = [1, .66, .33][i];
      outputs.style(el, 'transform', `translate(${(ex * k).toFixed(2)}px,${(ey * k).toFixed(2)}px)`);
    });
    outputs.style(umbra, 'transform', `translate(${(-state.ry * 1.05 * .62).toFixed(2)}px,${(10 * state.shk + state.rx * .95 * .5).toFixed(2)}px)`);
    btnX = Number((sRy * cfg.btnZ * state.shk).toFixed(2));
    btnY = Number((-sRx * cfg.btnZ * state.shk).toFixed(2));
    outputs.style(parallax, 'transform', `translate3d(${btnX}px,${btnY}px,0)`);
    for (const { ink, factor, travel: [mx, ox, my, oy] } of linear) {
      const dx = factor * (state.bx * mx - ox), dy = factor * (state.by * my - oy);
      outputs.style(ink, 'transform', `translate3d(${dx.toFixed(3)}%,${dy.toFixed(3)}%,0)`);
    }
    moveGlare(glare, width, height, state.py);
    if (!night) moveGlare(drawerGlare, drawerWidth, drawerHeight, state.py - 60);
    for (const ink of inks) outputs.style(ink, 'opacity', state.o.toFixed(3));
    outputs.style(drawerCoating, 'opacity', (state.o * (night ? .26 : .48)).toFixed(3));
    if (projector && geometry) {
      const maxEdgeX = isRecords ? geometry.width - 14 : geometry.width * (kind === 'profile' ? 355 : 339) / 380;
      drawProjection(projector, geometry, projectedCorners(geometry, btnX, btnY, now), maxEdgeX, outputs);
    }
  }

  function resetImmediate() {
    sweepToken++;
    isPointerInside = false;
    isPressed = false;
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    if (activePointerId !== null && sensorEl.hasPointerCapture(activePointerId)) sensorEl.releasePointerCapture(activePointerId);
    activePointerId = null;
    outputs.clear();
  }

  function tick(now: number) {
    const k = isPressed ? Math.min(0.24, cfg.stiffness * 2.2) : Math.min(0.14, cfg.stiffness * 1.45);
    const d = isPressed ? 0.44 : Math.min(0.32, cfg.damping * 1.25);
    let moving = false;
    for (const key of ['rx', 'ry', 'px', 'py', 'bx', 'by', 'o', 'ps', 'shk']) {
      const vk = 'v' + key;
      state[vk] = (state[vk] + (target[key] - state[key]) * k) * (1 - d);
      state[key] += state[vk];
      const eps = key === 'o' || key === 'ps' || key === 'shk' ? 0.01 : 0.08;
      if (Math.abs(target[key] - state[key]) > eps || Math.abs(state[vk]) > eps) moving = true;
      else {
        state[key] = target[key];
        state[vk] = 0;
      }
    }
    paint(now);
    if (moving) rafId = requestAnimationFrame(tick);
    else rafId = null;
  }

  const wake = () => {
    if (reducedMotion) {
      Object.assign(state, target);
      paint();
      return;
    }
    if (!rafId) rafId = requestAnimationFrame(tick);
  };

  function setFromPercent(pctX: number, pctY: number, pressing = false) {
    if (!isExpanded()) return;
    const x = clamp(pctX, 0, 100),
      y = clamp(pctY, 0, 100);
    const nx = (x - 50) / 50,
      ny = (y - 50) / 50;
    const amp = isRecords ? 0.64 : 1.0,
      mult = pressing ? 1.2 : 1.0;
    target.ry = nx * cfg.maxRy * amp * mult;
    target.rx = -ny * cfg.maxRx * amp * mult;
    target.px = x;
    target.py = y;
    target.bx = adjust(x, 0, 100, 32, 68);
    target.by = adjust(y, 0, 100, 30, 70);
    target.o = pressing ? Math.min(1, cfg.activeO + 0.14) : cfg.activeO;
    target.ps = pressing ? cfg.pressScale : 1;
    target.shk = pressing ? 0.62 : 1.0;
    wake();
  }

  function settleExpanded() {
    if (!isExpanded()) {
      resetImmediate();
      return;
    }
    target.rx = isRecords ? 2.1 : 1.8;
    target.ry = isRecords ? -2.6 : -2.2;
    target.px = isRecords ? 26 : 30;
    target.py = isRecords ? 20 : 24;
    target.bx = isRecords ? 38 : 42;
    target.by = isRecords ? 36 : 40;
    target.o = cfg.restO;
    target.ps = 1;
    target.shk = 1.0;
    wake();
  }

  function triggerLaunchSweep(originPctX = 28) {
    const myToken = ++sweepToken;
    if (reducedMotion) {
      settleExpanded();
      return;
    }
    state.rx = -6.8;
    state.ry = (originPctX - 50) * 0.14;
    state.px = 14;
    state.py = 18;
    state.bx = 32;
    state.by = 32;
    state.o = cfg.activeO;
    state.ps = 1;
    state.shk = 1.16;
    paint();
    target.rx = 2.6;
    target.ry = -5.4;
    target.px = 78;
    target.py = 64;
    target.bx = 64;
    target.by = 62;
    target.o = cfg.activeO;
    target.ps = 1;
    target.shk = 1.0;
    wake();

    setTimeout(() => {
      if (signal.aborted || myToken !== sweepToken || isPointerInside || isPressed || !isExpanded()) return;
      settleExpanded();
    }, 360);
  }

  function getPercentFromSensor(e: PointerEvent) {
    // A second touch can land while the whole slot is still rising. Sample that
    // short transition on input events only; a settled slot shares one cached rect.
    if (sensorIsMoving || !sensorRect) sensorRect = stationarySensor.getBoundingClientRect();
    const rect = sensorRect;
    return {
      x: ((e.clientX - rect.left) / Math.max(1, rect.width)) * 100,
      y: ((e.clientY - rect.top) / Math.max(1, rect.height)) * 100,
    };
  }

  const ACTION_CONTROL_SELECTOR =
    '.exp-cta, .r5-jump-btn, .stats-calendar-trigger, .profile-rename, .profile-switch, .hm-sq, .bar-col-btn, .chart-mode-seg, .ak-periods, .hm-half-seg, .statistics-calendar, [data-viz-hit], [data-rec-drawer], input, a, summary';

  sensorEl.addEventListener(
    'pointerenter',
    (e) => {
      if (!isExpanded() || e.pointerType === 'touch') return;
      isPointerInside = true;
      sweepToken++;
      const p = getPercentFromSensor(e);
      setFromPercent(p.x, p.y, false);
    },
    { signal },
  );
  sensorEl.addEventListener(
    'pointerdown',
    (e) => {
      if (!isExpanded()) return;
      if (e.target instanceof Element && e.target.closest(ACTION_CONTROL_SELECTOR)) return;
      isPressed = true;
      isPointerInside = true;
      activePointerId = e.pointerId;
      pressDownX = e.clientX;
      pressDownY = e.clientY;
      pressDownTime = performance.now();
      didDragOrHold = false;
      pressOnTitleButton = Boolean(e.target instanceof Element && e.target.closest('button'));
      capturedPointer = false;
      sweepToken++;
      if (!pressOnTitleButton) {
        try {
          sensorEl.setPointerCapture(e.pointerId);
          capturedPointer = true;
        } catch {
          /* capture optional */
        }
      }
      const p = getPercentFromSensor(e);
      setFromPercent(p.x, p.y, true);
    },
    { signal },
  );
  const handleMove = (e: PointerEvent) => {
    if (!isExpanded()) return;
    if (isPressed) {
      if (activePointerId !== null && e.pointerId !== activePointerId) return;
      const moved = Math.hypot(e.clientX - pressDownX, e.clientY - pressDownY);
      if (moved > 6) didDragOrHold = true;
      if (pressOnTitleButton && !capturedPointer && moved > 5) {
        try {
          sensorEl.setPointerCapture(e.pointerId);
          capturedPointer = true;
        } catch {
          /* capture optional */
        }
      }
      const p = getPercentFromSensor(e);
      setFromPercent(p.x, p.y, true);
      return;
    }
    if (e.pointerType === 'touch') return;
    isPointerInside = true;
    const p = getPercentFromSensor(e);
    setFromPercent(p.x, p.y, false);
  };
  sensorEl.addEventListener('pointermove', handleMove, { signal });
  window.addEventListener(
    'pointermove',
    (e) => {
      if (isPressed && activePointerId === e.pointerId && !(e.target instanceof Node && sensorEl.contains(e.target))) handleMove(e);
    },
    { signal },
  );
  sensorEl.addEventListener(
    'contextmenu',
    (e) => {
      if (isPressed) e.preventDefault();
    },
    { signal },
  );
  sensorEl.addEventListener(
    'click',
    (e) => {
      if (performance.now() < suppressClickUntil) {
        suppressClickUntil = 0;
        e.preventDefault();
        e.stopPropagation();
      }
    },
    { capture: true, signal },
  );
  const releasePress = (e: PointerEvent) => {
    if (!isPressed) return;
    if (activePointerId !== null && e.pointerId !== activePointerId) return;
    if (capturedPointer) {
      try {
        sensorEl.releasePointerCapture(e.pointerId);
      } catch {
        /* already released */
      }
    }
    if (didDragOrHold || performance.now() - pressDownTime >= 240) {
      suppressClickUntil = performance.now() + 400;
    }
    isPressed = false;
    activePointerId = null;
    capturedPointer = false;
    pressOnTitleButton = false;
    didDragOrHold = false;
    if (!isExpanded()) {
      resetImmediate();
      return;
    }
    if (isPointerInside && e.pointerType !== 'touch') {
      const p = getPercentFromSensor(e);
      setFromPercent(p.x, p.y, false);
    } else settleExpanded();
  };
  window.addEventListener('pointerup', releasePress, { signal });
  window.addEventListener('pointercancel', releasePress, { signal });

  sensorEl.addEventListener(
    'pointerleave',
    (e) => {
      if (isPressed || e.pointerType === 'touch') return;
      isPointerInside = false;
      settleExpanded();
    },
    { signal },
  );
  const observer = new ResizeObserver(() => {
    readGeometry();
    paint();
  });
  // Refresh references when React mounts a drawer, action, or replacement frame.
  // Other subtree edits (e.g. chart labels) do not require rescanning the card.
  const leafSelector = '[data-proj-svg],.rim-core,.holo-parallax-wrap,.mat-ink,.rec-drawer-bg,.thick-layer,.shadow-umbra';
  const mounts = new MutationObserver(records => {
    const changed = records.some(record => [...record.addedNodes, ...record.removedNodes].some(node =>
      node instanceof Element && (node.matches(leafSelector) || node.querySelector(leafSelector))));
    if (changed) bindLeaves();
  });
  const theme = new MutationObserver(() => { cacheMaterial(); paint(); });
  theme.observe(themeHost, { attributes: true, attributeFilter: ['data-nautilus-theme'] });
  mounts.observe(cardEl, { childList: true, subtree: true });
  const invalidateSensor = () => { sensorRect = null; };
  window.addEventListener('scroll', invalidateSensor, { signal, capture: true, passive: true });
  const trackSlotTransition = (event: TransitionEvent) => {
    if (event.target !== sensorEl || event.propertyName !== 'transform') return;
    sensorIsMoving = event.type === 'transitionrun';
    invalidateSensor();
  };
  sensorEl.addEventListener('transitionrun', trackSlotTransition, { signal });
  sensorEl.addEventListener('transitionend', trackSlotTransition, { signal });
  sensorEl.addEventListener('transitioncancel', trackSlotTransition, { signal });
  bindLeaves();
  triggerLaunchSweep(originPctX);
  return () => {
    controller.abort();
    mounts.disconnect();
    observer.disconnect();
    theme.disconnect();
    drawerCoating?.remove();
    resetImmediate();
  };
}
