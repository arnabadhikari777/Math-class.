# One way calling
Live camera + microphone, one direction only (student B -> student A). Needs a teacher grant and B's Allow each time. Nothing is recorded.

- `calling-server/` - the Render service (Go at the root, `c/`, `cpp/`, `rust/` native libraries, Dockerfile)
- `configs/render.yaml` - reference settings
- `tests/e2e/` - real engine + Flask + WebRTC + `camera.js`: `npm install && node harness.mjs`
- `docs/DEPLOYMENT.md` - short deployment steps (full Bengali guide: `FINAL_DEPLOYMENT_GUIDE_BN.md`)

Integration files that stay in the main app: `backend/services/camera_service.py`, `backend/routes/web/camera.py`,
`backend/db/m030_camera.py`, `static/js/camera.js`, `templates/teacher/camera.html`, `tests/test_camera_access.py`,
plus small hooks in `bootstrap.py`, `security.py`, `migrations.py` and the chat templates.
