// База знаний: форма записи. Без внешних библиотек.
(function () {
  "use strict";

  var form = document.querySelector("[data-kb-form]");
  if (!form) return;

  // 1. Тип записи: показываем только нужное поле. Спрятанные поля отключаем —
  //    браузер их не отправит (сервер всё равно проверяет, что заполнено ровно нужное).
  var upload = form.querySelector("[data-upload]");

  function currentKind() {
    var checked = form.querySelector("[data-kind-radio]:checked");
    return checked ? checked.value : "link";
  }

  function applyKind() {
    var kind = currentKind();
    form.querySelectorAll("[data-kind-only]").forEach(function (el) {
      var show = el.dataset.kindOnly.split(" ").indexOf(kind) !== -1;
      el.classList.toggle("d-none", !show);
      el.querySelectorAll("input, textarea, select").forEach(function (input) {
        // Вложенный блок решает сам за себя: отключаем, только если спрятан ближайший блок.
        if (input.closest("[data-kind-only]") === el) input.disabled = !show;
      });
    });
    if (upload) upload.accept = kind === "image" ? upload.dataset.acceptImage : upload.dataset.acceptFile;
  }

  form.addEventListener("change", function (e) {
    if (e.target.matches("[data-kind-radio]")) applyKind();
  });
  applyKind();

  // 2. Теги: подсказываем существующие по последнему слову после запятой.
  var input = form.querySelector("[data-tag-input]");
  var box = form.querySelector("[data-tag-suggest]");
  var dataEl = document.getElementById("kb-tag-names");
  var names = dataEl ? JSON.parse(dataEl.textContent) : [];

  function norm(s) { return s.trim().replace(/\s+/g, " ").toLowerCase(); }

  function parts() { return input.value.split(","); }

  function suggest() {
    box.innerHTML = "";
    var list = parts();
    var last = norm(list[list.length - 1] || "");
    var used = list.slice(0, -1).map(norm);
    if (!last) return;
    names.filter(function (n) {
      var key = norm(n);
      return key.indexOf(last) !== -1 && key !== last && used.indexOf(key) === -1;
    }).slice(0, 8).forEach(function (name) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "btn btn-sm btn-outline-primary rounded-pill";
      b.textContent = name;  // textContent — имя тега не может стать разметкой
      b.addEventListener("click", function () {
        var list = parts();
        list[list.length - 1] = " " + name;
        input.value = list.join(",").replace(/^\s+/, "") + ", ";
        box.innerHTML = "";
        input.focus();
      });
      box.appendChild(b);
    });
  }

  if (input && box) input.addEventListener("input", suggest);
})();
