import { useStudyVoice } from './useStudyVoice';
import { useStudyRoomTheme } from './studyRoomTheme';
import { ComposerToolsContext } from './ComposerDrawer';
import { readLocalDraft, writeLocalDraft } from './device-drafts';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEventHandler, type KeyboardEventHandler, type ReactNode, type RefObject } from 'react';
import { EmbeddedInputContext, isTextInput } from './embedded-input';
import './styles/generative-ui.css';
import DialogPortal from './DialogPortal';
import { Mic, ArrowDown, ArrowUp, Clock3, ScanText, Zap, Bot, Check, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Copy, GitBranch, Pencil, RefreshCw, Send, Share2, Square, UserRound } from 'lucide-react';

declare global {
  interface Window { __nautilusImeFrame?: (inset: number, settled: boolean) => void }
}

type ImeSnapshot = {
  startScrollTop: number; clientHeight: number; topInset: number;
  basePad: number; realContentHeight: number; wasPinned: boolean; latestTurnHeight: number | null;
};

export function LearningChatPanel({ title, children, notice, composer, messagesRef, pinTurnNonce, pinMessageId, followSignal, scrollHeader, scrollKey }: {
  title: string; children: ReactNode; notice?: ReactNode; composer?: ReactNode;
  messagesRef?: RefObject<HTMLDivElement | null>; pinTurnNonce: number; pinMessageId?: string | null; followSignal?: object | null;
  scrollHeader?: ReactNode; scrollKey: string;
}) {
  const localRef = useRef<HTMLDivElement>(null);
  const ref = messagesRef ?? localRef;
  const composerSlot = useRef<HTMLDivElement>(null);
  const notices = useRef<HTMLDivElement>(null);
  const trackRef = useRef<HTMLDivElement>(null);
  const spacerRef = useRef<HTMLDivElement>(null);
  const settledImeRef = useRef(0);
  const imeAnimRef = useRef<ImeSnapshot | null>(null);
  const turnPinnedRef = useRef(false);
  const initialScroll = useRef(true);
  const entryFrame = useRef(0);
  const previousKey = useRef(scrollKey);
  const consumedNonce = useRef(pinTurnNonce);
  const pendingPin = useRef<{ messageId?: string | null } | null>(null);
  const bottomTarget = useRef(0);
  const [showBottom, setShowBottom] = useState(false);
  const scene = Boolean(scrollHeader);
  const lastScrollTop = useRef(0);
  const directionDistance = useRef(0);
  const userScrollUntil = useRef(0);
  const [headerHidden, setHeaderHidden] = useState(false);
  const [inputSource, setInputSource] = useState<string | null>(null);
  const focusEmbedded = useCallback((source: string, active: boolean) => {
    setInputSource(current => active ? source : current === source ? null : current);
  }, []);
  const embeddedInput = useMemo(() => ({ focus: focusEmbedded }), [focusEmbedded]);
  useLayoutEffect(() => {
    setHeaderHidden(false);
    directionDistance.current = 0;
    userScrollUntil.current = 0;
    setInputSource(null);
  }, [scrollKey]);
  // The spacer starts exactly at the end of the real content, including its last margin.
  // Its position also works for short conversations where scrollHeight floors at clientHeight.
  const refresh = useCallback(() => {
    const list = ref.current, track = trackRef.current, spacer = spacerRef.current;
    if (!list || !track || !spacer || imeAnimRef.current) return;
    const style = getComputedStyle(list);
    const pad = parseFloat(style.paddingBottom);
    const top = parseFloat(style.paddingTop);
    const contentEnd = top + spacer.offsetTop;
    if (pendingPin.current || turnPinnedRef.current) {
      const users = track.getElementsByClassName('ai-message--user');
      const user = users.item(users.length - 1);
      const pin = pendingPin.current;
      if (user && (!pin?.messageId || user.closest<HTMLElement>('[data-message-id]')?.dataset.messageId === pin.messageId)) {
        const anchorY = user.getBoundingClientRect().top - track.getBoundingClientRect().top;
        const height = Math.max(0, list.clientHeight - top - pad - (spacer.offsetTop - anchorY));
        if (spacer.style.height !== height + 'px') spacer.style.height = height + 'px';
        if (pin) {
          pendingPin.current = null;
          turnPinnedRef.current = true;
          userScrollUntil.current = directionDistance.current = 0;
          setHeaderHidden(false);
          list.scrollTo({ top: Math.max(0, anchorY), behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
        }
      }
    }
    bottomTarget.current = Math.max(0, contentEnd + pad - list.clientHeight);
    setShowBottom(bottomTarget.current - list.scrollTop > 120);
  }, [ref]);

  useLayoutEffect(() => {
    const list = ref.current!, track = trackRef.current!, spacer = spacerRef.current!;
    const slot = composerSlot.current!, notice = notices.current!, panel = slot.parentElement!;
    const measureComposer = () => {
      if (imeAnimRef.current) return;
      panel.style.setProperty('--room-compose-height', slot.offsetHeight + 'px');
      panel.style.setProperty('--room-notice-height', notice.offsetHeight + 'px');
      refresh();
    };
    measureComposer();
    const dockObserver = new ResizeObserver(measureComposer);
    dockObserver.observe(slot); dockObserver.observe(notice);
    const observer = new ResizeObserver(() => refresh());
    observer.observe(track); observer.observe(list);
    if (!scene) return () => { observer.disconnect(); dockObserver.disconnect(); };

    const root = document.documentElement;
    settledImeRef.current = parseFloat(getComputedStyle(root).getPropertyValue('--nautilus-ime-settled')) || 0;
    function frame(inset: number, settled: boolean) {
      const startSettled = settledImeRef.current;
      let snapshot = imeAnimRef.current;
      if (!snapshot) {
        if (settled && inset === startSettled) return;
        // Some hosts publish only the final event. Measure its old layout before handoff.
        if (settled) root.style.setProperty('--nautilus-ime-settled', startSettled + 'px');
        const style = getComputedStyle(list);
        const pad = parseFloat(style.paddingBottom);
        const topInset = parseFloat(style.paddingTop);
        const clientHeight = list.clientHeight, startScrollTop = list.scrollTop;
        const users = track.getElementsByClassName('ai-message--user');
        const anchor = turnPinnedRef.current ? users.item(users.length - 1) : null;
        snapshot = imeAnimRef.current = {
          startScrollTop, clientHeight, topInset, basePad: Math.max(0, pad - startSettled),
          wasPinned: list.scrollHeight - clientHeight - startScrollTop < 48,
          realContentHeight: topInset + spacer.offsetTop,
          latestTurnHeight: anchor ? spacer.getBoundingClientRect().top - anchor.getBoundingClientRect().top : null,
        };
        track.style.willChange = 'transform';
      }
      const { startScrollTop, clientHeight, topInset, basePad, realContentHeight, wasPinned, latestTurnHeight } = snapshot;
      const bottomPad = basePad + inset;
      const spacerHeight = latestTurnHeight === null ? 0 : Math.max(0, clientHeight - topInset - bottomPad - latestTurnHeight);
      const maxScroll = Math.max(0, realContentHeight + spacerHeight + bottomPad - clientHeight);
      const shift = inset > startSettled
        ? (wasPinned ? -Math.max(0, Math.min(inset - startSettled, realContentHeight - startScrollTop - clientHeight + bottomPad)) : 0)
        : Math.max(0, startScrollTop - maxScroll);
      if (!settled) {
        track.style.transform = Math.abs(shift) < .05 ? '' : 'translate3d(0,' + shift.toFixed(2) + 'px,0)';
        return;
      }
      root.style.setProperty('--nautilus-ime-settled', inset + 'px');
      if (turnPinnedRef.current) spacer.style.height = spacerHeight + 'px';
      track.style.transform = '';
      track.style.willChange = '';
      list.scrollTop = Math.max(0, startScrollTop - shift);
      lastScrollTop.current = list.scrollTop;
      settledImeRef.current = inset;
      imeAnimRef.current = null;
      measureComposer();
    }
    const end = (event: Event) => {
      const inset = (event as CustomEvent<{ inset: number }>).detail?.inset;
      if (Number.isFinite(inset)) frame(inset, true);
    };
    window.__nautilusImeFrame = frame;
    window.addEventListener('nautilus-ime-settled', end);
    return () => {
      observer.disconnect(); dockObserver.disconnect();
      if (window.__nautilusImeFrame === frame) delete window.__nautilusImeFrame;
      window.removeEventListener('nautilus-ime-settled', end);
      imeAnimRef.current = null;
      track.style.transform = track.style.willChange = '';
    };
  }, [ref, scene, refresh]);

  useLayoutEffect(() => {
    const list = ref.current!;
    return () => {
      cancelAnimationFrame(entryFrame.current);
      delete list.dataset.entering;
    };
  }, [ref, scrollKey]);
  useLayoutEffect(() => {
    const list = ref.current!, track = trackRef.current!, spacer = spacerRef.current!;
    if (previousKey.current !== scrollKey) {
      if (!(previousKey.current === 'new' && (turnPinnedRef.current || pendingPin.current))) {
        pendingPin.current = null;
        initialScroll.current = true;
        turnPinnedRef.current = false;
        spacer.style.height = '0px';
      }
      previousKey.current = scrollKey;
    }
    if (consumedNonce.current !== pinTurnNonce) {
      delete list.dataset.entering;
      consumedNonce.current = pinTurnNonce;
      pendingPin.current = { messageId: pinMessageId };
      initialScroll.current = false;
      refresh();
    } else if (initialScroll.current && track.querySelector('.ai-message')) {
      initialScroll.current = false;
      // Initial history can still have content-visibility placeholders. Keep the
      // tail aligned across their first paint without following later updates.
      list.dataset.entering = '';
      list.style.setProperty('--entry-bottom-pad', getComputedStyle(list).paddingBottom);
      list.scrollTop = list.scrollHeight;
      entryFrame.current = requestAnimationFrame(() => {
        entryFrame.current = requestAnimationFrame(() => { delete list.dataset.entering; });
      });
      lastScrollTop.current = list.scrollTop;
      refresh();
    } else refresh();
  }, [scrollKey, pinTurnNonce, pinMessageId, followSignal, refresh, ref]);
  function markUserScroll(target: EventTarget) {
    if (target instanceof Element && target.closest('.room-scroll-header')) return;
    userScrollUntil.current = performance.now() + 1500;
  }
  return <EmbeddedInputContext.Provider value={embeddedInput}><section className={`ai-room-chat tool-panel${headerHidden ? ' room-header-hidden' : ''}`}
    onPointerDownCapture={event => { if (!isTextInput(event.target)) setInputSource(null); }}>
    <div className="ai-chat-titlebar"><div className="ai-chat-title-copy"><h2>{title}</h2></div></div>
    {scrollHeader && <div className="room-scroll-header" inert={headerHidden}>{scrollHeader}</div>}
    <div className="ai-message-list" ref={ref}
      onFocusCapture={event => { if (isTextInput(event.target) && event.target.closest('.interactive-card')) setInputSource('legacy'); }}
      onBlurCapture={event => { if (isTextInput(event.target) && !isTextInput(event.relatedTarget)) focusEmbedded('legacy', false); }}
      onWheel={event => markUserScroll(event.target)}
      onTouchMove={event => markUserScroll(event.target)}
      onPointerDown={event => markUserScroll(event.target)}
      onKeyDown={event => { if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) markUserScroll(event.target); }}
      onScroll={event => {
        if (imeAnimRef.current) return;
        const node = event.currentTarget;
        const next = Math.max(0, node.scrollTop);
        setShowBottom(bottomTarget.current - next > 120);
        const delta = next - lastScrollTop.current;
        lastScrollTop.current = next;
        if (!scrollHeader) return;
        if (next <= 0) { setHeaderHidden(false); directionDistance.current = 0; return; }
        if (performance.now() > userScrollUntil.current || Math.abs(delta) < 0.5) return;
        // A reversal starts a fresh threshold; tiny finger movements don't toggle the header.
        directionDistance.current = Math.sign(delta) === Math.sign(directionDistance.current) ? directionDistance.current + delta : delta;
        if (Math.abs(directionDistance.current) >= 18) {
          setHeaderHidden(directionDistance.current > 0);
          directionDistance.current = 0;
        }
      }} aria-live="off">
      <div className="ai-message-track" ref={trackRef}>{children}<div className="ai-turn-spacer" ref={spacerRef} aria-hidden="true" /></div>
    </div>
    <button type="button" className="room-scroll-bottom-btn" data-visible={showBottom} inert={!showBottom} aria-hidden={!showBottom} aria-label="回到底部" onClick={() => ref.current?.scrollTo({ top: bottomTarget.current, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })}><ArrowDown size={18}/></button>
    <div ref={notices} className="ai-chat-notice">{notice}</div>
    <div ref={composerSlot} className={`embedded-composer-slot${inputSource ? ' is-hidden' : ''}`} inert={Boolean(inputSource)} aria-hidden={Boolean(inputSource)}><div>{composer}</div></div>
  </section></EmbeddedInputContext.Provider>;
}

export function LearningMessage({ id, role, status, state, children, assistantLabel = 'AI 学习伙伴' }: { id?: string; role: 'user' | 'assistant'; status?: string; state?: string; children: ReactNode; assistantLabel?: string }) {
  return <article id={id} className={`ai-message ai-message--${role}${state ? ` ai-message--${state}` : ''}`}>
    <div className="ai-message-meta">{role === 'user' ? <UserRound size={14} /> : <Bot size={14} />}<span>{role === 'user' ? '我' : assistantLabel}</span>{status && <small>{status}</small>}</div>
    {children}
  </article>;
}

export type MessageVersion = { disabled?: boolean; index: number; count: number; onPrevious: () => void; onNext: () => void };

function MessageVersions({ version, label }: { version?: MessageVersion; label: '回答' | '消息' }) {
  if (!version || version.count < 2) return null;
  return <div className="ai-reply-versions" role="group" aria-label={`${label}版本`}>
    <button type="button" className="icon-button" aria-label={`上一个${label}`} title={`上一个${label}`} disabled={version.disabled || version.index === 0} onClick={version.onPrevious}><ChevronLeft size={15} /></button>
    <span aria-label={`${label} ${version.index + 1}/${version.count}`}>{version.index + 1}/{version.count}</span>
    <button type="button" className="icon-button" aria-label={`下一个${label}`} title={`下一个${label}`} disabled={version.disabled || version.index === version.count - 1} onClick={version.onNext}><ChevronRight size={15} /></button>
  </div>;
}

export function CopyMessageButton({ content, label = '复制' }: { content: string; label?: string }) {
  const [copyState, setCopyState] = useState('');
  useEffect(() => {
    if (!copyState) return;
    const timer = window.setTimeout(() => setCopyState(''), 2500);
    return () => window.clearTimeout(timer);
  }, [copyState]);
  async function copy() {
    try {
      try {
        if (!navigator.clipboard?.writeText) throw new Error('Clipboard API unavailable');
        await navigator.clipboard.writeText(content);
      } catch {
        // WSL's HTTP IP address is not a secure context; keep copy usable there.
        const previous = document.activeElement as HTMLElement | null;
        const input = document.createElement('textarea');
        input.value = content;
        input.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
        document.body.appendChild(input);
        try {
          input.select();
          if (!document.execCommand('copy')) throw new Error('Copy rejected');
        } finally { input.remove(); previous?.focus({ preventScroll: true }); }
      }
      setCopyState('已复制');
    } catch { setCopyState('复制失败，请手动选择正文复制'); }
  }
  return <>
    <button className="icon-button" type="button" aria-label={label} disabled={!content} onClick={() => void copy()} title={copyState || label}>{copyState === '已复制' ? <Check size={15} /> : <Copy size={15} />}</button>
    {copyState && <span className={copyState === '已复制' ? 'reply-sr-only' : ''} role="status">{copyState}</span>}
  </>;
}

export function LearningReplyActions({ content, onRetry, retryDisabled, onBranch, branchDisabled, version, more, info, hideBranch = false }: {
  content: string; onRetry?: () => void; retryDisabled?: boolean; onBranch?: () => void; branchDisabled?: boolean; version?: MessageVersion; more?: ReactNode; info?: ReactNode; hideBranch?: boolean;
}) {
  return <div className="ai-reply-actions" role="group" aria-label="回复操作">
    <MessageVersions version={version} label="回答" />
    <CopyMessageButton content={content} />
    <button className="icon-button" type="button" aria-label="重新生成" disabled={retryDisabled || !onRetry} onClick={onRetry} title="重新生成"><RefreshCw size={15} /></button>
    {!hideBranch && <button className="icon-button" type="button" aria-label={onBranch ? '从这里创建分支' : '分支（尚未实现）'} disabled={branchDisabled || !onBranch} title={onBranch ? '从这里创建分支' : '分支（尚未实现）'} onClick={onBranch}><GitBranch size={15} /></button>}
    {info}{more}
  </div>;
}

export type ShareMessage = { id: string; role: 'user' | 'assistant'; content: string; created_at?: string };

function messageTime(value?: string) {
  if (!value) return '发送时间未知';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '发送时间未知';
  const prefix = date.toDateString() === new Date().toDateString() ? '今天' : date.getFullYear() + '年' + (date.getMonth()+1) + '月' + date.getDate() + '日';
  return prefix + ' ' + [date.getHours(), date.getMinutes(), date.getSeconds()].map(n => String(n).padStart(2, '0')).join(':');
}

async function copyText(value: string) {
  if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(value); return; }
  const input = document.createElement('textarea'); input.value = value; input.style.cssText = 'position:fixed;left:-9999px;top:0'; document.body.appendChild(input);
  try { input.select(); if (!document.execCommand('copy')) throw new Error('copy failed'); } finally { input.remove(); }
}

function ShareDialog({ items, onClose }: { items: ShareMessage[]; onClose: () => void }) {
  const [selected, setSelected] = useState(() => new Set(items.map(item => item.id)));
  const chosen = items.filter(item => selected.has(item.id));
  const text = chosen.map(item => `${item.role === 'user' ? '我' : 'AI 学习伙伴'}：\n${item.content}`).join('\n\n');
  function toggle(id: string) { setSelected(previous => { const next = new Set(previous); if (next.has(id)) next.delete(id); else next.add(id); return next; }); }
  function selectAll() { setSelected(previous => previous.size === items.length ? new Set() : new Set(items.map(item => item.id))); }
  async function shareText() {
    try { if (navigator.share) await navigator.share({ text }); else await copyText(text); } catch { /* 用户取消分享 */ }
  }
  async function shareImage() {
    const lines = text.split('\n'); const width = 900; const lineHeight = 30; const canvas = document.createElement('canvas'); canvas.width = width; canvas.height = Math.max(180, 70 + lines.length * lineHeight); const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.fillStyle = '#f7fafc'; ctx.fillRect(0, 0, width, canvas.height); ctx.fillStyle = '#253843'; ctx.font = '20px system-ui, sans-serif'; lines.forEach((line, index) => ctx.fillText(line.slice(0, 70), 36, 48 + index * lineHeight));
    const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/png'));
    if (!blob) return;
    try { const file = new File([blob], '学海无涯对话.png', { type: 'image/png' }); if (navigator.share && (!navigator.canShare || navigator.canShare({ files: [file] }))) await navigator.share({ files: [file], title: '学海无涯对话' }); else { const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = file.name; link.click(); URL.revokeObjectURL(link.href); } } catch { /* 用户取消分享 */ }
  }
  return <DialogPortal><div className="message-share-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}><section className="message-share-dialog" role="dialog" aria-modal="true" aria-label="分享提示">
    <header><h2>分享提示</h2><button className="icon-button" type="button" aria-label="关闭分享提示" onClick={onClose}>×</button></header>
    <p className="message-share-time">选择要分享的对话内容</p>
    <button className="message-share-select-all" type="button" onClick={selectAll}>{selected.size === items.length ? '取消全选' : '全选'}</button>
    <div className="message-share-list">{items.map(item => <label key={item.id}><input type="checkbox" checked={selected.has(item.id)} onChange={() => toggle(item.id)} /><span>{item.role === 'user' ? '我' : 'AI'}：{item.content.slice(0, 90)}</span></label>)}</div>
    <div className="message-share-actions"><button className="button button--quiet" type="button" disabled={!chosen.length} onClick={() => void shareText()}>以文本分享</button><button className="button button--accent" type="button" disabled={!chosen.length} onClick={() => void shareImage()}><Share2 size={15} />以截图图片分享</button></div>
  </section></div></DialogPortal>;
}

export function LearningUserMessage({ scene = false, draftKey, content, automatic, editing, onStartEdit, onCancelEdit, onSendEdit, editDisabled, sendDisabled, version, attachments, maxLength, createdAt, shareItems }: {
  scene?: boolean; draftKey?: string | null; content: string; automatic?: boolean; editing: boolean; onStartEdit: () => void; onCancelEdit: () => void;
  onSendEdit: (content: string) => Promise<boolean>; editDisabled?: boolean; sendDisabled?: boolean;
  version?: MessageVersion; attachments?: ReactNode; maxLength?: number; createdAt?: string; shareItems?: ShareMessage[];
}) {
  const [draft, setDraft] = useState(content);
  const [draftError, setDraftError] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const sending = useRef(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const editButton = useRef<HTMLButtonElement>(null);
  const bubble = useRef<HTMLDivElement>(null);
  const pressTimer = useRef<number | null>(null);
  const [mobileMenu, setMobileMenu] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const origin = useRef({x:0, y:0});
  const menu = useRef<HTMLElement>(null);
  function clearPress() {
    if (pressTimer.current !== null) clearTimeout(pressTimer.current);
    pressTimer.current = null;
  }
  useEffect(() => clearPress, []);
  useLayoutEffect(() => {
    if (!mobileMenu || !scene || !bubble.current || !menu.current) return;
    const anchor = bubble.current.getBoundingClientRect();
    const card = menu.current;
    const shade = card.parentElement!;
    shade.style.setProperty('--bubble-top', (anchor.top - 2) + 'px');
    shade.style.setProperty('--bubble-bottom', (anchor.bottom + 5) + 'px');
    shade.style.setProperty('--bubble-left', (anchor.left - 2) + 'px');
    shade.style.setProperty('--bubble-right', (anchor.right + 5) + 'px');
    const top = anchor.bottom + 6 + card.offsetHeight > innerHeight - 12 ? anchor.top - card.offsetHeight - 6 : anchor.bottom + 6;
    card.style.top = Math.max(12, Math.min(top, innerHeight - card.offsetHeight - 12)) + 'px';
    card.style.left = Math.max(8, Math.min(anchor.right - card.offsetWidth, innerWidth - card.offsetWidth - 8)) + 'px';
    card.querySelector('button')?.focus({ preventScroll: true });
  }, [mobileMenu, scene]);
  useEffect(() => {
    if (!mobileMenu && !shareOpen) return;
    const close = (event: Event) => {
      if (event instanceof KeyboardEvent && event.key !== 'Escape') return;
      event.preventDefault();
      if (shareOpen) setShareOpen(false); else setMobileMenu(false);
    };
    document.addEventListener('keydown', close);
    document.addEventListener('nautilus:study-back', close);
    window.addEventListener('nautilus:study-back', close);
    return () => { document.removeEventListener('keydown', close); document.removeEventListener('nautilus:study-back', close); window.removeEventListener('nautilus:study-back', close); };
  }, [mobileMenu, shareOpen]);
  useLayoutEffect(() => {
    if (editing) { const saved = readLocalDraft<{ text: string }>(draftKey ?? null); setDraft(typeof saved?.text === 'string' ? saved.text : content); input.current?.focus({ preventScroll: true }); }
  }, [editing, content, draftKey]);
  useLayoutEffect(() => {
    if (editing && input.current) {
      input.current.style.height = 'auto';
      input.current.style.height = `${input.current.scrollHeight}px`;
    }
  }, [editing, draft]);
  function cancel() {
    if (sending.current) return;
    if (!writeLocalDraft(draftKey ?? null, null)) { setDraftError(true); return; }
    onCancelEdit();
    window.requestAnimationFrame(() => editButton.current?.focus({ preventScroll: true }));
  }
  async function submit() {
    if (sending.current || sendDisabled || !draft.trim()) return;
    sending.current = true; setSubmitting(true);
    try { if (await onSendEdit(draft.trim())) { writeLocalDraft(draftKey ?? null, null); onCancelEdit(); } }
    finally { sending.current = false; setSubmitting(false); }
  }
  const body = editing ? <div className="ai-user-bubble"><form className="ai-message-editor" aria-label="修改消息" onSubmit={event => { event.preventDefault(); void submit(); }}>
    <textarea ref={input} aria-label="修改消息内容" value={draft} onChange={event => { const text = event.target.value; setDraft(text); setDraftError(!writeLocalDraft(draftKey ?? null, { text })); }} maxLength={maxLength} rows={2} disabled={submitting}
      onKeyDown={event => {
        if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
        if (event.key === 'Escape') { event.preventDefault(); cancel(); }
        if (event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault(); void submit(); }
      }} />
    {draftError && <p role="alert" className="form-error">修改草稿暂时无法保存到本机。</p>}
    <div className="ai-message-editor-actions">
      <button className="button button--quiet" type="button" disabled={submitting} onClick={cancel}>取消</button>
      <button className="button button--accent" type="submit" disabled={submitting || sendDisabled || !draft.trim()}>{submitting ? '发送中…' : '发送'}</button>
    </div>
  </form></div> : <>
    <div ref={bubble} className="ai-user-bubble"
      onPointerDown={event => {
        if (event.pointerType === 'mouse' || event.button !== 0) return;
        clearPress(); origin.current = {x:event.clientX, y:event.clientY};
        pressTimer.current = window.setTimeout(() => { setMobileMenu(true); navigator.vibrate?.(8); }, 480);
      }}
      onPointerMove={event => { if (Math.hypot(event.clientX-origin.current.x,event.clientY-origin.current.y)>9) clearPress(); }}
      onPointerUp={clearPress} onPointerCancel={clearPress} onContextMenu={event => {
        if (scene || window.matchMedia('(pointer: coarse)').matches) { event.preventDefault(); clearPress(); setMobileMenu(true); }
      }}>{attachments}<div className="ai-message-content">{content}</div></div>
    <div className="ai-reply-actions ai-user-actions" role="group" aria-label="消息操作">
      <MessageVersions version={version} label="消息" />
      <CopyMessageButton content={content} />
      <button ref={editButton} className="icon-button" type="button" aria-label="修改" title="修改" disabled={editDisabled} onClick={onStartEdit}><Pencil size={15} /></button>
    </div>
  </>;
  const items = shareItems?.length ? shareItems : [{ id: 'current', role: 'user' as const, content, created_at: createdAt }];
  const mobileLayer = mobileMenu && !editing && <DialogPortal><div className={scene ? "message-menu-backdrop room-message-menu" : "message-menu-backdrop"} onMouseDown={event => { if (event.target === event.currentTarget) setMobileMenu(false); }}><section ref={menu} className="message-action-sheet" role="dialog" aria-modal="true" aria-label="消息操作">
    <time>{messageTime(createdAt)}</time>
    <button type="button" onClick={() => { void copyText(content); setMobileMenu(false); }}><Copy size={16}/>复制</button>
    <button type="button" onClick={() => { const range = document.createRange(); if (bubble.current) { range.selectNodeContents(bubble.current); const selection = window.getSelection(); selection?.removeAllRanges(); selection?.addRange(range); } setMobileMenu(false); }}><ScanText size={16}/>选择文本</button>
    <button type="button" disabled={editDisabled} onClick={() => { setMobileMenu(false); onStartEdit(); }}><Pencil size={16}/>编辑消息</button>
    <button type="button" onClick={() => { setMobileMenu(false); setShareOpen(true); }}><Share2 size={16} />分享</button>
  </section></div></DialogPortal>;
  const rendered = automatic && !editing ? <details className="ai-learning-prompt"><summary>自动发送的学习提示</summary>{body}</details> : <LearningMessage role="user" state={editing ? 'editing' : undefined}>{body}</LearningMessage>;
  return <>{rendered}{mobileLayer}{shareOpen && <ShareDialog items={items} onClose={() => setShareOpen(false)} />}</>;
}

export function LearningComposer({ id, label = '输入学习问题', value, onChange, onSubmit, onKeyDown, placeholder, disabled, sendDisabled, maxLength, textareaRef, attachments, tools, suggestions, actions, sendSettings, sendLabel = '发送问题', scene = false, onStop, onQueue, queueTray, modelSelector, clock, inputError, collapseSignal = 0, voiceContext, onVoiceSend, nextSuggestion = '', onExpandedChange }: {
  voiceContext?: string; onVoiceSend?: (text: string) => void;
  onExpandedChange?: (expanded: boolean) => void; queueTray?: ReactNode; onQueue?: () => void; clock?: ReactNode; inputError?: string; collapseSignal?: number;
  nextSuggestion?: string; scene?: boolean; modelSelector?: ReactNode; onStop?: () => void; id: string; label?: string; value: string; onChange: (value: string) => void;
  onSubmit: FormEventHandler<HTMLFormElement>; onKeyDown?: KeyboardEventHandler<HTMLTextAreaElement>;
  placeholder: string; disabled?: boolean; sendDisabled?: boolean; maxLength?: number;
  textareaRef?: RefObject<HTMLTextAreaElement | null>; attachments?: ReactNode | ((slot: HTMLElement | null) => ReactNode); tools?: ReactNode; suggestions?: ReactNode; actions?: ReactNode; sendSettings?: ReactNode; sendLabel?: string;
}) {
  const { glow } = useStudyRoomTheme();
  const localRef = useRef<HTMLTextAreaElement>(null);
  const ref = textareaRef ?? localRef;
  const [triggerSlot, setTriggerSlot] = useState<HTMLSpanElement | null>(null);
  const attachmentView = typeof attachments === 'function' ? attachments(triggerSlot) : attachments;
  const voice = useStudyVoice({
    enabled: scene && !!onVoiceSend && !disabled && !sendDisabled,
    context: voiceContext, reset: collapseSignal, draft: value, onChange, onAutoSend: onVoiceSend,
  });
  const listening = voice.phase === 'starting' || voice.phase === 'listening';
  const suggested = !value.trim() && Boolean(nextSuggestion) && !disabled;
  const suggestionRef = useRef<HTMLButtonElement>(null);
  const touchHint = useRef<{ hint: string; tap?: { time: number; x: number; y: number } } | null>(null);
  useLayoutEffect(() => { touchHint.current = null; }, [nextSuggestion, suggested, id, collapseSignal]);
  const formRef = useRef<HTMLFormElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [overflows, setOverflows] = useState(false);
  // Collapse only when the parent confirms a send; failed sends retain the editor.
  useEffect(() => { setExpanded(false); }, [collapseSignal]);
  useLayoutEffect(() => { onExpandedChange?.(expanded); }, [expanded, onExpandedChange]);
  const textMetrics = useRef<{ padding: number; limit: number } | null>(null);
  const resize = useCallback(() => {
    const node = ref.current;
    if (!node) return;
    const hintHeight = suggestionRef.current?.scrollHeight ?? 0;
    if (!scene) {
      node.style.height = 'auto';
      node.style.height = Math.max(node.scrollHeight, hintHeight ? hintHeight + 12 : 0) + 'px';
      return;
    }
    if (!textMetrics.current) {
      const style = getComputedStyle(node);
      const padding = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
      textMetrics.current = { padding, limit: parseFloat(style.lineHeight) * 4 + padding };
    }
    const { padding, limit } = textMetrics.current;
    const top = node.scrollTop;
    node.style.height = '0px';
    const natural = Math.max(node.scrollHeight, hintHeight ? hintHeight + padding : 0);
    setOverflows(natural > limit + 1);
    node.style.height = formRef.current?.classList.contains('is-expanded') ? '100%' : Math.min(natural, limit) + 'px';
    node.scrollTop = top;
  }, [ref, scene]);
  useLayoutEffect(() => { resize(); }, [resize, value, nextSuggestion, suggested, expanded]);
  useEffect(() => {
    const node = ref.current;
    if (!scene || !node) return;
    let width = -1;
    const observer = new ResizeObserver(([entry]) => {
      if (width === entry.contentRect.width) return;
      width = entry.contentRect.width;
      textMetrics.current = null;
      resize();
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [ref, scene, resize]);
  useLayoutEffect(() => {
    if (!expanded || !scene) return;
    const form = formRef.current;
    const viewport = window.visualViewport;
    const place = () => {
      form?.style.setProperty('--composer-top', `${viewport?.offsetTop ?? 0}px`);
      form?.style.setProperty('--composer-left', `${viewport?.offsetLeft ?? 0}px`);
      form?.style.setProperty('--composer-width', `${viewport?.width ?? window.innerWidth}px`);
      form?.style.setProperty('--composer-height', `${viewport?.height ?? window.innerHeight}px`);
    };
    place();
    viewport?.addEventListener('resize', place);
    viewport?.addEventListener('scroll', place);
    window.addEventListener('resize', place);
    return () => {
      viewport?.removeEventListener('resize', place);
      viewport?.removeEventListener('scroll', place);
      window.removeEventListener('resize', place);
    };
  }, [expanded, scene]);
  function toggleExpanded() {
    setExpanded(previous => !previous);
    ref.current?.focus({ preventScroll: true });
  }
  const input = (<div className={`next-suggestion-input${scene && (overflows || expanded) ? ' has-expand-control' : ''}`}>
    {scene && (overflows || expanded) && <button className="composer-expand" type="button" aria-label={expanded ? '收起全屏输入' : '展开全屏输入'} aria-expanded={expanded} aria-controls={id}
      onPointerDown={event => event.preventDefault()} onClick={toggleExpanded}>{expanded ? <ChevronDown size={14}/> : <ChevronUp size={14}/>}</button>}
    <textarea ref={ref} id={id} value={value} onChange={event => { touchHint.current = null; voice.cancel(); onChange(event.target.value); }}
      onBlur={() => { touchHint.current = null; }}
      onClick={event => {
        if (!suggested || value || !event.detail || !window.matchMedia('(pointer: coarse)').matches) return;
        // Count a double tap only after the first tap has opened the editor.
        if (touchHint.current?.hint !== nextSuggestion) {
          touchHint.current = { hint: nextSuggestion };
          return;
        }
        const last = touchHint.current.tap;
        const time = performance.now();
        if (last && time - last.time <= 350 && Math.hypot(event.clientX - last.x, event.clientY - last.y) <= 24) {
          touchHint.current = null;
          onChange(nextSuggestion);
        } else {
          touchHint.current.tap = {time, x: event.clientX, y: event.clientY};
        }
      }}
      onKeyDown={event => {
        // Full-screen editing uses Return for a new line, as in the approved mobile editor.
        if (scene && expanded && event.key === 'Enter' && !event.ctrlKey && !event.metaKey) return;
        if (onKeyDown) { onKeyDown(event); return; }
        if (event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
          event.preventDefault();
          if (!disabled && !sendDisabled && (value.trim() || suggested)) event.currentTarget.form?.requestSubmit();
        }
      }} placeholder={suggested ? '' : placeholder} rows={1} maxLength={maxLength} disabled={disabled} />
      {suggested && <button ref={suggestionRef} className="next-suggestion-text" type="button" aria-label="编辑建议" onClick={() => { onChange(nextSuggestion); ref.current?.focus(); }}>{nextSuggestion}</button>}
      {scene && expanded && inputError && <p className="composer-error" role="alert">{inputError}</p>}
    </div>);
  if (scene) return <ComposerToolsContext.Provider value={{ tools }}><div className={'composer-dock' + (onStop ? ' is-thinking' : '')} data-composer-theme="FINAL" data-glow={glow}>{queueTray}<form ref={formRef} className={`ai-composer scene-composer composer-shell composer-revised${expanded ? ' is-expanded' : ''}`} aria-label={expanded ? '全屏输入' : undefined} onSubmit={event => { voice.cancel(); onSubmit(event); }}
    onKeyDown={event => {
      if (expanded && event.key === 'Escape' && !document.querySelector('[role="dialog"], .conversation-model-backdrop, .reasoning-popover, .search-picker-panel, .chat-materials-panel') && !formRef.current?.querySelector('details[open], .attachment-picker-menu')) {
        event.preventDefault(); event.stopPropagation(); toggleExpanded();
      }
    }}>
    <label htmlFor={id}>{label}</label>
    <div className="composer-glow-layer" aria-hidden="true"><span className="mesh-orb m1"/><span className="mesh-orb m2"/><span className="mesh-orb m3"/><span className="mesh-orb m4"/></div>
    {attachmentView}
    {input}
    {listening && <div className="voice-strip">
      <span className="voice-dot" style={{ transform: `scale(${0.75 + voice.level * 0.65})` }}/>
      <span className="voice-msg">{voice.phase === 'starting' ? '正在启动语音…' : '正在听…'}</span>
      <button type="button" className="voice-action" onClick={voice.cancel}>取消</button>
    </div>}
    {voice.phase === 'countdown' && <button type="button" className="voice-strip" onClick={() => { voice.cancel(); ref.current?.focus(); }}>
      即将发送<span className="voice-bar"><i style={{ transform: `scaleX(${voice.remaining})` }}/></span><span className="voice-action">点击修改</span>
    </button>}
    {voice.phase === 'error' && <button type="button" className="voice-strip voice-error" onClick={voice.retry}>{voice.message}</button>}
    <div className="scene-composer-toolbar">
      <div className="scene-primary-tools"><span className="plus-slot" ref={setTriggerSlot}/>{modelSelector}{sendSettings}{clock}</div>
      {onQueue && value.trim() && <button type="button" className="composer-queue-btn" onClick={() => { voice.cancel(); onQueue(); }}><Clock3 size={13}/>排队</button>}
      <span className={'voice-mic-wrap' + (listening ? ' is-listening' : '')}>
        <span className="voice-mic-halo" style={{ transform: `scale(${0.84 + voice.level * 0.34})` }}/>
        <button type="button" className="voice-mic-btn" aria-label={listening ? '结束听写' : '语音转文字'} aria-pressed={listening}
          disabled={disabled || sendDisabled} onClick={listening ? voice.stop : voice.start}><Mic size={16}/></button>
      </span>
      {onStop && onQueue && value.trim() ? <button type="submit" className="scene-send is-interrupt-mode" aria-label="立即打断并发送"><Zap size={18}/></button>
        : onStop ? <button className="scene-send" type="button" onClick={onStop} aria-label="停止生成" title="停止生成"><Square size={17} fill="currentColor" /></button>
        : <button className={`scene-send${suggested ? ' is-suggested' : ''}`} type="submit" disabled={disabled || sendDisabled || !value.trim() && !suggested} aria-label={sendLabel} title={sendLabel}><ArrowUp size={22} /></button>}
    </div>
  </form></div></ComposerToolsContext.Provider>;
  return <form className={`ai-composer${suggestions ? " ai-composer--suggestions" : ""}`} onSubmit={onSubmit}>
    {suggestions && <div className="ai-composer-suggestions">{suggestions}</div>}
    <label htmlFor={id}>{label}</label>
    <div className={`ai-composer-input${attachmentView ? "" : " ai-composer-input--plain"}`}>{attachmentView}
    {input}</div>
    <div className="ai-composer-actions"><span>Enter 发送 · Shift+Enter 换行</span>
      <div>{tools}{actions}{sendSettings}<button className={`button button--accent button--with-icon${suggested ? ' is-suggested' : ''}`} type="submit" disabled={disabled || sendDisabled || !value.trim() && !suggested}><Send size={14} />{sendLabel}</button></div>
    </div>
  </form>;
}
