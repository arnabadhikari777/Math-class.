# End-to-end camera test
Real Go engine + real Flask app (temporary DB) + real WebRTC (`@roamhq/wrtc`) + the real `static/js/camera.js` in jsdom with fake devices.
Needs: Go + the built engine (`bash "one way calling/calling-server/scripts/build_all.sh"`), Python deps of the project, Node 18+, `coturn` for the relay scenarios.

    cd "one way calling/tests/e2e" && npm install
    node harness.mjs deny flow stop revoke reconnect      # group 1
    node harness.mjs restart switch devices twopairs      # group 2
    node harness.mjs relay-udp relay-tcp                  # group 3 (needs turnserver)

Run the groups separately: the app limits each student to 6 camera requests per minute, which one long run would exceed.
