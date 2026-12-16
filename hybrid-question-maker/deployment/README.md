# deployment/

| File | Purpose |
|---|---|
| `Dockerfile` | Image of the Go backend + its four engines. Built by Render from `/render.yaml`. |
| `build-engines.sh` | Builds and tests every component locally without Docker. |

**The one authoritative Render configuration is `/render.yaml` at the repository root** (Render only reads a Blueprint from
there). The two older files that described the same services (`hybrid-question-maker/deployment/render.yaml` and
`render.flask-legacy.yaml`) were removed in Phase 1 so there is no second, conflicting configuration.

Step-by-step Bengali instructions: `docs/PHASE1_DEPLOYMENT_BN.md`.
