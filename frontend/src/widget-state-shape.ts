// A structural description of logical state. Values, input controls and
// array lengths never enter a compatibility record.
export function widgetStateShape(value: unknown): string | null {
  function describe(item: unknown, depth: number): unknown {
    if (depth > 12) throw Error();
    if (item === null) return 'null';
    if (typeof item === 'boolean' || typeof item === 'string') return typeof item;
    if (typeof item === 'number' && Number.isFinite(item)) return 'number';
    if (Array.isArray(item)) {
      return ['array', [...new Set(item.map(v => JSON.stringify(describe(v, depth + 1))))].sort()];
    }
    if (typeof item === 'object' && item !== null) {
      const obj = item as Record<string, unknown>;
      return ['object', Object.keys(obj).sort().map(key => [key, describe(obj[key], depth + 1)])];
    }
    throw Error();
  }
  try {
    const shape = JSON.stringify(describe(value, 0));
    return shape.length <= 2048 ? shape : null;
  } catch { return null; }
}

// Project only the fields the revised work demonstrated it can persist. This
// permits removing a field without moving its value to the new local draft.
export function compatibleWidgetState(value: unknown, shape: string): unknown {
  function project(input: unknown, schema: unknown, depth: number): unknown {
    if (depth > 12) return undefined;
    if (typeof schema === 'string') {
      if (schema === 'null') return input === null ? null : undefined;
      if (schema === 'number') return typeof input === 'number' && Number.isFinite(input) ? input : undefined;
      return (schema === 'string' || schema === 'boolean') && typeof input === schema ? input : undefined;
    }
    if (!Array.isArray(schema) || schema.length !== 2 || !Array.isArray(schema[1])) return undefined;
    if (schema[0] === 'object' && input && typeof input === 'object' && !Array.isArray(input)) {
      const result: Record<string, unknown> = Object.create(null);
      for (const field of schema[1]) {
        if (!Array.isArray(field) || field.length !== 2 || typeof field[0] !== 'string' || !Object.hasOwn(input, field[0])) return undefined;
        const nested = project((input as Record<string, unknown>)[field[0]], field[1], depth + 1);
        if (nested === undefined) return undefined;
        result[field[0]] = nested;
      }
      return result;
    }
    if (schema[0] === 'array' && Array.isArray(input)) {
      const patterns = schema[1].map((s: string) => JSON.parse(s));
      const result: unknown[] = [];
      for (const item of input) {
        let match: unknown;
        for (const pattern of patterns) {
          match = project(item, pattern, depth + 1);
          if (match !== undefined) break;
        }
        if (match === undefined) return undefined;
        result.push(match);
      }
      return result;
    }
    return undefined;
  }
  try {
    return shape.length <= 2048 ? project(value, JSON.parse(shape), 0) : undefined;
  } catch { return undefined; }
}
