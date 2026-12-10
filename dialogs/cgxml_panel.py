# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 RYXLAB SOFT TECH SRL (RyxLabs)
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Imobile CGXML panel beside the map: the imobile of the last conversion and the problems
found, searchable and shown on the map with a click."""

from collections import defaultdict
from datetime import date
from html import escape

from qgis.PyQt.QtCore import (  # type: ignore
    QAbstractTableModel, QEvent, QModelIndex, QRect, QSettings, Qt, QTimer, pyqtSignal,
)
from qgis.PyQt.QtGui import QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap  # type: ignore
from qgis.PyQt.QtWidgets import (  # type: ignore
    QAbstractItemView, QAction, QApplication, QComboBox, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QMenu, QPushButton, QSplitter, QStackedWidget, QStyledItemDelegate,
    QStyleOptionViewItem, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)
from qgis.core import (  # type: ignore
    Qgis, QgsCoordinateTransform, QgsCsException, QgsGeometry, QgsPointXY, QgsProject,
    QgsRectangle,
)
from qgis.gui import QgsDockWidget, QgsFilterLineEdit, QgsRubberBand  # type: ignore

from . import _ui_helpers, theme, widgets
from ..features import QT_TRANSLATE_NOOP
from ..i18n import tr as _tr
from ..services import cgxml_inventory, cgxml_reader, fmt, stereo70
from ..services.cgxml_inventory import ERROR, OTHER, UNREADABLE

# the map highlight; the converted layers are magenta and cyan
HIGHLIGHT = "#FF4500"
# when the map shows an imobil or a problem: the smallest extent, in metres, and the factor its
# bounding box is enlarged by
MIN_VIEW_M = 60.0
VIEW_SCALE = 1.6
# the rows a group of problems adds at a time: a whole UAT can have tens of thousands
TREE_LIMIT = 2000
# a problem text is wrapped in a column at least this many characters wide; a narrower one
# keeps one line a row, and the row's tooltip has the whole text
WRAP_MIN_CHARS = 12
# milliseconds after the last key typed before the list is filtered
SEARCH_PAUSE = 200
SETTINGS = "CADex/CgxmlPanel"
EMPTY_PAGE, LIST_PAGE = 0, 1
IMOBILE_TAB, PROBLEMS_TAB = 0, 1

# Probleme comes right after ID, so a dock of usual width shows it without scrolling
ID, PROBLEMS, IE, SECTOR, TARLA, PARCELS, AREA, BUILDINGS, OWNERS, FILE = range(10)
HEADERS = (
    QT_TRANSLATE_NOOP("CADex", "ID"), QT_TRANSLATE_NOOP("CADex", "Probleme"),
    QT_TRANSLATE_NOOP("CADex", "IE"), QT_TRANSLATE_NOOP("CADex", "Sector"),
    QT_TRANSLATE_NOOP("CADex", "Tarla"), QT_TRANSLATE_NOOP("CADex", "Parcelă"),
    QT_TRANSLATE_NOOP("CADex", "Suprafață (mp)"), QT_TRANSLATE_NOOP("CADex", "Constr."),
    QT_TRANSLATE_NOOP("CADex", "Proprietari"), QT_TRANSLATE_NOOP("CADex", "Fișier"),
)
HEADER_TIPS = {
    AREA: QT_TRANSLATE_NOOP("CADex", "Suprafața măsurată din fișier"),
    BUILDINGS: QT_TRANSLATE_NOOP("CADex", "Numărul de construcții"),
    OWNERS: QT_TRANSLATE_NOOP("CADex", "Proprietari și posesori"),
    PROBLEMS: QT_TRANSLATE_NOOP("CADex", "Problemele găsite la conversie"),
}
WIDTHS = (70, 70, 70, 50, 55, 70, 95, 50, 200, 120)
NUMERIC = frozenset((SECTOR, AREA, BUILDINGS, PROBLEMS))

FILTERS = (
    ("all", QT_TRANSLATE_NOOP("CADex", "Toate imobilele")),
    ("problems", QT_TRANSLATE_NOOP("CADex", "Cu probleme")),
    ("unmapped", QT_TRANSLATE_NOOP("CADex", "Fără geometrie")),
    ("buildings", QT_TRANSLATE_NOOP("CADex", "Cu construcții")),
)
_TESTS = {
    "all": lambda imobil: True,
    "problems": lambda imobil: bool(imobil.problems),
    "unmapped": lambda imobil: imobil.geometry is None,
    "buildings": lambda imobil: imobil.buildings > 0,
}

GROUPS = {
    UNREADABLE: QT_TRANSLATE_NOOP("CADex", "Fișiere necitite"),
    cgxml_reader.UNBUILT: QT_TRANSLATE_NOOP("CADex", "Geometrie neconstruită"),
    cgxml_reader.INVALID: QT_TRANSLATE_NOOP("CADex", "Geometrie invalidă"),
    cgxml_reader.OVERLAP: QT_TRANSLATE_NOOP("CADex", "Imobile suprapuse"),
    cgxml_reader.OUTSIDE: QT_TRANSLATE_NOOP("CADex", "Construcții în afara imobilului"),
    cgxml_reader.BUILDING_OVERLAP: QT_TRANSLATE_NOOP("CADex", "Construcții suprapuse"),
    cgxml_reader.AREA: QT_TRANSLATE_NOOP(
        "CADex", "Suprafața din coordonate diferă de cea măsurată"),
    cgxml_reader.DUPLICATE: QT_TRANSLATE_NOOP("CADex", "Imobile în mai multe fișiere"),
    cgxml_reader.NOT_A_NUMBER: QT_TRANSLATE_NOOP("CADex", "Valori care nu sunt numere"),
    cgxml_reader.UNLINKED: QT_TRANSLATE_NOOP("CADex", "Elemente fără legătură cu imobilul"),
    OTHER: QT_TRANSLATE_NOOP("CADex", "Alte probleme"),
}

PROBLEM_ROLE = Qt.ItemDataRole.UserRole
KIND_ROLE = Qt.ItemDataRole.UserRole + 1
# on the "Arată încă" row of a group: where in the group the rows it adds start
MORE_ROLE = Qt.ItemDataRole.UserRole + 2
# the problems a tooltip of the list names before "și încă"
TIP_LIMIT = 10
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

_ERROR_ICON = []


def severity_icon(severity) -> QIcon:
    """The QGIS warning triangle for a warning, a red disk with "!" for an error: the QGIS
    critical icon is a grey crossed circle, which in a list reads as "disabled"."""
    if severity != ERROR:
        return _ui_helpers.theme_icon("/mIconWarning.svg")
    if not _ERROR_ICON:
        pixmap = QPixmap(32, 32)
        pixmap.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ERROR_MARK))
        painter.drawEllipse(2, 2, 28, 28)
        painter.setPen(QPen(QColor("#FFFFFF"), 4, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        painter.drawLine(16, 8, 16, 17)
        painter.drawPoint(16, 24)
        painter.end()
        _ERROR_ICON.append(QIcon(pixmap))
    return _ERROR_ICON[0]


def _alignment(flags):
    # a model returns the alignment as a number; PyQt6 has no int() of a flag
    return flags.value if hasattr(flags, "value") else int(flags)


def _cell(text) -> str:
    """A value for one cell of a pasted table: on one line, without tabs."""
    return " ".join(str(text).split())


def _copy(text):
    clipboard = QApplication.clipboard()
    if clipboard is not None:
        clipboard.setText(text)


def _problem_line(problem) -> str:
    if problem.element == cgxml_inventory.ON_IMOBIL:
        return problem.text
    return f"{problem.element}: {problem.text}"


class _WrappedText(QStyledItemDelegate):
    """Rows as tall as the text of a column of a tree needs, wrapped at the column's width.
    A column too narrow for a few words keeps one line a row."""

    def sizeHint(self, option, index):
        width = self.parent().columnWidth(index.column())
        if width < WRAP_MIN_CHARS * option.fontMetrics.averageCharWidth():
            return super().sizeHint(option, index)
        wrapped = QStyleOptionViewItem(option)
        # QTreeView asks for the size without the width of the column
        wrapped.rect = QRect(0, 0, width, 1)
        return super().sizeHint(wrapped, index)


class ImobileModel(QAbstractTableModel):
    """The imobile the list shows, after the search and the filter, in the order chosen."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.inventory = None
        # indexes into inventory.imobile, in the order shown
        self.rows = []
        self._order = (ID, Qt.SortOrder.AscendingOrder)
        self._colors = (QColor(theme.ERROR_LIGHT), QColor(theme.WARNING_LIGHT))
        self._row_of = None

    def set_colors(self, tokens):
        self._colors = (QColor(tokens.error), QColor(tokens.warning))
        if self.rows:
            self.dataChanged.emit(self.index(0, PROBLEMS),
                                  self.index(len(self.rows) - 1, PROBLEMS))

    def show(self, inventory, rows):
        self.beginResetModel()
        self.inventory = inventory
        self.rows = list(rows)
        self._sort_rows()
        self.endResetModel()

    def imobil(self, row):
        return self.inventory.imobile[self.rows[row]]

    def row_of(self, index) -> int:
        """The row of the imobil with this index in the inventory, -1 when it is not shown."""
        if self._row_of is None:
            self._row_of = {imobil: row for row, imobil in enumerate(self.rows)}
        return self._row_of.get(index, -1)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return _tr(HEADERS[section])
        if role == Qt.ItemDataRole.ToolTipRole and section in HEADER_TIPS:
            return _tr(HEADER_TIPS[section])
        return None

    @staticmethod
    def value(imobil, column):
        if column == PROBLEMS:
            return imobil.errors + imobil.warnings
        return (imobil.id, None, imobil.ie, imobil.sector, imobil.tarla, imobil.parcels,
                imobil.area, imobil.buildings, imobil.owners, imobil.file)[column]

    def text(self, imobil, column, copied=False) -> str:
        """The text of a cell; copied writes an area without thousands separators, as a
        spreadsheet reads it."""
        value = self.value(imobil, column)
        if value is None:
            return ""
        if column == AREA:
            return fmt.number(value, 2, thousands=not copied)
        if column in (BUILDINGS, PROBLEMS):
            return str(value) if value else ""
        return str(value)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.inventory is None:
            return None
        imobil, column = self.imobil(index.row()), index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text(imobil, column)
        if role == Qt.ItemDataRole.TextAlignmentRole and column in NUMERIC:
            return _alignment(RIGHT)
        if column == PROBLEMS and imobil.problems:
            if role == Qt.ItemDataRole.DecorationRole:
                return severity_icon(ERROR if imobil.errors else cgxml_inventory.WARNING)
            if role == Qt.ItemDataRole.ForegroundRole:
                return self._colors[0] if imobil.errors else self._colors[1]
            if role == Qt.ItemDataRole.ToolTipRole:
                return self._problems_tip(imobil)
        if role == Qt.ItemDataRole.ToolTipRole and column in (OWNERS, FILE, PARCELS, TARLA):
            return self.text(imobil, column) or None
        return None

    def _problems_tip(self, imobil) -> str:
        problems = self.inventory.problems
        lines = [_problem_line(problems[i]) for i in imobil.problems[:TIP_LIMIT]]
        rest = len(imobil.problems) - TIP_LIMIT
        if rest > 0:
            lines.append(_tr("și încă {0}").format(fmt.number(rest, 0)))
        return "\n".join(lines)

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        self.layoutAboutToBeChanged.emit()
        # the view's selection and current row stay on their imobile
        before = self.persistentIndexList()
        held = [(self.rows[i.row()], i.column()) if i.isValid() else None for i in before]
        self._order = (column, order)
        self._sort_rows()
        after = [self.index(self.row_of(h[0]), h[1]) if h is not None else QModelIndex()
                 for h in held]
        self.changePersistentIndexList(before, after)
        self.layoutChanged.emit()

    def _sort_rows(self):
        """Natural order on the column, empty cells last both ways; equal cells keep the
        order of their ID."""
        self._row_of = None
        if self.inventory is None:
            return
        imobile = self.inventory.imobile
        column, order = self._order
        rows = sorted(self.rows, key=lambda i: cgxml_inventory.sort_key(imobile[i].title))
        filled = [i for i in rows if self.value(imobile[i], column) not in (None, "")]
        empty = [i for i in rows if self.value(imobile[i], column) in (None, "")]
        if column in NUMERIC:
            filled.sort(key=lambda i: self.value(imobile[i], column),
                        reverse=order == Qt.SortOrder.DescendingOrder)
        else:
            filled.sort(key=lambda i: cgxml_inventory.sort_key(self.value(imobile[i], column)),
                        reverse=order == Qt.SortOrder.DescendingOrder)
        self.rows = filled + empty


class CgxmlPanel(QgsDockWidget):
    """The imobile of the last conversion and the problems found, beside the map. The plugin
    makes it at the first conversion of the session and gives it each one after."""

    # the help window, at the page of a catalog method
    help_requested = pyqtSignal(str)
    # the Conversie CGXML window, from the panel before its first conversion
    convert_requested = pyqtSignal()

    def __init__(self, iface, parent=None):
        super().__init__(_tr("CADex: Imobile CGXML"), parent)
        self.setObjectName("CadexCgxmlPanel")
        self.setWindowIcon(_ui_helpers.plugin_icon("cgxml.svg"))
        self.iface = iface
        self.inventory = None
        self.tokens = theme.tokens()
        # the index of the imobil the lower part of the list shows
        self._current = None
        # the lower part says that the search and filter leave no imobil in the list
        self._no_match = False
        # while the list is changed from code: no imobil is shown on the map for it
        self._quiet = False
        # (what the map was moved to, the map extent then): a second click on it moves the
        # map again only when it was moved away meanwhile
        self._zoomed = None
        # (imobil outline, construcție outline, point) on the map, in Stereo 70
        self._shown = None
        self._bands = []
        # [(bounding box, imobil index)] for the map's context menu, made at its first use
        self._boxes = None
        # problem indexes of each kind, for the groups of the Probleme tab
        self._groups = {}
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_PAUSE)
        self._search_timer.timeout.connect(self._apply_filter)
        self._build()
        self._restore_layout()
        for signal, slot in self._connections():
            signal.connect(slot)
        self.visibilityChanged.connect(self._draw_highlight)

    def _connections(self):
        canvas = self.iface.mapCanvas()
        return ((QgsProject.instance().cleared, self._on_project_cleared),
                (canvas.contextMenuAboutToShow, self._add_canvas_action),
                (canvas.destinationCrsChanged, self._draw_highlight))

    # --- widgets ---

    def _build(self):
        body = QWidget()
        outer = QVBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("cadexBrandBar")
        outer.addWidget(bar)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)

        empty = QWidget()
        column = QVBoxLayout(empty)
        column.setContentsMargins(16, 16, 16, 16)
        column.addStretch(1)
        self.empty_text = QLabel(_tr("Imobilele și problemele unei conversii apar aici după ce "
                                     "rulați Conversie CGXML."))
        self.empty_text.setWordWrap(True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.empty_text)
        self.convert_btn = QPushButton(_tr("Conversie CGXML..."))
        self.convert_btn.setIcon(_ui_helpers.plugin_icon("cgxml.svg"))
        self.convert_btn.clicked.connect(lambda _checked=False: self.convert_requested.emit())
        column.addWidget(self.convert_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch(2)
        self.pages.addWidget(empty)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        head = QHBoxLayout()
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.summary.setWordWrap(True)
        head.addWidget(self.summary, 1)
        help_btn = QToolButton()
        help_btn.setIcon(_ui_helpers.theme_icon("/mActionHelpContents.svg"))
        help_btn.setAutoRaise(True)
        help_btn.setToolTip(_tr("Cum se folosește acest panou"))
        help_btn.setAccessibleName(help_btn.toolTip())
        help_btn.clicked.connect(lambda: self.help_requested.emit("convert_cgxml"))
        head.addWidget(help_btn, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self._imobile_tab(), _tr("Imobile"))
        self.tabs.addTab(self._problems_tab(), _tr("Probleme"))
        layout.addWidget(self.tabs, 1)
        self.pages.addWidget(content)
        self.setWidget(body)
        body.setStyleSheet(theme.dialog_stylesheet(self.tokens))

    def _imobile_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(6)
        row = QHBoxLayout()
        self.search = QgsFilterLineEdit()
        self.search.setShowSearchIcon(True)
        self.search.setPlaceholderText(_tr("Caută ID, IE, T12, S3, proprietar..."))
        self.search.setToolTip(_tr(
            "Caută după ID, IE, tarla (T12), sector (S3), parcelă, proprietar sau numele "
            "fișierului. Mai multe cuvinte se caută împreună."))
        self.search.setAccessibleName(_tr("Caută imobile"))
        self.search.textChanged.connect(self._on_search_text)
        row.addWidget(self.search, 1)
        self.filter_combo = QComboBox()
        for key, text in FILTERS:
            self.filter_combo.addItem(_tr(text), key)
        self.filter_combo.setToolTip(_tr("Ce imobile arată lista"))
        self.filter_combo.setAccessibleName(self.filter_combo.toolTip())
        self.filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        row.addWidget(self.filter_combo)
        layout.addLayout(row)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.model = ImobileModel(self)
        self.model.set_colors(self.tokens)
        # the ID stays in view while the other columns scroll sideways
        self.table = widgets.FrozenColumnTable()
        self.table.setModel(self.model)
        self.table.setAccessibleName(_tr("Imobile"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        rows = self.table.verticalHeader()
        rows.hide()
        rows.setDefaultSectionSize(self.table.fontMetrics().height() + 6)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        for column, width in enumerate(WIDTHS):
            self.table.setColumnWidth(column, width)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(ID, Qt.SortOrder.AscendingOrder)
        self.table.selectionModel().currentRowChanged.connect(self._on_current_row)
        self.table.clicked.connect(self._on_row_clicked)
        self.table.activated.connect(self._on_row_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self._add_copy(self.table, self.copy_rows)
        self.splitter.addWidget(self.table)

        detail = QWidget()
        lower = QVBoxLayout(detail)
        lower.setContentsMargins(0, 4, 0, 0)
        lower.setSpacing(4)
        self.detail_title = QLabel()
        self.detail_title.setTextFormat(Qt.TextFormat.RichText)
        self.detail_title.setWordWrap(True)
        lower.addWidget(self.detail_title)
        self.detail_note = QLabel()
        self.detail_note.setWordWrap(True)
        lower.addWidget(self.detail_note)
        self.detail_tree = self._problem_tree([_tr("Element"), _tr("Problemă")], (70,))
        self.detail_tree.setRootIsDecorated(False)
        self.detail_tree.setAccessibleName(_tr("Problemele imobilului"))
        lower.addWidget(self.detail_tree, 1)
        # fills the space of the problem list while it is hidden, so the title and the note
        # stay at the top
        lower.addStretch()
        self.splitter.addWidget(detail)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        layout.addWidget(self.splitter, 1)
        return tab

    def _problems_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(6)
        self.problems_tree = self._problem_tree(
            [_tr("Imobil"), _tr("Element"), _tr("Problemă")], (170, 60))
        self.problems_tree.setAccessibleName(_tr("Probleme"))
        self.problems_tree.itemExpanded.connect(self._expand_group)
        layout.addWidget(self.problems_tree, 1)
        note = QLabel(_tr(
            "Sunt problemele găsite la citirea fișierelor și la verificarea geometriei. "
            "Golurile dintre imobile și punctele neracordate le găsește Verificare "
            "Topologică."))
        note.setWordWrap(True)
        layout.addWidget(note)
        return tab

    def _problem_tree(self, headers, widths):
        tree = QTreeWidget()
        tree.setHeaderLabels(headers)
        tree.setWordWrap(True)
        tree.setUniformRowHeights(False)
        tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = tree.header()
        for column, width in enumerate(widths):
            header.resizeSection(column, width)
        tree.setItemDelegateForColumn(len(headers) - 1, _WrappedText(tree))
        # the rows are measured again when the event loop next runs, once for all the width
        # changes made before it
        relayout = QTimer(tree)
        relayout.setSingleShot(True)
        relayout.timeout.connect(tree.doItemsLayout)
        header.sectionResized.connect(lambda *_args: relayout.start())
        tree.itemClicked.connect(lambda item, _column: self._on_problem_clicked(item))
        tree.itemActivated.connect(lambda item, _column: self._on_problem_clicked(item))
        tree.currentItemChanged.connect(self._on_current_problem)
        self._add_copy(tree, lambda: self.copy_problems(tree))
        return tree

    @staticmethod
    def _add_copy(view, slot):
        action = QAction(_tr("Copiază"), view)
        action.setShortcut(QKeySequence(QKeySequence.StandardKey.Copy))
        action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        action.triggered.connect(lambda _checked=False: slot())
        view.addAction(action)

    # --- the conversion shown ---

    def show_inventory(self, inventory):
        """Show the imobile and problems of a conversion, the search and filter emptied, and
        bring the panel into view."""
        self.inventory = inventory
        self._current = None
        self._zoomed = None
        self._boxes = None
        self._clear_highlight()
        self._quiet = True
        try:
            self.search.clear()
            self.filter_combo.setCurrentIndex(0)
        finally:
            self._quiet = False
        self._search_timer.stop()
        self._fill_summary()
        self._apply_filter()
        self._fill_problems()
        self._show_detail(None)
        self.tabs.setCurrentIndex(IMOBILE_TAB)
        self.pages.setCurrentIndex(LIST_PAGE)
        self.setUserVisible(True)
        self.raise_()

    def clear(self):
        """Forget the conversion shown and take its highlight off the map."""
        self._search_timer.stop()
        self.inventory = None
        self._current = None
        self._zoomed = None
        self._boxes = None
        self._groups = {}
        self._clear_highlight()
        self.model.show(None, [])
        self.problems_tree.clear()
        self.detail_tree.clear()
        self.pages.setCurrentIndex(EMPTY_PAGE)

    def _on_project_cleared(self):
        # the conversion was made for the project just closed
        try:
            self.clear()
            self.setUserVisible(False)
        except RuntimeError:
            pass  # the panel is being destroyed

    def _fill_summary(self):
        inventory = self.inventory
        parts = [fmt.count(len(inventory.imobile), _tr("imobil"), _tr("imobile"))]
        flagged = inventory.flagged()
        parts.append(_tr("{0} cu probleme").format(fmt.number(flagged, 0)) if flagged
                     else _tr("fără probleme la conversie"))
        if inventory.unread:
            parts.append(fmt.plural(inventory.unread, _tr("{0} necitit"),
                                    _tr("{0} necitite")).format(
                fmt.count(inventory.unread, _tr("fișier"), _tr("fișiere"))))
        finished = inventory.finished
        if finished.date() == date.today():
            when = _tr("Conversia de la ora {0}.").format(finished.strftime("%H:%M"))
        else:
            when = _tr("Conversia din {0}, ora {1}.").format(
                finished.strftime("%d.%m.%Y"), finished.strftime("%H:%M"))
        name = inventory.name or _tr("Conversie CGXML")
        self.summary.setText(f"<b>{escape(name)}</b><br>"
                             f"{escape(', '.join(parts))}. {escape(when)}")

    # --- the list of imobile ---

    def _on_search_text(self, _text):
        if not self._quiet:
            self._search_timer.start()

    def _on_filter_changed(self, _index):
        if not self._quiet:
            self._apply_filter()

    def _apply_filter(self):
        if self.inventory is None:
            return
        words = cgxml_inventory.search_words(self.search.text())
        test = _TESTS.get(self.filter_combo.currentData(), _TESTS["all"])
        rows = [i for i, imobil in enumerate(self.inventory.imobile)
                if test(imobil) and imobil.matches(words)]
        self.model.show(self.inventory, rows)
        if self._current is not None:
            self._select_row(self._current)
        total = len(self.inventory.imobile)
        title = (_tr("Imobile ({0})").format(fmt.number(total, 0)) if len(rows) == total
                 else _tr("Imobile ({0} din {1})").format(fmt.number(len(rows), 0),
                                                          fmt.number(total, 0)))
        self.tabs.setTabText(IMOBILE_TAB, title)
        if not rows:
            self._no_match = True
            self.detail_title.setText(escape(_tr(
                "Niciun imobil nu se potrivește căutării și filtrului ales.")))
            self.detail_note.hide()
            self.detail_tree.hide()
        elif self._no_match:
            self._show_detail(self._current)

    def _select_row(self, index):
        """Make the imobil with this index the list's current row, without showing it on the
        map again; no row when the list does not show it."""
        row = self.model.row_of(index)
        self._quiet = True
        try:
            if row < 0:
                self.table.clearSelection()
                return
            self.table.selectRow(row)
            self.table.scrollTo(self.model.index(row, 0))
        finally:
            self._quiet = False

    def _on_current_row(self, current, _previous):
        if self._quiet or not current.isValid():
            return
        # a list that gets keyboard focus makes its first row current without selecting it
        if not self.table.selectionModel().isRowSelected(current.row(), QModelIndex()):
            return
        self.show_imobil(self.model.rows[current.row()])

    def _on_row_clicked(self, index):
        if index.isValid():
            self.show_imobil(self.model.rows[index.row()])

    def show_imobil(self, index, zoom=True):
        """Show the imobil with this index in the lower part of the list and on the map, and
        move the map to it."""
        imobil = self.inventory.imobile[index]
        self._current = index
        self._show_detail(index)
        self._highlight(imobil.geometry)
        if zoom and imobil.geometry is not None:
            self._zoom(("imobil", index), imobil.geometry.boundingBox())

    def reveal(self, index):
        """Bring the imobil with this index into the list, clearing a search or filter that
        hides it, and show it without moving the map."""
        if self.model.row_of(index) < 0:
            self._quiet = True
            try:
                self.search.clear()
                self.filter_combo.setCurrentIndex(0)
            finally:
                self._quiet = False
            self._search_timer.stop()
            self._apply_filter()
        self.tabs.setCurrentIndex(IMOBILE_TAB)
        self.setUserVisible(True)
        self.raise_()
        self._select_row(index)
        self.show_imobil(index, zoom=False)

    def _show_detail(self, index):
        self._no_match = False
        tree = self.detail_tree
        tree.clear()
        if index is None:
            self.detail_title.setText(escape(_tr("Un clic pe un imobil îl arată pe hartă.")))
            self.detail_note.hide()
            tree.hide()
            return
        imobil = self.inventory.imobile[index]
        self.detail_title.setText(f"<b>{escape(imobil.title)}</b> · {escape(imobil.file)}")
        notes = []
        if imobil.geometry is None and imobil.has_points:
            notes.append(_tr("Geometria nu a putut fi construită din punctele fișierului și "
                             "nu apare pe hartă."))
        elif imobil.geometry is None:
            notes.append(_tr("Nu are coordonate în fișier și nu apare pe hartă."))
        if not imobil.problems:
            notes.append(_tr("Nicio problemă la conversie."))
        self.detail_note.setText(" ".join(notes))
        self.detail_note.setVisible(bool(notes))
        for problem_index in imobil.problems:
            problem = self.inventory.problems[problem_index]
            item = QTreeWidgetItem([problem.element, problem.text])
            self._mark_problem(item, problem_index, problem, text_column=1)
            tree.addTopLevelItem(item)
        tree.setVisible(bool(imobil.problems))

    def _table_menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        imobil_index = self.model.rows[index.row()]
        imobil = self.inventory.imobile[imobil_index]
        menu = QMenu(self)
        zoom = menu.addAction(_ui_helpers.theme_icon("/mActionZoomToSelected.svg"),
                              _tr("Arată pe hartă"))
        zoom.setEnabled(imobil.geometry is not None)
        zoom.triggered.connect(lambda _checked=False: self._zoom_again(imobil_index))
        menu.addSeparator()
        rows = menu.addAction(_tr("Copiază rândurile selectate"))
        rows.triggered.connect(lambda _checked=False: self.copy_rows())
        number = menu.addAction(_tr("Copiază {0}").format(imobil.title))
        number.triggered.connect(
            lambda _checked=False: _copy(imobil.id or imobil.ie or imobil.file))
        try:
            menu.exec(self.table.viewport().mapToGlobal(pos))
        finally:
            menu.deleteLater()

    def _zoom_again(self, index):
        self._zoomed = None
        self.show_imobil(index)

    def _header_menu(self, pos):
        header = self.table.horizontalHeader()
        shown = [c for c in range(len(HEADERS)) if not header.isSectionHidden(c)]
        menu = QMenu(self)
        for column in range(len(HEADERS)):
            action = menu.addAction(_tr(HEADERS[column]))
            action.setCheckable(True)
            action.setChecked(column in shown)
            # the last column shown stays
            action.setEnabled(shown != [column])
            action.toggled.connect(
                lambda on, c=column: header.setSectionHidden(c, not on))
        try:
            menu.exec(header.mapToGlobal(pos))
        finally:
            menu.deleteLater()

    def copy_rows(self):
        """The selected rows, the current one without a selection, as tab-separated text
        with a header row, the columns hidden left out."""
        if self.inventory is None:
            return
        header = self.table.horizontalHeader()
        columns = sorted((c for c in range(len(HEADERS)) if not header.isSectionHidden(c)),
                         key=header.visualIndex)
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows and self.table.currentIndex().isValid():
            rows = [self.table.currentIndex().row()]
        if not rows:
            return
        lines = ["\t".join(_tr(HEADERS[c]) for c in columns)]
        for row in rows:
            imobil = self.model.imobil(row)
            lines.append("\t".join(_cell(self.model.text(imobil, c, copied=True))
                                   for c in columns))
        _copy("\n".join(lines) + "\n")

    # --- problems ---

    def _fill_problems(self):
        tree = self.problems_tree
        tree.clear()
        self._groups = {}
        problems = self.inventory.problems
        by_kind = defaultdict(list)
        for index, problem in enumerate(problems):
            by_kind[problem.kind].append(index)
        kinds = list(cgxml_inventory.KINDS) + sorted(k for k in by_kind
                                                     if k not in cgxml_inventory.KINDS)
        for kind in kinds:
            found = by_kind.get(kind)
            if not found:
                continue
            found.sort(key=lambda i: (cgxml_inventory.sort_key(self._subject(problems[i])),
                                      i))
            self._groups[kind] = found
            title = _tr(GROUPS.get(kind, GROUPS[OTHER]))
            item = QTreeWidgetItem([f"{title} ({fmt.number(len(found), 0)})"])
            severe = any(problems[i].severity == ERROR for i in found)
            item.setIcon(0, severity_icon(ERROR if severe else cgxml_inventory.WARNING))
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            item.setData(0, KIND_ROLE, kind)
            item.setChildIndicatorPolicy(
                QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            tree.addTopLevelItem(item)
            item.setFirstColumnSpanned(True)
        if not problems:
            item = QTreeWidgetItem([_tr("Nicio problemă la conversie.")])
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            tree.addTopLevelItem(item)
            item.setFirstColumnSpanned(True)
        elif tree.topLevelItemCount() == 1:
            tree.topLevelItem(0).setExpanded(True)
        self.tabs.setTabText(PROBLEMS_TAB, _tr("Probleme ({0})").format(
            fmt.number(len(problems), 0)) if problems else _tr("Probleme"))

    def _subject(self, problem) -> str:
        """What a problem is about in the first column: its imobil, or its file."""
        if problem.imobil is None:
            return problem.file
        return self.inventory.imobile[problem.imobil].title

    def _expand_group(self, item):
        if item.parent() is None and not item.childCount():
            self._add_problem_rows(item, 0)

    def _add_problem_rows(self, group, start):
        """Add to a group of the Probleme tab its problems from start on, at most TREE_LIMIT,
        and an "Arată încă" row for the rest; returns the first row added."""
        found = self._groups.get(group.data(0, KIND_ROLE), [])
        end = start + TREE_LIMIT
        children = []
        for index in found[start:end]:
            problem = self.inventory.problems[index]
            child = QTreeWidgetItem([self._subject(problem), problem.element, problem.text])
            self._mark_problem(child, index, problem, text_column=2)
            children.append(child)
        rest = len(found) - end
        if rest > 0:
            if rest > TREE_LIMIT:
                text = _tr("Arată încă {0}, din cele {1} rămase").format(
                    fmt.count(TREE_LIMIT, _tr("problemă"), _tr("probleme")),
                    fmt.number(rest, 0))
            else:
                text = _tr("Arată încă {0}").format(
                    fmt.count(rest, _tr("problemă"), _tr("probleme")))
            more = QTreeWidgetItem([text])
            more.setData(0, MORE_ROLE, end)
            more.setToolTip(0, _tr("Un clic sau Enter adaugă problemele în listă."))
            children.append(more)
        group.addChildren(children)
        if rest > 0:
            children[-1].setFirstColumnSpanned(True)
        return children[0] if children else None

    def _more_problems(self, item):
        """Replace an "Arată încă" row with the next problems of its group. The map does not
        change: the row Qt makes current meanwhile is not shown on it."""
        tree, group, start = item.treeWidget(), item.parent(), item.data(0, MORE_ROLE)
        blocked = tree.blockSignals(True)
        try:
            group.removeChild(item)
            first = self._add_problem_rows(group, start)
            if first is not None:
                tree.setCurrentItem(first)
                tree.scrollToItem(first)
        finally:
            tree.blockSignals(blocked)

    def _on_problem_clicked(self, item):
        if item is None:
            return
        if item.data(0, MORE_ROLE) is not None:
            self._more_problems(item)
        else:
            self._on_problem_item(item)

    @staticmethod
    def _mark_problem(item, index, problem, text_column):
        item.setIcon(0, severity_icon(problem.severity))
        item.setData(0, PROBLEM_ROLE, index)
        tip = f"{problem.file}\n{problem.text}"
        for column in range(text_column + 1):
            item.setToolTip(column, tip)

    def _on_current_problem(self, current, _previous):
        if current is not None:
            self._on_problem_item(current)

    def _on_problem_item(self, item):
        index = item.data(0, PROBLEM_ROLE)
        if index is not None and self.inventory is not None:
            self.show_problem(index)

    def show_problem(self, index):
        """Show a problem on the map: its imobil, with the construcție or the point it names,
        and move the map to the most precise of them; the point flashes, so it can be found on
        a map with many layers. From the Probleme tab the list of imobile follows."""
        problem = self.inventory.problems[index]
        if problem.imobil is None:
            self._clear_highlight()
            return
        imobil = self.inventory.imobile[problem.imobil]
        point = QgsPointXY(*problem.point) if problem.point is not None else None
        self._highlight(imobil.geometry, problem.geometry, point)
        if self.tabs.currentIndex() == PROBLEMS_TAB and problem.imobil != self._current:
            self._current = problem.imobil
            self._show_detail(problem.imobil)
            self._select_row(problem.imobil)
        if point is not None:
            # a box of no size is an empty rectangle to QGIS
            box = QgsRectangle(point.x() - 0.5, point.y() - 0.5,
                               point.x() + 0.5, point.y() + 0.5)
        elif problem.geometry is not None:
            box = problem.geometry.boundingBox()
        elif imobil.geometry is not None:
            box = imobil.geometry.boundingBox()
        else:
            return
        self._zoom(("problem", index), box)
        if point is not None:
            color = QColor(HIGHLIGHT)
            self.iface.mapCanvas().flashGeometries(
                [QgsGeometry.fromPointXY(point)], stereo70.crs(), color,
                QColor(color.red(), color.green(), color.blue(), 0))

    def copy_problems(self, tree):
        """The selected rows of a list of problems as tab-separated text, with the file."""
        lines = []
        for item in tree.selectedItems():
            index = item.data(0, PROBLEM_ROLE)
            if index is None:
                continue
            problem = self.inventory.problems[index]
            lines.append("\t".join(_cell(text) for text in (
                self._subject(problem), problem.element, problem.text, problem.file)))
        if lines:
            _copy("\n".join(lines) + "\n")

    # --- the map ---

    def _to_canvas(self):
        return QgsCoordinateTransform(stereo70.crs(),
                                      self.iface.mapCanvas().mapSettings().destinationCrs(),
                                      QgsProject.instance())

    def _zoom(self, key, box):
        """Move the map to box, in Stereo 70, with room around it. The same target clicked
        again leaves a map that has not moved since as it is."""
        canvas = self.iface.mapCanvas()
        if self._zoomed is not None and self._zoomed[0] == key \
                and self._zoomed[1] == canvas.extent():
            return
        try:
            box = self._to_canvas().transformBoundingBox(box)
        except QgsCsException:
            return
        # about a metre on a map in degrees
        metre = 1 / 111000.0 if canvas.mapSettings().destinationCrs().isGeographic() else 1.0
        least = MIN_VIEW_M * metre
        box.scale(VIEW_SCALE)
        if box.width() < least and box.height() < least:
            center = box.center()
            box = QgsRectangle(center.x() - least / 2, center.y() - least / 2,
                               center.x() + least / 2, center.y() + least / 2)
        canvas.setExtent(box)
        canvas.refresh()
        self._zoomed = (key, QgsRectangle(canvas.extent()))

    def _make_bands(self):
        if not self._bands:
            canvas = self.iface.mapCanvas()
            color = QColor(HIGHLIGHT)
            outline = QgsRubberBand(canvas, Qgis.GeometryType.Polygon)
            outline.setStrokeColor(color)
            outline.setWidth(3)
            outline.setFillColor(QColor(color.red(), color.green(), color.blue(), 45))
            part = QgsRubberBand(canvas, Qgis.GeometryType.Polygon)
            part.setStrokeColor(color)
            part.setWidth(2)
            part.setLineStyle(Qt.PenStyle.DashLine)
            part.setFillColor(QColor(color.red(), color.green(), color.blue(), 90))
            # a ring around the point and a dot on it, each with a white edge for dark maps
            ring = QgsRubberBand(canvas, Qgis.GeometryType.Point)
            ring.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
            ring.setIconSize(24)
            ring.setWidth(3)
            ring.setStrokeColor(color)
            ring.setSecondaryStrokeColor(QColor("white"))
            ring.setFillColor(QColor(color.red(), color.green(), color.blue(), 0))
            dot = QgsRubberBand(canvas, Qgis.GeometryType.Point)
            dot.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
            dot.setIconSize(7)
            dot.setWidth(1)
            dot.setStrokeColor(QColor("white"))
            dot.setFillColor(color)
            self._bands = [outline, part, ring, dot]
        return self._bands

    def _highlight(self, outline, part=None, point=None):
        self._shown = (outline, part, point)
        self._draw_highlight()

    def _clear_highlight(self):
        self._shown = None
        self._draw_highlight()

    def _draw_highlight(self, *_args):
        """Draw what _shown holds, in the map's CRS, while the panel is in view; called again
        when either changes."""
        if not self._bands and self._shown is None:
            return
        try:
            outline_band, part_band, *spot_bands = self._make_bands()
            shown = self._shown if self.isVisible() else None
            outline, part, point = shown or (None, None, None)
            crs = stereo70.crs()
            outline_band.reset(Qgis.GeometryType.Polygon)
            part_band.reset(Qgis.GeometryType.Polygon)
            for band in spot_bands:
                band.reset(Qgis.GeometryType.Point)
                if point is not None:
                    band.setToGeometry(QgsGeometry.fromPointXY(point), crs)
            if outline is not None:
                outline_band.setToGeometry(outline, crs)
            if part is not None:
                part_band.setToGeometry(part, crs)
        except RuntimeError:
            pass  # the map is being destroyed

    def _imobil_at(self, point):
        """The index of the smallest imobil whose outline contains point, in Stereo 70; None
        when none does."""
        if self._boxes is None:
            self._boxes = [(imobil.geometry.boundingBox(), index)
                           for index, imobil in enumerate(self.inventory.imobile)
                           if imobil.geometry is not None]
        spot = QgsGeometry.fromPointXY(point)
        found = [index for box, index in self._boxes if box.contains(point)
                 and self.inventory.imobile[index].geometry.contains(spot)]
        if not found:
            return None
        return min(found, key=lambda i: self.inventory.imobile[i].geometry.area())

    def _add_canvas_action(self, menu, event):
        """"Arată ID 10188 în panoul Imobile CGXML" on the map's context menu over an imobil
        of the conversion shown."""
        if self.inventory is None:
            return
        try:
            point = QgsCoordinateTransform(
                self.iface.mapCanvas().mapSettings().destinationCrs(), stereo70.crs(),
                QgsProject.instance()).transform(event.mapPoint())
            index = self._imobil_at(point)
        except (QgsCsException, RuntimeError):
            return
        if index is None:
            return
        title = self.inventory.imobile[index].title
        action = QAction(_tr("Arată {0} în panoul Imobile CGXML").format(title), menu)
        action.triggered.connect(lambda _checked=False: self.reveal(index))
        menu.addSeparator()
        menu.addAction(action)

    # --- palette, layout, unloading ---

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._follow_palette()

    def _follow_palette(self):
        tokens = theme.tokens()
        if tokens == self.tokens:
            return
        self.tokens = tokens
        self.widget().setStyleSheet(theme.dialog_stylesheet(tokens))
        self.model.set_colors(tokens)
        # the plugin icons have a variant for a dark palette
        self.setWindowIcon(_ui_helpers.plugin_icon("cgxml.svg"))
        self.convert_btn.setIcon(_ui_helpers.plugin_icon("cgxml.svg"))

    def _restore_layout(self):
        settings = QSettings()
        columns = settings.value(f"{SETTINGS}/columns")
        header = self.table.horizontalHeader()
        if columns and header.restoreState(columns):
            # the order the header shows, which restoreState sets without sorting
            column = header.sortIndicatorSection()
            if 0 <= column < len(HEADERS):
                self.table.sortByColumn(column, header.sortIndicatorOrder())
        split = settings.value(f"{SETTINGS}/split")
        if split:
            self.splitter.restoreState(split)

    def _save_layout(self):
        settings = QSettings()
        settings.setValue(f"{SETTINGS}/columns", self.table.horizontalHeader().saveState())
        settings.setValue(f"{SETTINGS}/split", self.splitter.saveState())

    def dispose(self):
        """On plugin unload: keep the column layout, take the highlight off the map and
        disconnect from the signals of the project and the map. The plugin removes the panel
        from the window."""
        self._search_timer.stop()
        try:
            self._save_layout()
        except RuntimeError:
            pass  # already destroyed
        for signal, slot in self._connections():
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        for band in self._bands:
            try:
                scene = band.scene()
                if scene is not None:
                    scene.removeItem(band)
            except RuntimeError:
                pass  # the map is already destroyed
        self._bands = []
        self._shown = None
        self.inventory = None
