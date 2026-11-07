// SQLite is owned by the Python host. Reuse upstream storage validators and
// checkpoint policy; this module implements only their documented backend seam.
import SessionPersistence, {
  SessionAlreadyExistsError, SessionAlreadyOwnedError, SessionHandleClosedError,
  SessionOwnershipLostError, SessionPersistenceCorruptionError, SessionPersistenceNotFoundError,
  SessionReadOnlyError, SessionPersistenceRevision, assertContiguous, assertStoredId,
  assertVersion, materializeAppendBatch, materializeCreateHeader, validateStoredEvents,
} from '@deepseek-ai/dsh-session-persistence';

function storageError(error, id, operation) {
  const code = error.code?.replace(/^journal_/, '');
  if (code === 'already_exists') return new SessionAlreadyExistsError(id);
  if (code === 'already_owned') return new SessionAlreadyOwnedError(id);
  if (code === 'not_found') return new SessionPersistenceNotFoundError(id);
  if (code === 'handle_closed') return new SessionHandleClosedError(id, operation);
  if (code === 'read_only') return new SessionReadOnlyError(id, operation);
  if (code === 'ownership_lost') return new SessionOwnershipLostError(id);
  if (['cursor_mismatch', 'history_incomplete', 'history_corrupted', 'history_rewound'].includes(code)) {
    return new SessionPersistenceCorruptionError(`Host refused invalid session history: ${code}`);
  }
  return error;
}

class HostHandle {
  tail = Promise.resolve();
  closed = false;
  closing;
  failure;
  constructor(backend, metadata) {
    this.backend = backend;
    this.id = metadata.header.id;
    this.header = materializeCreateHeader(metadata.header);
    assertVersion(this.header);
    this.access = metadata.access;
    this.inheritedEventCount = metadata.inheritedEventCount;
    this.cursor = metadata.eventCount;
    this.token = metadata.token;
  }
  check(operation, write = false) {
    if (this.closed || this.closing) throw new SessionHandleClosedError(this.id, operation);
    if (write && this.access !== 'write') throw new SessionReadOnlyError(this.id, operation);
  }
  async call(operation, params = {}) {
    try {
      return await this.backend.request(operation, { token: this.token, ...params });
    } catch (error) { throw storageError(error, this.id, operation); }
  }
  enqueue(events) {
    // This synchronous copy happens before Session.append returns. The original
    // event listener is not awaited, so flush must join this exact ordered tail.
    let batch;
    try {
      this.check('append', true);
      batch = materializeAppendBatch(events);
    } catch (error) { this.failure ??= error; throw error; }
    this.tail = this.tail.then(async () => {
      assertContiguous(this.id, batch, this.cursor);
      if (this.failure) throw this.failure;
      await this.call('append', { events: batch });
      this.cursor += batch.length;
    });
    // Retain failure for the awaited barrier; don't create an unhandled observer rejection.
    void this.tail.catch(() => {});
    return this.tail;
  }
  append(events, options = {}) {
    options.signal?.throwIfAborted();
    return this.enqueue(events);
  }
  async read(offset = 0, length, options = {}) {
    this.check('read');
    options.signal?.throwIfAborted();
    await this.tail;
    const events = await this.call('read', { offset, ...(length === undefined ? {} : { length }) });
    return { events: validateStoredEvents(this.header, events), eventState: 'detached' };
  }
  async flush(options = {}) {
    this.check('flush', true);
    options.signal?.throwIfAborted();
    await this.tail;
    if (this.failure) throw this.failure;
    await this.call('flush');
  }
  close() {
    if (!this.closing) {
      this.closing = (async () => {
        try {
          await this.tail;
          if (this.failure) throw this.failure;
          if (this.access === 'write') await this.call('flush');
        } finally {
          try { await this.call('close'); }
          finally {
            this.closed = true;
            this.backend.handles.delete(this);
            if (this.backend.writers.get(this.id) === this) this.backend.writers.delete(this.id);
          }
        }
      })();
    }
    return this.closing;
  }
  [Symbol.asyncDispose]() { return this.close(); }
}

export default class HostSessionPersistence extends SessionPersistence {
  static inject = ['sessions'];
  handles = new Set();
  writers = new Map();
  constructor(ctx, config) {
    super(ctx);
    this.request = config.request;
    // The backend owns these listeners through consumer teardown, as required
    // by the upstream session-persistence contract and JSONL routing pattern.
    ctx.on('session/event', (session, event) => {
      const writer = this.writers.get(session.id);
      if (writer) void writer.enqueue([event]);
    });
    ctx.on('session/flush', session => this.writers.get(session.id)?.flush());
    ctx.on('session/disposed', session => {
      const writer = this.writers.get(session.id);
      if (writer) void writer.close().catch(() => {});
    });
    ctx.effect(() => async () => {
      const settled = await Promise.allSettled([...this.handles].map(handle => handle.close()));
      const failures = settled.filter(item => item.status === 'rejected').map(item => item.reason);
      if (failures.length) throw new AggregateError(failures, 'Session handles failed to close');
    });
  }
  adopt(metadata, id) {
    assertStoredId(id, metadata.header);
    const handle = new HostHandle(this, metadata);
    this.handles.add(handle);
    if (handle.access === 'write') this.writers.set(handle.id, handle);
    return handle;
  }
  async create(header, options = {}) {
    options.signal?.throwIfAborted();
    const snapshot = materializeCreateHeader(header);
    assertVersion(snapshot);
    try {
      return this.adopt(await this.request('create', { header: snapshot, inheritedEventCount: options.inheritedEventCount ?? 0 }), snapshot.id);
    } catch (error) { throw storageError(error, snapshot.id, 'create'); }
  }
  async open(id, access, options = {}) {
    options.signal?.throwIfAborted();
    try { return this.adopt(await this.request('open', { id, access }), id); }
    catch (error) { throw storageError(error, id, 'open'); }
  }
  async flush() {
    const settled = await Promise.allSettled([...this.writers.values()].map(handle => handle.flush()));
    const failures = settled.filter(item => item.status === 'rejected').map(item => item.reason);
    if (failures.length) throw new AggregateError(failures, 'Session durability barrier failed');
  }
  async stat(id, options = {}) {
    options.signal?.throwIfAborted();
    const value = await this.request('stat', { id });
    return value === null ? undefined : { ...value, revision: SessionPersistenceRevision(value.revision) };
  }
  async list(options = {}) {
    options.signal?.throwIfAborted();
    return (await this.request('list', {})).map(value => ({ ...value, revision: SessionPersistenceRevision(value.revision) }));
  }
}
