/* Live classes: copy button, and reload when a Join button should change. */
(function () {
  'use strict';
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-copy]');
    if (!b) return;
    var text = b.getAttribute('data-copy'), old = b.textContent;
    function say(msg) { b.textContent = msg; setTimeout(function () { b.textContent = old; }, 1800); }
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(function () { say('Copied'); }, function () { say('Copy failed'); });
    else say('Copy failed');
  });
  var waits = [].map.call(document.querySelectorAll('[data-refresh-in]'), function (el) {
    return parseInt(el.getAttribute('data-refresh-in'), 10);
  }).filter(function (n) { return n > 0; });
  if (!waits.length) return;
  var due = Date.now() + Math.min(Math.min.apply(null, waits) + 1, 3600) * 1000;
  function check() { if (Date.now() >= due) location.reload(); }
  setInterval(check, 5000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) check(); });
})();
