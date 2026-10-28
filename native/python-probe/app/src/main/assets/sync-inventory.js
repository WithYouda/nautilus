// Evaluated by the native host in its own local top-level document. Only names
// and field paths leave this function; draft text and stored values do not.
(() => {
  function paths(value, prefix, found) {
    if (prefix) found.add(prefix);
    if (Array.isArray(value)) {
      for (const child of value) paths(child, prefix + '[]', found);
    } else if (value !== null && typeof value === 'object') {
      for (const key of Object.keys(value)) {
        if (!key || /[.\[\]]/.test(key)) throw new Error('untyped_setting_map_key');
        paths(value[key], prefix ? prefix + '.' + key : key, found);
      }
    } else if (!prefix) found.add('$');
  }
  function inventory(storage) {
    const result = Object.create(null);
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i), raw = storage.getItem(key);
      let value;
      try { value = JSON.parse(raw); } catch { value = raw; }
      const found = new Set(); paths(value, '', found);
      result[key] = [...found].sort();
    }
    return result;
  }
  try { return { local_storage: inventory(localStorage), session_storage: inventory(sessionStorage) }; }
  catch { return { inventory_error: true }; }
})()
