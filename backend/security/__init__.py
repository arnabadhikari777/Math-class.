# -*- coding: utf-8 -*-
"""Central security utilities (passwords, lockouts, events, request hardening, startup checks).

Everything security-related that more than one module needs lives here, so there is ONE implementation:

* passwords.py   - Argon2id hashing (scrypt/pbkdf2 hashes keep working), transparent upgrade on login
* redaction.py   - removes passwords / tokens / API keys / e-mail addresses from log text
* events.py      - security event log (rotating file + SQLite table) and critical-event alerts
* throttle.py    - per-account / per-IP failure counters, temporary lockouts, temporary IP blocks (SQLite, no Redis)
* hardening.py   - request hooks: Origin check, host allow-list, session binding, abuse detection, extra headers
* startup.py     - production configuration validation and file-permission hardening
* idcodec.py     - signed opaque identifiers (defence in depth ONLY - never a replacement for ownership checks)
"""
