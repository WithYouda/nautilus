import { flushSync } from 'react-dom';
import { playLiquidSound, stopLiquidSound } from './liquid-audio';

export type Theme = 'day' | 'night';
export type TransitionMode = 't1' | 't2' | 't4' | 't5';
type Cutout = { present: boolean; cx: number; top: number; bottom: number; radius: number };
type ThemeWindow = Window & {
  NautilusTheme?: { setTheme?(theme: Theme): void };
  __NAUTILUS_DISPLAY_CUTOUT__?: Cutout;
};
const native = window as ThemeWindow;
const root = document.documentElement;
const listeners = new Set<(theme: Theme) => void>();
let sequence = 0;
let cancelTransition: (() => void) | undefined;
export function getTheme(): Theme {
  return root.dataset.nautilusTheme === 'night' ? 'night' : 'day';
}
export function subscribeTheme(cb: (theme: Theme) => void) {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}
function readMode(): TransitionMode {
  try {
    const value = localStorage.getItem('nautilus.ui.transition');
    if (value === 't1' || value === 't2' || value === 't4') return value;
  } catch {
    /* Storage can be unavailable in an embedded browser. */
  }
  return 't5';
}
let modePreference = readMode();
export function getTransitionMode() {
  return modePreference;
}
export function setTransitionMode(mode: TransitionMode) {
  modePreference = mode;
  try {
    localStorage.setItem('nautilus.ui.transition', mode);
  } catch {
    /* session only */
  }
}
function applyTheme(theme: Theme) {
  root.dataset.nautilusTheme = theme;
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute('content', theme === 'night' ? '#0f1722' : '#ffffff');
  try {
    localStorage.setItem('nautilus.ui.theme', theme);
  } catch {
    /* session only */
  }
  try {
    native.NautilusTheme?.setTheme?.(theme);
  } catch {
    /* bridge is optional */
  }
  flushSync(() => {
    for (const cb of listeners) cb(theme);
  });
}

// Keep the old theme's tokens, SVG IDs, portals and scroll positions isolated from the live document.
function snapshot(theme: Theme, sheets: CSSStyleSheet[]) {
  const host = document.createElement('div');
  host.className = 'theme-snap-clone';
  host.inert = true;
  host.setAttribute('aria-hidden', 'true');
  const shadow = host.attachShadow({ mode: 'open' });
  shadow.adoptedStyleSheets = sheets;
  const html = root.cloneNode(false) as HTMLElement;
  html.dataset.nautilusTheme = theme;
  const inherited = getComputedStyle(root);
  for (const property of inherited)
    if (property.startsWith('--')) html.style.setProperty(property, inherited.getPropertyValue(property));
  html.style.cssText += ';height:100%;overflow:clip;position:relative';
  const body = document.body.cloneNode(false) as HTMLElement;
  html.append(body);
  shadow.append(html);
  const scrollers: [Element, number, number][] = [];
  for (const source of document.body.children) {
    if (!(source instanceof HTMLElement) || source.matches('script,style,link,.theme-trans-layer')) continue;
    const copy = source.cloneNode(true) as HTMLElement;
    const originals = [source, ...source.querySelectorAll('*')];
    const copies = [copy, ...copy.querySelectorAll('*')];
    originals.forEach((node, i) => {
      if (node.scrollTop || node.scrollLeft) scrollers.push([copies[i], node.scrollLeft, node.scrollTop]);
      if (node instanceof HTMLSelectElement)
        (copies[i] as HTMLSelectElement).selectedIndex = node.selectedIndex;
    });
    copy.querySelectorAll('iframe,script,video,audio').forEach((node) => node.remove());
    body.append(copy);
  }
  const syncScroll = () => {
    html.scrollTop = window.scrollY;
    for (const [el, x, y] of scrollers) el.scrollTo(x, y);
  };
  return { host, syncScroll };
}
// Production CSS is immutable. Reuse parsed sheets on subsequent toggles.
const sheetCache = new WeakMap<CSSStyleSheet, CSSStyleSheet>();
function snapshotSheets() {
  return Array.from(document.styleSheets, (sheet) => {
    const cached = sheetCache.get(sheet);
    if (cached) return cached;
    const copy = new CSSStyleSheet();
    copy.replaceSync(
      Array.from(sheet.cssRules, (rule) => rule.cssText)
        .join('\n')
        .replace(/:root\b/g, 'html'),
    );
    sheetCache.set(sheet, copy);
    return copy;
  });
}
export function toggleThemeWithTransition(opts: { originEl?: HTMLElement | null; nextTheme?: Theme } = {}) {
  const previous = getTheme();
  const targetTheme = opts.nextTheme ?? (previous === 'day' ? 'night' : 'day');
  if (previous === targetTheme) return;
  cancelTransition?.();
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
    applyTheme(targetTheme);
    return;
  }
  let sheets: CSSStyleSheet[];
  try {
    sheets = snapshotSheets();
  } catch {
    applyTheme(targetTheme);
    return;
  }
  const mode = getTransitionMode();
  const trigger = opts.originEl ?? document.querySelector('.ak-blade-theme');
  const rect = trigger?.getBoundingClientRect();
  const W = root.clientWidth,
    H = window.innerHeight;
  const origin = rect?.width
    ? { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, bottom: rect.bottom }
    : { x: W - 64, y: 58, bottom: 70 };
  const dirCls = targetTheme === 'night' ? 'to-night' : 'to-day';
  const snapshots: ReturnType<typeof snapshot>[] = [];
  const clone = (theme: Theme) => {
    const result = snapshot(theme, sheets);
    snapshots.push(result);
    return result.host;
  };
  const oldClone = clone(previous);
  const secondPlate = mode === 't4' ? clone(previous) : null;
  applyTheme(targetTheme);
  const layer = document.createElement('div');
  layer.className = `theme-trans-layer trans-${mode}`;
  layer.setAttribute('aria-hidden', 'true');
  layer.inert = true;
  layer.style.setProperty('--ox', origin.x + 'px');
  layer.style.setProperty('--oy', origin.y + 'px');
  layer.style.setProperty('--reveal-radius', Math.hypot(W, H) + 'px');
  let raf = 0,
    timer = 0;
  const finish = () => {
    cancelAnimationFrame(raf);
    clearTimeout(timer);
    layer.remove();
    document.getElementById('root')?.classList.remove('t4-under-settle');
    cancelTransition = undefined;
  };
  cancelTransition = () => {
    stopLiquidSound();
    finish();
  };
  const attach = () => {
    document.body.append(layer);
    snapshots.forEach((item) => item.syncScroll());
  };
  if (mode === 't1') {
    // T1: Origin-Locked Prism Ripple (Triple concentric clip-path: razor-sharp red + cyan prism ring!)
    const newClone = clone(targetTheme);
    oldClone.style.zIndex = '1';
    const rimRed = document.createElement('div');
    rimRed.className = `t1-rim-red ${dirCls}`;
    const rimCyan = document.createElement('div');
    rimCyan.className = `t1-rim-cyan ${dirCls}`;
    newClone.classList.add('t1-new-reveal');
    const flash = document.createElement('div');
    flash.className = `t1-origin-flash ${dirCls}`;
    layer.append(oldClone, rimRed, rimCyan, newClone, flash);
  } else if (mode === 't2') {
    // T2: 16-Blade Diagonal Shutter Wipe (right-top -> left-bottom, exposing live new theme!)
    oldClone.classList.add('t2-old-wipe');
    const bladesStage = document.createElement('div');
    bladesStage.className = `t2-blades-stage ${dirCls}`;
    const n = 16;
    const step = 100 / n;
    bladesStage.innerHTML = Array.from({ length: n }, (_, i) => {
      // Sweep from right (i=0) to left (i=n-1)
      const leftPct = 100 - (i + 1) * step;
      const p = (i / (n - 1)).toFixed(3);
      return `<div class="t2-blade${i % 2 === 1 ? ' alt' : ''}" style="left:${leftPct.toFixed(2)}%;width:${(step * 1.24).toFixed(2)}%;--p:${p}"></div>`;
    }).join('');
    layer.append(oldClone, bladesStage);
  } else if (mode === 't4') {
    // T4: Diagonal Split-Aperture Shear (-18deg crease slash + dual old plates shearing apart)
    const plateA = oldClone;
    const plateB = secondPlate!;
    plateA.classList.add('t4-plate-a');
    plateB.classList.add('t4-plate-b');
    const seamStroke = targetTheme === 'night' ? '#62daff' : '#ef442d';
    const seamGlow = targetTheme === 'night' ? 'rgba(98,218,255,0.85)' : 'rgba(239,68,45,0.85)';
    const seamSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    seamSvg.setAttribute('class', 't4-seam-svg');
    seamSvg.setAttribute('viewBox', '0 0 412 915');
    seamSvg.setAttribute('preserveAspectRatio', 'none');
    seamSvg.innerHTML = `
      <line class="t4-seam-glow" x1="355" y1="0" x2="57" y2="915" stroke="${seamGlow}" stroke-width="7"/>
      <line class="t4-seam-line" x1="355" y1="0" x2="57" y2="915" stroke="${seamStroke}" stroke-width="2.4"/>
      <line class="t4-seam-line" x1="355" y1="0" x2="57" y2="915" stroke="#ffffff" stroke-width="1"/>
    `;
    document.getElementById('root')?.classList.add('t4-under-settle');
    layer.append(plateA, plateB, seamSvg);
  }

  if (mode === 't5') {
    // T5: Liquid Theme Reveal — Dual-layer dynamic SVG clipPath driven by ONE rAF loop!
    // Original theme stays as bottom layer (oldClone); New theme (newClone) is clipped by the liquid union contour!
    const newClone = clone(targetTheme);
    oldClone.style.zIndex = '1';
    newClone.classList.add('t5-new-reveal');
    const clipUid = `liq-clip-${++sequence}`;
    const svgDefs = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svgDefs.setAttribute('class', 't5-clip-defs');
    svgDefs.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svgDefs.innerHTML = `<defs><clipPath id="${clipUid}" clipPathUnits="userSpaceOnUse"><path data-liq-path d=""/></clipPath></defs>`;
    const clipPathEl = svgDefs.querySelector('[data-liq-path]')!;

    // Subtle liquid surface specular meniscus highlight (thin shimmering wave edge)
    const specSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    specSvg.setAttribute('class', 't5-specular-svg');
    specSvg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    specSvg.setAttribute('preserveAspectRatio', 'none');
    const meniscusStroke =
      targetTheme === 'night' ? 'rgba(116, 206, 255, 0.58)' : 'rgba(255, 255, 255, 0.85)';
    specSvg.innerHTML = `<path data-liq-meniscus fill="none" stroke="${meniscusStroke}" stroke-width="2" stroke-linecap="round" d=""/>`;
    const meniscusEl = specSvg.querySelector('[data-liq-meniscus]')!;

    newClone.style.clipPath = `url(#${clipUid})`;

    layer.append(oldClone, svgDefs, newClone, specSvg);
    attach();

    const cutout = native.__NAUTILUS_DISPLAY_CUTOUT__;
    const spout =
      cutout?.present && Number.isFinite(cutout.cx) && Number.isFinite(cutout.bottom)
        ? { x: cutout.cx, y: cutout.bottom, r: cutout.radius || 6.5, fromCutout: true }
        : { x: origin.x, y: origin.bottom, r: 7.2, fromCutout: false };
    const ox = spout.x,
      oy = spout.y,
      durMs = 1180;
    const startTime = performance.now();
    const soundSess = playLiquidSound(dirCls);
    const droplets = [
      { off: -5, lag: 0.03, r: 4.2 },
      { off: 4, lag: 0.08, r: 3.3 },
      { off: -2, lag: 0.14, r: 2.8 },
    ];
    const splashes = [
      { vx: -92, vy: -145, r: 4.5, d: 0.0 },
      { vx: -52, vy: -180, r: 3.6, d: 0.02 },
      { vx: -18, vy: -130, r: 2.8, d: 0.04 },
      { vx: 26, vy: -150, r: 3.2, d: 0.01 },
      { vx: 68, vy: -175, r: 4.2, d: 0.03 },
      { vx: 108, vy: -125, r: 3.0, d: 0.05 },
    ];

    const circlePath = (cx: number, cy: number, r: number) => {
      if (r <= 0.4) return '';
      return `M ${(cx - r).toFixed(1)} ${cy.toFixed(1)} a ${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(2 * r).toFixed(1)} 0 a ${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(-2 * r).toFixed(1)} 0 `;
    };

    function buildLiquidFrame(p: number) {
      const parts = [];
      let meniscusD = '';

      // Phase 1 & 3: Pool surface level rises after bottom impact (p >= 0.24)
      const hitP = 0.25;
      const hitBottom = p >= hitP;
      const fillT = Math.max(0, Math.min(1, (p - hitP) / (1 - hitP)));
      // Smooth S-curve rise from bottom H+16 up to -32 (past top edge)
      const fillEase = fillT < 0.5 ? 2 * fillT * fillT : 1 - Math.pow(-2 * fillT + 2, 2.15) / 2;
      const baseY = hitBottom ? H + 14 - fillEase * (H + 56) : H + 20;

      // 1. Pouring slender stream from (ox, oy) down to min(tipY, baseY + 12)
      const streamDropT = Math.min(1, p / hitP);
      const streamDropEase = streamDropT * streamDropT; // gravity acceleration!
      const tipY = oy + streamDropEase * (H - oy + 8);
      // Stream fades/thins cleanly as pool approaches origin oy
      const streamFade = p < 0.72 ? 1 : Math.max(0, 1 - (p - 0.72) / 0.14);
      const streamEndY = hitBottom ? Math.max(oy + 4, baseY + 14) : tipY;

      if (streamFade > 0.03 && streamEndY > oy + 3) {
        const segs = 14;
        const leftPts = [],
          rightPts = [];
        for (let i = 0; i <= segs; i++) {
          const u = i / segs;
          const y = oy + u * (streamEndY - oy);
          const sway = Math.sin(u * 6.5 - p * 16.0) * u * (3.2 + u * 5.0) * streamFade;
          // Natural thickness: matches camera cutout radius at spout, pinches into slender swaying ribbon mid-air
          const topHalfW = spout.fromCutout ? spout.r * 0.94 : 7.2;
          const baseHalfW = (topHalfW * (1 - u * 0.54) + Math.sin(u * 10 - p * 22) * 1.35) * streamFade;
          const tipTaper = !hitBottom && u > 0.82 ? (1 - (u - 0.82) / 0.18) * 0.65 + 0.35 : 1;
          const hw = Math.max(1.8, baseHalfW * tipTaper);
          const cx = ox + sway;
          leftPts.push([cx - hw, y]);
          rightPts.push([cx + hw, y]);
        }
        let d = `M ${leftPts[0][0].toFixed(1)} ${leftPts[0][1].toFixed(1)} `;
        for (let i = 1; i < leftPts.length; i++)
          d += `L ${leftPts[i][0].toFixed(1)} ${leftPts[i][1].toFixed(1)} `;
        for (let i = rightPts.length - 1; i >= 0; i--)
          d += `L ${rightPts[i][0].toFixed(1)} ${rightPts[i][1].toFixed(1)} `;
        d += 'Z ';
        parts.push(d);
        // Rounded spout bead at origin
        parts.push(circlePath(ox, oy, (spout.fromCutout ? spout.r * 1.04 : 7.5) * streamFade));

        // Detaching falling droplets along the pour
        if (!hitBottom || p < 0.42) {
          droplets.forEach((dr) => {
            const dp = Math.max(0, p - dr.lag);
            const dy = oy + Math.pow(Math.min(1.1, dp / hitP), 1.85) * (H - oy + 12);
            if (dy > oy + 20 && dy < baseY - 6) {
              const dx = ox + dr.off + Math.sin(dp * 28 + dr.off) * 4;
              parts.push(circlePath(dx, dy, dr.r * streamFade));
            }
          });
        }
      }

      // 2. Bottom impact splash droplets + local ripple bulge (0.24 -> 0.56)
      if (hitBottom && p < 0.6) {
        const st = (p - hitP) / 0.34;
        splashes.forEach((sp) => {
          const tLoc = st - sp.d;
          if (tLoc > 0 && tLoc < 0.82) {
            const sx = ox + sp.vx * tLoc;
            const sy = Math.min(H - 2, baseY + sp.vy * tLoc + 320 * tLoc * tLoc);
            const sr = sp.r * (1 - tLoc * 0.85);
            if (sy < baseY + 6) parts.push(circlePath(sx, sy, sr));
          }
        });
      }

      // 3. Rising continuous multi-harmonic wave pool covering viewport
      if (hitBottom) {
        const waveAmp =
          (1 - Math.pow(Math.max(0, (fillT - 0.78) / 0.22), 1.6)) * (13 + Math.sin(p * 12) * 3.5);
        const rippleAmp = p < 0.62 ? (1 - (p - hitP) / 0.38) * 14 : 0;
        const steps = 28;
        let poolD = `M -8 ${(H + 24).toFixed(1)} L -8 `;
        let mPts = [];
        for (let i = 0; i <= steps; i++) {
          const x = -8 + (i / steps) * (W + 16);
          const nx = x / W;
          const w1 = Math.sin(nx * Math.PI * 2.4 - p * 15.0) * waveAmp;
          const w2 = Math.sin(nx * Math.PI * 5.2 + p * 19.5) * (waveAmp * 0.42);
          // Local impact ripple radiating outward from ox
          const dist = Math.abs(x - ox);
          const impactWave =
            rippleAmp > 0.2
              ? Math.cos(dist * 0.085 - (p - hitP) * 34) * Math.exp(-dist * 0.011) * rippleAmp
              : 0;
          const y = baseY + w1 + w2 + impactWave;
          if (i === 0) poolD += `${y.toFixed(1)} `;
          else poolD += `L ${x.toFixed(1)} ${y.toFixed(1)} `;
          mPts.push(`${x.toFixed(1)},${y.toFixed(1)}`);
        }
        poolD += `L ${(W + 8).toFixed(1)} ${(H + 24).toFixed(1)} Z `;
        parts.push(poolD);
        if (baseY > -6 && baseY < H + 6) meniscusD = 'M ' + mPts.join(' L ');
      }

      clipPathEl.setAttribute('d', parts.join(''));
      meniscusEl.setAttribute('d', meniscusD);
      return hitBottom;
    }

    function tick(now: number) {
      const p = Math.min(1, (now - startTime) / durMs);
      const hitBottom = buildLiquidFrame(p);
      soundSess?.onProgress(p, hitBottom);
      if (p < 1) {
        raf = requestAnimationFrame(tick);
      } else {
        soundSess?.finish();
        finish();
      }
    }
    raf = requestAnimationFrame(tick);
    return;
  }
  attach();
  timer = window.setTimeout(finish, { t1: 650, t2: 640, t4: 660 }[mode]);
}
