# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 RYXLAB SOFT TECH SRL (RyxLabs)
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Imobile CGXML panel: what a conversion shows beside the map, a click that finds an
imobil or a problem on the map, the search, and what happens to the panel when the project
changes or the plugin unloads. Needs a GUI QgsApplication; the offscreen platform works."""

import os
import tempfile
import threading
import unittest
from unittest import mock

import helpers
import synthetic

helpers.start_qgis(gui=True)

from qgis.core import (  # noqa: E402  # type: ignore
    Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsPointXY, QgsProject, QgsRectangle,
)
from qgis.gui import QgsMapMouseEvent, QgsRubberBand  # noqa: E402  # type: ignore
from qgis.PyQt.QtCore import (  # noqa: E402  # type: ignore
    QCoreApplication, QEvent, QPoint, QPointF, Qt,
)
from qgis.PyQt.QtGui import QContextMenuEvent, QWheelEvent  # noqa: E402  # type: ignore
from qgis.PyQt.QtTest import QTest  # noqa: E402  # type: ignore
from qgis.PyQt.QtWidgets import QApplication, QMenu, QToolButton  # noqa: E402  # type: ignore

from cadex.cadex import Cadex  # noqa: E402
from cadex.dialogs import cgxml_panel  # noqa: E402
from cadex.services import cgxml_export, cgxml_inventory, settings_service  # noqa: E402

X0, Y0 = 500000, 400000
# the centre of the map before the panel moves it, 4.5 km from the imobile
FAR_AWAY = (X0 - 4500, Y0 - 4500)
AREA_500 = ("suprafața imobilului calculată din coordonate este 400 mp, iar cea măsurată din "
            "fișier este 500 mp")


def land(n, **values):
    """Imobil n: ID n, a 20 m square 100 m east of imobil n - 1."""
    values.setdefault("cadgenno", str(n))
    rings = values.pop("rings", [synthetic.square(X0 + 100 * n, Y0, 20)])
    return synthetic.Land(rings=rings, **values)


class PanelTest(unittest.TestCase):

    def setUp(self):
        # registered first, so it runs last: the windows the test leaves are deleted as in
        # the event loop of QGIS
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        settings_service.reset_all()
        settings_service.set_("general/welcome_shown", True)
        self.project = QgsProject.instance()
        self.project.clear()
        self.iface = helpers.fake_iface()
        window = self.iface.mainWindow()
        window.resize(1200, 800)
        window.setCentralWidget(self.iface.mapCanvas())
        window.show()
        self.addCleanup(window.close)
        self.canvas = self.iface.mapCanvas()
        self.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3844"))
        self.far_away = QgsRectangle(X0 - 5000, Y0 - 5000, X0 - 4000, Y0 - 4000)
        self.canvas.setExtent(self.far_away)
        self.tmp = tempfile.mkdtemp(prefix="cadex_panel_")
        self.addCleanup(helpers.remove_folder, self.tmp)
        self.results = []
        self.plugin = Cadex(self.iface)
        self.plugin.initGui()
        # unload() sets provider to None; a test may unload the plugin itself
        self.addCleanup(lambda: self.plugin.provider is not None and self.plugin.unload())

    def tearDown(self):
        self.project.clear()

    def window(self, fmt_key="dxf", source="livrare", base=None):
        """The plugin's Conversie CGXML window set to convert the folder source into files
        named base, by default as the folder."""
        dialog = self.plugin.convert_cgxml()
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData(fmt_key))
        dialog.add_to_project.setChecked(False)
        dialog.source.set_paths([os.path.join(self.tmp, source)])
        dialog.source.refresh()
        helpers.count_files(dialog.source)
        dialog.output_row.set_path(os.path.join(self.tmp, "out"))
        dialog.base_edit.setText(base or source)
        dialog.confirm = lambda *args, **kwargs: True
        dialog.show_result = lambda headline, **kwargs: self.results.append(kwargs)
        return dialog

    def convert(self, *lands, fmt_key="dxf", source="livrare", base=None):
        """Write the lands as 1.cgxml, 2.cgxml... into the folder source and convert them in
        the plugin's window; returns the plugin's panel."""
        for n, entry in enumerate(lands, start=1):
            synthetic.write(os.path.join(self.tmp, source), f"{n}.cgxml", entry)
        dialog = self.window(fmt_key, source, base)
        started = []
        dialog.start_task = lambda task, message="": started.append(task)
        try:
            dialog._run()
        finally:
            # the plugin keeps the window for the next conversion
            del dialog.start_task
        [task] = started
        dialog._on_finished(task.run(), task)
        # the dock is laid out and the map resized beside it
        QApplication.processEvents()
        return self.plugin._panel

    # --- what the map and the panel show ---

    def drawn(self, geometry_type):
        return [item.asGeometry() for item in self.canvas.scene().items()
                if isinstance(item, QgsRubberBand) and item.size()
                and item.asGeometry().type() == geometry_type]

    def outlined_areas(self):
        """The areas of the outlines drawn over the map, largest first."""
        return sorted((round(geometry.area(), 3)
                       for geometry in self.drawn(Qgis.GeometryType.Polygon)), reverse=True)

    def marked_points(self):
        """The places marked over the map, each once."""
        return sorted({(round(vertex.x(), 3), round(vertex.y(), 3))
                       for geometry in self.drawn(Qgis.GeometryType.Point)
                       for vertex in geometry.vertices()})

    def nothing_drawn(self):
        return not self.drawn(Qgis.GeometryType.Polygon) and not self.drawn(
            Qgis.GeometryType.Point)

    @staticmethod
    def shown_ids(panel):
        return [panel.model.text(panel.model.imobil(row), cgxml_panel.ID)
                for row in range(panel.model.rowCount())]

    @staticmethod
    def current_id(panel):
        return panel.model.imobil(panel.table.currentIndex().row()).id

    def click_row(self, panel, imobil_id):
        """A click on the imobil's ID, in the column that stays at the list's left edge."""
        row = self.shown_ids(panel).index(imobil_id)
        frozen = panel.table.frozen
        rect = frozen.visualRect(panel.model.index(row, cgxml_panel.ID))
        QTest.mouseClick(frozen.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, rect.center())

    def search(self, panel, text, filter_key="all"):
        panel.filter_combo.setCurrentIndex(panel.filter_combo.findData(filter_key))
        panel.search.setText(text)
        self.assertTrue(helpers.wait(lambda: not panel._search_timer.isActive(), 5))
        return self.shown_ids(panel)

    def group(self, panel, title):
        """The group of the Probleme tab whose title starts with title, opened."""
        tree = panel.problems_tree
        for i in range(tree.topLevelItemCount()):
            item = tree.topLevelItem(i)
            if item.text(0).startswith(title):
                item.setExpanded(True)
                return item
        self.fail(f"no group {title}")

    @staticmethod
    def rows_of(group):
        return [group.child(i) for i in range(group.childCount())]

    def map_centre(self):
        centre = self.canvas.extent().center()
        return round(centre.x(), 3), round(centre.y(), 3)

    def right_click_menu(self, x, y):
        """The map's context menu at (x, y) in the map's CRS, as the plugins fill it."""
        pixel = self.canvas.getCoordinateTransform().transform(QgsPointXY(x, y))
        event = QgsMapMouseEvent(self.canvas, QEvent.Type.MouseButtonPress,
                                 QPoint(int(pixel.x()), int(pixel.y())),
                                 Qt.MouseButton.RightButton)
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        self.canvas.contextMenuAboutToShow.emit(menu, event)
        return menu


class ConversionTests(PanelTest):

    def test_a_conversion_opens_the_panel_with_its_imobile_and_problems(self):
        panel = self.convert(land(1), land(2, measured_area=500), land(3, rings=[]))
        self.assertTrue(panel.isUserVisible())
        self.assertEqual(self.iface.mainWindow().dockWidgetArea(panel),
                         Qt.DockWidgetArea.RightDockWidgetArea)
        self.assertEqual(self.shown_ids(panel), ["1", "2", "3"])
        self.assertEqual([panel.tabs.tabText(i) for i in range(2)],
                         ["Imobile (3)", "Probleme (1)"])
        self.assertIn("<b>livrare</b><br>3 imobile, 1 cu probleme.", panel.summary.text())
        self.assertEqual(panel.detail_title.text(), "Un clic pe un imobil îl arată pe hartă.")
        # the map stays where it was until an imobil is chosen
        self.assertEqual(self.map_centre(), FAR_AWAY)
        self.assertIn("Lista completă a problemelor este în detalii și în panoul Imobile CGXML.",
                      self.results[-1]["notes"])

    def test_the_next_conversion_replaces_the_list_and_empties_the_search(self):
        panel = self.convert(land(1), land(2))
        self.search(panel, "2")
        self.click_row(panel, "2")
        panel = self.convert(land(5), land(6), land(7), source="alta")
        self.assertIs(panel, self.plugin._panel)
        self.assertEqual((panel.search.text(), self.shown_ids(panel)), ("", ["5", "6", "7"]))
        self.assertIn("<b>alta</b>", panel.summary.text())
        self.assertTrue(self.nothing_drawn())

    def test_the_panel_names_the_conversion_as_its_files_and_layers_are_named(self):
        panel = self.convert(land(1), source="livrare", base="lot_b")
        self.assertIn("<b>lot_b</b><br>1 imobil", panel.summary.text())

    def test_every_format_fills_the_panel(self):
        for n, fmt_key in enumerate(("gpkg", "shp", "dxf", "xlsx")):
            with self.subTest(fmt=fmt_key):
                panel = self.convert(land(1), land(2), fmt_key=fmt_key, source=f"s{n}")
                self.assertEqual(self.shown_ids(panel), ["1", "2"])
                self.click_row(panel, "2")
                self.assertEqual(self.outlined_areas(), [400.0])

    def test_a_run_whose_project_was_replaced_leaves_the_new_project_without_the_panel(self):
        panel = self.convert(land(1))
        synthetic.write(os.path.join(self.tmp, "alta"), "9.cgxml", land(9, measured_area=500))
        dialog = self.window(source="alta")
        gate = threading.Event()
        self.addCleanup(gate.set)
        run = cgxml_export.ConversionTask.run

        def waiting(task):
            gate.wait(20)
            return run(task)
        with mock.patch.object(cgxml_export.ConversionTask, "run", waiting):
            dialog._run()
            self.assertIsNotNone(dialog._task)
            self.project.clear()
            gate.set()
            self.assertTrue(helpers.wait(lambda: dialog._task is None, 30))
        self.assertFalse(panel.isUserVisible())
        self.assertIsNone(panel.inventory)
        # its result window points only to the details
        notes = self.results[-1]["notes"]
        self.assertIn("Lista completă a problemelor este în detalii.", notes)
        self.assertFalse([note for note in notes if "panoul" in note], notes)

    def test_an_inventory_that_cannot_be_made_is_named_in_the_result_window(self):
        with mock.patch.object(cgxml_inventory, "build", side_effect=ValueError("probă")):
            panel = self.convert(land(1))
        self.assertIsNone(panel)
        [result] = self.results
        self.assertTrue(result["warning"])
        self.assertIn("Panoul Imobile CGXML nu a putut fi completat (probă). Fișierele "
                      "rezultate sunt complete; detaliile tehnice sunt în jurnalul de mesaje "
                      "al QGIS, în fila CADex.", result["notes"])


class MapTests(PanelTest):

    def test_a_click_on_an_imobil_moves_the_map_to_it_and_outlines_it(self):
        panel = self.convert(land(1), land(2))
        self.click_row(panel, "2")
        self.assertEqual(self.map_centre(), (X0 + 210, Y0 + 10))
        self.assertTrue(self.canvas.extent().contains(
            QgsRectangle(X0 + 200, Y0, X0 + 220, Y0 + 20)))
        # with room around it, not out to the next imobil
        self.assertLess(self.canvas.extent().width(), 100)
        self.assertEqual(self.outlined_areas(), [400.0])
        self.assertEqual(panel.detail_title.text(), "<b>ID 2</b> · 2.cgxml")

    def test_a_large_imobil_fills_most_of_the_map(self):
        panel = self.convert(land(1, rings=[synthetic.square(X0, Y0, 1000)]))
        self.click_row(panel, "1")
        extent = self.canvas.extent()
        self.assertEqual(self.map_centre(), (X0 + 500, Y0 + 500))
        self.assertTrue(1000 < min(extent.width(), extent.height()) < 2000)

    def test_the_keyboard_moves_the_map_from_imobil_to_imobil(self):
        panel = self.convert(land(1), land(2))
        self.click_row(panel, "1")
        QTest.keyClick(panel.table, Qt.Key.Key_Down)
        self.assertEqual(self.map_centre(), (X0 + 210, Y0 + 10))
        self.assertEqual(self.current_id(panel), "2")

    def test_keyboard_focus_on_the_list_after_a_conversion_does_not_move_the_map(self):
        panel = self.convert(land(1), land(2))
        self.iface.mainWindow().activateWindow()
        # as when the Conversie CGXML window closes and the list had keyboard focus before
        panel.table.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        QApplication.processEvents()
        self.assertIs(self.iface.mainWindow().focusWidget(), panel.table)
        self.assertEqual(self.map_centre(), FAR_AWAY)
        self.assertTrue(self.nothing_drawn())
        self.assertEqual(panel.detail_title.text(), "Un clic pe un imobil îl arată pe hartă.")
        # the arrow keys still go from imobil to imobil
        QTest.keyClick(panel.table, Qt.Key.Key_Down)
        self.assertEqual(self.current_id(panel), "2")
        self.assertEqual(self.map_centre(), (X0 + 210, Y0 + 10))

    def test_a_second_click_brings_back_an_imobil_the_map_was_moved_away_from(self):
        panel = self.convert(land(1))
        self.click_row(panel, "1")
        self.canvas.setExtent(self.far_away)
        self.click_row(panel, "1")
        self.assertEqual(self.map_centre(), (X0 + 110, Y0 + 10))

    def test_an_imobil_without_coordinates_says_so_and_leaves_the_map(self):
        panel = self.convert(land(1), land(2, rings=[]))
        self.click_row(panel, "1")
        before = self.canvas.extent()
        self.click_row(panel, "2")
        self.assertEqual(self.canvas.extent(), before)
        self.assertTrue(self.nothing_drawn())
        self.assertEqual(panel.detail_note.text(), "Nu are coordonate în fișier și nu apare "
                                                   "pe hartă. Nicio problemă la conversie.")

    def test_an_imobil_whose_geometry_was_not_built_says_so(self):
        panel = self.convert(land(1, rings=[[(X0, Y0), (X0 + 10, Y0)]]))
        self.click_row(panel, "1")
        self.assertEqual(panel.detail_note.text(), "Geometria nu a putut fi construită din "
                                                   "punctele fișierului și nu apare pe hartă.")
        self.assertTrue(self.nothing_drawn())

    def test_an_imobil_is_found_on_a_map_in_another_crs(self):
        panel = self.convert(land(1))
        self.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        self.click_row(panel, "1")
        [outline] = self.drawn(Qgis.GeometryType.Polygon)
        self.assertTrue(self.canvas.extent().contains(outline.boundingBox()))
        # Web Mercator stretches it
        self.assertGreater(outline.area(), 600)

    def test_the_outline_follows_a_change_of_the_map_crs(self):
        panel = self.convert(land(1))
        self.click_row(panel, "1")
        self.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
        [outline] = self.drawn(Qgis.GeometryType.Polygon)
        centre = outline.boundingBox().center()
        self.assertTrue(20 < centre.x() < 30 and 40 < centre.y() < 50, centre.toString())

    def test_the_context_menu_of_the_map_over_an_imobil_shows_it_in_the_list(self):
        panel = self.convert(land(1), land(2))
        self.search(panel, "1")
        self.canvas.setExtent(QgsRectangle(X0 + 150, Y0 - 50, X0 + 270, Y0 + 70))
        before = self.canvas.extent()
        menu = self.right_click_menu(X0 + 205, Y0 + 5)
        [action] = [a for a in menu.actions() if not a.isSeparator()]
        self.assertEqual(action.text(), "Arată ID 2 în panoul Imobile CGXML")
        action.trigger()
        # the search that hid it is emptied, and the map stays where the user clicked
        self.assertEqual(panel.search.text(), "")
        self.assertEqual(self.current_id(panel), "2")
        self.assertEqual(self.canvas.extent(), before)
        self.assertEqual(self.outlined_areas(), [400.0])

    def test_the_context_menu_of_the_map_away_from_the_imobile_is_left_alone(self):
        self.convert(land(1))
        centre = self.canvas.extent().center()
        self.assertEqual(self.right_click_menu(centre.x(), centre.y()).actions(), [])

    def test_the_context_menu_after_a_new_project_is_left_alone(self):
        self.convert(land(1))
        self.project.clear()
        self.assertEqual(self.right_click_menu(X0 + 105, Y0 + 5).actions(), [])


class ListTests(PanelTest):

    def test_the_search_finds_an_imobil_by_id_ie_tarla_sector_owner_and_file(self):
        panel = self.convert(
            land(1, plot="12", sector="3", owners=("ȘTEFĂNESCU ANA",)),
            land(2, plot="7", sector="4", owners=("POPESCU ION",)),
            land(13, ie="50124", cadgenno="", owners=("IONESCU MARIA",)))
        for text, found in (("1", ["1"]), ("t12", ["1"]), ("S4", ["2"]),
                            ("stefanescu", ["1"]), ("Ștefănescu ana", ["1"]),
                            ("pop ion", ["2"]), ("ID 2", ["2"]), ("50124", [""]),
                            ("3.cgxml", [""]), ("t99", [])):
            with self.subTest(text=text):
                self.assertEqual(self.search(panel, text), found)
        self.assertEqual(panel.tabs.tabText(cgxml_panel.IMOBILE_TAB), "Imobile (0 din 3)")
        self.assertEqual(panel.detail_title.text(),
                         "Niciun imobil nu se potrivește căutării și filtrului ales.")

    def test_the_filter_shows_the_imobile_with_problems_without_geometry_or_buildings(self):
        building = synthetic.Building(1, [synthetic.square(X0 + 305, Y0 + 5, 5)])
        panel = self.convert(land(1), land(2, measured_area=500), land(3, rings=[]),
                             land(4, rings=[synthetic.square(X0 + 300, Y0, 20)],
                                  buildings=[building]))
        self.assertEqual(self.search(panel, "", "problems"), ["2"])
        self.assertEqual(self.search(panel, "", "unmapped"), ["3"])
        self.assertEqual(self.search(panel, "", "buildings"), ["4"])
        self.assertEqual(self.search(panel, "", "all"), ["1", "2", "3", "4"])

    def test_the_imobil_shown_stays_chosen_while_the_search_keeps_it(self):
        panel = self.convert(land(1), land(2), land(21))
        self.click_row(panel, "2")
        self.assertEqual(self.search(panel, "2"), ["2", "21"])
        self.assertEqual(self.current_id(panel), "2")
        self.assertEqual(self.outlined_areas(), [400.0])

    def test_a_search_that_finds_nothing_says_so_and_the_imobil_shown_returns_after_it(self):
        panel = self.convert(land(1), land(2, measured_area=500))
        self.click_row(panel, "2")
        self.assertEqual(self.search(panel, "t99"), [])
        self.assertEqual(panel.detail_title.text(),
                         "Niciun imobil nu se potrivește căutării și filtrului ales.")
        self.assertTrue(panel.detail_tree.isHidden())
        self.assertEqual(self.search(panel, ""), ["1", "2"])
        self.assertEqual(panel.detail_title.text(), "<b>ID 2</b> · 2.cgxml")
        self.assertFalse(panel.detail_tree.isHidden())

    def test_columns_sort_in_natural_order_with_empty_cells_last(self):
        panel = self.convert(land(10, sector="2"), land(9, sector=""), land(100, sector="1"))
        self.assertEqual(self.shown_ids(panel), ["9", "10", "100"])
        panel.table.sortByColumn(cgxml_panel.ID, Qt.SortOrder.DescendingOrder)
        self.assertEqual(self.shown_ids(panel), ["100", "10", "9"])
        for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            panel.table.sortByColumn(cgxml_panel.SECTOR, order)
            self.assertEqual(self.shown_ids(panel)[-1], "9")

    def test_sorting_keeps_the_imobil_shown_chosen(self):
        panel = self.convert(land(1), land(2), land(3))
        self.click_row(panel, "1")
        panel.table.sortByColumn(cgxml_panel.ID, Qt.SortOrder.DescendingOrder)
        self.assertEqual((panel.table.currentIndex().row(), self.current_id(panel)), (2, "1"))

    def test_the_problem_column_counts_and_names_the_problems(self):
        panel = self.convert(land(1), land(2, measured_area=500, sector="2A"))
        row = self.shown_ids(panel).index("2")
        index = panel.model.index(row, cgxml_panel.PROBLEMS)
        self.assertEqual(panel.model.data(index), "2")
        self.assertEqual(panel.model.data(index, Qt.ItemDataRole.ToolTipRole),
                         f"sector nenumeric '2A'\n{AREA_500}")
        self.assertEqual(panel.model.data(panel.model.index(0, cgxml_panel.PROBLEMS)), "")

    def test_the_rows_chosen_are_copied_as_a_table_without_the_hidden_columns(self):
        panel = self.convert(land(1, measured_area=1234.5, owners=("POPESCU ION",)), land(2))
        panel.table.horizontalHeader().setSectionHidden(cgxml_panel.FILE, True)
        panel.table.selectAll()
        [copy] = panel.table.actions()
        self.assertEqual(copy.text(), "Copiază")
        copy.trigger()
        lines = QApplication.clipboard().text().splitlines()
        self.assertEqual(lines[0].split("\t"), ["ID", "Probleme", "IE", "Sector", "Tarla",
                                                "Parcelă", "Suprafață (mp)", "Constr.",
                                                "Proprietari"])
        self.assertEqual(len(lines), 3)
        first = lines[1].split("\t")
        self.assertEqual((first[cgxml_panel.ID], first[cgxml_panel.AREA],
                          first[cgxml_panel.OWNERS]), ("1", "1234,5", "POPESCU ION"))


class FrozenIdTests(PanelTest):
    """The ID column stays at the list's left edge while the other columns scroll under it."""

    def narrow(self, panel):
        """The panel narrow enough for the list to scroll sideways; its scroll bar."""
        self.iface.mainWindow().resizeDocks([panel], [260], Qt.Orientation.Horizontal)
        QApplication.processEvents()
        bar = panel.table.horizontalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        return bar

    @staticmethod
    def id_strip(table):
        return table.grab(table.frozen.geometry()).toImage()

    @staticmethod
    def wheel(widget, x, y):
        centre = widget.rect().center()
        QApplication.sendEvent(widget, QWheelEvent(
            QPointF(centre), QPointF(widget.mapToGlobal(centre)), QPoint(), QPoint(x, y),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False))

    @staticmethod
    def menu_at(widget, pos):
        """The menu a right click at pos on widget opens."""
        shown = []
        with mock.patch.object(QMenu, "exec", lambda menu, *args: shown.append(menu)):
            QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos))
        [menu] = shown
        return menu

    def id_header_centre(self, table):
        top = table.frozen.horizontalHeader()
        return top.viewport(), QPoint(top.sectionSize(cgxml_panel.ID) // 2, top.height() // 2)

    def test_the_id_column_stays_while_the_list_scrolls_sideways_with_a_shadow(self):
        panel = self.convert(land(1), land(2), land(3))
        table = panel.table
        bar = self.narrow(panel)
        at_rest = self.id_strip(table)
        self.assertFalse(table.shadow.isVisible())
        bar.setValue(bar.maximum())
        self.assertEqual(self.id_strip(table), at_rest)
        self.assertTrue(table.shadow.isVisible())
        self.assertEqual(table.shadow.x(), table.frozen.geometry().right() + 1)
        bar.setValue(0)
        self.assertFalse(table.shadow.isVisible())

    def test_a_click_on_an_id_shows_the_imobil_and_focuses_the_list(self):
        panel = self.convert(land(1), land(2), land(3))
        bar = self.narrow(panel)
        bar.setValue(bar.maximum())
        panel.search.setFocus()
        self.click_row(panel, "2")
        self.assertEqual(self.current_id(panel), "2")
        self.assertEqual(self.map_centre(), (X0 + 210, Y0 + 10))
        self.assertEqual({i.row() for i in panel.table.selectionModel().selectedRows()}, {1})
        self.assertIs(self.iface.mainWindow().focusWidget(), panel.table)
        # the other columns stay where they were scrolled
        self.assertEqual(bar.value(), bar.maximum())

    def test_the_id_header_sorts_the_list(self):
        panel = self.convert(land(1), land(2), land(3))
        bar = self.narrow(panel)
        bar.setValue(bar.maximum())
        header, pos = self.id_header_centre(panel.table)
        QTest.mouseClick(header, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        self.assertEqual(self.shown_ids(panel), ["3", "2", "1"])
        sorted_by = panel.table.horizontalHeader()
        self.assertEqual((sorted_by.sortIndicatorSection(), sorted_by.sortIndicatorOrder()),
                         (cgxml_panel.ID, Qt.SortOrder.DescendingOrder))
        # sorted on another column, the ID header loses its arrow
        panel.table.sortByColumn(cgxml_panel.IE, Qt.SortOrder.AscendingOrder)
        self.assertEqual(panel.table.frozen.horizontalHeader().sortIndicatorSection(),
                         cgxml_panel.IE)

    def test_a_right_click_on_an_id_opens_the_menu_of_its_imobil(self):
        panel = self.convert(land(1), land(2))
        bar = self.narrow(panel)
        bar.setValue(bar.maximum())
        frozen = panel.table.frozen
        cell = frozen.visualRect(panel.model.index(1, cgxml_panel.ID))
        menu = self.menu_at(frozen.viewport(), cell.center())
        self.assertIn("Copiază ID 2", [action.text() for action in menu.actions()])

    def test_the_id_column_is_hidden_and_shown_from_the_column_menu_and_stays_so(self):
        panel = self.convert(land(1))
        menu = self.menu_at(*self.id_header_centre(panel.table))
        [id_action] = [action for action in menu.actions() if action.text() == "ID"]
        id_action.trigger()
        QApplication.processEvents()
        table = panel.table
        self.assertTrue(table.frozen.isHidden())
        self.assertEqual(table.indexAt(QPoint(5, 5)).column(), cgxml_panel.PROBLEMS)
        self.plugin.unload()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.plugin = Cadex(self.iface)
        self.plugin.initGui()
        table = self.convert(land(1), source="alta").table
        self.assertTrue(table.frozen.isHidden())
        table.horizontalHeader().setSectionHidden(cgxml_panel.ID, False)
        QApplication.processEvents()
        self.assertFalse(table.frozen.isHidden())
        self.assertEqual(table.frozen.width(), table.columnWidth(cgxml_panel.ID))

    def test_the_ids_line_up_with_their_rows_under_a_dark_qgis_theme(self):
        # the dark themes give every item view a border and a padding
        QgsApplication.instance().setUITheme("Night Mapping")
        self.addCleanup(QgsApplication.instance().setUITheme, "default")
        table = self.convert(land(1), land(2)).table
        QApplication.processEvents()
        self.assertEqual(table.frozen.viewport().mapTo(table, QPoint(0, 0)),
                         table.viewport().mapTo(table, QPoint(0, 0)))

    def test_a_drag_on_the_id_header_edge_resizes_the_column(self):
        panel = self.convert(land(1))
        panel.table.frozen.horizontalHeader().resizeSection(cgxml_panel.ID, 130)
        self.assertEqual(panel.table.columnWidth(cgxml_panel.ID), 130)
        self.assertEqual(panel.table.frozen.width(), 130)

    def test_the_ids_stay_level_with_their_rows_and_the_wheel_over_them_scrolls_the_list(self):
        panel = self.convert(*(land(n) for n in range(1, 41)))
        bar = self.narrow(panel)
        table, frozen = panel.table, panel.table.frozen
        rows = table.verticalScrollBar()
        self.assertGreater(rows.maximum(), 0)
        self.wheel(frozen.viewport(), 0, -240)
        self.assertGreater(rows.value(), 0)
        self.assertEqual(frozen.rowAt(0), table.rowAt(0))
        bar.setValue(bar.maximum() // 2)
        self.wheel(frozen.viewport(), -240, 0)
        self.assertNotEqual(bar.value(), bar.maximum() // 2)
        rows.setValue(rows.maximum())
        last = table.viewport().height() - 1
        self.assertEqual(frozen.rowAt(last), table.rowAt(last))
        self.assertEqual(table.rowAt(last), 39)


class ProblemTests(PanelTest):

    def test_problems_are_grouped_by_kind_with_the_errors_first(self):
        outside = [synthetic.square(100, 100, 20)]
        panel = self.convert(land(1, measured_area=500), land(2, rings=outside),
                             land(3, sector="3A"), land(4, measured_area=600))
        tree = panel.problems_tree
        self.assertEqual([tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())],
                         ["Geometrie neconstruită (1)",
                          "Suprafața din coordonate diferă de cea măsurată (2)",
                          "Valori care nu sunt numere (1)"])
        self.assertEqual([(row.text(0), row.text(1))
                          for row in self.rows_of(self.group(panel, "Suprafața"))],
                         [("ID 1", "Imobil"), ("ID 4", "Imobil")])
        self.assertEqual(panel.tabs.tabText(cgxml_panel.PROBLEMS_TAB), "Probleme (4)")

    def test_a_file_that_cannot_be_read_is_listed_with_its_reason(self):
        folder = os.path.join(self.tmp, "livrare")
        os.makedirs(folder)
        with open(os.path.join(folder, "0.cgxml"), "wb") as fp:
            fp.write(b"<CGXML><Land>")
        panel = self.convert(land(1))
        [row] = self.rows_of(self.group(panel, "Fișiere necitite"))
        self.assertEqual((row.text(0), row.text(1)), ("0.cgxml", "Fișier"))
        self.assertIn("1 imobil, fără probleme la conversie, 1 fișier necitit.",
                      panel.summary.text())
        panel.problems_tree.itemClicked.emit(row, 0)
        self.assertTrue(self.nothing_drawn())
        self.assertEqual(self.map_centre(), FAR_AWAY)

    def test_a_click_on_a_problem_of_a_construction_outlines_the_construction(self):
        building = synthetic.Building(1, [synthetic.square(X0 + 105, Y0 + 5, 5)],
                                      levels="P+1")  # type: ignore[arg-type]
        panel = self.convert(land(1, buildings=[building]), land(2))
        panel.tabs.setCurrentIndex(cgxml_panel.PROBLEMS_TAB)
        [row] = self.rows_of(self.group(panel, "Valori"))
        self.assertEqual((row.text(0), row.text(1), row.text(2)),
                         ("ID 1", "C1", "număr de niveluri nenumeric 'P+1'"))
        panel.problems_tree.itemClicked.emit(row, 0)
        self.assertEqual(self.outlined_areas(), [400.0, 25.0])
        self.assertEqual(self.map_centre(), (X0 + 107.5, Y0 + 7.5))
        # the list of imobile follows
        self.assertEqual(self.current_id(panel), "1")

    def test_an_invalid_outline_is_shown_at_the_point_where_it_crosses_itself(self):
        crossed = [(X0, Y0), (X0 + 30, Y0 + 30), (X0 + 30, Y0), (X0, Y0 + 10)]
        panel = self.convert(land(1, rings=[crossed]), land(2), fmt_key="gpkg")
        [row] = self.rows_of(self.group(panel, "Geometrie invalidă"))
        panel.problems_tree.itemClicked.emit(row, 0)
        self.assertEqual(self.map_centre(), (X0 + 7.5, Y0 + 7.5))
        self.assertEqual(self.marked_points(), [(X0 + 7.5, Y0 + 7.5)])

    def test_the_problems_of_the_imobil_shown_are_listed_under_the_list(self):
        panel = self.convert(land(1), land(2, measured_area=500))
        self.click_row(panel, "2")
        tree = panel.detail_tree
        self.assertEqual([(tree.topLevelItem(i).text(0), tree.topLevelItem(i).text(1))
                          for i in range(tree.topLevelItemCount())], [("Imobil", AREA_500)])
        self.assertTrue(panel.detail_note.isHidden())
        self.click_row(panel, "1")
        self.assertEqual((tree.isHidden(), panel.detail_note.text()),
                         (True, "Nicio problemă la conversie."))

    def test_an_imobil_without_problems_says_so_right_under_its_name(self):
        panel = self.convert(land(1), land(2, measured_area=500))
        # a lower part taller than its contents, as after the splitter is dragged
        panel.splitter.setSizes([300, 300])
        self.click_row(panel, "1")
        QApplication.processEvents()
        # one line of title, then the note
        below = panel.detail_note.y() - panel.detail_title.y()
        self.assertLess(below, 2 * panel.detail_title.fontMetrics().height())

    def wrapped(self, tree, item, column):
        """Whether the row of item grows taller than one line while its text in column is
        wider than the column; the rows are measured once the list has its width."""
        QApplication.processEvents()
        metrics = tree.fontMetrics()
        self.assertGreater(metrics.horizontalAdvance(item.text(column)),
                           tree.columnWidth(column))
        return helpers.wait(
            lambda: tree.visualItemRect(item).height() >= 2 * metrics.height(), 5)

    def test_a_long_problem_is_read_whole_on_more_lines_in_both_lists(self):
        panel = self.convert(land(1), land(2, measured_area=500))
        self.click_row(panel, "2")
        self.assertTrue(self.wrapped(panel.detail_tree, panel.detail_tree.topLevelItem(0), 1))
        panel.tabs.setCurrentIndex(cgxml_panel.PROBLEMS_TAB)
        [row] = self.rows_of(self.group(panel, "Suprafața"))
        self.assertTrue(self.wrapped(panel.problems_tree, row, 2))

    def test_a_problem_takes_one_line_again_when_the_panel_is_widened(self):
        panel = self.convert(land(1), land(2, measured_area=500))
        panel.tabs.setCurrentIndex(cgxml_panel.PROBLEMS_TAB)
        [row] = self.rows_of(self.group(panel, "Suprafața"))
        tree = panel.problems_tree
        self.assertTrue(self.wrapped(tree, row, 2))
        # widened by the width of the text, which depends on the platform's font
        text = tree.fontMetrics().horizontalAdvance(row.text(2))
        window = self.iface.mainWindow()
        window.resize(window.width() + text, window.height())
        window.resizeDocks([panel], [panel.width() + text], Qt.Orientation.Horizontal)
        QApplication.processEvents()
        self.assertGreater(tree.columnWidth(2), text)
        one_line = 2 * tree.fontMetrics().height()
        self.assertTrue(helpers.wait(lambda: tree.visualItemRect(row).height() < one_line, 5))

    def test_a_problem_column_too_narrow_to_read_keeps_one_line_a_row(self):
        panel = self.convert(land(1), land(2, measured_area=500))
        panel.tabs.setCurrentIndex(cgxml_panel.PROBLEMS_TAB)
        [row] = self.rows_of(self.group(panel, "Suprafața"))
        tree = panel.problems_tree
        average = tree.fontMetrics().averageCharWidth()
        # squeezed, the column keeps about the header's default section size; how many
        # characters that holds depends on the platform's font, so the limit is set above it
        chars = 2 * tree.header().defaultSectionSize() // average
        with mock.patch.object(cgxml_panel, "WRAP_MIN_CHARS", chars):
            self.iface.mainWindow().resizeDocks([panel], [180], Qt.Orientation.Horizontal)
            QApplication.processEvents()
            self.assertLess(tree.columnWidth(2), chars * average)
            one_line = 2 * tree.fontMetrics().height()
            self.assertTrue(
                helpers.wait(lambda: tree.visualItemRect(row).height() < one_line, 5))

    def test_a_long_group_lists_its_problems_a_batch_at_a_time(self):
        with mock.patch.object(cgxml_panel, "TREE_LIMIT", 2):
            panel = self.convert(*(land(n, measured_area=500) for n in range(1, 6)))
            self.click_row(panel, "1")
            before = self.canvas.extent()
            group = self.group(panel, "Suprafața")
            self.assertEqual([row.text(0) for row in self.rows_of(group)],
                             ["ID 1", "ID 2", "Arată încă 2 probleme, din cele 3 rămase"])
            panel.problems_tree.itemClicked.emit(self.rows_of(group)[-1], 0)
            self.assertEqual([row.text(0) for row in self.rows_of(group)],
                             ["ID 1", "ID 2", "ID 3", "ID 4", "Arată încă 1 problemă"])
            # the keyboard reaches the rest too
            panel.problems_tree.setCurrentItem(self.rows_of(group)[-1])
            QTest.keyClick(panel.problems_tree, Qt.Key.Key_Return)
            self.assertEqual([row.text(0) for row in self.rows_of(group)],
                             ["ID 1", "ID 2", "ID 3", "ID 4", "ID 5"])
        self.assertEqual(self.canvas.extent(), before)
        self.assertEqual(panel.problems_tree.currentItem().text(0), "ID 5")

    def test_problems_are_copied_with_their_file(self):
        panel = self.convert(land(1), land(2, measured_area=500))
        tree = panel.problems_tree
        [row] = self.rows_of(self.group(panel, "Suprafața"))
        row.setSelected(True)
        [copy] = tree.actions()
        copy.trigger()
        self.assertEqual(QApplication.clipboard().text(),
                         f"ID 2\tImobil\t{AREA_500}\t2.cgxml\n")

    def test_overlaps_and_constructions_out_of_their_imobil_are_shown_where_they_are(self):
        corners = [(X0 + 315, Y0 + 5), (X0 + 325, Y0 + 5), (X0 + 328, Y0 + 15), (X0 + 315, Y0 + 15)]
        reaching_out = synthetic.Building(1, [corners])
        panel = self.convert(land(1), land(2, rings=[synthetic.square(X0 + 110, Y0, 20)]),
                             land(3, buildings=[reaching_out]))
        tree = panel.problems_tree
        self.assertEqual([tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())],
                         ["Imobile suprapuse (2)", "Construcții în afara imobilului (1)"])
        overlaps = self.rows_of(self.group(panel, "Imobile suprapuse"))
        self.assertEqual([row.text(0) for row in overlaps], ["ID 1", "ID 2"])
        panel.problems_tree.itemClicked.emit(overlaps[0], 0)
        # the imobil and the area where the two overlap
        self.assertEqual(self.outlined_areas(), [400.0, 200.0])
        self.assertEqual(self.map_centre(), (X0 + 115, Y0 + 10))
        [outside] = self.rows_of(self.group(panel, "Construcții în afara"))
        self.assertEqual((outside.text(0), outside.text(1)), ("ID 3", "C1"))
        with mock.patch.object(self.canvas, "flashGeometries") as flash:
            panel.problems_tree.itemClicked.emit(outside, 0)
        self.assertEqual(self.current_id(panel), "3")
        # the corner farthest out, marked, at the centre of the map and flashed
        self.assertEqual(self.marked_points(), [(X0 + 328, Y0 + 15)])
        self.assertEqual(self.map_centre(), (X0 + 328, Y0 + 15))
        [flashed] = flash.call_args.args[0]
        self.assertEqual(flashed.asPoint(), QgsPointXY(X0 + 328, Y0 + 15))

    def test_a_conversion_without_problems_says_so(self):
        panel = self.convert(land(1))
        self.assertEqual(panel.problems_tree.topLevelItem(0).text(0),
                         "Nicio problemă la conversie.")
        self.assertIn("1 imobil, fără probleme la conversie.", panel.summary.text())
        self.assertEqual(panel.tabs.tabText(cgxml_panel.PROBLEMS_TAB), "Probleme")


class LifecycleTests(PanelTest):

    def test_a_new_project_empties_and_hides_the_panel_and_its_outline(self):
        panel = self.convert(land(1))
        self.click_row(panel, "1")
        self.project.clear()
        self.assertFalse(panel.isUserVisible())
        self.assertIsNone(panel.inventory)
        self.assertTrue(self.nothing_drawn())
        self.assertEqual(panel.pages.currentIndex(), cgxml_panel.EMPTY_PAGE)

    def test_unloading_the_plugin_removes_the_panel_and_its_outline(self):
        self.convert(land(1))
        self.click_row(self.plugin._panel, "1")
        self.plugin.unload()
        self.assertTrue(self.nothing_drawn())
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(self.iface.mainWindow().findChildren(cgxml_panel.CgxmlPanel), [])

    def test_hidden_columns_stay_hidden_in_the_next_session(self):
        panel = self.convert(land(1))
        panel.table.horizontalHeader().setSectionHidden(cgxml_panel.OWNERS, True)
        self.plugin.unload()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.plugin = Cadex(self.iface)
        self.plugin.initGui()
        panel = self.convert(land(1), source="alta")
        self.assertTrue(panel.table.horizontalHeader().isSectionHidden(cgxml_panel.OWNERS))
        self.assertFalse(panel.table.horizontalHeader().isSectionHidden(cgxml_panel.ID))

    def test_the_menu_entry_shows_and_hides_the_panel_and_follows_it(self):
        action = self.plugin.panel_action
        self.assertFalse(action.isChecked())
        action.trigger()
        panel = self.plugin._panel
        self.assertEqual((panel.isUserVisible(), action.isChecked()), (True, True))
        self.assertEqual(panel.pages.currentIndex(), cgxml_panel.EMPTY_PAGE)
        # closed with its own button
        panel.close()
        self.assertFalse(action.isChecked())
        action.trigger()
        self.assertIs(self.plugin._panel, panel)
        self.assertTrue(panel.isUserVisible())
        action.trigger()
        self.assertFalse(panel.isUserVisible())

    def test_a_closed_panel_leaves_the_map_clear_and_outlines_its_imobil_again_on_opening(self):
        panel = self.convert(land(1), land(2))
        self.click_row(panel, "2")
        panel.close()
        self.assertTrue(self.nothing_drawn())
        self.plugin.panel_action.trigger()
        self.assertEqual(self.outlined_areas(), [400.0])
        # hidden from the menu entry
        self.plugin.panel_action.trigger()
        self.assertFalse(panel.isUserVisible())
        self.assertTrue(self.nothing_drawn())

    def test_a_panel_closed_after_a_conversion_reopens_with_its_imobile(self):
        panel = self.convert(land(1), land(2))
        panel.close()
        self.assertFalse(self.plugin.panel_action.isChecked())
        self.plugin._dialogs["convert_cgxml"].panel_btn.click()
        self.assertTrue(panel.isUserVisible())
        self.assertTrue(self.plugin.panel_action.isChecked())
        self.assertEqual(self.shown_ids(panel), ["1", "2"])

    def test_the_empty_panel_opens_the_conversion_window(self):
        self.plugin.panel_action.trigger()
        panel = self.plugin._panel
        self.assertFalse(panel.convert_btn.isHidden())
        panel.convert_btn.click()
        self.assertTrue(self.plugin._dialogs["convert_cgxml"].isVisible())

    def test_the_help_button_opens_the_help_at_the_conversion(self):
        panel = self.convert(land(1))
        [button] = [b for b in panel.findChildren(QToolButton)
                    if b.toolTip() == "Cum se folosește acest panou"]
        button.click()
        help_window = self.plugin._dialogs["open_help"]
        self.assertEqual(help_window.tools.currentItem().text(), "Conversie CGXML")


def tearDownModule():
    settings_service.reset_all()
    QgsProject.instance().clear()
    QgsApplication.processEvents()
    helpers.stop_qgis()


if __name__ == "__main__":
    helpers.main()
