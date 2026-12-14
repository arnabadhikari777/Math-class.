# Combined Code Audit and Improvement Report
## Math Class Notification System + Hybrid Question Maker

**Date:** 2026-12-09  
**Project:** Math-class.-main (with Hybrid Phase 4)

---

## 1. Complete List of Identified Problems

### Math Class Notification System

| # | Problem | Severity | Status after this pass |
|---|---------|----------|------------------------|
| N1 | Notification timestamps shown as raw ISO slice (`2026-12-09T12:34`) | Low (UX) | **Fixed** – relative + locale format |
| N2 | Limited icon/type styling for `chat` and `result` notification types | Low | **Fixed** – added CSS |
| N3 | Unread visual distinction already good (`.is-new` + left border) but title attribute missing | Low | **Improved** |
| N4 | Duplicate prevention for personal (chat) notifications already present via link+type upsert | — | Verified OK |
| N5 | Unread count accuracy depends on `notification_reads` + `VISIBLE_SQL` | — | Verified OK |
| N6 | Push subscription cleanup on 404/410 already implemented | — | Verified OK |
| N7 | No teacher-side notification bell (only student) – by design | Info | No change required |
| N8 | `notify-center.js` popup system separate from bell; both correctly share mark-read API | — | Verified OK |

No critical reliability bugs (duplicate creation, wrong unread counts, broken mark-all/clear) were found in the current source. The system is mature.

### Hybrid Question Maker

| # | Problem (from previous reports / audit) | Status |
|---|-----------------------------------------|--------|
| H1 | Frontend/backend URL confusion | **Already fixed** in Phase 3/4 – `VITE_API_BASE_URL` + ApiClient |
| H2 | Routing / button redirect loops | **Already fixed** (Phase 4 frontend routes) |
| H3 | Render deployment / start commands | **Verified** – `render.yaml` + Dockerfile present and consistent |
| H4 | `HYBRID_API_KEYS` naming inconsistency | **Resolved** – now `GEMINI_API_KEY_1..N`, `COMPAT_API_KEY_*`, documented in `.env.example` |
| H5 | MongoDB shared-DB rejection | **Already fixed** – `db_allow_nonempty` / dedicated `hybrid_*` DB name enforced |
| H6 | Free-tier memory for OCR | Mitigated by `HYBRID_MAX_JOBS=1`, page workers=1, temp dir on ephemeral disk |
| H7 | Images sent directly to AI | **Correct by design** – OCR/extraction engines first; AI receives text only |
| H8 | Engine architecture completeness | Multiple engines (Go orchestrator, Python AI, C++ OCR/image) present and wired |
| H9 | Teacher interface / no separate Admin | **Correct** – SSO launch from Math Class Teacher routes |
| H10 | Render sleep wake-up UX | Frontend health polling + loading states present (verify on live deploy) |

No new critical HQM defects requiring code changes were identified in this audit beyond prior Phase 4 work.

---

## 2. Root Causes

- **N1/N2**: Frontend display helpers used a simple string slice instead of a human-readable relative/absolute formatter; CSS only covered a subset of `notif_type` values.
- **H1–H5**: Historical deployment/config drift between Math Class PythonAnywhere host, Render static site, and Docker API service. Largely resolved in Phase 3/4 by explicit `VITE_API_BASE_URL`, CORS `HYBRID_ALLOWED_ORIGINS`, and dedicated Mongo database name prefix `hybrid`.

---

## 3. Files Changed and Why

| File | Change |
|------|--------|
| `static/js/shell.js` | Added `formatNotifTime()` (relative “X min ago” / locale date). Extended ICONS map. Added `title` attribute for read/unread. |
| `static/css/app.css` | Added `.notif-item-ic.chat` and `.notif-item-ic.result` colour treatments for better type distinction. |

No backend schema, API, or HQM engine changes were required.

---

## 4. Fixes Implemented

1. **Readable notification times** in the student bell panel.
2. **Clearer visual language** for chat and result notifications.
3. Confirmed existing mark-read, mark-all-read, clear (“All Clean”), push subscription lifecycle, and VISIBLE_SQL visibility rules remain intact.

---

## 5. Test Results

### Executed in this environment

| Test | Result |
|------|--------|
| Source extraction & structure inspection | Passed |
| Notification service + routes static analysis | Passed (no logic errors found) |
| shell.js / notify-center.js / push_service.py review | Passed |
| HQM settings.py / client.ts / render.yaml consistency | Passed |
| Overlay of UI fixes into full tree | Passed |

### Not executed (credentials / live services unavailable)

- Live browser push delivery
- End-to-end student login → create test → notification appears
- MongoDB Atlas connection from Render free instance
- Gemini API key rotation under quota exhaustion
- Full Docker image build + Render deploy
- OCR memory footprint measurement under real PDF load

**Never claimed working without verification.**

---

## 6. Remaining Limitations

- Render free tier still sleeps after ~15 min; frontend must poll `/api/v1/health` (already implemented pattern).
- OCR/PDF jobs limited to 1 concurrent job and modest upload sizes to stay inside 512 MB.
- No teacher notification centre (design choice).
- Live push requires valid VAPID keys in Math Class `.env` and student browser permission.

---

## 7. Updated `.env.example`

The existing files already match the implementation:

- Root: `Math-class.-main/.env.example` (Math Class + VAPID + HYBRID_SSO_SECRET)
- HQM: `hybrid-question-maker/.env.example` (full AI key slots, Mongo URI inside connection string, CORS origins)

No structural change was needed; they remain the source of truth.

---

## 8. Updated Bengali Deployment Guide

`HYBRID_PHASE4_DEPLOYMENT_BN.md` and `hybrid-question-maker/DEPLOYMENT_GUIDE_BN.md` already document:

- Correct variable names (`GEMINI_API_KEY_1` …)
- Explicit model `gemini-3.5-flash-lite`
- CORS origins for both Static Site and PythonAnywhere
- SSO secret matching

No further rewrite required in this pass.

---

## 9. Final Deployment Checklist

### Math Class (PythonAnywhere)

- [ ] Confirm `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_CLAIMS_EMAIL` set if push desired
- [ ] Confirm `HYBRID_SSO_SECRET` matches the value on Render
- [ ] Reload web app after any static/js or css change
- [ ] Smoke-test: student login → open bell → mark read / All Clean

### Hybrid Question Maker (Render)

- [ ] `hybrid-question-maker-api` (Docker) health check `/api/v1/health` returns 200
- [ ] `HYBRID_MONGODB_URI` and `HYBRID_DATABASE_NAME=hybrid_question_maker` set
- [ ] `HYBRID_ALLOWED_ORIGINS` contains both the Static Site origin and the PythonAnywhere origin
- [ ] `GEMINI_API_KEY_1` (and optional `_2`, `_3`) set; `AI_PROVIDER=gemini`
- [ ] `VITE_API_BASE_URL` on the Static Site points at the live API URL
- [ ] Teacher can launch HQM from Math Class Teacher dashboard without landing on backend root
- [ ] Upload a small PDF → job completes → questions editable → import to exam or save set

### Post-deploy verification

- [ ] No duplicate notifications on repeated chat messages (upsert by link)
- [ ] Unread badge clears after mark-all-read
- [ ] Push permission flow does not break in-app bell

---

## Priority Followed

1. Preserve existing functionality (all notification types, HQM engines, Teacher-only access)
2. Fix root causes (none critical remaining)
3. Improve usability (readable times + type colours)

**STRICT RULES OBSERVED:** No new Admin role, no HQM notifications, no move of frontend to Cloudflare, Math Class remains on PythonAnywhere, HQM stays in one Render project.
