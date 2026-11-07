// Isolated verification origin. Use the exact production renderer and local
// draft implementation. Only the isolated verifier page loads this entry.
import { inspectionSpec, sourceLocation } from './source-location';
import { horizontalSpan } from './horizontal-span.mjs';
import React from 'react';
import { createRoot } from 'react-dom/client';
import GenerativeWidget from '../../src/GenerativeWidget';
import { interactiveDraftKey } from '../../src/interactive-drafts';
import { readLocalDraft } from '../../src/device-drafts';
import { widgetStateShape, compatibleWidgetState } from '../../src/widget-state-shape';
import type { GenerativeSpec, InteractiveDefinition } from '../../src/interactive-learning';
import { validWidgetState, type WidgetState } from '../../src/generative-frame';

const owner = 'verifier', scope = 'artifact-check';
const root = createRoot(document.getElementById('root')!);

Object.assign(window, {
  sourceLocation, horizontalSpan, describeState: widgetStateShape,
  compatibleState: compatibleWidgetState,
  readDraft(answer: string) {
    const draft = readLocalDraft<{ text: string }>(interactiveDraftKey(owner, 'conversation', scope, answer));
    return draft ? JSON.parse(draft.text) : null;
  },
  mountArtifact({ answer, digest, spec, initial, localParent, locateSource }: {
    answer: string; digest: string; spec: GenerativeSpec; initial?: WidgetState; localParent?: InteractiveDefinition['local_state_parent']; locateSource?: boolean;
  }) {
    if (initial != null && !validWidgetState(initial)) throw Error('提交状态与当前作品不兼容');
    const host = { owner, kind: 'conversation' as const, id: scope, answerId: answer,
      attempts: [], complete: true, streaming: false, disabled: false,
      onSubmit: async (_text: string, attempt: unknown) => {
        // Capture to the host, with no connection to a provider or real chat.
        Object.assign(window, { submitted: attempt });
        return true;
      } };
    const rendered = locateSource ? inspectionSpec(spec) : spec;
    root.render(<div data-check-answer={answer}><GenerativeWidget key={answer + digest} host={host} observationHead={(window as Window & { checkerHead?: string }).checkerHead}
      definition={{ code: '', digest, spec, initial_state: initial, local_state_parent: localParent }} spec={rendered} /></div>);
  },
});
