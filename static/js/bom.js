// Всплывающее окно BOM: закрыть после успешного действия, очистить при закрытии.
(function () {
  "use strict";
  var EMPTY = '<div class="modal-body text-body-secondary">Загрузка…</div>';

  document.body.addEventListener("bomChanged", function () {
    var el = document.getElementById("bom-modal");
    var modal = el && window.bootstrap ? bootstrap.Modal.getInstance(el) : null;
    if (modal) modal.hide();
  });

  document.addEventListener("hidden.bs.modal", function (e) {
    if (e.target.id === "bom-modal") document.getElementById("bom-modal-body").innerHTML = EMPTY;
  });
})();
