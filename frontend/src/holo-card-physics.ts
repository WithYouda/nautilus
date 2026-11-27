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

type RoleMap = Map<string, SVGElement | null>;
const roleCache = new WeakMap<SVGSVGElement, RoleMap>();
function getRole(svg: SVGSVGElement, role: string): SVGElement | null {
  let map = roleCache.get(svg);
  if (!map) {
    map = new Map();
    roleCache.set(svg, map);
  }
  if (!map.has(role)) map.set(role, svg.querySelector<SVGElement>(`[data-role="${role}"]`));
  return map.get(role) ?? null;
}

// The laser rim and projector share the card plane. Measure its four live SVG
// vertices in projector coordinates ONLY when geometry actually changes.
function syncFrustumProjection(
  hostEl: HTMLElement,
  svg: SVGSVGElement,
  rim: SVGPolygonElement,
  maxEdgeX: number,
) {
  const hW = hostEl.offsetWidth,
    hH = hostEl.offsetHeight;
  if (!hW || !hH) return;
  const viewBox = svg.viewBox.baseVal;
  if (viewBox.width !== hW || viewBox.height !== hH) svg.setAttribute('viewBox', `0 0 ${hW} ${hH}`);
  const world = rim.getScreenCTM(),
    plane = svg.getScreenCTM();
  if (!world || !plane) return;
  const local = plane.inverse().multiply(world);
  const [tl, tr, br, bl] = Array.from(rim.points, (point) => point.matrixTransform(local));
  const [tlX, tlY, trX, trY, brX, brY, blX, blY] = [tl.x, tl.y, tr.x, tr.y, br.x, br.y, bl.x, bl.y];
  const yE = hH - 1.6;
  const botSpan = brX - blX;
  const inset = Math.max(15, botSpan * 0.18);
  let xER = Math.min(maxEdgeX - 3.5, brX - inset);
  let xEL = Math.max(blX + inset, xER - Math.max(54, botSpan * 0.6));
  // Guarantee strict diverging upward frustum: xEL > blX + 8 and xER < brX - 8
  if (xEL > xER - 34) xEL = Math.max(blX + 8, xER - 44);
  const xEM = (xEL + xER) * 0.5;

  const f = (n: number) => n.toFixed(1);
  const q = (role: string) => getRole(svg, role);
  const setLine = (role: string, x1: number, y1: number, x2: number, y2: number) => {
    const el = q(role);
    if (!el) return;
    el.setAttribute('x1', f(x1));
    el.setAttribute('y1', f(y1));
    el.setAttribute('x2', f(x2));
    el.setAttribute('y2', f(y2));
  };

  // Rear volumetric cone (emitter -> TL..TR) + Front crisp light curtain (emitter -> BL..BR)
  const rearConePts = `${f(xEL)},${f(yE)} ${f(blX)},${f(blY)} ${f(tlX)},${f(tlY)} ${f(trX)},${f(trY)} ${f(brX)},${f(brY)} ${f(xER)},${f(yE)}`;
  const frontCurtain = `${f(xEL)},${f(yE)} ${f(blX)},${f(blY)} ${f(brX)},${f(brY)} ${f(xER)},${f(yE)}`;

  q('cone-soft')?.setAttribute('points', rearConePts);
  q('cone-core')?.setAttribute('points', frontCurtain);
  // Clip rising scan waves & photons STRICTLY inside the front curtain (between emitter & button bottom!)
  q('cone-clip-poly')?.setAttribute('points', frontCurtain);

  const bg = q('beam-group');
  if (bg) bg.style.transformOrigin = `${f(xEM)}px ${f(yE)}px`;

  // 4 True 3D Frustum Corner Rays (ZERO crossing, ZERO straddling!)
  setLine('ray-left', xEL, yE, blX, blY);
  setLine('ray-right', xER, yE, brX, brY);
  setLine('ray-tl', xEL, yE, tlX, tlY);
  setLine('ray-tr', xER, yE, trX, trY);

  // 3 Inner volumetric light curtain rays (strictly emitter -> button bottom edge BL..BR)
  setLine('ray-s1', xEL + (xER - xEL) * 0.24, yE, blX + botSpan * 0.24, blY);
  setLine('ray-s2', xEL + (xER - xEL) * 0.5, yE, blX + botSpan * 0.5, blY);
  setLine('ray-s3', xEL + (xER - xEL) * 0.76, yE, blX + botSpan * 0.76, blY);

  const spill = q('card-spill');
  if (spill) {
    spill.setAttribute('cx', f(xEM));
    spill.setAttribute('cy', f(yE - 3));
  }
  for (const wr of ['wave-1', 'wave-2', 'wave-3']) setLine(wr, blX - 4, yE - 1, brX + 4, yE - 1);
  const p1 = q('photon-1'),
    p2 = q('photon-2'),
    p3 = q('photon-3');
  if (p1) {
    p1.setAttribute('cx', f(xEL + (xER - xEL) * 0.36));
    p1.setAttribute('cy', f(yE - 2));
  }
  if (p2) {
    p2.setAttribute('cx', f(xEL + (xER - xEL) * 0.66));
    p2.setAttribute('cy', f(yE - 2));
  }
  if (p3) {
    p3.setAttribute('cx', f(xEL + (xER - xEL) * 0.18));
    p3.setAttribute('cy', f(yE - 2));
  }

  // Recessed Bottom-Edge Emitter Slit (100% on solid bottom edge)
  setLine('e3-groove', xEL - 2, yE, xER + 2, yE);
  setLine('emitter-lens-l', xEL, yE - 0.3, xEM, yE - 0.3);
  setLine('emitter-lens-r', xEM, yE - 0.3, xER, yE - 0.3);
  setLine('e3-core', xEL + (xER - xEL) * 0.18, yE - 0.3, xER - (xER - xEL) * 0.18, yE - 0.3);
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
    tickCount = 0,
    sweepToken = 0;

  const isExpanded = () =>
    isRecords ? sensorEl.classList.contains('is-active') : cardEl.classList.contains('is-selected');

  function applyVars() {
    const sRx = Math.sin(state.rx * DEG2RAD),
      sRy = Math.sin(state.ry * DEG2RAD);
    const liftFactor = state.shk;
    cardEl.style.setProperty('--rx', `${state.rx.toFixed(2)}deg`);
    cardEl.style.setProperty('--ry', `${state.ry.toFixed(2)}deg`);
    cardEl.style.setProperty('--px', `${state.px.toFixed(1)}%`);
    cardEl.style.setProperty('--py', `${state.py.toFixed(1)}%`);
    cardEl.style.setProperty('--bx', `${state.bx.toFixed(1)}%`);
    cardEl.style.setProperty('--by', `${state.by.toFixed(1)}%`);
    cardEl.style.setProperty('--po', state.o.toFixed(3));
    cardEl.style.setProperty('--press-s', state.ps.toFixed(4));
    cardEl.style.setProperty('--sh-k', state.shk.toFixed(3));
    cardEl.style.setProperty('--ext-x', `${(-sRy * cfg.thickScale).toFixed(2)}px`);
    cardEl.style.setProperty('--ext-y', `${(cfg.baseY + sRx * cfg.thickScale).toFixed(2)}px`);
    cardEl.style.setProperty('--sh-x', `${(-state.ry * 1.05).toFixed(2)}px`);
    cardEl.style.setProperty('--sh-y', `${(state.rx * 0.95).toFixed(2)}px`);
    if (cfg.btnZ > 0) {
      const btnX = sRy * cfg.btnZ * liftFactor,
        btnY = -sRx * cfg.btnZ * liftFactor;
      cardEl.style.setProperty('--fx-btn', `${btnX.toFixed(2)}px`);
      cardEl.style.setProperty('--fy-btn', `${btnY.toFixed(2)}px`);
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
    Object.assign(state, {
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
    });
    Object.assign(target, { rx: 0, ry: 0, px: 50, py: 50, bx: 50, by: 50, o: 0, ps: 1, shk: 1 });
    applyVars();
  }

  function tick() {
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
    applyVars();
    if (isPressed && (++tickCount & 1) === 0) scheduleProjectionSync();
    if (moving) rafId = requestAnimationFrame(tick);
    else {
      rafId = null;
      scheduleProjectionSync();
    }
  }

  const wake = () => {
    if (reducedMotion) {
      Object.assign(state, target);
      applyVars();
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
    applyVars();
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
    const rect = (hitPadEl || sensorEl).getBoundingClientRect();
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
      if (isPressed && activePointerId === e.pointerId) handleMove(e);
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
  const host = cardEl.querySelector<HTMLElement>('[data-rec-drawer]') ?? cardEl;
  const svg = host.querySelector<SVGSVGElement>('[data-proj-svg]');
  const rim = host.querySelector<SVGPolygonElement>('.rim-core');
  let projectionFrame = 0;
  let projectionTimers: number[] = [];
  const syncOnce = () => {
    projectionFrame = 0;
    if (svg && rim && !signal.aborted) {
      const maxEdgeX = isRecords
        ? host.offsetWidth - 14
        : kind === 'profile'
          ? (host.offsetWidth * 355) / 380
          : (host.offsetWidth * 339) / 380;
      syncFrustumProjection(host, svg, rim, maxEdgeX);
    }
  };
  function scheduleProjectionSync() {
    if (!svg || !rim || signal.aborted || projectionFrame) return;
    projectionFrame = requestAnimationFrame(syncOnce);
  }
  const observer = new ResizeObserver(() => {
    scheduleProjectionSync();
  });
  observer.observe(host);
  triggerLaunchSweep(originPctX);
  // Sync on expand and once layout/expand animation finishes — ZERO infinite rAF loop!
  scheduleProjectionSync();
  projectionTimers = [140, 340, 560].map((ms) => window.setTimeout(scheduleProjectionSync, ms));
  return () => {
    controller.abort();
    observer.disconnect();
    cancelAnimationFrame(projectionFrame);
    for (const t of projectionTimers) clearTimeout(t);
    resetImmediate();
  };
}
