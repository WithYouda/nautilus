import { useEffect, useRef, useState, type MutableRefObject } from 'react';
import { Check, GitMerge, Pencil } from 'lucide-react';
import {
  compareBranches,
  confirmBranchComparison,
  type BranchComparison as Preview,
  type BranchMapNode,
  type MergeSelection,
  type MergeTurn,
  type MergeVariant,
} from './api';
import { BranchJump } from './BranchSourceLink';
import { ModelSummary } from './ModelControl';
import LearningMarkdown from './LearningMarkdown';

type Props = {
  kind: 'conversation' | 'discussion';
  left: string;
  right: string;
  initiator: string;
  nodes: BranchMapNode[];
  onSaved: (id: string) => Promise<void>;
  onBusy: (busy: boolean) => void;
  onRead: (reading: boolean) => void;
  onBack: () => void;
  backRef: MutableRefObject<() => void>;
};
export default function BranchComparison({
  kind,
  left,
  right,
  initiator,
  nodes,
  onSaved,
  onBusy,
  onRead,
  onBack,
  backRef,
}: Props) {
  const titles = [left, right].map((id) => nodes.find((n) => n.id === id)?.title ?? '所选对话');
  const [title, setTitle] = useState(() =>
    (titles[0] === titles[1] ? titles[0].slice(0, 53) + ' · 合并笔记' : titles.join('与')).slice(0, 60),
  );
  const [titleEdit, setTitleEdit] = useState(false),
    [preview, setPreview] = useState<Preview | null>(null),
    [retry, setRetry] = useState(0);
  const [choices, setChoices] = useState<Record<string, MergeSelection>>({}),
    [editing, setEditing] = useState<Record<string, string>>({});
  const [showResult, setShowResult] = useState(false),
    [saving, setSaving] = useState(false),
    [saved, setSaved] = useState(''),
    [error, setError] = useState('');
  const [reading, setReading] = useState<{ side: number; turn: MergeTurn } | null>(null),
    scroll = useRef<HTMLDivElement>(null),
    scrollTop = useRef(0);
  const alive = useRef(true),
    savingRef = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    setPreview(null);
    setChoices({});
    setEditing({});
    setError('');
    compareBranches(kind, left, right, initiator, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setPreview(next);
        setShowResult(!next.cards.some((c) => c.conflict));
        setChoices(
          Object.fromEntries(
            next.cards
              .filter((c) => !c.conflict)
              .map((c) => [c.id, { id: c.id, choice: 'auto', text: c.variants[0].text }]),
          ),
        );
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : '合并内容暂时无法整理');
      });
    return () => controller.abort();
  }, [kind, left, right, initiator, retry]);
  function read(side: number, id?: string) {
    const source = preview?.sources[side];
    const turn = source?.turns.find((t) => t.id === (id ?? source.leaf_id) || t.question_id === id);
    if (!turn) return;
    scrollTop.current = scroll.current?.scrollTop ?? 0;
    setReading({ side, turn });
    onRead(true);
  }
  backRef.current = () => {
    setReading(null);
    onRead(false);
    requestAnimationFrame(() => {
      if (scroll.current) scroll.current.scrollTop = scrollTop.current;
    });
  };
  function choose(id: string, choice: MergeSelection['choice'], text: string) {
    setChoices((s) => ({ ...s, [id]: { id, choice, text } }));
    setEditing((s) => {
      const next = { ...s };
      delete next[id];
      return next;
    });
  }
  const cards = preview?.cards ?? [],
    selected = cards.map((c) => choices[c.id]).filter((s): s is MergeSelection => Boolean(s));
  const unresolved = cards.filter((c) => !choices[c.id] || c.id in editing).length;
  async function save() {
    if (!preview?.preview_id || unresolved || !title.trim() || savingRef.current) return;
    savingRef.current = true;
    setSaving(true);
    onBusy(true);
    setError('');
    try {
      let id = saved;
      if (!id) {
        id = (await confirmBranchComparison(preview.preview_id, title, selected)).id;
        setSaved(id);
      }
      if (alive.current) await onSaved(id);
    } catch (err) {
      if (alive.current) setError(err instanceof Error ? err.message : '无法保存或打开，请重试');
    } finally {
      savingRef.current = false;
      if (alive.current) {
        setSaving(false);
        onBusy(false);
      }
    }
  }
  function citation(v: MergeVariant) {
    const side = v.side === 'left' ? 0 : 1;
    return (
      <button key={v.side} type="button" className="br-cite" onClick={() => read(side, v.id)}>
        原文 {side === 0 ? 'A' : 'B'}
        <BranchJump />
      </button>
    );
  }
  if (reading)
    return (
      <article className="br-original">
        <div className="br-byline">
          <b className="br-key">{reading.side === 0 ? 'A' : 'B'}</b>来源原文
        </div>
        <h3>{titles[reading.side]}</h3>
        <h4>原问题</h4>
        <p>{reading.turn.question}</p>
        <h4>原回答</h4>
        <LearningMarkdown>{reading.turn.answer}</LearningMarkdown>
      </article>
    );
  if (!preview)
    return (
      <section className="br-state" aria-label="分支比较">
        {error ? (
          <>
            <p role="alert">{error}</p>
            <button type="button" className="br-secondary" onClick={() => setRetry((n) => n + 1)}>
              重新整理
            </button>
          </>
        ) : (
          <p role="status">正在比较两条对话…</p>
        )}
      </section>
    );
  return (
    <section className="br-document" aria-label="分支比较">
      <div className="br-doc-scroll" ref={scroll}>
        <div className="br-paper">
          <section className="br-origins">
            <h3 className="br-kicker">合并来源</h3>
            <div className="br-doc-sources">
              {titles.map((t, i) => (
                <button
                  type="button"
                  className="br-doc-source"
                  key={i}
                  aria-label={`查看来源 ${i ? 'B' : 'A'}：${t}`}
                  onClick={() => read(i)}
                >
                  <b className="br-key">{i ? 'B' : 'A'}</b>
                  <span className="br-source-copy">
                    <strong>{t}</strong>
                    <small>{preview.sources[i]?.last_question}</small>
                  </span>
                  <BranchJump />
                </button>
              ))}
            </div>
          </section>
          <section className="br-manuscript">
            {preview.empty_reason ? (
              <>
                <h3 className="br-doc-title">没有新增内容</h3>
                <p className="br-muted" role="status">
                  {preview.empty_reason}
                </p>
                <button type="button" className="br-secondary" onClick={onBack}>
                  返回选取
                </button>
              </>
            ) : (
              <>
                <p className="br-kicker">新对话标题</p>
                <div className="br-edit-title">
                  {titleEdit ? (
                    <input
                      autoFocus
                      aria-label="新对话标题"
                      maxLength={60}
                      className="br-inline-edit"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.nativeEvent.isComposing) setTitleEdit(false);
                      }}
                    />
                  ) : (
                    <h3 className="br-doc-title">{title}</h3>
                  )}
                  <button
                    type="button"
                    className="br-icon"
                    disabled={saving || !!saved}
                    aria-label={titleEdit ? '完成编辑' : '编辑标题'}
                    onClick={() => setTitleEdit(!titleEdit)}
                  >
                    {titleEdit ? <Check /> : <Pencil />}
                  </button>
                </div>
                {cards
                  .filter((c) => c.conflict)
                  .map((c) => (
                    <section className="br-conflict" key={c.id}>
                      <header className="br-conflict-head">
                        <small>{choices[c.id] ? '已解决' : '冲突'}</small>
                        <h4>{c.topic}</h4>
                      </header>
                      {c.variants.map((v) => {
                        const key = v.side === 'left' ? 'A' : 'B',
                          chosen = choices[c.id]?.choice === v.side;
                        return (
                          <div key={v.side} className="br-variant">
                            <button
                              type="button"
                              className="br-variant-pick"
                              disabled={saving || !!saved}
                              aria-label={`采用 ${key} · ${c.topic}`}
                              aria-pressed={chosen}
                              onClick={() => choose(c.id, v.side, v.text)}
                            >
                              <span className="br-choice-mark">{chosen ? '✓' : key}</span>
                              <span className="br-variant-text">
                                <small>
                                  {chosen ? '已采用' : '采用'} {key}
                                </small>
                                {v.text}
                              </span>
                            </button>
                            <button
                              type="button"
                              className="br-icon"
                              aria-label={`查看原文 ${key} · ${c.topic}`}
                              onClick={() => read(v.side === 'left' ? 0 : 1, v.id)}
                            >
                              <BranchJump />
                            </button>
                          </div>
                        );
                      })}
                      {c.id in editing ? (
                        <>
                          <textarea
                            className="br-inline-edit"
                            autoFocus
                            aria-label={'手动合并 · ' + c.topic}
                            placeholder="写下最终采用的结论"
                            rows={3}
                            value={editing[c.id]}
                            onChange={(e) => setEditing({ ...editing, [c.id]: e.target.value })}
                          />
                          <div className="br-actions">
                            <button
                              type="button"
                              className="br-secondary"
                              disabled={!editing[c.id].trim()}
                              onClick={() => choose(c.id, 'manual', editing[c.id].trim())}
                            >
                              采用这段
                            </button>
                            <button
                              type="button"
                              className="br-secondary"
                              onClick={() =>
                                setEditing((s) => {
                                  const n = { ...s };
                                  delete n[c.id];
                                  return n;
                                })
                              }
                            >
                              取消
                            </button>
                          </div>
                        </>
                      ) : (
                        <>
                          <button
                            type="button"
                            className="br-manual"
                            disabled={saving || !!saved}
                            onClick={() => setEditing({ ...editing, [c.id]: choices[c.id]?.text ?? '' })}
                          >
                            <Pencil />
                            {choices[c.id]?.choice === 'manual' ? '修改合写结果' : '手动合并'}
                          </button>
                          {choices[c.id]?.choice === 'manual' && (
                            <p className="br-doc-text">{choices[c.id].text}</p>
                          )}
                        </>
                      )}
                    </section>
                  ))}
                <button
                  type="button"
                  className="br-results-toggle"
                  aria-expanded={showResult}
                  onClick={() => setShowResult(!showResult)}
                >
                  {showResult ? '收起结果' : '查看合并结果'} · {selected.length} 项
                </button>
                {showResult && (
                  <div className="br-resolved">
                    {cards
                      .filter((c) => choices[c.id])
                      .map((c) => (
                        <div key={c.id} className="br-resolved-entry">
                          <p className="br-doc-text">{choices[c.id].text}</p>
                          {c.variants
                            .filter(
                              (v) =>
                                !c.conflict ||
                                choices[c.id].choice === 'manual' ||
                                choices[c.id].choice === v.side,
                            )
                            .map(citation)}
                        </div>
                      ))}
                  </div>
                )}
                {preview.model_config && (
                  <details className="model-config-history">
                    <summary>本次比较模型</summary>
                    <ModelSummary value={preview.model_config} />
                  </details>
                )}
              </>
            )}
            {error && <p role="alert">{error}</p>}
          </section>
        </div>
      </div>
      {preview.preview_id && (
        <footer className="br-doc-footer">
          <span className="br-kept-count" role="status">
            {unresolved
              ? `待处理 ${unresolved} 处冲突`
              : cards.some((c) => c.conflict)
                ? '冲突已处理'
                : '没有冲突'}
          </span>
          <button
            type="button"
            className="br-primary"
            disabled={saving || !!unresolved || !title.trim()}
            onClick={() => void save()}
          >
            <GitMerge />
            {saving ? '正在保存…' : saved ? '打开合并对话' : '创建合并对话'}
          </button>
        </footer>
      )}
    </section>
  );
}
