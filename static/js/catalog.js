// Небольшие помощники для страниц каталога. Без внешних библиотек.
(function () {
  "use strict";

  // Блоки с data-show-if="#галочка" видны, только когда галочка стоит
  // (например, «Замена» — только у позиции, снятой с производства).
  function syncShowIf() {
    document.querySelectorAll("[data-show-if]").forEach(function (block) {
      var box = document.querySelector(block.dataset.showIf);
      if (box) block.hidden = !box.checked;
    });
  }

  document.addEventListener("change", function (e) {
    // Галочки фильтров каталога сразу перезагружают страницу.
    if (e.target.matches("[data-autosubmit]")) e.target.form.submit();
    syncShowIf();
  });

  document.addEventListener("click", function (e) {
    var pick = e.target.closest("[data-pick-id]");
    var clear = e.target.closest("[data-pick-clear]");
    if (!pick && !clear) return;
    e.preventDefault();
    var hidden = document.getElementById("id_replacement");
    var label = document.getElementById("replacement-name");
    hidden.value = pick ? pick.dataset.pickId : "";
    label.textContent = pick ? pick.dataset.pickName : label.dataset.empty;
    document.getElementById("pick-results").innerHTML = "";
    var search = document.querySelector("[data-pick-search]");
    if (search) search.value = "";
  });

  // Enter в поиске замены не должен отправлять всю форму.
  document.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && e.target.matches("[data-pick-search]")) e.preventDefault();
  });

  document.addEventListener("DOMContentLoaded", syncShowIf);
})();
