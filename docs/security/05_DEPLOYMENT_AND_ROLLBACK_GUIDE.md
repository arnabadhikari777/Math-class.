# 5. Deployment, migration and rollback (PythonAnywhere free plan)

## 5.1 Before you deploy (10 minutes)
1. **Back up the currently deployed project before changing anything.** From the current project directory run `python -m backend.db.migrations backup`. Also make separate private copies of `.env`, `.secret_key` (if present), `database.db`, `uploads/`, and any separately configured chat-backup directory. Verify that the database backup exists and is non-empty.
2. Decide the rollback question: Argon2id hashes cannot be read by the *old* code. If you want to keep the option of going back to the old ZIP after deploying, leave `PASSWORD_REHASH_ON_LOGIN` unset (the default is now **0**: existing hashes are never touched). Only passwords that are newly set (register / reset / change) are Argon2id. Set it to `1` only after the new version has run well for some days.
3. If the old docstring in `image_store.py` held your real Cloudinary key/secret: rotate them in Cloudinary and put the new ones in `.env`.

## 5.2 Deploy
1. **Extract the final ZIP into a NEW, separate project directory. Do not overwrite or delete the currently deployed project directory.** This preserves a fast code rollback path.
2. Copy the current production `.env`, `.secret_key` (if present), `database.db`, and `uploads/` into the new directory. Also copy any separately configured chat-backup directory if the app stores it inside the old project. Do not replace the production `.env` with `.env.example`.
3. In a PythonAnywhere Bash console, activate the virtualenv configured for the web app and run `pip install -r requirements.txt` from the new directory. *Use Python 3.10 or newer, matching the Web tab's configured interpreter. Do not install into a different Python environment.*
3. Optional but recommended: make a hash for the teacher password: `python scripts/make_teacher_hash.py`, paste the printed line (with its single quotes) into `.env`, delete `TEACHER_PASSWORD`.
5. Preserve the existing signing key. If `SECRET_KEY` is already set in the production `.env`, keep it unchanged. If the old app used `.secret_key` instead, keep that file and copy its exact value into `SECRET_KEY` only if you need an explicit value; do not generate a new key for this deployment. Set `ALLOWED_HOSTS=yourname.pythonanywhere.com`, `FORCE_HTTPS=1`, and `FLASK_DEBUG=0` (or unset). Keep `PASSWORD_REHASH_ON_LOGIN=0` or unset for the first deployment. Keep `STRICT_STARTUP=0` or unset initially.
6. From the new directory, activate the same virtualenv and run `python scripts/security_preflight.py --audit`. Fix every FAIL. Review WARNs; do not enable `STRICT_STARTUP=1` until all required production settings are configured and preflight is clean.
7. In the PythonAnywhere Web tab, change the WSGI code's project path to the NEW directory while keeping the existing virtualenv and static mapping correct. Keep `/static/` mapped to `static/` only. Never map the project root, `uploads/`, `.env`, `logs/` or `backups/` as static files. Then Reload.
8. On first startup the app applies migration `029_security_events` automatically (after its migration backup) and tightens file permissions. Existing student password hashes are **not** upgraded on login when `PASSWORD_REHASH_ON_LOGIN=0` (the default). New passwords created by registration, reset, or password change use Argon2id. Open Teacher > Security and run the smoke tests listed below.
9. Optional daily PythonAnywhere Task: run `python scripts/secure_backup.py --encrypt --keep 14` from the NEW project directory using the app's virtualenv. Generate the key with `--make-key`, store it in `.env` as `BACKUP_ENCRYPTION_KEY` **and** in a separate secure location. Without the key encrypted backups cannot be restored.

## 5.3 Backup / restore drill (do it once)
```
python scripts/secure_backup.py                    # creates + verifies backups/secure/database-*.db (+ .manifest.json)
python scripts/secure_backup.py --verify backups/secure/database-XXXX.db
python scripts/secure_restore.py backups/secure/database-XXXX.db            # verify only
python scripts/secure_restore.py backups/secure/database-XXXX.db --apply    # real restore (reload the web app after)
```
`--apply` first saves the current database in `backups/pre-restore/`. Uploaded files (`uploads/notes`, `uploads/chat`) are not inside the database - copy those folders yourself.

## 5.4 Database migration & rollback
* Migration `029_security_events` creates one new table; nothing else in the database changes, no data is rewritten (the only data change is the optional password re-hash described in 5.1).
* Roll back just the migration (tested): `python -m backend.db.migrations rollback 029_security_events` (drops only `security_events`).
* Roll back the code: in the PythonAnywhere Web tab, point the WSGI project path back to the preserved OLD project directory and Reload. The extra `security_events` table is ignored by old code. **Important:** the old code cannot verify Argon2id hashes. This can affect accounts that registered, reset, or changed their password while the new code was live, even with `PASSWORD_REHASH_ON_LOGIN=0`. Those users must use the existing password-reset flow, or you must restore the pre-deployment database backup (which loses data created since that backup). Do not overwrite the old project directory during deployment.
* Never needed: no destructive migration exists in this upgrade.

## 5.5 Secret key rotation (no mass logout)
Put the new key in `SECRET_KEY`, the old one in `SECRET_KEY_FALLBACKS`, Reload. Remove the old key after 30 days. Teacher sessions end once (their fingerprint uses the key); pending e-mail OTPs (10 min) are invalidated.

## 5.6 Tuning / emergencies
* A student locked by mistake: wait 15 min, or let them use *Forgot password*. To clear all counters now: `sqlite3 database.db "DELETE FROM rate_limit_hits;"`.
* An address blocked by the monitor (HTTP 429 "suspicious requests") lifts itself after `IP_BLOCK_MINUTES`; a logged-in teacher is never blocked. Raise `IP_BLOCK_STRIKES` if a school network shares one address.
* Security log: `logs/security.log` (rotated). Events: Teacher > Security. Critical alerts go to `SECURITY_ALERT_EMAIL`/`EMAIL_ADDRESS`.
* If a legitimate other website must POST to this app (none is known): `TRUSTED_ORIGINS=https://that.site`.
* Hybrid Question Maker (Render) keeps its own `requirements.txt` - upgrade it separately (see unresolved risks).


## 5.9 Final additions (verified in the final audit)
* **Keep the same SECRET_KEY.** If production never had `SECRET_KEY` in `.env`, the app has been using the file `.secret_key` in the project folder. Do **not** delete it. To make the key explicit (needed before `STRICT_STARTUP=1`), copy its content once: `cat .secret_key` -> put the value into `.env` as `SECRET_KEY=<that value>`. The signing key is then identical and no session is invalidated.
* **Key rotation:** put the new key in `SECRET_KEY`, the old key in `SECRET_KEY_FALLBACKS`, reload; after the longest session age (30 days) remove the fallback. Changing the key without a fallback logs every user out (teacher too) but loses no data.
* **STRICT_STARTUP stays OFF (default 0)** until `python scripts/security_preflight.py` shows 0 FAIL **and** these are set: `SECRET_KEY` (>= 32 random chars), `ALLOWED_HOSTS`, `FORCE_HTTPS=1`, teacher credentials (`TEACHER_PASSWORD_HASH` preferred), `FLASK_DEBUG` unset/0. Verified: with STRICT off, a hosted start with none of the new variables succeeds; with STRICT on and nothing configured it refuses (by design); with everything configured it starts. Debug mode on a hosted server is always refused (also with STRICT off).
* **Backups:** the encryption key (`BACKUP_ENCRYPTION_KEY`) is **not recoverable**. If it is lost, every `*.enc` backup is permanently unreadable. Store a copy in a password manager, never next to the backups. Encrypted backup, verify, wrong-key refusal and restore were executed in the final audit (see test report).
* **Python / packages:** use a PythonAnywhere Python 3.10 or newer virtualenv; `pip install -r requirements.txt` (now lists `cryptography` explicitly, previously only a transitive dependency of `pywebpush`).
* **WSGI** is unchanged (`from app import app as application` as before); `TRUSTED_PROXY_COUNT` defaults to 1 (PythonAnywhere).
* **Do the pre-deployment backup first:** `python scripts/secure_backup.py` (or at least `cp database.db database.db.pre-security`), plus copy `uploads/` and `.env` somewhere private.
