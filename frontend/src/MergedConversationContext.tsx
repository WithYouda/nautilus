import { useEffect, useState } from 'react';
import { GitMerge } from 'lucide-react';
import LearningMarkdown from './LearningMarkdown';
import { ModelConfigHistory } from './ModelControl';
import { BranchJump } from './BranchSourceLink';
import type { MergePoint, MergeSource, ModelRunConfig } from './api';
import './styles/merged-conversation.css';

export default function MergedConversationContext({
  content,
  sources,
  points,
  continued,
  onNavigate,
  disabled,
  config,
  purged = false,
}: {
  content: string;
  sources: MergeSource[];
  points?: MergePoint[];
  continued: boolean;
  onNavigate: (id: string, sourceId: string) => void;
  disabled?: boolean;
  config?: ModelRunConfig | null;
  purged?: boolean;
}) {
  const [open, setOpen] = useState(!continued);
  useEffect(() => setOpen(!continued), [continued]);
  return (
    <section className="merged-context" aria-label="合并对话起点">
      <div className="merged-context__heading">
        <GitMerge size={16} />
        <strong>合并对话</strong>
      </div>
      {!purged && (
        <div className="merged-context__sources" aria-label="合并来源">
          {sources.map((s, i) => (
            <button
              type="button"
              key={s.id}
              disabled={disabled || !s.available}
              onClick={() => onNavigate(s.id, s.source_id)}
            >
              <b>{i ? 'B' : 'A'}</b>
              <span>{s.title}</span>
              <BranchJump />
            </button>
          ))}
        </div>
      )}
      {purged ? (
        <p>合并内容已清除。</p>
      ) : (
        <details className="merged-context__content" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
          <summary>这次合并保留的内容</summary>
          {points?.length ? (
            points.map((point, i) => (
              <div className="merged-point" key={i}>
                <LearningMarkdown>{point.text}</LearningMarkdown>
                {point.references.map((ref) => (
                  <button
                    type="button"
                    key={ref.side}
                    aria-label={`第 ${i + 1} 项原文 ${ref.side ? 'B' : 'A'}`}
                    disabled={disabled || !ref.available}
                    onClick={() => onNavigate(ref.id, ref.source_id)}
                  >
                    {ref.side ? 'B' : 'A'}
                  </button>
                ))}
              </div>
            ))
          ) : (
            <LearningMarkdown>{content}</LearningMarkdown>
          )}
          <ModelConfigHistory config={config} />
        </details>
      )}
      <div className="merged-context__divider">从合并内容继续</div>
    </section>
  );
}
