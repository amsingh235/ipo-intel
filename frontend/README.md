# IPO Intel: frontend (research terminal)

Next.js (App Router, TypeScript strict) + Tailwind v4. Research and education only; no trade execution.

## Run
```bash
cd frontend
npm install
NEXT_PUBLIC_API_BASE=http://localhost:8000 npm run dev      # or: npm run build && npm start
npm run lint && npx tsc --noEmit
```
`NEXT_PUBLIC_API_BASE` defaults to `http://localhost:8000`. The UI never asks for or stores an API key.

## Principles (enforced in code)
- **No mock/demo data.** Every number comes from the API. Failed or empty fetches render `ErrorBox` / `Empty` (components/ui) that say what is missing and why. Null renders as `—` with a tooltip, never 0.
- **No simulated progress.** Task state comes from `/api/runs/{id}`; the run is refetched (debounced) whenever an SSE event arrives. Only `status === "running"` animates. `failed`, `blocked`, `stalled` render loudly with `error`. Overall progress = Σweight(succeeded+skipped)/Σweight. The 5 s clock only refreshes displayed ages.
- **Provenance everywhere.** `ProvenanceChip` (Official / Third-party / Derived / AI / Estimate / Unverified) opens the `EvidenceDrawer` (source registry lookup, page, quote, verification, dates).
- **GMP** is always labelled "Unofficial grey-market quote · grade D".
- Disclaimer (verbatim `DISCLAIMER`, `lib/disclaimer.ts`) in the global footer, prediction views, reports and the verdict.

## Layout
- `app/`: routes: `/`, `/research/new`, `/workspace`, `/workspace/[runId]`, `/company`, `/company/[id]` (11 tabs), `/reports`, `/reports/[id]`, `/pipeline`, `/history`, `/predictions`, `/peers`, `/valuation`, `/risk`, `/models`, `/sources`, `/settings`.
- `lib/`: `api.ts` (fetch + `ApiError`; status 0 = backend unreachable), `sse.ts` (EventSource + `?after=` resume, falls back to `events.json` polling), `types.ts` (mirrors contracts.py), `format.ts`, `hooks.ts`.
- `components/`: `ui/` primitives (hand-written), `provenance.tsx`, `prediction/PredictionView.tsx`, `workspace/` (React Flow graph, agent panel, timeline), `company/`, `charts/`, `shell/` (nav, Ctrl/Cmd-K palette, theme toggle).

## Known gaps
- The API contract does not fix several payloads (POST /api/ipos body, financial/peer/valuation row columns, `/api/models/performance` row shapes). Those are rendered generically (`DynTable`, `Generic`) and the manual-entry form posts IPOSummary field names.
- Pipeline reads `dashboard.pipeline`; there is no dedicated multi-status list endpoint.
- Heartbeat age is derived from the latest event for the task (TaskOut carries no heartbeat field).
- No automated frontend tests yet; verified by build, tsc, lint and Playwright screenshots (see `screenshots/`, captured with no backend running).
