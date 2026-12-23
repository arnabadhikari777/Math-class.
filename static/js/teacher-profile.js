/* Live preview for the teacher's chat profile. Text only; the server validates everything again on save. */
(function () {
    "use strict";
    var form = document.getElementById("tidForm");
    if (!form) return;
    var name = document.getElementById("tidName"), file = document.getElementById("tidFile");
    var note = document.getElementById("tidFileNote"), remove = document.getElementById("tidRemove");
    var faces = document.querySelectorAll(".tid-av"), saved = faces[0].querySelector("img");
    var savedSrc = saved ? saved.src : "", picked = "";

    function paintFaces() {
        var src = picked || (remove && remove.checked ? "" : savedSrc);
        faces.forEach(function (f) {
            f.textContent = src ? "" : "\u03c0";
            if (src) { var im = document.createElement("img"); im.src = src; im.alt = ""; f.appendChild(im); }
        });
    }
    name.addEventListener("input", function () {
        var v = name.value.trim() || name.getAttribute("data-default");
        document.querySelectorAll(".tid-name").forEach(function (n) { n.textContent = v; });
    });
    form.addEventListener("change", function (e) {
        if (e.target.name !== "font") return;
        document.querySelectorAll(".tid-preview .tid-name").forEach(function (n) { n.className = "tid-name tid-font-" + e.target.value; });
    });
    file.addEventListener("change", function () {
        var f = file.files[0], max = Number(file.getAttribute("data-max"));
        if (picked) URL.revokeObjectURL(picked);
        picked = "";
        if (f && f.size > max * 1048576) { file.value = ""; note.textContent = "That picture is larger than " + max + " MB. Choose a smaller one."; }
        else if (f) { picked = URL.createObjectURL(f); if (remove) remove.checked = false; note.textContent = "Save changes to use this picture."; }
        paintFaces();
    });
    if (remove) remove.addEventListener("change", paintFaces);
})();
