#!/bin/sh
# Verifies that everything the engines need is really present. Used as a Docker build step and runnable by hand:
#   HYBRID_ENGINES_DIR=/path/to/engines deployment/verify-install.sh [path/to/orchestrator]
# Exit code 0 only if every check passes. Prints one line per check.
set -u
ENGINES="${HYBRID_ENGINES_DIR:-/app/engines}"
ORCH="${1:-/app/bin/orchestrator}"
fail=0
ok()  { printf 'ok    %s\n' "$1"; }
bad() { printf 'FAIL  %s\n' "$1"; fail=1; }

command -v python3 >/dev/null 2>&1 && ok "python3 $(python3 --version 2>&1)" || bad "python3 missing"
python3 - <<'PY' && ok "python deps import (pymupdf, pypdf, sympy)" || bad "python dependencies missing (pip install -r engines/python/*/requirements.txt)"
import pymupdf, pypdf, sympy  # noqa: F401 (the mcq-engine needs only the standard library)
PY
if command -v tesseract >/dev/null 2>&1; then
  langs="$(tesseract --list-langs 2>/dev/null)"
  for l in ben eng osd; do echo "$langs" | grep -qx "$l" && ok "tesseract language data: $l" || bad "tesseract language data missing: $l (apt: tesseract-ocr-$l)"; done
else
  # runtime image has the libraries, not the CLI: look for the traineddata files instead
  for l in ben eng osd; do
    found=""; for d in /usr/share/tesseract-ocr/5/tessdata /usr/share/tesseract-ocr/4.00/tessdata /usr/share/tessdata "${TESSDATA_PREFIX:-/nonexistent}"; do [ -f "$d/$l.traineddata" ] && found=1; done
    [ -n "$found" ] && ok "tesseract language data: $l" || bad "tesseract language data missing: $l"
  done
fi
for bin in "$ENGINES/cpp/image-processing/build/image_processing" "$ENGINES/cpp/ocr-engine/build/ocr_engine"; do
  if [ -x "$bin" ]; then
    missing="$(ldd "$bin" 2>/dev/null | grep 'not found')"
    [ -z "$missing" ] && ok "native libraries resolve: $(basename "$bin")" || bad "unresolved native libraries for $(basename "$bin"): $missing"
  else bad "engine binary missing: $bin"; fi
done
[ -x "$ORCH" ] && ok "orchestrator binary: $ORCH" || bad "orchestrator binary missing: $ORCH"
# every engine must answer the JSON Lines protocol (describe) from its own manifest
if [ -x "$ORCH" ]; then
  out="$("$ORCH" -engines "$ENGINES" check 2>&1)"; rc=$?
  [ $rc -eq 0 ] && ok "all engines answer ping/describe via the orchestrator" || { bad "engine check failed:"; echo "$out"; }
fi
[ $fail -eq 0 ] && echo "verify-install: ALL CHECKS PASSED" || echo "verify-install: FAILED"
exit $fail
