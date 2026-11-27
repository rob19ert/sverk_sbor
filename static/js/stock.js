// Небольшие помощники для страниц склада. Без внешних библиотек.
(function () {
  "use strict";

  document.addEventListener("change", function (e) {
    // Галочки фильтров сразу перезагружают страницу.
    if (e.target.matches("[data-autosubmit]")) e.target.form.submit();
    // «Отметить все» — для печати нескольких этикеток.
    if (e.target.matches("[data-check-all]")) {
      var name = e.target.dataset.checkAll;
      e.target.form.querySelectorAll('input[name="' + name + '"]').forEach(function (cb) {
        cb.checked = e.target.checked;
      });
    }
  });

  // Выбор позиции для прихода: щелчок по результату поиска пишет её в скрытое поле.
  document.addEventListener("click", function (e) {
    var pick = e.target.closest("[data-pick-id]");
    if (!pick) return;
    e.preventDefault();
    document.getElementById("id_item").value = pick.dataset.pickId;
    document.getElementById("pick-name").textContent = pick.dataset.pickName;
    document.getElementById("pick-results").innerHTML = "";
    var search = document.querySelector("[data-pick-search]");
    if (search) search.value = "";
  });

  // Кнопки −/+ у количества (шаблон stock/_stepper.html). Границы — min/max поля.
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-step]");
    if (!btn) return;
    var input = btn.closest("[data-stepper]").querySelector("input");
    var value = parseInt(input.value, 10);
    if (isNaN(value)) value = 0;
    value += parseInt(btn.dataset.step, 10);
    var min = input.min !== "" ? parseInt(input.min, 10) : 0;
    if (value < min) value = min;
    if (input.max !== "" && value > parseInt(input.max, 10)) value = parseInt(input.max, 10);
    input.value = value;
  });

  // Защита от двойного нажатия: после отправки кнопки формы блокируются.
  // Блокируем чуть позже — иначе браузер не отправит значение нажатой кнопки.
  // Настоящая защита — на сервере (одноразовый номер формы), это только удобство.
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches("[data-once]")) return;
    if (form.dataset.sent) { e.preventDefault(); return; }
    form.dataset.sent = "1";
    setTimeout(function () {
      form.querySelectorAll("button[type=submit]").forEach(function (b) { b.disabled = true; });
    }, 0);
  });

  // Вернулись на страницу кнопкой «Назад» — снова разрешаем отправку (номер формы тот же,
  // так что повтор всё равно не создаст вторую операцию).
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted) return;
    document.querySelectorAll("form[data-once]").forEach(function (form) {
      delete form.dataset.sent;
      form.querySelectorAll("button[type=submit]").forEach(function (b) { b.disabled = false; });
    });
  });

  // Enter в поиске позиции не должен отправлять всю форму.
  document.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && e.target.matches("[data-pick-search]")) e.preventDefault();
  });
})();
