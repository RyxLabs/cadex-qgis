# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 RYXLAB SOFT TECH SRL (RyxLabs)
# SPDX-License-Identifier: GPL-2.0-or-later
"""Conversie CGXML window."""

import html
import json
import os
import re

from qgis.PyQt.QtCore import Qt, pyqtSignal  # type: ignore
from qgis.PyQt.QtGui import QFont  # type: ignore
from qgis.PyQt.QtWidgets import (  # type: ignore
    QAbstractItemView, QCheckBox, QComboBox, QDialogButtonBox, QGroupBox, QHeaderView,
    QLineEdit, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from qgis.core import QgsLayerTree, QgsMapLayerStyle, QgsProject, QgsVectorLayer  # type: ignore

from . import _ui_helpers
from .base_dialog import BaseDialog
from .widgets import (
    CgxmlSource, ExistingFiles, PathRow, StatusLabel, add_field_row, hint_label, make_form,
)
from .. import features
from ..i18n import tr as _tr
from ..services import (
    cgxml_columns, cgxml_export, cgxml_geometry, cgxml_uses, dialog_memory, fmt, layer_style,
    roles, settings_service, siruta, tasks, xlsx_report,
)

# sample values for the DXF label preview
_SAMPLES = {
    "id": "10188", "ie": "50124", "ie_imobil": "50124", "sector": "3",
    "judet": "Brașov", "uat": "Cristian", "localitate": "Cristian",
    "adresa": "UAT Cristian, Strada Mare, Nr. 10", "desc_adresa": "lângă școală",
    "nr_postal": "10", "tip_teren": "Intravilan", "nr_tarla": "12",
    "nr_parcele": "345/1", "categ_fol": "CC, A", "nr_titlu": "1234",
    "imprej": "Da", "sup_mas": "2628", "sup_acte": "2600",
    "propr": "POPESCU ION", "alte_pers": "BANCA EXEMPLU SA (ipotecă)",
    "nr_cad_vechi": "1543", "nr_cf_vechi": "4663",
    "note": "...", "nr_constr": "C1",
    "destinatie": "CL", "destinatie_text": "Construcții de locuințe",
    "etaje": "2", "sup_tot": "240", "are_acte": "Da",
}
_FILE_NAME = re.compile(r'^[^<>:"/\\|?*\x00-\x1f]+$')
KEY_ROLE = Qt.ItemDataRole.UserRole


def _group_path(group) -> tuple:
    """The names of a layer tree group and of the groups it is in, from the top; () for the
    project's root."""
    path = []
    while group.parent() is not None:
        path.insert(0, group.name())
        group = group.parent()
    return tuple(path)


def _group_at(root, path):
    """The group at path in the layer tree, root for (); None when it is not there."""
    group = root
    for name in path:
        group = next((child for child in group.children()
                      if QgsLayerTree.isGroup(child) and child.name() == name), None)
        if group is None:
            return None
    return group


def _inner_tabs():
    tabs = QTabWidget()
    tabs.setDocumentMode(True)
    return tabs


class ColumnTree(QWidget):
    """Column layout of one output layer: which columns, in what order, under what field
    names."""

    def __init__(self, which, parent=None):
        super().__init__(parent)
        self.which = which
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([_tr("Coloană"), _tr("Nume câmp"), _tr("Tip")])
        self.tree.headerItem().setToolTip(0, _tr("Denumirea coloanei, folosită și în Excel"))
        self.tree.headerItem().setToolTip(
            1, _tr("Numele câmpului în GeoPackage și Shapefile; dublu clic pentru a-l schimba"))
        self.tree.setRootIsDecorated(False)
        self.tree.setMinimumHeight(220)
        # only the name column is editable
        self.tree.setEditTriggers(QTreeWidget.EditTrigger.NoEditTriggers)
        self.tree.itemDoubleClicked.connect(lambda item, _col: self.tree.editItem(item, 1))
        # items lack ItemIsDropEnabled, so a dragged row cannot become a child of another
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.tree.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.tree.setDropIndicatorShown(True)
        self.tree.currentItemChanged.connect(lambda *_: self._update_buttons())
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.resizeSection(1, 130)
        layout.addWidget(self.tree)

        self.up_btn = _ui_helpers.small_button(
            "", _tr("Mută coloana selectată mai sus"),
            _ui_helpers.theme_icon("/mActionArrowUp.svg"))
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn = _ui_helpers.small_button(
            "", _tr("Mută coloana selectată mai jos"),
            _ui_helpers.theme_icon("/mActionArrowDown.svg"))
        self.down_btn.clicked.connect(lambda: self._move(1))
        reset = _ui_helpers.small_button(
            _tr("Implicite"), _tr("Revine la coloanele, ordinea și numele inițiale"))
        reset.clicked.connect(lambda: self.set_layout(cgxml_columns.default_layout(which)))
        row, _all, _none = _ui_helpers.make_select_row(
            lambda: _ui_helpers.set_all_check_states(self.tree, True),
            lambda: _ui_helpers.set_all_check_states(self.tree, False),
            extra_buttons=(self.up_btn, self.down_btn, reset))
        layout.addLayout(row)
        self._update_buttons()

    def set_layout(self, layout):
        kinds = {"int": _tr("număr întreg"), "real": _tr("număr"), "text": _tr("text")}
        self.tree.clear()
        for column in layout:
            label = cgxml_columns.label_of(self.which, column["key"])
            item = QTreeWidgetItem([label, column["name"],
                                    kinds[cgxml_columns.kind_of(self.which, column["key"])]])
            item.setData(0, KEY_ROLE, column["key"])
            hint = cgxml_columns.hint_of(self.which, column["key"])
            item.setToolTip(0, f"{label}: {hint}" if hint else label)
            item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable
                           | Qt.ItemFlag.ItemIsEditable) & ~Qt.ItemFlag.ItemIsDropEnabled)
            item.setCheckState(0, Qt.CheckState.Checked if column["on"]
                               else Qt.CheckState.Unchecked)
            self.tree.addTopLevelItem(item)
        self._update_buttons()

    def current_layout(self):
        result = []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            result.append({"key": item.data(0, KEY_ROLE), "name": item.text(1).strip(),
                           "on": _ui_helpers.is_checked(item, 0)})
        return result

    def _update_buttons(self):
        item = self.tree.currentItem()
        index = self.tree.indexOfTopLevelItem(item) if item is not None else -1
        self.up_btn.setEnabled(index > 0)
        self.down_btn.setEnabled(0 <= index < self.tree.topLevelItemCount() - 1)

    def _move(self, step):
        item = self.tree.currentItem()
        if item is None:
            return
        index = self.tree.indexOfTopLevelItem(item)
        target = index + step
        if not 0 <= target < self.tree.topLevelItemCount():
            return
        self.tree.takeTopLevelItem(index)
        self.tree.insertTopLevelItem(target, item)
        self.tree.setCurrentItem(item)


class LabelTree(QWidget):
    """DXF label of one layer: columns, prefix and suffix, with a preview."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([_tr("Coloană"), _tr("Prefix"), _tr("Sufix"),
                                   _tr("Exemplu")])
        self.tree.setRootIsDecorated(False)
        self.tree.setMinimumHeight(150)
        # only prefix and suffix are editable
        self.tree.setEditTriggers(QTreeWidget.EditTrigger.NoEditTriggers)
        self.tree.itemDoubleClicked.connect(
            lambda item, col: self.tree.editItem(item, col if col in (1, 2) else 1))
        header = self.tree.header()
        for i, width in ((0, 200), (1, 70), (2, 70)):
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(i, width)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.tree.itemChanged.connect(self._refresh_example)
        layout.addWidget(self.tree)
        row, _all, _none = _ui_helpers.make_select_row(
            lambda: _ui_helpers.set_all_check_states(self.tree, True),
            lambda: _ui_helpers.set_all_check_states(self.tree, False))
        layout.addLayout(row)

    def set_columns(self, columns, config):
        """columns: [(key, column label)]; config: [{"key", "prefix", "suffix", "on"}]."""
        stored = {c["key"]: c for c in config}
        italic = QFont()
        italic.setItalic(True)
        self.tree.blockSignals(True)
        self.tree.clear()
        for key, name in columns:
            entry = stored.get(key)
            prefix, suffix = cgxml_export.LABEL_DEFAULTS.get(key, ("", ""))
            if entry is not None:
                prefix = entry.get("prefix", prefix)
                suffix = entry.get("suffix", suffix)
            item = QTreeWidgetItem([name, prefix, suffix, ""])
            item.setData(0, KEY_ROLE, key)
            item.setToolTip(0, name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable
                          | Qt.ItemFlag.ItemIsEditable)
            item.setCheckState(0, Qt.CheckState.Checked if entry and entry.get("on")
                               else Qt.CheckState.Unchecked)
            item.setFont(3, italic)
            self.tree.addTopLevelItem(item)
            self._set_example(item)
        self.tree.blockSignals(False)

    def _set_example(self, item):
        key = item.data(0, KEY_ROLE)
        item.setText(3, f"{item.text(1)}{_SAMPLES.get(key, '...')}{item.text(2)}")

    def _refresh_example(self, item, _column):
        self.tree.blockSignals(True)
        self._set_example(item)
        self.tree.blockSignals(False)

    def config(self):
        result = []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            result.append({"key": item.data(0, KEY_ROLE), "prefix": item.text(1),
                           "suffix": item.text(2),
                           "on": _ui_helpers.is_checked(item, 0)})
        return result


class CgxmlDialog(BaseDialog):
    FEATURE = "convert_cgxml"

    # the cgxml_inventory.Inventory of a complete run, for the panel beside the map; a run
    # whose project was replaced meanwhile gives none
    converted = pyqtSignal(object)
    # the panel beside the map is asked for, as it is or empty before the first conversion
    panel_requested = pyqtSignal()

    def __init__(self, iface=None, parent=None):
        super().__init__(iface, parent)
        self.setMinimumWidth(640)
        self._auto_base = ""
        # the layers removed from the project for the run in progress (_described)
        self._removed = []
        self._setup_ui()

    # --- ui ---

    def _setup_ui(self):
        self.tabs = QTabWidget()
        self.tabs.addTab(self._general_tab(), self.tr("General"))
        self.columns_tab_index = self.tabs.addTab(self._columns_tab(), self.tr("Coloane"))
        self.labels_tab_index = self.tabs.addTab(self._labels_tab(), self.tr("Etichete DXF"))
        self.tabs.setTabToolTip(self.labels_tab_index,
                                self.tr("Textul etichetelor, pentru formatul DXF."))
        self.body.addWidget(self.tabs)

        self.set_tip(self.tr("Fișierele CGXML se verifică după regulile ANCPI, gratuit, pe"),
                     features.WEBSITE_VALIDATOR, "cadex.ro/validator")
        self.run_btn = self.add_run_buttons(self.tr("Convertește"), self._run)
        self.panel_btn = self.add_button(self.tr("Arată panoul Imobile CGXML"),
                                         QDialogButtonBox.ButtonRole.ActionRole,
                                         self.panel_requested.emit)
        self.panel_btn.setToolTip(self.tr(
            "Panoul de lângă hartă, cu imobilele și problemele ultimei conversii"))

        self.remember("recursive", self.source.recursive)
        self.remember("format", self.format_combo)
        self.remember("split", self.split_combo)
        self.remember("add_to_project", self.add_to_project)
        self.remember("input", self.source.edit, per_project=True)
        self.remember("output", self.output_row.edit, per_project=True)
        self.restore_remembered()
        self._on_format_changed()
        self.source.refresh()

    def _general_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        source = QGroupBox(self.tr("Fișiere CGXML"))
        source_layout = QVBoxLayout(source)
        self.source = CgxmlSource()
        self.source.changed.connect(self._on_source_changed)
        source_layout.addWidget(self.source)
        layout.addWidget(source)

        output = QGroupBox(self.tr("Rezultat"))
        form = make_form(output)
        self.format_combo = QComboBox()
        self.format_combo.addItem(self.tr("GeoPackage (.gpkg), un fișier cu ambele layere"), "gpkg")
        self.format_combo.addItem(self.tr("Shapefile (.shp), un fișier pe layer"), "shp")
        self.format_combo.addItem(self.tr("DXF (.dxf), contururi și etichete"), "dxf")
        self.format_combo.addItem(self.tr("Excel (.xlsx), tabele fără geometrie"), "xlsx")
        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        form.addRow(self.tr("Format:"), self.format_combo)
        self.output_row = PathRow("folder", self.tr("Alegeți folderul de ieșire"))
        self.output_row.edit.textChanged.connect(lambda _text: self._show_targets())
        form.addRow(self.tr("Folder de ieșire:"), self.output_row)
        self.base_edit = QLineEdit()
        self.base_edit.setToolTip(self.tr(
            "Numele fișierului rezultat, fără extensie. Urmează numele folderului "
            "sursă până când scrieți altul."))
        self.base_edit.textChanged.connect(lambda _text: self._show_targets())
        form.addRow(self.tr("Nume fișier:"), self.base_edit)
        self.targets_label = StatusLabel()
        add_field_row(form, self.targets_label)
        self._existing = ExistingFiles(self)
        self._existing.found.connect(self._show_existing)
        self.name_imobile = QLineEdit(settings_service.get("cgxml/layer_imobile"))
        self.name_imobile.textChanged.connect(lambda _text: self._show_targets())
        form.addRow(self.tr("Nume layer imobile:"), self.name_imobile)
        self.name_constructii = QLineEdit(settings_service.get("cgxml/layer_constructii"))
        self.name_constructii.textChanged.connect(lambda _text: self._show_targets())
        form.addRow(self.tr("Nume layer construcții:"), self.name_constructii)
        self.split_combo = QComboBox()
        self.split_combo.addItem(self.tr("Într-un singur layer"), "one")
        self.split_combo.addItem(self.tr("Câte un layer pentru fiecare destinație"), "uses")
        self.split_combo.currentIndexChanged.connect(self._on_format_changed)
        form.addRow(self.tr("Construcții:"), self.split_combo)
        self.split_legend = hint_label(self._legend())
        self.split_legend.setTextFormat(Qt.TextFormat.RichText)
        add_field_row(form, self.split_legend)
        self.add_to_project = QCheckBox(
            self.tr("Adaugă layerele în proiect, cu simbologie și etichete"))
        self.add_to_project.setChecked(True)
        add_field_row(form, self.add_to_project)
        layout.addWidget(output)
        layout.addStretch()
        return tab

    def _columns_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(hint_label(self.tr(
            "Bifați coloanele de scris și trageți-le în ordinea dorită. Numele câmpului este "
            "cel din GeoPackage și Shapefile; dublu clic pe el pentru a-l înlocui cu numele "
            "folosit în firma dumneavoastră. Poate conține litere fără diacritice, cifre și "
            "'_', iar în Shapefile se scurtează la 10 caractere. În Excel, capul de tabel "
            "are denumirea coloanei. Alegerea se păstrează pentru conversiile următoare.")))
        inner = _inner_tabs()
        self.columns = {}
        for which, title in (("imobile", self.tr("Imobile")),
                             ("constructii", self.tr("Construcții"))):
            tree = ColumnTree(which)
            tree.set_layout(cgxml_columns.layout_from_json(
                which, settings_service.get(f"cgxml/columns_{which}")))
            self.columns[which] = tree
            inner.addTab(tree, title)
        layout.addWidget(inner)
        return tab

    def _labels_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(hint_label(self.tr(
            "Textul scris în DXF în interiorul fiecărui poligon. Fiecare coloană "
            "bifată devine un rând al etichetei (dublu clic pe prefix sau sufix "
            "pentru a-l modifica). Eticheta unui imobil se pune în partea lui "
            "neacoperită de construcții, iar textul construcțiilor are cel mult 1,5 m "
            "înălțime, al imobilelor cel mult 2,5 m.")))
        try:
            stored = json.loads(dialog_memory.load("CgxmlDialog", "labels", "") or "{}")
        except (TypeError, ValueError):
            stored = {}
        self.labels = {}
        inner = _inner_tabs()
        for which, title in (("imobile", self.tr("Imobile")),
                             ("constructii", self.tr("Construcții"))):
            tree = LabelTree()
            config = stored.get(which) or [
                {"key": k, "on": True} for k in cgxml_export.DEFAULT_LABELS[which]]
            tree.set_columns(self._label_columns(which), config)
            self.labels[which] = tree
            inner.addTab(tree, title)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        layout.addWidget(inner)
        return tab

    def _label_columns(self, which):
        return [(key, cgxml_columns.label_of(which, key)) for key, _name in
                cgxml_columns.output_names(self.columns[which].current_layout(), False)]

    def _on_tab_changed(self, index):
        # the label columns follow the column layout
        if index != self.labels_tab_index:
            return
        for which, tree in self.labels.items():
            tree.set_columns(self._label_columns(which), tree.config())

    # --- inputs ---

    def _on_source_changed(self):
        paths = self.source.paths()
        self._update_base_name(paths)
        # whether the source exists comes from the count on a worker thread; checking here
        # would block the window on an unreachable network drive
        missing = self.source.missing()
        if paths and missing is not None and paths[0] not in missing \
                and not self.output_row.path():
            # beside the source folder, not inside it, so the result is not copied along with
            # the delivery
            self.output_row.set_path(os.path.dirname(os.path.normpath(paths[0])))

    def _update_base_name(self, paths):
        current = self.base_edit.text().strip()
        if current and current != self._auto_base:
            return
        stem = cgxml_export.source_stem(paths)
        self._auto_base = cgxml_export.BASE_PREFIX + stem if stem else "cgxml"
        self.base_edit.setText(self._auto_base)

    def _legend(self) -> str:
        """The names and colors of the layers of the destinații, as rich text."""
        def row(color, text):
            return f'<span style="color:{color}">&#9632;</span> {html.escape(text)}'
        rows = [row(color, cgxml_uses.use_of(code).title)
                for code, color in cgxml_uses.COLORS.items()]
        rows.append(row(cgxml_uses.OTHER_COLOR, self.tr(
            "celelalte destinații și construcțiile fără destinație")))
        return "<br>".join([html.escape(self.tr(
            "Fiecare layer are numele și culoarea destinației:"))] + rows)

    def _split(self, fmt_key) -> bool:
        """Whether the run writes a layer for each destinație: Excel keeps one sheet."""
        return self.split_combo.currentData() == "uses" and fmt_key != "xlsx"

    def _on_format_changed(self, *_args):
        fmt_key = self.format_combo.currentData()
        split = self._split(fmt_key)
        self.add_to_project.setEnabled(fmt_key in ("gpkg", "shp"))
        self.tabs.setTabEnabled(self.labels_tab_index, fmt_key == "dxf")
        self.split_combo.setEnabled(fmt_key != "xlsx")
        self.split_combo.setToolTip(self.tr(
            "Excel păstrează construcțiile într-o singură foaie, cu destinația în coloana ei.")
            if fmt_key == "xlsx" else self.tr(
            "Câte un layer pentru fiecare destinație desparte construcțiile după codul "
            "destinației, de exemplu locuințele de anexe, fiecare destinație în culoarea ei."))
        self.split_legend.setVisible(split)
        # a DXF of the destinații names its layers after them
        self.name_constructii.setEnabled(not (split and fmt_key == "dxf"))
        self.name_constructii.setToolTip(self.tr(
            "Numele grupului din proiect în care stau layerele construcțiilor.") if split
            else "")
        self._show_targets()

    def _show_targets(self):
        """List the files the run will write; _show_existing() then warns about those that
        exist, checked on a worker thread because the folder can be on a network drive."""
        output_dir = self.output_row.path()
        base = self.base_edit.text().strip()
        if not output_dir or not base or not _FILE_NAME.match(base):
            self._existing.check([])
            self.targets_label.set_status("")
            return
        fmt_key = self.format_combo.currentData()
        targets = self._targets(fmt_key, output_dir, base)
        names = ", ".join(os.path.basename(t) for t in targets)
        if fmt_key == "shp" and self._split(fmt_key):
            example = cgxml_uses.shapefile_name(base, cgxml_uses.use_of("CL"))
            text = self.tr("Se vor crea {0} și câte un fișier pentru fiecare destinație a "
                           "construcțiilor, de exemplu {1}.").format(names, example)
        else:
            text = fmt.plural(len(targets), self.tr("Se va crea {0}."),
                              self.tr("Se vor crea {0}.")).format(names)
        self.targets_label.set_status(text)
        self._existing.check(self._replaced(fmt_key, output_dir, base, every=True))

    def _show_existing(self, existing):
        if existing:
            self.targets_label.set_status(fmt.plural(
                len(existing), self.tr("{0} există deja și va fi înlocuit."),
                self.tr("{0} există deja și vor fi înlocuite.")).format(
                    ", ".join(os.path.basename(t) for t in existing)), "warning")

    # --- run ---

    def _layer_names(self):
        return {"imobile": self.name_imobile.text().strip() or self.tr("Imobile"),
                "constructii": self.name_constructii.text().strip() or self.tr("Construcții")}

    def _targets(self, fmt_key, output_dir, base):
        """The files the run writes that are known before it reads the source: for Shapefile
        with a layer for each destinație, only the imobile."""
        if fmt_key == "shp":
            names = self._layer_names()
            kinds = ("imobile",) if self._split(fmt_key) else ("imobile", "constructii")
            return [cgxml_export.shapefile_path(output_dir, base, names[w]) for w in kinds]
        return [os.path.join(output_dir, base + cgxml_export.EXTENSIONS[fmt_key])]

    def _replaced(self, fmt_key, output_dir, base, every=False):
        """The files the run replaces or removes: _targets() and, for Shapefile, the construcții
        Shapefiles of an earlier run with this name, one layer or one for each destinație. With
        every, those it can have written, whether they are there or not, and without listing
        the folder: those of a destinație of no known name are left out."""
        paths = self._targets(fmt_key, output_dir, base)
        if fmt_key != "shp":
            return paths
        single = cgxml_export.shapefile_path(output_dir, base, self._layer_names()["constructii"])
        if every:
            earlier = [single] + [os.path.join(output_dir, cgxml_uses.shapefile_name(base, use))
                                  for use in cgxml_uses.KNOWN]
        else:
            earlier = cgxml_export.construction_shapefiles(
                output_dir, base, self._layer_names()["constructii"])
        seen = {os.path.normcase(os.path.abspath(p)) for p in paths}
        for path in earlier:
            key = os.path.normcase(os.path.abspath(path))
            if key not in seen:
                seen.add(key)
                paths.append(path)
        return paths

    def _layout_problems(self, fmt_key, which, layout):
        """GeoPackage and Shapefile write the field names, Excel heads its columns with the
        labels and DXF writes no columns."""
        if fmt_key in ("gpkg", "shp"):
            return cgxml_columns.layout_problems(layout, fmt_key == "shp", which,
                                                 geopackage=fmt_key == "gpkg")
        if fmt_key == "xlsx" and not cgxml_columns.output_names(layout, False):
            return [self.tr("Nu este bifată nicio coloană.")]
        return []

    def _same_place(self, fmt_key, names, split=False):
        """The warning for layer names the output would store in the same place, else ""."""
        first, second = names["imobile"], names["constructii"]
        stored = cgxml_export.stored_layer_name(fmt_key, first)
        if split:
            # the DXF layers of the destinații keep their spaces, which stored_layer_name
            # replaces, so only the tables and files can meet
            for use in cgxml_uses.KNOWN if fmt_key in ("gpkg", "shp") else ():
                if stored.lower() == cgxml_export.table_name(use.title).lower():
                    return self.tr(
                        "Numele '{0}' devine în fișierul rezultat numele layerului de "
                        "construcții '{1}'. Alegeți alt nume pentru layerul de imobile.").format(
                            first, use.title)
            return ""
        if stored.lower() != cgxml_export.stored_layer_name(fmt_key, second).lower():
            return ""
        if first.lower() == second.lower():
            return self.tr("Layerele de imobile și de construcții au nevoie de nume diferite.")
        return self.tr(
            "Numele '{0}' și '{1}' devin același nume în fișierul rezultat, '{2}', unde nu "
            "contează literele mari, diacriticele și semnele de punctuație. Alegeți nume "
            "diferite pentru layerele de imobile și de construcții.").format(
                first, second, stored)

    def _run(self):
        if not self.sources_ready([(self.source, "")], self._run):
            return
        paths = self.source.paths()
        found, _problem, _unreadable = self.source.outcome()
        output_dir = self.output_row.path()
        if not output_dir:
            self.warn(self.tr("Alegeți folderul de ieșire."), self.output_row.edit)
            return
        base = self.base_edit.text().strip()
        if not base or not _FILE_NAME.match(base):
            self.warn(self.tr("Numele fișierului rezultat trebuie completat și nu poate "
                              "conține caracterele < > : \" / \\ | ? *"), self.base_edit)
            return
        fmt_key = self.format_combo.currentData()
        layouts = {w: tree.current_layout() for w, tree in self.columns.items()}
        for which, title in (("imobile", self.tr("imobile")),
                             ("constructii", self.tr("construcții"))):
            problems = self._layout_problems(fmt_key, which, layouts[which])
            if problems:
                self.warn(self.tr("Coloanele pentru {0} nu pot fi scrise: {1}")
                          .format(title, " ".join(problems)), self.columns[which].tree)
                return
        names = self._layer_names()
        split = self._split(fmt_key)
        same = self._same_place(fmt_key, names, split)
        if same:
            self.warn(same, self.name_imobile if split else self.name_constructii)
            return

        targets = self._replaced(fmt_key, output_dir, base)
        if not self.confirm_overwrite(targets):
            return
        removed = self._described(self.layers_reading(targets))
        if not self.release_files(targets):
            return
        self._removed = removed

        self._save_choices(layouts, names)
        label_config = {w: tree.config() for w, tree in self.labels.items()}
        self.start_task(cgxml_export.ConversionTask(
            input_paths=paths, recursive=self.source.recursive.isChecked(),
            output_dir=output_dir, base_name=base, fmt=fmt_key, layouts=layouts,
            layer_names=names, label_config=label_config, split=split,
            finished_cb=self._on_finished),
            fmt.plural(found, self.tr("Se convertește {0}..."),
                       self.tr("Se convertesc {0}...")).format(
                fmt.count(found, self.tr("fișier"), self.tr("fișiere"))))

    def _save_choices(self, layouts, names):
        self.save_remembered()
        for which, layout in layouts.items():
            settings_service.set_(f"cgxml/columns_{which}",
                                  cgxml_columns.layout_to_json(layout))
        settings_service.set_("cgxml/layer_imobile", names["imobile"])
        settings_service.set_("cgxml/layer_constructii", names["constructii"])
        dialog_memory.save("CgxmlDialog", "labels", json.dumps(
            {w: tree.config() for w, tree in self.labels.items()}, ensure_ascii=False))

    # --- result ---

    def _on_finished(self, ok, task):
        self.task_done()
        removed, self._removed = self._removed, []
        if not ok:
            # the files of the previous result are as they were
            self._put_back(removed)
        # a cancel that came after the outputs were put in place leaves a complete run
        if not ok and task.isCanceled():
            self.notice(self.tr("Conversia a fost anulată."))
            return
        if not ok:
            self.fail(self.tr("Conversia nu s-a putut finaliza:\n\n{0}").format(
                task.error_msg or self.tr("eroare necunoscută")))
            return

        added = []
        place = None
        # in a project opened during the run the groups of the removed layers are gone
        if removed and self._withheld is None:
            loading = task.fmt in ("gpkg", "shp") and self.add_to_project.isChecked()
            place = self._old_place(removed, keep=loading)
        if task.fmt in ("gpkg", "shp"):
            added = self._load_layers(task, place)
        self._show_targets()

        read_count = task.read_count
        headline = fmt.plural(read_count, self.tr("S-a citit {0}: {1} și {2}."),
                              self.tr("S-au citit {0}: {1} și {2}.")).format(
            fmt.count(read_count, self.tr("fișier"), self.tr("fișiere")),
            fmt.count(len(task.imobile), self.tr("imobil"), self.tr("imobile")),
            fmt.count(len(task.constructii), self.tr("construcție"), self.tr("construcții")))
        notes = []
        if task.fmt in ("gpkg", "shp", "dxf"):
            unmapped = (cgxml_export.unmapped_notes("imobile", task.imobile)
                        + cgxml_export.unmapped_notes("constructii", task.constructii))
            if unmapped:
                notes.extend(unmapped)
                notes.append(self.tr("Formatul Excel include și înregistrările fără geometrie."))
        if task.use_layers:
            # a DXF names its layers without diacritics
            layers = ", ".join(f"{use.cad_name if task.fmt == 'dxf' else use.title} ({count})"
                               for use, _uri, count in task.use_layers)
            notes.append(self.tr("Construcțiile sunt în câte un layer pentru fiecare destinație: "
                                 "{0}.").format(layers))
        elif task.fmt in ("gpkg", "shp") and "constructii" not in task.outputs:
            notes.append(self.tr("Sursa nu are construcții cu coordonate, deci nu s-a scris un "
                                 "layer de construcții."))
        if task.errors:
            notes.append(fmt.plural(
                len(task.errors), self.tr("{0} nu a putut fi citit."),
                self.tr("{0} nu au putut fi citite.")).format(
                    fmt.count(len(task.errors), self.tr("fișier"), self.tr("fișiere"))))
        if task.geometry_counts is not None:
            notes.append(cgxml_geometry.summary_note(task.geometry_counts))
            if task.invalid and task.fmt != "xlsx":
                notes.append(self.tr("Contururile invalide sunt scrise așa cum sunt în fișiere."))
        if task.check_error:
            notes.append(self.tr(
                "Verificarea geometriei nu s-a putut face ({0}). Fișierele rezultate sunt "
                "complete; detaliile tehnice sunt în jurnalul de mesaje al QGIS, în fila "
                "CADex.").format(task.check_error))
        if task.truncated:
            notes.append(cgxml_export.truncated_note(task.truncated))
        if task.cut_cells:
            notes.append(xlsx_report.cut_note(task.cut_cells))
        notes.extend(task.write_notes)
        report = self.report_notes(task)
        notes.extend(report)
        no_names = siruta.problem()
        if no_names:
            notes.append(no_names)
        if added:
            notes.append(fmt.plural(
                len(added), self.tr("Layer adăugat în proiect: {0}."),
                self.tr("Layere adăugate în proiect: {0}."),
            ).format(", ".join(layer.name() for layer in added)))
        details = "\n".join(f"{f}: {m}" for f, m in task.errors + task.warnings)
        # the panel is not filled when the project was replaced during the run
        panel = task.inventory is not None and self._withheld is None
        if details:
            notes.append(self.tr("Lista completă a problemelor este în detalii și în panoul "
                                 "Imobile CGXML.") if panel
                         else self.tr("Lista completă a problemelor este în detalii."))
        if task.inventory_error:
            notes.append(self.tr(
                "Panoul Imobile CGXML nu a putut fi completat ({0}). Fișierele rezultate sunt "
                "complete; detaliile tehnice sunt în jurnalul de mesaje al QGIS, în fila "
                "CADex.").format(task.inventory_error))
        # the panel is filled before the result window opens, which is modal
        if panel:
            self.converted.emit(task.inventory)
        self.show_result(headline, notes=notes, file_path=task.outputs.get("file"),
                         details=details or None,
                         warning=bool(task.errors or task.write_notes or task.cut_cells
                                      or report or no_names or task.inventory_error
                                      or task.check_error),
                         layers=added)

    @staticmethod
    def _described(layers) -> list:
        """For each vector layer, what _put_back() needs to add it again unchanged: (source,
        name, provider, style, _group_path() of its group, place in the group, shown)."""
        root = QgsProject.instance().layerTreeRoot()
        described = []
        for layer in layers:
            node = root.findLayer(layer.id())
            if node is None or not isinstance(layer, QgsVectorLayer):
                continue
            group = node.parent()
            place = [child.layerId() if hasattr(child, "layerId") else None
                     for child in group.children()].index(layer.id())
            style = QgsMapLayerStyle()
            style.readFromLayer(layer)
            described.append((layer.source(), layer.name(), layer.providerType(), style,
                              _group_path(group), place, node.itemVisibilityChecked()))
        return described

    @staticmethod
    def _put_back(described):
        """Add the _described() layers to the project again, each with its style, in its
        group and place, shown or hidden as it was."""
        project = QgsProject.instance()
        root = project.layerTreeRoot()
        # by place, so that a layer finds before it the layers that were before it
        for source, name, provider, style, group_path, place, shown in sorted(
                described, key=lambda entry: entry[5]):
            options = QgsVectorLayer.LayerOptions()
            options.loadDefaultStyle = False
            layer = QgsVectorLayer(source, name, provider, options)
            if not layer.isValid():
                continue
            style.writeToLayer(layer)
            project.addMapLayer(layer, False)
            group = _group_at(root, group_path)
            # compared with None: on QGIS 4 a group without children is false
            if group is None:
                group = root
            node = group.insertLayer(min(place, len(group.children())), layer)
            node.setItemVisibilityChecked(shown)

    @staticmethod
    def _old_place(described, keep):
        """The place in the layer list of the _described() layers, for the layers that replace
        them: (the innermost group that held all of them, the position of the first of them in
        it), or None when that group is gone. The groups inside it that the old layers left
        empty are removed, and so is that group itself when it is left empty and keep is false;
        the groups around it stay."""
        root = QgsProject.instance().layerTreeRoot()
        paths = [entry[4] for entry in described]
        common = paths[0]
        for path in paths[1:]:
            while path[:len(common)] != common:
                common = common[:-1]
        group = _group_at(root, common)
        if group is None:
            return None
        depth = len(common)
        names = [child.name() if QgsLayerTree.isGroup(child) else None
                 for child in group.children()]
        # an old layer of the group itself, or the group inside it that held one
        positions = []
        for entry in described:
            path = entry[4]
            if path == common:
                positions.append(entry[5])
            elif path[depth] in names:
                positions.append(names.index(path[depth]))
        index = min(positions, default=len(names))
        for path in sorted(set(paths), key=len, reverse=True):
            while len(path) > depth:
                inner = _group_at(root, path)
                if inner is None or inner.children():
                    break
                inner.parent().removeChildNode(inner)
                path = path[:-1]
        if not keep and group.parent() is not None and not group.children():
            group.parent().removeChildNode(group)
            return None
        return group, min(index, len(group.children()))

    def _load_layers(self, task, place=None):
        """Style and mark the output layers, save that with their files, and add them to the
        project when asked: at place, the _old_place() of the layers they replace, or at the
        top. The layers added, or []."""
        batch = roles.new_batch()

        def load(uri, which, name, color=None):
            layer = QgsVectorLayer(uri, cgxml_export.display_name(name, task.base_name), "ogr")
            if not layer.isValid():
                self.log(f"Layer rezultat invalid: {uri}")
                return None
            names = cgxml_columns.output_names(task.layouts[which], task.fmt == "shp")
            layer_style.style_cadastral(layer, which,
                                        layer_style.cadastral_label_parts(which, names), color)
            roles.mark_batch(layer, batch)
            roles.mark_columns(layer, names)
            layer_style.store_with_file(layer)
            return layer

        layers = [load(task.outputs[w], w, task.layer_names[w])
                  for w in ("imobile", "constructii") if task.outputs.get(w)]
        uses = [load(uri, "constructii", use.title, use.color)
                for use, uri, _count in task.use_layers if uri]
        if not self.add_to_project.isChecked():
            return []
        nested = (task.layer_names["constructii"], uses) if uses else None
        if place is None:
            return _ui_helpers.add_layers(layers, task.base_name, report=False, nested=nested)
        group, index = place
        # the group that held the old layers takes the new ones; when that is the top level of
        # the layer list, the new ones go in a group of the run there
        title = task.base_name if group.parent() is None else None
        return _ui_helpers.add_layers(layers, title, report=False, nested=nested, group=group,
                                      index=index)

    def dispose(self):
        removed, self._removed = self._removed, []
        task = self._task
        super().dispose()
        # a canceled run may already be moving its outputs onto the files of the removed
        # layers; the layers come back once it has left its thread
        tasks.wait_for([task] if task is not None else [], tasks.UNLOAD_WAIT)
        self._put_back(removed)

    def project_changed(self):
        super().project_changed()
        # the layers removed for the run in progress belong to the project that was closed
        self._removed = []
        # the typed file name was for the closed project's source; propose one for the
        # current source
        self.base_edit.clear()
        self._on_source_changed()
