# Running the tests

    pip install -r requirements.txt pytest
    python -m pytest tests -q

Optional tools (the matching tests are skipped when they are missing):

    npm install jsdom                      # equation editor / chat screen / AI widget DOM tests (needs node)
    pip install playwright && playwright install chromium     # real-browser mobile layout tests
    LAYOUT_SHOTS=/tmp/shots python -m pytest tests/test_mobile_layout_stage6.py   # also keeps screenshots
