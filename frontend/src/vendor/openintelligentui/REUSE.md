# OpenIntelligentUI reuse

Upstream: [CopilotKit/OpenIntelligentUI](https://github.com/CopilotKit/OpenIntelligentUI/tree/8391a94c1c3939c679e40ddd7bfc08a9ef690e70), commit `8391a94c1c3939c679e40ddd7bfc08a9ef690e70`.

License: MIT, Copyright (c) Atai Barkai. The complete notice is shipped in `frontend/public/licenses/OpenIntelligentUI.txt`.

The following upstream files are copied and used:

- `apps/app/src/components/generative-ui/open-generative-ui/renderer.tsx`: sandbox lifecycle, script ordering, sizing, loading, preview/throttling. CopilotKit's hook is replaced with the small Nautilus host context; its export overlay is omitted; lifecycle/error callbacks connect the existing host. The renderer itself is retained. Completed widgets apply measured height immediately so initial iframe resizing does not move the hit area during a click; streaming preview retains the original transition.
- The same directory's `schema.ts`, `process-partial-html.ts`, `trip-animator.ts` and `websandbox.d.ts` are copied unchanged.
- `frame-content.ts`: theme, frame assembly, autosizing and preview morphing. Imports point to the copied design system. Nautilus establishes CSP before all generated markup, packages modules locally, applies the existing white/red/blue appearance, and supplies state/focus/gesture glue.
- `websandbox-loader.ts`: retains the upstream loader for `@jetbrains/websandbox@1.2.1`; a narrow RPC boundary accepts only explicitly registered methods, a single initialization and known response IDs. Remote interface/prototype mutation and object-path method calls are rejected.
- `apps/app/src/components/generative-ui/idiomorph-inline.ts` is copied unchanged as `idiomorph-inline.ts`.
- `packages/design-system/src/index.ts` is copied unchanged as `design-system.ts`.
- `apps/agent/src/prompt.py` is copied unchanged under `backend/app/vendor/openintelligentui`. The host reuses its execution/interaction guidance and adapts transport, available capabilities and presentation choice.
- `apps/agent/src/visualization_router.py`: `JEV_URL`, `VISUALIZATIONS`, `ChoiceAnswer` and `decision_from_response` are copied unchanged into `backend/app/vendor/openintelligentui/presentation.py`. The request's choice instructions and `jev-latest` contract are retained. Nautilus supplies encrypted local credentials, HTTP, cancellation, settings and frozen history.

Nautilus retains its existing provider, conversations, teaching envelopes, answer versions and sync. It does not add a second Next.js/CopilotKit/LangGraph conversation runtime. Completed upstream-style tool arguments are transported inside an `open-generative-ui` answer fence with `version: 2`, then adapted to `OpenGenUIContentSchema`. Incomplete responses remain a loading indicator; v1 historical exercises remain readable. Jev's basic table choice uses the existing Markdown table renderer.

Local module bundles offer D3, Three.js (including OrbitControls), Chart.js and GSAP. Zod uses the compatible fixed release 4.6.7 rather than upstream 3.23.8 ([GHSA-mrhx-c7xc-m3w5](https://github.com/advisories/GHSA-mrhx-c7xc-m3w5)); the copied schema is unchanged. Dependencies are pinned in the npm lockfile, built by `frontend/scripts/build-generative-libraries.mjs`, and shipped with notices. CSP restricts HTTP/resource requests and frame navigation; host DOM, cookie/storage and native interfaces remain inaccessible. WebRTC constructors are disabled in the generated document, and Android applies that restriction to every subframe. State uses the existing device-draft store (at most 100 ordinary input controls and 30 KB of JSON; exceeding the limit shows a save error and does not silently truncate); an explicit user action may submit a version-bound followup through the existing chat pipeline. This is browser iframe isolation, not a claim of independent CPU/process isolation.

Android uses an origin-limited document-start script and a private closure capability for the existing synchronous native interfaces. Subframes cannot obtain that capability. Older WebViews without document-start support retain the existing host but do not execute generated widgets.

Files under `examples/interactive-learning/generated-*.json` are synthetic verification fixtures only. The ordinary board has no notes field; `generated-input-check.json` is selected only by the explicit input-test marker. They are not imported by the renderer or shipped as built-in chess/chart capabilities; production content comes from the configured model.

The desktop work verifier mounts the production renderer in a fresh, isolated browser context. The final renderer marks its host iframe once the initial execution queue has completed so behavior checks can wait for actual execution.
