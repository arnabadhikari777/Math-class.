/* One-way live camera + microphone viewing (owner -> viewer).
 *
 * Owner (the person being watched): sees a plain consent question; only after pressing Allow does the browser ask for the
 * camera and the microphone (together). While sharing, only a small red indicator with Stop (and Switch camera when the
 * device has two) is shown - no preview, no call screen. One audio track and one video track are sent, nothing is received.
 * Viewer: never calls getUserMedia, never publishes media; it only receives the owner's audio and video.
 * Nothing is recorded. The engine (one way calling/calling-server) rejects any other media direction on the server side as well.
 */
(function () {
    "use strict";
    var CSRF = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
    var head = document.querySelector("#chatRoom .room-head"), more = head && head.querySelector(".head-more");
    if (!head) return;

    var S = null;               // the one live session of this tab
    var dismissed = {};         // request ids the owner already answered: a revoked or denied request never restarts
    var polling = false, pollTimer = null, pollFails = 0;
    var MAX_POLL_FAILS = 5;     // the owner stops sharing when permission cannot be checked this many times in a row
    var RECOVER_MS = 20000;     // how long a lost camera/microphone may take to come back
    var MAX_TRIES = 20;         // reconnect attempts (3 s apart)

    // ---------- tiny DOM helpers ----------
    function el(tag, text, parent, click, cls) {
        var e = document.createElement(tag);
        if (text) e.textContent = text;
        if (cls) e.className = cls;
        if (tag === "button") { e.type = "button"; if (!cls) e.className = "btn btn-sm"; if (click) e.addEventListener("click", click); }
        if (parent) parent.appendChild(e);
        return e;
    }
    function uid() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 10); }
    function roomName() { var n = document.getElementById("roomName"); return n ? n.textContent : "this student"; }
    function cid() { var m = location.pathname.match(/^\/chat\/(\d+)/); return m ? m[1] : ""; }

    var viewBtn = el("button", "\uD83D\uDCF7", null, ask);
    viewBtn.hidden = true;
    viewBtn.setAttribute("aria-label", "Ask to watch this student's live camera");
    head.insertBefore(viewBtn, more);

    // Dialog: consent question (owner), waiting / live view (viewer), final messages.
    var box = el("div", "", document.body);
    box.hidden = true;
    box.setAttribute("role", "alertdialog");
    box.setAttribute("aria-live", "assertive");
    box.style.cssText = "position:fixed;right:12px;bottom:80px;z-index:9999;width:min(340px,92vw);padding:12px;border-radius:12px;background:#111;color:#fff;box-shadow:0 8px 30px #0008";
    var msg = el("p", "", box), sub = el("p", "", box), video = el("video", "", box), actions = el("div", "", box);
    sub.style.cssText = "font-size:.85em;opacity:.8;margin:.4em 0";
    actions.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px";
    video.autoplay = true; video.playsInline = true; video.style.cssText = "width:100%;border-radius:8px;margin-top:6px"; video.hidden = true;

    // Owner indicator while sharing: small, always visible, with Stop.
    var pill = el("div", "", document.body);
    pill.hidden = true;
    pill.setAttribute("role", "status");
    pill.setAttribute("aria-live", "polite");
    pill.style.cssText = "position:fixed;top:calc(env(safe-area-inset-top,0px) + 8px);left:50%;transform:translateX(-50%);z-index:10000;" +
        "display:flex;align-items:center;gap:8px;padding:6px 10px;border-radius:999px;background:#7f1d1d;color:#fff;font-size:.85rem;box-shadow:0 4px 16px #0006;max-width:94vw";
    var pillText = el("span", "", pill), pillSwitch = el("button", "Switch camera", pill, function () { switchCamera(); });
    var pillStop = el("button", "Stop", pill, function () { finish("You stopped sharing."); });
    pillSwitch.hidden = true;

    function show(text, buttons, detail) {
        box.hidden = false; msg.textContent = text; sub.textContent = detail || ""; sub.hidden = !detail; actions.textContent = "";
        (buttons || []).forEach(function (b) { el("button", b[0], actions, b[1]); });
    }
    function closeBox() { box.hidden = true; }
    function api(url, body) {
        return fetch("/api/camera/" + url, body === undefined ? { credentials: "same-origin" } : {
            method: "POST", credentials: "same-origin", keepalive: true,
            headers: { "Content-Type": "application/json", "X-CSRFToken": CSRF }, body: JSON.stringify(body)
        }).then(function (r) {
            return r.json().then(function (j) {
                var d = j.data || j;
                if (!r.ok || j.ok === false) {
                    var err = new Error((j.error && j.error.message) || j.message || j.error || "Request failed");
                    err.status = r.status;
                    throw err;
                }
                return d;
            });
        });
    }

    // ---------- status text ----------
    function live(text) {
        var s = S; if (!s) return;
        if (s.role === "owner") {
            box.hidden = true; pill.hidden = false;
            pillText.textContent = "\uD83D\uDD34 Sharing camera and microphone with " + s.peer + (text ? " \u00B7 " + text : "");
        } else {
            show(s.peer + "'s camera and microphone: " + (text || "live"), [
                ["End viewing", function () { finish("Viewing ended."); }],
                [video.muted ? "Unmute" : "Mute", function () { video.muted = !video.muted; live(text); }]
            ]);
        }
    }

    // ---------- teardown ----------
    function stopTracks(s) {
        if (!s || !s.stream) return;
        s.stream.getTracks().forEach(function (t) { t.onended = null; t.onmute = null; t.onunmute = null; try { t.stop(); } catch (e) { /* already stopped */ } });
        s.stream = null;
    }
    function cleanup(text, detail) {
        var s = S; S = null;
        if (s) {
            s.stopping = true;
            stopTracks(s);                                   // camera and microphone off first, before anything async
            clearTimeout(s.retry); clearTimeout(s.recoverTimer); clearTimeout(s.discTimer); clearInterval(s.statTimer);
            if (s.pc) { try { s.pc.close(); } catch (e) { /* closed */ } }
            if (s.ws) { s.ws.onclose = null; try { s.ws.close(); } catch (e) { /* closed */ } }
            if (s.wake) { try { s.wake.release(); } catch (e) { /* released */ } }
        }
        video.srcObject = null; video.hidden = true; pill.hidden = true; pillSwitch.hidden = true;
        if (text) show(text, [["Close", closeBox]], detail); else closeBox();
    }
    function finish(text, detail) {
        var s = S;
        if (s) {
            stopTracks(s);                                   // immediate: no media after Stop, even if the network is slow
            if (s.ws && s.ws.readyState === 1) { try { s.ws.send(JSON.stringify({ type: "hangup", id: uid(), payload: {} })); } catch (e) { /* closed */ } }
            if (s.id) api(s.id + "/end", {}).catch(function () {});
        }
        cleanup(text || "Camera session ended.", detail);
    }

    // ---------- device errors ----------
    function permissionState(name) {
        if (!navigator.permissions || !navigator.permissions.query) return Promise.resolve("unknown");
        return navigator.permissions.query({ name: name }).then(function (p) { return p.state; }, function () { return "unknown"; });
    }
    function describeMediaError(e) {
        var n = e && e.name;
        if (n === "NotAllowedError" || n === "SecurityError" || n === "PermissionDeniedError") {
            return Promise.all([permissionState("camera"), permissionState("microphone")]).then(function (st) {
                var cam = st[0] === "denied", mic = st[1] === "denied";
                if (cam && !mic) return "Camera permission is blocked for this site. Allow the camera in your browser settings, then ask again.";
                if (mic && !cam) return "Microphone permission is blocked for this site. Allow the microphone in your browser settings, then ask again.";
                return "Camera and microphone permission was not granted. Allow both in your browser, then ask again.";
            });
        }
        if (n === "NotFoundError" || n === "DevicesNotFoundError") {
            if (!navigator.mediaDevices.enumerateDevices) return Promise.resolve("No camera or microphone was found on this device.");
            return navigator.mediaDevices.enumerateDevices().then(function (d) {
                var cam = d.some(function (x) { return x.kind === "videoinput"; }), mic = d.some(function (x) { return x.kind === "audioinput"; });
                return !cam && !mic ? "No camera and no microphone were found on this device." : !cam ? "No camera was found on this device." : !mic ? "No microphone was found on this device." : "The camera or microphone could not be found.";
            }, function () { return "No camera or microphone was found on this device."; });
        }
        if (n === "NotReadableError" || n === "TrackStartError" || n === "AbortError") return Promise.resolve("The camera or microphone is already in use by another app or browser tab. Close it and try again.");
        if (n === "OverconstrainedError") return Promise.resolve("This device cannot provide the requested camera or microphone settings.");
        return Promise.resolve("Could not start the camera and microphone" + (e && e.message ? ": " + e.message : "."));
    }
    var VIDEO = { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 24, max: 30 } };
    var AUDIO = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };

    // ---------- viewer: ask ----------
    function ask() {
        if (S) return;
        api("request", { cid: Number(cid()) }).then(function (r) {
            S = { id: r.id, role: "viewer", peer: roomName() };
            show("Waiting for " + S.peer + " to allow\u2026", [["Cancel", function () { finish("Request cancelled."); }]]);
        }).catch(function (e) { show(e.message, [["Close", closeBox]]); });
    }

    // ---------- owner: consent ----------
    function incoming(req) {
        if (S || dismissed[req.id]) return;
        show(req.peer_name + " asks to see your live camera and hear your microphone.", [
            ["Allow", function () { allow(req); }],
            ["Deny", function () { dismissed[req.id] = 1; closeBox(); api(req.id + "/deny", {}).catch(function () {}); }]
        ], "If you press Allow, " + req.peer_name + " will watch your camera and listen to your microphone live until you press Stop. " +
           "Nothing is recorded. Your browser will then ask for camera and microphone permission.");
    }
    function allow(req) {
        dismissed[req.id] = 1;
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.RTCPeerConnection) {
            show("This browser cannot share a camera and microphone.", [["Close", closeBox]]);
            api(req.id + "/deny", {}).catch(function () {});
            return;
        }
        // Both permissions are requested together, only after the explicit Allow above.
        navigator.mediaDevices.getUserMedia({ video: VIDEO, audio: AUDIO }).then(function (stream) {
            if (stream.getVideoTracks().length !== 1 || stream.getAudioTracks().length !== 1) throw new Error("The device did not provide exactly one camera and one microphone.");
            var s = S = { id: req.id, role: "owner", peer: req.peer_name, stream: stream };
            bindTracks(s);
            keepAwake(s);
            return api(req.id + "/allow", {}).then(function () {
                if (S !== s) return;
                live("Connecting\u2026"); offerSwitch(s);
                if (!s.started) connect();              // the status poll may already have started it
            });
        }).catch(function (e) {
            if (S && S.id === req.id) { var s = S; S = null; stopTracks(s); }
            api(req.id + "/deny", {}).catch(function () {});
            describeMediaError(e).then(function (t) { cleanup(t); });
        });
    }
    function keepAwake(s) {   // keeps the screen on so a phone does not lock and pause the camera while sharing
        if (navigator.wakeLock && navigator.wakeLock.request) navigator.wakeLock.request("screen").then(function (w) { s.wake = w; }, function () {});
    }
    document.addEventListener("visibilitychange", function () {
        if (S && S.role === "owner" && !document.hidden && (!S.wake || S.wake.released)) keepAwake(S);
    });

    // ---------- owner: track handling, recovery, camera switching ----------
    function bindTracks(s) {
        s.stream.getTracks().forEach(function (t) {
            t.onended = function () { if (S === s && !s.stopping) recover(s, t.kind); };
            t.onmute = function () { if (S === s && !s.stopping) live("paused by your device"); };
            t.onunmute = function () { if (S === s && !s.stopping) live(); };
        });
    }
    function swapTrack(s, kind, fresh) {
        var old = s.stream.getTracks().filter(function (t) { return t.kind === kind; })[0];
        if (old) { old.onended = null; try { old.stop(); } catch (e) { /* ended */ } s.stream.removeTrack(old); }
        s.stream.addTrack(fresh);
        bindTracks(s);
        var snd = null;
        if (s.pc && s.pc.getTransceivers) s.pc.getTransceivers().forEach(function (t) { if (t.sender && (t.receiver && t.receiver.track && t.receiver.track.kind === kind)) snd = t.sender; });
        return snd ? snd.replaceTrack(fresh) : Promise.resolve();
    }
    // A camera or microphone vanished (unplugged, taken by another app): try to get it back for a while, then stop.
    function recover(s, kind) {
        if (S !== s || s.recovering) return;
        s.recovering = true; s.recoverStart = Date.now();
        live("the " + (kind === "video" ? "camera" : "microphone") + " was disconnected - trying to reconnect\u2026");
        (function attempt() {
            if (S !== s) return;
            if (Date.now() - s.recoverStart > RECOVER_MS) return finish("Sharing stopped: the " + (kind === "video" ? "camera" : "microphone") + " could not be reconnected.");
            var c = kind === "video" ? { video: VIDEO } : { audio: AUDIO };
            navigator.mediaDevices.getUserMedia(c).then(function (st) {
                var t = st.getTracks()[0];
                if (S !== s) { t.stop(); return; }
                return swapTrack(s, kind, t).then(function () { s.recovering = false; live(); });
            }).catch(function () { s.recoverTimer = setTimeout(attempt, 2000); });
        })();
    }
    function offerSwitch(s) {
        if (!navigator.mediaDevices.enumerateDevices) return;
        navigator.mediaDevices.enumerateDevices().then(function (d) {
            s.cams = d.filter(function (x) { return x.kind === "videoinput"; });
            pillSwitch.hidden = !(S === s && s.cams.length > 1);
        }).catch(function () {});
    }
    function switchCamera() {
        var s = S;
        if (!s || s.role !== "owner" || !s.cams || s.cams.length < 2 || s.switching) return;
        s.switching = true;
        var cur = (s.stream.getVideoTracks()[0].getSettings() || {}).deviceId, idx = 0;
        s.cams.forEach(function (c, i) { if (c.deviceId === cur) idx = i; });
        var next = s.cams[(idx + 1) % s.cams.length].deviceId;
        function open(id) { return navigator.mediaDevices.getUserMedia({ video: Object.assign({}, VIDEO, { deviceId: { exact: id }, facingMode: undefined }), audio: false }); }
        open(next).catch(function () {                       // many phones can open only one camera at a time: release ours first
            var o = s.stream.getVideoTracks()[0]; if (o) { o.onended = null; o.stop(); }
            return open(next).catch(function () { return open(cur); });
        }).then(function (st) { return swapTrack(s, "video", st.getVideoTracks()[0]); })
          .catch(function () { live("could not switch the camera"); })
          .then(function () { s.switching = false; offerSwitch(s); });
    }

    // ---------- signalling and WebRTC ----------
    function connect() {
        var s = S;
        if (!s || s.stopping || s.connecting) return;   // one attempt at a time: a second socket would replace the first
        s.connecting = true;
        clearTimeout(s.retry);
        if (s.ws) { s.ws.onclose = null; try { s.ws.close(); } catch (e) { /* closed */ } s.ws = null; }
        s.started = true;
        api(s.id + "/token", {}).then(function (t) {
            return fetch(t.url + "/ice", { headers: { "X-Call-Token": t.token } }).then(function (r) {
                return r.json().then(function (ice) {
                    // A failing or unconfigured TURN provider is reported, never silently replaced by STUN only.
                    if (!r.ok) throw new Error("connection service problem" + (ice && ice.error ? " (" + ice.error + ")" : ""));
                    return ice;
                });
            }).then(function (ice) {
                s.connecting = false;
                if (S !== s) return;
                s.ice = ice.iceServers || []; s.turn = !!ice.turn_configured;
                var ws = s.ws = new WebSocket(t.url.replace(/^http/, "ws") + "/ws", ["goppo.v1", "auth." + t.token]), chain = Promise.resolve();
                ws.onmessage = function (ev) {
                    var m; try { m = JSON.parse(ev.data); } catch (e) { return; }
                    chain = chain.then(function () { if (S === s && s.ws === ws) return handle(s, m); }).catch(function (e) { live("connection problem: " + e.message); });
                };
                ws.onclose = function () { if (s.replaced) finish("This session was opened in another tab or window, so it stopped here."); else retry(s); };
            });
        }).catch(function (e) { s.connecting = false; s.lastError = e && e.message; retry(s); });
    }
    function retry(s) {
        if (S !== s || s.stopping) return;
        s.tries = (s.tries || 0) + 1;
        if (s.tries > MAX_TRIES) return finish("Connection lost.", s.lastError || "");
        live("reconnecting\u2026" + (s.lastError && s.tries > 3 ? " (" + s.lastError + ")" : ""));
        s.retry = setTimeout(connect, 3000);
    }
    function send(s, type, payload) { if (s.ws && s.ws.readyState === 1) s.ws.send(JSON.stringify({ type: type, id: uid(), payload: payload })); }

    function pathType(pc) {
        return pc.getStats().then(function (stats) {
            var pair = null;
            stats.forEach(function (r) { if (r.type === "transport" && r.selectedCandidatePairId) pair = stats.get(r.selectedCandidatePairId); });
            if (!pair) stats.forEach(function (r) { if (r.type === "candidate-pair" && r.state === "succeeded" && (r.selected || r.nominated)) pair = r; });
            var l = pair && stats.get(pair.localCandidateId);
            return l ? (l.candidateType === "relay" ? "relay" : "direct") : "";
        }).catch(function () { return ""; });
    }
    function peerConnection(s, gen) {
        if (s.pc) { try { s.pc.close(); } catch (e) { /* closed */ } }
        var pc = s.pc = new RTCPeerConnection({ iceServers: s.ice });
        s.gen = gen;
        s.remote = null;                                   // a new connection gets a fresh stream: no stale ended tracks
        pc.onicecandidate = function (e) { if (e.candidate) { var c = e.candidate.toJSON(); c.gen = gen; send(s, "ice-candidate", c); } };
        pc.ondatachannel = function (e) { try { e.channel.close(); } catch (x) { /* ignore */ } };   // never accept data channels
        pc.onconnectionstatechange = function () {
            if (S !== s || s.pc !== pc) return;
            clearTimeout(s.discTimer);
            if (pc.connectionState === "connected") {
                s.tries = 0; s.connectedOnce = true;
                pathType(pc).then(function (p) { if (S === s && s.pc === pc) { s.path = p; live(p ? "live (" + p + ")" : "live"); } });
            } else if (pc.connectionState === "disconnected") {
                live("network interrupted - reconnecting\u2026");
                s.discTimer = setTimeout(function () { if (S === s && s.pc === pc && pc.connectionState !== "connected") recoverIce(s); }, 4000);
            } else if (pc.connectionState === "failed") {
                live("reconnecting\u2026"); recoverIce(s);
            }
        };
        pc.ontrack = function (e) {
            if (s.role !== "viewer") return;
            if (!s.remote) s.remote = new MediaStream();
            s.remote.addTrack(e.track);
            if (s.remote.getAudioTracks().length && s.remote.getVideoTracks().length) attach(s);
        };
        return pc;
    }
    function attach(s) {
        video.srcObject = s.remote; video.hidden = false; video.muted = false;
        var p = video.play();
        if (p && p.catch) p.catch(function () {   // the browser wants a tap before it plays sound
            video.muted = true; video.play().catch(function () {});
            show(s.peer + "'s camera is live (sound is off).", [["Turn sound on", function () { video.muted = false; video.play().catch(function () {}); live(s.path ? "live (" + s.path + ")" : "live"); }],
                ["End viewing", function () { finish("Viewing ended."); }]]);
        });
    }
    // ICE restart on the same connection first; a brand-new connection if that does not help.
    function recoverIce(s) {
        if (S !== s || s.stopping) return;
        if (s.role === "owner") {
            s.restarts = (s.restarts || 0) + 1;
            if (s.restarts <= 3 && s.pc && s.pc.signalingState !== "closed") offer(s, true); else { s.restarts = 0; offer(s, false); }
        } else {
            send(s, "ready", {});                              // asks the owner for a new offer
        }
    }
    function offer(s, restart) {
        var pc = restart && s.pc && s.pc.signalingState !== "closed" ? s.pc : null;
        if (!s.stream) return Promise.resolve();
        if (!pc) {
            pc = peerConnection(s, uid());
            s.stream.getAudioTracks().forEach(function (t) { pc.addTransceiver(t, { direction: "sendonly", streams: [s.stream] }); });
            s.stream.getVideoTracks().forEach(function (t) { pc.addTransceiver(t, { direction: "sendonly", streams: [s.stream] }); });
        } else if (pc.restartIce) pc.restartIce();
        return pc.createOffer(restart ? { iceRestart: true } : undefined).then(function (o) { return pc.setLocalDescription(o); })
            .then(function () { send(s, "offer", { sdp: pc.localDescription.sdp, gen: s.gen }); });
    }
    function handle(s, m) {
        if (m.seq && s.ws.readyState === 1) s.ws.send(JSON.stringify({ type: "ack", seq: m.seq }));
        var p = m.payload || {};
        if (m.type === "welcome") { send(s, "ready", {}); if (s.role === "owner" && m.peer && m.peer.ready) return offer(s, false); }
        else if (s.role === "owner" && (m.type === "peer_ready" || (m.type === "peer_online" && m.ready))) return offer(s, false);
        else if (m.type === "offer" && s.role === "viewer") {
            var pc = s.pc && s.gen === p.gen && s.pc.signalingState !== "closed" ? s.pc : peerConnection(s, p.gen);   // same gen = ICE restart
            return pc.setRemoteDescription({ type: "offer", sdp: p.sdp }).then(function () { return pc.createAnswer(); })
                .then(function (a) { return pc.setLocalDescription(a); })
                .then(function () { send(s, "answer", { sdp: pc.localDescription.sdp, gen: p.gen }); });
        }
        else if (m.type === "answer" && s.role === "owner" && p.gen === s.gen && s.pc) return s.pc.setRemoteDescription({ type: "answer", sdp: p.sdp });
        else if (m.type === "ice-candidate" && s.pc && p.gen === s.gen) return s.pc.addIceCandidate(p).catch(function () {});
        else if (m.type === "peer_offline") live("the other person disconnected - waiting\u2026");
        else if (m.type === "error" && m.code === "one_way_violation") finish("The connection was refused because it was not a one-way camera session.");
        else if (m.type === "session_end") {
            if (m.reason === "replaced") { s.replaced = true; return; }
            if (m.reason === "server_shutdown") return;      // the service restarts: onclose reconnects with a new token
            finish(m.reason === "teacher_revoked" ? "Your teacher ended this permission." : m.reason === "expired" ? "The session time is over. Ask again to continue." : "Camera session ended.");
        }
        else if (m.type === "hangup") finish(s.role === "owner" ? "The viewer stopped watching." : "The camera owner stopped sharing.");
    }

    // ---------- status polling (also the backup that ends a revoked session) ----------
    function poll() {
        if (polling) return schedule();
        polling = true;
        var c = cid(), s = S;
        api("state?cid=" + c + (s ? "&sid=" + s.id : "")).then(function (r) {
            viewBtn.hidden = !r.can_view || c !== cid() || !!S;
            viewBtn.textContent = "\uD83D\uDCF7 View " + roomName() + "'s camera";
            pollFails = 0;
            if (S !== s) return;
            if (s) {
                var st = r.session && r.session.status;
                if (st === "approved" && !s.started) connect();
                else if (st !== "approved" && st !== "requested") cleanup(st === "denied" ? "The request was denied." : st === "revoked" ? "Your teacher ended this permission." : st === "expired" ? "The session time is over. Ask again to continue." : "Camera session ended.");
            } else if (r.incoming) incoming(r.incoming);
        }).catch(function (e) {
            // Fail closed: media is peer to peer, so a signed-out or unreachable page must stop it here.
            var signedOut = e && (e.status === 401 || e.status === 403);
            if (S && S === s && (signedOut || (s.role === "owner" && ++pollFails >= MAX_POLL_FAILS))) {
                pollFails = 0;
                finish(signedOut ? "Camera session ended: you are no longer signed in." : "Sharing stopped: permission could not be checked.");
            }
        }).then(function () { polling = false; schedule(); });
    }
    function schedule() { clearTimeout(pollTimer); pollTimer = setTimeout(poll, document.hidden ? 15000 : 4000); }
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { clearTimeout(pollTimer); poll(); } });
    window.addEventListener("online", function () { var s = S; if (s && s.started && !s.stopping) { clearTimeout(s.retry); if (!s.ws || s.ws.readyState > 1) connect(); else recoverIce(s); } });
    window.addEventListener("pagehide", function () { if (S) finish(); });
    poll();

    // Read-only status for support and automated tests; it exposes no media.
    window.MathClassCamera = { state: function () { return S ? { role: S.role, id: S.id, path: S.path || "", connected: !!(S.pc && S.pc.connectionState === "connected"), sending: !!(S.stream && S.stream.getTracks().length) } : null; } };
})();
