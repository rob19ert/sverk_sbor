/*
  Мелкие действия интерфейса (окна, раскрывающиеся блоки, фильтры). Работает и для блоков,
  которые подгрузил HTMX: события ловятся на всём документе.

  В шаблоне:
    data-dialog-open="id"    — открыть всплывающее окно <dialog id="id">
    data-dialog-close        — закрыть окно, внутри которого стоит кнопка
    data-toggle="id"         — показать/скрыть блок с этим id (атрибут hidden;
                               у блока .px-collapse-md — только на телефоне, отметка data-open)
    data-dismiss             — убрать блок с классом .js-dismissible (сообщение)
    data-autosubmit          — у галочки или выпадающего списка: изменили → форма отправляется
*/
(function () {
  "use strict";

  document.addEventListener("click", function (event) {
    var opener = event.target.closest("[data-dialog-open]");
    if (opener) {
      var dialog = document.getElementById(opener.dataset.dialogOpen);
      if (dialog && typeof dialog.showModal === "function") {
        // Ссылку с hx-get (содержимое окна грузит HTMX) не трогаем — переход отменит сам HTMX.
        if (!opener.hasAttribute("hx-get")) event.preventDefault();
        if (!dialog.open) dialog.showModal();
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
        var open;
        if (block.classList.contains("px-collapse-md")) {
          // Свёрнут только на телефоне: переключаем отметку data-open, а не hidden.
          open = block.toggleAttribute("data-open");
        } else {
          block.hidden = !block.hidden;
          open = !block.hidden;
        }
        toggler.setAttribute("aria-expanded", String(open));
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

  // Фильтры: галочка или выпадающий список сразу применяются.
  document.addEventListener("change", function (event) {
    var field = event.target;
    // submit(), а не requestSubmit(): страница перезагружается целиком, даже если у формы
    // есть HTMX-поиск (в каталоге галочки меняют и ссылки дерева категорий).
    if (field.matches("[data-autosubmit]") && field.form) field.form.submit();
  });

  // Окно с атрибутом data-reset-on-close после закрытия очищается (в следующий раз — «Загрузка…»).
  document.addEventListener("close", function (event) {
    var d = event.target;
    if (d.tagName === "DIALOG" && d.dataset.resetOnClose) {
      var body = d.querySelector("[data-dialog-body]");
      if (body) body.innerHTML = '<p class="text-ink-soft">Загрузка…</p>';
    }
  }, true);

  // Открытое меню-«шторка» закрываем при переходе по ссылке (кнопка «назад» в браузере).
  window.addEventListener("pageshow", function () {
    document.querySelectorAll("dialog[open]").forEach(function (d) { d.close(); });
  });
})();
