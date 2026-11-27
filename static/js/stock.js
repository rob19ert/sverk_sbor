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

  // Enter в поиске позиции не должен отправлять всю форму.
  document.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && e.target.matches("[data-pick-search]")) e.preventDefault();
  });
})();
