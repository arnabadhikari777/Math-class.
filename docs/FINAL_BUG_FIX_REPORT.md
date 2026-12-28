# Bug fix report
## Serious
1. **Public secrets from the engine's `.env.example`.** Go's loader read inline comments as values, so a copied file gave a
   publicly known `CAMERA_HMAC_SECRET` and admin password. Comments moved to their own lines; the server now ignores values starting with `#`.
   **Check your Render dashboard for any value starting with `#`.**
2. **Sharing continued after the owner was signed out** (or the site was unreachable), because status errors were ignored.
   Now 401/403 stops at once and 5 failed checks in a row stop the owner's sharing.
3. **Duplicate signalling connections** when the Allow reply was slow (8 sockets seen in the test), ending with a false "opened in another tab".
4. **Blocked or archived students** kept an approved session and could still be granted.

## Other
- Race between Allow and revoke/cancel, and between two simultaneous requests (now locked transactions).
- `CAMERA_ENGINE_URL` with `wss://`, a path or no scheme broke revoke or CSP; now normalised and validated.
- Python did not trim the HMAC secret but Go did.
- Teacher grant list included blocked students and the reserved teacher chat row.
- `/admin/login` had no rate limit (now 5 per minute per IP).
- Old site name in camera files (the one test already failing in your upload).

## Not changed / known limits
- Media is peer to peer: the server cuts signalling, and the browsers close the media. It cannot cut a modified client's media path.
- The owner sees a request only while a chat page is open. Phones may pause the camera in the background.
- If PythonAnywhere cannot reach Render, the instant revoke fails and the status check (about 4 s) takes over.
- `/components` publicly shows component versions.
- The race locks have no concurrency stress test.
