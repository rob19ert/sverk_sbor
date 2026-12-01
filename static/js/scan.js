// Сканер QR-кодов коробок (библиотека html5-qrcode лежит локально в static/vendor).
// Принимаем только QR нашего портала: <PORTAL_URL>/b/<код>. Переходим не по ссылке из QR,
// а на свой адрес /b/<код> — так чужой или подменённый QR никуда не уведёт.
(function () {
  "use strict";

  var box = document.getElementById("scanner");
  if (!box) return;
  var message = document.getElementById("scan-message");
  var hint = document.getElementById("scan-hint");
  var codeLength = parseInt(box.dataset.codeLength, 10);
  var codeRe = new RegExp("^/b/([" + box.dataset.codeAlphabet + "]{" + codeLength + "})$");
  var origins = [window.location.origin];
  try { origins.push(new URL(box.dataset.portalUrl).origin); } catch (e) { /* PORTAL_URL пуст — только текущий адрес */ }

  // kind: success | warning | error | info — цвет полосы сообщения (классы px-message-* в app.css).
  function show(text, kind) {
    message.textContent = text;
    message.className = "px-message mt-3 px-message-" + kind;
    message.hidden = false;
  }

  function cameraFailed(text) {
    box.hidden = true;
    show(text + " Введите код коробки или найдите её по названию ниже.", "warning");
    var input = document.getElementById("scan-q");
    if (input) input.focus();
  }

  // Код коробки из текста QR или null, если это не наша этикетка.
  function boxCode(text) {
    var url;
    try { url = new URL(text.trim()); } catch (e) { return null; }
    if (origins.indexOf(url.origin) === -1 || url.search || url.hash) return null;
    var m = url.pathname.match(codeRe);
    return m ? m[1] : null;
  }

  if (!window.isSecureContext) {
    cameraFailed("Камера работает, только если портал открыт по защищённой ссылке (https://…).");
    return;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof Html5Qrcode === "undefined") {
    cameraFailed("Этот браузер не умеет включать камеру.");
    return;
  }

  var scanner = new Html5Qrcode("scan-video", { verbose: false });
  var lastBad = "";
  var done = false;

  function onScan(text) {
    if (done) return;
    var code = boxCode(text);
    if (code) {
      done = true;
      show("Коробка " + code + " — открываю…", "success");
      scanner.stop().catch(function () {}).then(function () {
        window.location.assign("/b/" + code);
      });
      return;
    }
    if (text !== lastBad) {
      lastBad = text;
      show("Это не этикетка коробки портала. Наведите камеру на QR-код с нашей этикетки.", "danger");
      if (navigator.vibrate) navigator.vibrate(200);
    }
  }

  scanner.start(
    { facingMode: "environment" },  // задняя камера
    { fps: 10, qrbox: function (w, h) { var s = Math.floor(Math.min(w, h) * 0.7); return { width: s, height: s }; } },
    onScan,
    function () { /* кадр без QR — это нормально, молчим */ }
  ).catch(function (err) {
    var name = (err && err.name) || String(err);
    if (/NotAllowed|Permission/i.test(name)) {
      cameraFailed("Нет разрешения на камеру. Разрешите доступ к камере в настройках браузера для этого сайта.");
    } else if (/NotFound|Overconstrained|DevicesNotFound/i.test(name)) {
      cameraFailed("Камера не найдена.");
    } else if (/NotReadable|TrackStart/i.test(name)) {
      cameraFailed("Камера занята другим приложением. Закройте его и обновите страницу.");
    } else {
      cameraFailed("Не получилось включить камеру.");
    }
  });
  if (hint) hint.hidden = false;

  // Уходим со страницы — выключаем камеру.
  window.addEventListener("pagehide", function () { if (scanner.isScanning) scanner.stop().catch(function () {}); });
})();
