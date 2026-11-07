// Isolated verification origin. Use the exact production renderer and local
// draft implementation. This entry is bundled by the checker, never by the app.
import React from 'react';
import { createRoot } from 'react-dom/client';
import GenerativeWidget from '../../src/GenerativeWidget';
import { interactiveDraftKey } from '../../src/interactive-drafts';
import { readLocalDraft } from '../../src/device-drafts';
import type { GenerativeSpec, GenerativeAttempt } from '../../src/interactive-learning';
import type { WidgetState } from '../../src/generative-frame';

const owner = 'verifier', scope = 'artifact-check';
const root = createRoot(document.getElementById('root')!);

Object.assign(window, {
  readDraft(answer: string) {
    const draft = readLocalDraft<{ text: string }>(interactiveDraftKey(owner, 'conversation', scope, answer));
    return draft ? JSON.parse(draft.text) : null;
  },
  mountArtifact({ answer, digest, spec, initial }: {
    answer: string; digest: string; spec: GenerativeSpec; initial?: WidgetState;
  }) {
    const attempts: GenerativeAttempt[] = initial ? [{
      version: 2, id: 'seed', answer_id: answer, digest, state: initial, text: '检查状态恢复',
    }] : [];
    const host = { owner, kind: 'conversation' as const, id: scope, answerId: answer,
      attempts, complete: true, streaming: false, disabled: false,
      onSubmit: async (_text: string, attempt: unknown) => {
        // Capture to the host, with no connection to a provider or real chat.
        Object.assign(window, { submitted: attempt });
        return true;
      } };
    root.render(<GenerativeWidget key={answer + digest} host={host}
      definition={{ code: '', digest, spec }} spec={spec} />);
  },
});
