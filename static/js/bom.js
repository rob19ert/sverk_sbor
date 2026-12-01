// Всплывающее окно BOM (<dialog id="bom-modal">): закрыть после успешного действия.
// Сервер присылает событие bomChanged (заголовок HX-Trigger), когда строка добавлена или изменена.
(function () {
  "use strict";
  document.body.addEventListener("bomChanged", function () {
    var dialog = document.getElementById("bom-modal");
    if (dialog && dialog.open) dialog.close();
  });
})();
