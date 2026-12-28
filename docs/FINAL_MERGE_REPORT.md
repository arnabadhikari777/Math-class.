# Merge report
`camera-calling-service.zip` was compared with `camera-engine/` inside the Math Class zip: **identical**, and already integrated.
So this release is a restructure of one copy, not a merge of two versions.

| Before | After (inside `one way calling/`) |
|---|---|
| `camera-engine/calling-server/*` | `calling-server/` |
| `camera-engine/audio-c` | `calling-server/c` |
| `camera-engine/media-engine` | `calling-server/cpp` |
| `camera-engine/secure-media-rs` | `calling-server/rust` |
| `camera-engine/{Dockerfile,scripts}` | `calling-server/` |
| `camera-engine/render.yaml` | `configs/render.yaml` |
| `tests/e2e_camera` | `tests/e2e` |

**Difference from your sample tree:** native code is inside `calling-server/`, not beside it, because Render Docker services
cannot read files outside the Root Directory (https://render.com/docs/monorepo-support).

Removed: `camera-engine/README.md`, `CAMERA_ACCESS.md`, `docs/CAMERA_*.md` (replaced by these reports) and
`fix_permissions.sh` (it referred to an Android project that is not here). The Flask integration files stay at their old paths.
No new database migration; the existing `030_camera_access` is unchanged.
