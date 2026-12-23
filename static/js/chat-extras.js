(function () {
  var root = document.getElementById("chatApp"), box = null;
  if (!root) return;
  function close() { if (box) { var b = box; box = null; b.style.opacity = 0; setTimeout(function () { b.remove(); }, 180); } }
  function open(av) {
    var img = av.querySelector("img");
    box = document.createElement("div");
    box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Profile picture"); box.tabIndex = -1;
    box.style.cssText = "position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.92);display:flex;align-items:center;justify-content:center;color:#fff;opacity:0;transition:opacity .18s";
    function letters(t) { box.textContent = t; box.style.fontSize = "4rem"; }
    if (img) {
      var full = new Image();
      box.textContent = "Loading…";
      full.alt = "Profile picture"; full.style.cssText = "max-width:94vw;max-height:90vh;object-fit:contain";
      full.onload = function () { if (box) { box.textContent = ""; box.appendChild(full); } };
      full.onerror = function () { if (box) letters("Image unavailable"); };
      full.src = img.src.replace(/c_limit,w_\d+,q_auto,f_auto\//, "");
    } else letters(av.textContent);
    box.addEventListener("click", function (e) { if (e.target.tagName !== "IMG") history.back(); });
    document.body.appendChild(box); box.focus();
    requestAnimationFrame(function () { if (box) box.style.opacity = 1; });
    history.pushState({ dp: 1 }, "");
  }
  root.addEventListener("click", function (e) {
    var av = e.target.closest(".avatar");
    if (av) { e.preventDefault(); e.stopPropagation(); open(av); }
  }, true);
  window.addEventListener("popstate", function (e) { if (box) { e.stopImmediatePropagation(); close(); } }, true);
  document.addEventListener("keydown", function (e) { if (box && e.key === "Escape") history.back(); });

  var menu = document.getElementById("headMenu");
  if (!menu || root.dataset.readonly === "1" || root.dataset.teacher === "1") return;
  var b = document.createElement("button");
  b.type = "button"; b.className = "nick-item"; b.setAttribute("role", "menuitem"); b.textContent = "Edit nickname";
  b.onclick = function () {
    var m = location.pathname.match(/^\/chat\/(\d+)/);
    if (!m) return;
    var n = prompt("Nickname (only you see it). Leave empty to remove.", document.getElementById("roomName").textContent);
    if (n === null) return;
    fetch("/api/chat/nickname/" + m[1], { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": (document.querySelector('meta[name="csrf-token"]') || {}).content || "" },
      body: JSON.stringify({ nickname: n }) })
      .then(function (r) { if (!r.ok) throw 0; location.reload(); })
      .catch(function () { alert("Could not save the nickname."); });
  };
  menu.appendChild(b);
})();
