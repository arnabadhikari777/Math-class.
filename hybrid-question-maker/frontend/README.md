# Hybrid Question Maker - frontend (TypeScript + Vite)

Static single-page app (vanilla TypeScript, no UI framework). It talks to the backend **only** through the documented `/api/v1` API and contains no secrets:
the API address is public (`VITE_API_BASE_URL` at build time or `public/config.json` at run time) and each user types their own access key into the page (kept in `sessionStorage` for that tab).

Features: PDF/image upload (multiple files, drag and drop, content-based validation), pipeline/language/page/maths/AI options, upload and processing progress, job list and status with per-step table,
engine status panel, extracted-content preview (PDF text, OCR text with uncertain words highlighted and confidences, page images, maths flagged as unverified, figure crops, AI results), page selection
("copy text", "understand/solve with AI" on selected pages), error display and **Retry** / **Cancel**. All server text is inserted with `textContent` (no HTML injection).

```bash
npm ci
npm run dev          # http://localhost:5173 (set VITE_API_BASE_URL=http://localhost:8080)
npm run typecheck    # tsc --noEmit
npm test             # unit tests; with HQM_E2E_API_URL/HQM_E2E_KEY[/HQM_E2E_OTHER_KEY] also the live end-to-end tests
npm run build        # dist/ (about 22 kB JS) for a Render Static Site (build command: npm ci && npm run build, publish directory: dist)
```
Add the site's origin to `HYBRID_ALLOWED_ORIGINS` on the API. The CSP/security headers are set in the root `render.yaml` (Render ignores `_headers`). Not yet tested in a real browser (see docs/PHASE2_REPORT.md).
