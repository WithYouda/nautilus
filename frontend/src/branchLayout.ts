import type { BranchMapNode } from './api';

export type Position = { x: number; y: number };
type Point = [number, number];
type Segment = [Point, Point];
type Box = { left: number; right: number; top: number; bottom: number };
export type MapNode = BranchMapNode & { inputs: string[]; missingSource: boolean };
export const tileHeight = 76;

export function visibleNodes(nodes: BranchMapNode[]): MapNode[] {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  return nodes
    .filter((node) => node.available)
    .map((node) => {
      if (node.merge_sources?.length)
        return {
          ...node,
          inputs: node.merge_sources.filter((p) => p.available && byId.get(p.id)?.available).map((p) => p.id),
          missingSource: node.merge_sources.some((p) => !p.available),
        };
      let parent = node.parent_id ? byId.get(node.parent_id) : undefined;
      const seen = new Set([node.id]);
      while (parent && !parent.available && !seen.has(parent.id)) {
        seen.add(parent.id);
        parent = parent.parent_id ? byId.get(parent.parent_id) : undefined;
      }
      const inputs = parent && !seen.has(parent.id) ? [parent.id] : [];
      return { ...node, inputs, missingSource: Boolean(node.parent_id && node.parent_id !== inputs[0]) };
    });
}

export function nearestSlot(wanted: Position, width: number, others: Position[], gap: number) {
  const free = (x: number, y: number) =>
    others.every((p) => Math.abs(x - p.x) >= width + gap - 0.01 || Math.abs(y - p.y) >= tileHeight + gap - 0.01);
  if (free(wanted.x, wanted.y)) return wanted;
  let result = wanted,
    distance = Infinity;
  const xs = [wanted.x, ...others.flatMap((p) => [p.x - width - gap, p.x + width + gap])];
  const ys = [wanted.y, ...others.flatMap((p) => [p.y - tileHeight - gap, p.y + tileHeight + gap])];
  for (const x of xs)
    for (const y of ys) {
      const d = (x - wanted.x) ** 2 + (y - wanted.y) ** 2;
      if (d < distance && free(x, y)) {
        result = { x, y };
        distance = d;
      }
    }
  return result;
}

export function layoutNodes(nodes: MapNode[], wide: boolean, width: number, saved: Record<string, Position>) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const depths = new Map<string, number>();
  function depth(id: string): number {
    if (!depths.has(id)) {
      depths.set(id, 0);
      const inputs = byId.get(id)?.inputs ?? [];
      depths.set(id, inputs.length ? Math.max(...inputs.map(depth)) + 1 : 0);
    }
    return depths.get(id)!;
  }
  const lanes: MapNode[][] = [];
  for (const node of nodes) (lanes[depth(node.id)] ??= []).push(node);
  const count = Math.max(1, ...lanes.map((lane) => lane.length));
  const positions = new Map<string, Position>();
  nodes.forEach((node) => {
    if (saved[node.id]) positions.set(node.id, saved[node.id]);
  });
  lanes.forEach((lane, level) =>
    lane.forEach((node, i) => {
      const slot = i + (count - lane.length) / 2;
      if (!positions.has(node.id))
        positions.set(
          node.id,
          nearestSlot(
            {
              x: 16 + (wide ? level * (width + 82) : slot * (width + 18)),
              y: 16 + (wide ? slot * (tileHeight + 24) : level * (tileHeight + 42)),
            },
            width,
            [...positions.values()],
            14,
          ),
        );
    }),
  );
  return positions;
}

function clear(a: Point, b: Point, boxes: Box[]) {
  return !boxes.some((r) =>
    a[0] === b[0]
      ? a[0] > r.left && a[0] < r.right && Math.max(a[1], b[1]) > r.top && Math.min(a[1], b[1]) < r.bottom
      : a[1] > r.top && a[1] < r.bottom && Math.max(a[0], b[0]) > r.left && Math.min(a[0], b[0]) < r.right,
  );
}

function route(start: Point, end: Point, boxes: Box[], wide: boolean, used: Segment[]): Point[] {
  const axis = wide ? 0 : 1,
    cross = 1 - axis;
  const mid = (start[axis] + end[axis]) / 2;
  const xy = (main: number, other: number): Point => (wide ? [main, other] : [other, main]);
  const elbow = [start, xy(mid, start[cross]), xy(mid, end[cross]), end].filter(
    (p, i, a) => !i || p[0] !== a[i - 1][0] || p[1] !== a[i - 1][1],
  );
  function overlap(a: Point, b: Point) {
    const main = a[0] === b[0] ? 1 : 0,
      fixed = 1 - main;
    return used.some(
      ([c, d]) =>
        a[fixed] === c[fixed] &&
        c[fixed] === d[fixed] &&
        Math.min(Math.max(a[main], b[main]), Math.max(c[main], d[main])) -
          Math.max(Math.min(a[main], b[main]), Math.min(c[main], d[main])) >
          4,
    );
  }
  if (
    end[axis] >= start[axis] &&
    elbow.slice(1).every((p, i) => clear(elbow[i], p, boxes) && !overlap(elbow[i], p))
  )
    return elbow;
  const coords = (axis: number) =>
    [
      ...new Set([
        start[axis],
        end[axis],
        ...boxes.flatMap((r) => (axis ? [r.top, r.bottom] : [r.left, r.right])),
      ]),
    ].sort((a, b) => a - b);
  const xs = coords(0),
    ys = coords(1);
  type Step = { ix: number; iy: number; dir: number; cost: number; previous?: Step };
  const queue: Step[] = [{ ix: xs.indexOf(start[0]), iy: ys.indexOf(start[1]), dir: -1, cost: 0 }];
  const costs = new Map<string, number>();
  while (queue.length) {
    queue.sort((a, b) => b.cost - a.cost);
    const current = queue.pop()!;
    const at: Point = [xs[current.ix], ys[current.iy]];
    if (at[0] === end[0] && at[1] === end[1]) {
      const path: Point[] = [];
      for (let s: Step | undefined = current; s; s = s.previous) path.unshift([xs[s.ix], ys[s.iy]]);
      return path.filter(
        (p, i) =>
          !i ||
          i === path.length - 1 ||
          !(
            (path[i - 1][0] === p[0] && p[0] === path[i + 1][0]) ||
            (path[i - 1][1] === p[1] && p[1] === path[i + 1][1])
          ),
      );
    }
    if (current.cost > (costs.get([current.ix, current.iy, current.dir].join(',')) ?? Infinity)) continue;
    for (const [dx, dy] of [
      [1, 0],
      [0, 1],
      [-1, 0],
      [0, -1],
    ]) {
      const ix = current.ix + dx,
        iy = current.iy + dy,
        dir = dx ? 0 : 1;
      if (ix < 0 || iy < 0 || ix >= xs.length || iy >= ys.length) continue;
      const next: Point = [xs[ix], ys[iy]];
      if (!clear(at, next, boxes)) continue;
      const cost =
        current.cost +
        Math.abs(at[0] - next[0]) +
        Math.abs(at[1] - next[1]) +
        (current.dir !== -1 && current.dir !== dir ? 14 : 0) +
        (overlap(at, next) ? 30 : 0);
      const key = [ix, iy, dir].join(',');
      if (cost < (costs.get(key) ?? Infinity)) {
        costs.set(key, cost);
        queue.push({ ix, iy, dir, cost, previous: current });
      }
    }
  }
  return elbow;
}

function rounded(points: Point[]) {
  const path: (number | string)[] = ['M', ...points[0]];
  for (let i = 1; i < points.length - 1; i++) {
    const [x, y] = points[i],
      [px, py] = points[i - 1],
      [nx, ny] = points[i + 1];
    const a = Math.hypot(px - x, py - y),
      b = Math.hypot(nx - x, ny - y);
    if (!a || !b) continue;
    const r = Math.min(8, a / 2, b / 2);
    path.push(
      'L',
      x + ((px - x) * r) / a,
      y + ((py - y) * r) / a,
      'Q',
      x,
      y,
      x + ((nx - x) * r) / b,
      y + ((ny - y) * r) / b,
    );
  }
  return [...path, 'L', ...points.at(-1)!].join(' ');
}

export function drawEdges(nodes: MapNode[], positions: Map<string, Position>, width: number, wide: boolean) {
  const boxes = [...positions.values()].map((p) => ({
    left: p.x - 6,
    right: p.x + width + 6,
    top: p.y - 6,
    bottom: p.y + tileHeight + 6,
  }));
  const used: Segment[] = [];
  return nodes.flatMap((node) => {
    const target = positions.get(node.id)!;
    const order = [...node.inputs].sort(
      (a, b) => positions.get(a)![wide ? 'y' : 'x'] - positions.get(b)![wide ? 'y' : 'x'] || a.localeCompare(b),
    );
    return node.inputs.map((parent) => {
      const merged = Boolean(node.merge_sources?.length);
      const index = node.merge_sources?.findIndex((source) => source.id === parent) ?? -1;
      const side = merged ? ((order.length === 2 ? order.indexOf(parent) : index) === 0 ? -1 : 1) : 0;
      const p = positions.get(parent)!;
      const start: Point = wide
        ? [p.x + width, p.y + tileHeight * (0.5 + side * 0.16)]
        : [p.x + width * (0.5 + side * 0.16), p.y + tileHeight];
      const end: Point = wide
        ? [target.x - 1, target.y + tileHeight * (0.5 + side * 0.24)]
        : [target.x + width * (0.5 + side * 0.24), target.y - 1];
      const out: Point = [...start],
        inc: Point = [...end];
      out[wide ? 0 : 1] += 10;
      inc[wide ? 0 : 1] -= merged ? 14 : 10;
      const path = [start, ...route(out, inc, boxes, wide, used), end];
      path.slice(1).forEach((pt, i) => used.push([path[i], pt]));
      return {
        source: parent,
        target: node.id,
        merged,
        index,
        port: inc,
        indirect: !merged && node.missingSource,
        d: rounded(path),
      };
    });
  });
}
