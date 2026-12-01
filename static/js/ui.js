/*
  Мелкие действия интерфейса без Bootstrap. Работает и для блоков,
  которые подгрузил HTMX: события ловятся на всём документе.

  В шаблоне:
    data-dialog-open="id"    — открыть всплывающее окно <dialog id="id">
    data-dialog-close        — закрыть окно, внутри которого стоит кнопка
    data-toggle="id"         — показать/скрыть блок с этим id (атрибут hidden)
    data-dismiss             — убрать блок с классом .js-dismissible (сообщение)
*/
(function () {
  "use strict";

  document.addEventListener("click", function (event) {
    var opener = event.target.closest("[data-dialog-open]");
    if (opener) {
      var dialog = document.getElementById(opener.dataset.dialogOpen);
      if (dialog && typeof dialog.showModal === "function") {
        event.preventDefault();
        dialog.showModal();
      }
      return;
    }

    var closer = event.target.closest("[data-dialog-close]");
    if (closer) {
      var parentDialog = closer.closest("dialog");
      if (parentDialog) {
        event.preventDefault();
        parentDialog.close();
      }
      return;
    }

    var toggler = event.target.closest("[data-toggle]");
    if (toggler) {
      var block = document.getElementById(toggler.dataset.toggle);
      if (block) {
        event.preventDefault();
        block.hidden = !block.hidden;
        toggler.setAttribute("aria-expanded", String(!block.hidden));
      }
      return;
    }

    var dismiss = event.target.closest("[data-dismiss]");
    if (dismiss) {
      var box = dismiss.closest(".js-dismissible");
      if (box) box.remove();
      return;
    }

    // Нажатие на затемнённый фон вокруг окна закрывает окно.
    if (event.target.tagName === "DIALOG" && event.target.open) {
      event.target.close();
    }
  });

  // Открытое меню-«шторка» закрываем при переходе по ссылке (кнопка «назад» в браузере).
  window.addEventListener("pageshow", function () {
    document.querySelectorAll("dialog[open]").forEach(function (d) { d.close(); });
  });
})();
