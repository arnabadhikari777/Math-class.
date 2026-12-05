# Safety guard: when someone runs a bare `pytest` from the REPOSITORY ROOT
# (the Math Class suite), do not collect Hybrid Question Maker tests into it.
# They have their own virtualenv/requirements. Run them from backend/:
#     cd hybrid-question-maker/backend && python -m pytest
# (That run uses backend/pytest.ini as its rootdir, so this file is not loaded.)
collect_ignore_glob = ["*"]
