"""BOM шаблона или проекта: правила и действия.

BOM видят и меняют только руководитель и администратор (проверка — во views,
@manager_required, и здесь — BomOwner.can_edit). BOM завершённого или отменённого
проекта только для чтения.
"""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404

from apps.catalog.models import Item
from apps.core.permissions import is_manager
from apps.stock.queries import stock_subquery

from .models import BOM_SECTIONS, BomFolder, BomLine, Project, ProductTemplate

MAX_QUANTITY = 1_000_000


class BomError(Exception):
    """Действие невозможно по правилам (текст — для показа пользователю)."""


class DuplicateLine(BomError):
    """В папке уже есть такая позиция. existing — та строка."""

    def __init__(self, existing):
        self.existing = existing
        where = f"в папке «{existing.folder.name}»" if existing.folder else "в блоке «Без папки»"
        super().__init__(f"Эта позиция уже есть {where}: {existing.quantity} шт.")


class BomOwner:
    """Чей BOM: шаблона (kind="template") или проекта (kind="project")."""

    def __init__(self, kind, obj):
        self.kind = kind
        self.obj = obj

    @property
    def owner_kwargs(self):
        return {self.kind: self.obj}

    @property
    def is_project(self):
        return self.kind == "project"

    @property
    def read_only_reason(self):
        if self.is_project and self.obj.is_closed:
            return "Проект завершён или отменён — BOM только для чтения."
        return None

    def can_edit(self, user):
        return is_manager(user) and self.read_only_reason is None

    def folders(self):
        return BomFolder.objects.filter(**self.owner_kwargs).order_by("name")

    def lines(self):
        return (
            BomLine.objects.filter(**self.owner_kwargs)
            .select_related("item", "item__replacement", "folder")
            # Остаток на складе — подзапросом, без отдельного запроса на каждую строку.
            .annotate(item_stock=stock_subquery("item_id"))
            .order_by("item__name")
        )

    def get_folder(self, folder_id):
        if folder_id in (None, "", 0, "0"):
            return None
        return get_object_or_404(self.folders(), pk=folder_id)

    def get_line(self, line_id):
        return get_object_or_404(self.lines(), pk=line_id)

    def grouped(self):
        """Папки со строками + «Без папки». У строки — остаток на складе и флаг нехватки."""
        lines = list(self.lines())
        for line in lines:
            line.stock = line.item_stock  # посчитано одним запросом в lines()
            line.is_short = line.stock < line.quantity
        groups = []
        for folder in self.folders():
            groups.append({"folder": folder, "lines": [ln for ln in lines if ln.folder_id == folder.pk]})
        groups.append({"folder": None, "lines": [ln for ln in lines if ln.folder_id is None]})
        return groups, lines


def get_owner(kind, owner_id):
    if kind == "template":
        return BomOwner(kind, get_object_or_404(ProductTemplate.objects.select_related("item"), pk=owner_id))
    if kind == "project":
        return BomOwner(kind, get_object_or_404(Project, pk=owner_id))
    raise Http404("Нет такого BOM")


# --- Проверки ------------------------------------------------------------------


def item_error(item):
    """Почему позицию нельзя добавить в BOM (None — можно)."""
    if item.section not in BOM_SECTIONS:
        return "В BOM добавляются только позиции из разделов «Компоненты» и «Платы»."
    if item.is_archived:
        return "Позиция в архиве каталога — её нельзя добавить."
    if item.is_discontinued:
        return "Позиция снята с производства — её нельзя добавить. Выберите замену."
    return None


def pickable_items():
    """Что предлагать в окне выбора: только разрешённые позиции."""
    return Item.objects.filter(section__in=BOM_SECTIONS, is_archived=False, is_discontinued=False)


def clean_quantity(value):
    try:
        quantity = int(str(value).strip())
    except (TypeError, ValueError):
        raise BomError("Количество — целое число больше нуля.")
    if quantity < 1:
        raise BomError("Количество — целое число больше нуля.")
    if quantity > MAX_QUANTITY:
        raise BomError(f"Слишком большое количество (больше {MAX_QUANTITY}).")
    return quantity


def clean_note(value):
    note = (value or "").strip()
    if len(note) > 255:
        raise BomError("Примечание длиннее 255 знаков.")
    return note


def _check_editable(owner, user):
    if not is_manager(user):
        raise PermissionDenied
    if owner.read_only_reason:
        raise BomError(owner.read_only_reason)


def _existing(owner, folder, item, exclude=None):
    qs = BomLine.objects.filter(folder=folder, item=item, **owner.owner_kwargs)
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)
    return qs.select_related("folder").first()


# --- Строки --------------------------------------------------------------------


@transaction.atomic
def add_line(owner, user, item, quantity, note="", folder=None, merge=False):
    """Добавить строку. Если позиция уже есть в папке — DuplicateLine
    (или, при merge=True, прибавить количество к существующей строке)."""
    _check_editable(owner, user)
    error = item_error(item)
    if error:
        raise BomError(error)
    quantity = clean_quantity(quantity)
    note = clean_note(note)
    existing = _existing(owner, folder, item)
    if existing:
        if not merge:
            raise DuplicateLine(existing)
        existing.quantity = clean_quantity(existing.quantity + quantity)
        if note and note not in existing.note:
            existing.note = clean_note(f"{existing.note}; {note}" if existing.note else note)
        existing.save()
        return existing
    return BomLine.objects.create(
        item=item, quantity=quantity, note=note, folder=folder, created_by=user, **owner.owner_kwargs
    )


@transaction.atomic
def update_line(owner, user, line, quantity, note):
    _check_editable(owner, user)
    line.quantity = clean_quantity(quantity)
    line.note = clean_note(note)
    line.save()
    return line


@transaction.atomic
def move_line(owner, user, line, folder, merge=False):
    """Перенести строку в другую папку. Если там уже есть такая позиция — DuplicateLine
    (или, при merge=True, объединить: количества складываются)."""
    _check_editable(owner, user)
    if line.folder_id == (folder.pk if folder else None):
        return line
    existing = _existing(owner, folder, line.item)
    if existing:
        if not merge:
            raise DuplicateLine(existing)
        existing.quantity = clean_quantity(existing.quantity + line.quantity)
        if line.note and line.note not in existing.note:
            existing.note = clean_note(f"{existing.note}; {line.note}" if existing.note else line.note)
        existing.save()
        line.delete()
        return existing
    line.folder = folder
    line.save()
    return line


@transaction.atomic
def replace_with_analog(owner, user, line):
    """Заменить позицию в строке на замену из каталога. Количество и примечание сохраняются.
    Если замена уже есть в той же папке — строки объединяются."""
    _check_editable(owner, user)
    replacement = line.item.replacement
    if replacement is None:
        raise BomError("У позиции не указана замена в каталоге.")
    error = item_error(replacement)
    if error:
        raise BomError(f"Замену «{replacement.name}» нельзя использовать: {error}")
    existing = _existing(owner, line.folder, replacement, exclude=line)
    if existing:
        existing.quantity = clean_quantity(existing.quantity + line.quantity)
        existing.save()
        line.delete()
        return existing
    line.item = replacement
    line.save()
    return line


@transaction.atomic
def delete_line(owner, user, line):
    _check_editable(owner, user)
    line.delete()  # simple-history запомнит удалённую строку и кто удалил


# --- Папки ---------------------------------------------------------------------


def _clean_folder_name(owner, name, exclude=None):
    name = (name or "").strip()
    if not name:
        raise BomError("Введите название папки.")
    if len(name) > 100:
        raise BomError("Название папки длиннее 100 знаков.")
    same = owner.folders().filter(name__iexact=name)
    if exclude is not None:
        same = same.exclude(pk=exclude.pk)
    if same.exists():
        raise BomError(f"Папка «{name}» уже есть.")
    return name


@transaction.atomic
def create_folder(owner, user, name):
    _check_editable(owner, user)
    return BomFolder.objects.create(name=_clean_folder_name(owner, name), created_by=user, **owner.owner_kwargs)


@transaction.atomic
def rename_folder(owner, user, folder, name):
    _check_editable(owner, user)
    folder.name = _clean_folder_name(owner, name, exclude=folder)
    folder.save()
    return folder


@transaction.atomic
def delete_folder(owner, user, folder):
    _check_editable(owner, user)
    if folder.lines.exists():
        raise BomError(f"В папке «{folder.name}» есть строки. Удалить можно только пустую папку.")
    folder.delete()


# --- Копирование из шаблона в проект -------------------------------------------


def copy_bom(template, project, user):
    """Копирует папки и строки BOM шаблона в проект. Вызывается внутри транзакции
    создания проекта. Снятые с производства строки копируются как есть (подсветятся)."""
    folder_map = {}
    for folder in template.bom_folders.order_by("pk"):
        folder_map[folder.pk] = BomFolder(project=project, name=folder.name, created_by=user)
    BomFolder.objects.bulk_create(folder_map.values())
    BomLine.objects.bulk_create(
        BomLine(
            project=project,
            folder=folder_map.get(line.folder_id),
            item_id=line.item_id,
            quantity=line.quantity,
            note=line.note,
            created_by=user,
        )
        for line in template.bom_lines.order_by("pk")
    )


def problem_lines_count(owner):
    """Сколько строк BOM со снятыми с производства или архивными позициями."""
    return (
        BomLine.objects.filter(**owner.owner_kwargs)
        .filter(Q(item__is_discontinued=True) | Q(item__is_archived=True))
        .count()
    )
