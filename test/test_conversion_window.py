# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 RYXLAB SOFT TECH SRL (RyxLabs)
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Conversie CGXML window run again onto a result that is open in the project. Needs a
GUI QgsApplication; the offscreen platform works."""

import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import helpers
import synthetic

helpers.start_qgis(gui=True)

from qgis.core import QgsProject  # noqa: E402  # type: ignore

from cadex.dialogs.cgxml_dialog import CgxmlDialog  # noqa: E402
from cadex.services import cgxml_export, roles, settings_service  # noqa: E402


class LongTextTests(unittest.TestCase):
    """Excel holds at most 32,767 characters in a cell; a longer text is cut."""

    def setUp(self):
        settings_service.reset_all()
        QgsProject.instance().clear()
        self.addCleanup(QgsProject.instance().clear)
        self.tmp = tempfile.mkdtemp(prefix="cadex_conv_win_")
        self.addCleanup(helpers.remove_folder, self.tmp)

    def result_of(self, land):
        """(notes, warning flag) of the result window after converting land to Excel."""
        source = os.path.join(self.tmp, "livrare")
        synthetic.write(source, "1.cgxml", land)
        dialog = CgxmlDialog(iface=helpers.fake_iface())
        self.addCleanup(dialog.deleteLater)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("xlsx"))
        dialog.source.set_paths([source])
        dialog.source.refresh()
        helpers.count_files(dialog.source)
        dialog.output_row.set_path(os.path.join(self.tmp, "out"))
        dialog.base_edit.setText("rezultat")
        dialog.confirm = lambda *args, **kwargs: True
        shown = []
        dialog.show_result = lambda headline, **kwargs: shown.append(kwargs)
        started = []
        dialog.start_task = lambda task, message="": started.append(task)
        dialog._run()
        [task] = started
        dialog._on_finished(task.run(), task)
        [result] = shown
        return result["notes"], result["warning"]

    def test_the_result_names_the_cells_cut_to_the_length_of_an_excel_cell(self):
        owners = tuple(f"PROPRIETAR NUMARUL {n:05d}" for n in range(2000))
        notes, warning = self.result_of(synthetic.Land(
            rings=[synthetic.square(500000, 400000, 20)], cadgenno="1", owners=owners))
        self.assertIn("1 celulă din fișierul Excel a fost scurtată la 32.767 de caractere, cât "
                      "cuprinde o celulă Excel.", notes)
        self.assertTrue(warning)

    def test_a_result_whose_texts_fit_has_no_note_on_cut_cells(self):
        notes, warning = self.result_of(synthetic.Land(
            rings=[synthetic.square(500000, 400000, 20)], cadgenno="1"))
        self.assertFalse([note for note in notes if "scurtat" in note])
        self.assertFalse(warning)


class WindowTest(unittest.TestCase):
    """A window set to convert two imobile, each with a construcție, into a folder of its
    own."""

    def setUp(self):
        settings_service.reset_all()
        self.iface = helpers.fake_iface()
        self.project = QgsProject.instance()
        self.project.clear()
        self.addCleanup(self.project.clear)
        self.tmp = tempfile.mkdtemp(prefix="cadex_conv_win_")
        self.addCleanup(helpers.remove_folder, self.tmp)
        self.source = os.path.join(self.tmp, "livrare")
        for n in (1, 2):
            square = synthetic.square(500000 + 50 * n, 400000, 20)
            synthetic.write(self.source, f"{n}.cgxml", synthetic.Land(
                rings=[square], cadgenno=str(n), buildings=[synthetic.Building(
                    1, [synthetic.square(500005 + 50 * n, 400005, 5)])]))

    def window(self, fmt_key):
        dialog = CgxmlDialog(iface=self.iface)
        self.addCleanup(dialog.deleteLater)
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData(fmt_key))
        dialog.add_to_project.setChecked(True)
        dialog.source.set_paths([self.source])
        dialog.source.refresh()
        helpers.count_files(dialog.source)
        dialog.output_row.set_path(os.path.join(self.tmp, "out"))
        dialog.base_edit.setText("rezultat")
        dialog.confirm = lambda *args, **kwargs: True
        dialog.show_result = lambda headline, **kwargs: None
        dialog.fail = lambda message: None
        dialog.notice = lambda message: None
        return dialog

    @staticmethod
    def run_now(dialog, before=None):
        """Press Convertește and run the task at once; before(task) is called first."""
        started = []
        dialog.start_task = lambda task, message="": started.append(task)
        dialog._run()
        [task] = started
        if before is not None:
            before(task)
        ok = task.run()
        dialog._on_finished(ok, task)
        return ok, task

    def tree(self):
        """[(group, layer name, shown, file of the layer, its ID column)] of the project's
        layer tree, top to bottom."""
        rows = []
        for node in self.project.layerTreeRoot().findLayers():
            layer = node.layer()
            rows.append((node.parent().name(), layer.name(), node.itemVisibilityChecked(),
                         os.path.basename(layer.source().split("|")[0]),
                         roles.column_of(layer, "id")))
        return rows

    def placed(self):
        """[(path of its group, layer name)] of the project's layers, top to bottom."""
        rows = []
        for node in self.project.layerTreeRoot().findLayers():
            path, group = [], node.parent()
            while group.parent() is not None:
                path.insert(0, group.name())
                group = group.parent()
            rows.append(("/".join(path), node.layer().name()))
        return rows

    @staticmethod
    def move(node, group, index=-1):
        """Move a node of the layer tree into group, at index or last, as a drag does."""
        group.insertChildNode(index, node.clone())
        node.parent().removeChildNode(node)

    def add_layer(self, name, group, index=-1):
        layer = helpers.polygon_layer(name, [(helpers.square(500000, 400000, 10), [1])])
        self.project.addMapLayer(layer, False)
        group.insertLayer(index, layer)


class RerunTests(WindowTest):
    """A run onto files open in the project removes their layers first. When the run does
    not replace the files, the layers come back as they were."""

    def arranged(self, dialog):
        """The first result with a layer renamed, one hidden and another layer above them."""
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        root = self.project.layerTreeRoot()
        imobile, constructii = [node.layer() for node in root.findLayers()]
        imobile.setName("Imobile verificate")
        root.findLayer(constructii.id()).setItemVisibilityChecked(False)
        other = helpers.polygon_layer("Limite", [(helpers.square(500000, 400000, 10), [1])])
        self.project.addMapLayer(other)
        rows = self.tree()
        self.assertEqual([row[1] for row in rows],
                         ["Limite", "Imobile verificate", "Construcții rezultat"])
        return rows

    def test_a_run_that_fails_puts_the_layers_back_as_they_were(self):
        for fmt_key in ("gpkg", "shp"):
            with self.subTest(fmt=fmt_key):
                self.project.clear()
                dialog = self.window(fmt_key)
                before = self.arranged(dialog)
                refused = OSError(28, "No space left on device")
                with mock.patch.object(cgxml_export, "write_vector", side_effect=refused):
                    ok, _task = self.run_now(dialog)
                self.assertFalse(ok)
                self.assertEqual(self.tree(), before)

    def test_a_canceled_run_puts_the_layers_back_as_they_were(self):
        dialog = self.window("gpkg")
        before = self.arranged(dialog)
        ok, _task = self.run_now(dialog, before=lambda task: task.cancel())
        self.assertFalse(ok)
        self.assertEqual(self.tree(), before)

    def test_a_shapefile_result_that_was_drawn_is_replaced_by_the_next_run(self):
        from qgis.core import QgsMapRendererSequentialJob, QgsMapSettings  # type: ignore
        from qgis.PyQt.QtCore import QSize  # type: ignore
        dialog = self.window("shp")
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        results = [layer for layer in self.project.mapLayers().values()
                   if layer.providerType() == "ogr"]
        self.assertEqual(len(results), 2)
        # drawing the layers makes QGIS hold the Shapefiles open
        settings = QgsMapSettings()
        settings.setLayers(results)
        settings.setDestinationCrs(results[0].crs())
        settings.setExtent(results[0].extent())
        settings.setOutputSize(QSize(200, 200))
        job = QgsMapRendererSequentialJob(settings)
        job.start()
        job.waitForFinished()
        del job, results
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)

    def test_a_run_that_replaces_the_files_adds_its_own_layers_only(self):
        dialog = self.window("gpkg")
        self.arranged(dialog)
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        self.assertEqual(self.placed(), [("", "Limite"), ("rezultat", "Imobile rezultat"),
                                         ("rezultat", "Construcții rezultat")])

    def test_a_run_takes_the_place_of_the_layers_it_replaces_inside_the_groups_around_them(self):
        dialog = self.window("gpkg")
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        root = self.project.layerTreeRoot()
        works = root.addGroup("Lucrări")
        self.add_layer("Limite", works)
        result = root.findGroup("rezultat")
        result.setName("CGXML Sector 3")
        result.setExpanded(False)
        self.move(result, works.addGroup("Sector 3"))
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        self.assertEqual([node.name() for node in root.children()], ["Lucrări"])
        self.assertEqual(self.placed(), [
            ("Lucrări", "Limite"),
            ("Lucrări/Sector 3/CGXML Sector 3", "Imobile rezultat"),
            ("Lucrări/Sector 3/CGXML Sector 3", "Construcții rezultat")])
        self.assertFalse(root.findGroup("CGXML Sector 3").isExpanded())

    def test_a_run_whose_layers_were_taken_out_of_their_group_puts_its_group_in_their_place(self):
        dialog = self.window("gpkg")
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        root = self.project.layerTreeRoot()
        result = root.findGroup("rezultat")
        self.add_layer("Limite", root, 0)
        for node in result.children():
            self.move(node, root)
        root.removeChildNode(result)
        self.add_layer("Drumuri", root)
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        self.assertEqual([node.name() for node in root.children()],
                         ["Limite", "rezultat", "Drumuri"])
        self.assertEqual(self.placed(), [("", "Limite"), ("rezultat", "Imobile rezultat"),
                                         ("rezultat", "Construcții rezultat"), ("", "Drumuri")])

    def test_a_run_left_out_of_the_project_removes_the_group_it_empties_and_no_other(self):
        dialog = self.window("gpkg")
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        root = self.project.layerTreeRoot()
        self.move(root.findGroup("rezultat"), root.addGroup("Lucrări"))
        dialog.add_to_project.setChecked(False)
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        self.assertEqual(self.placed(), [])
        [works] = root.children()
        self.assertEqual((works.name(), works.children()), ("Lucrări", []))

    def other_project(self, task=None):
        """Clear the project as File > New does and add one layer to it."""
        self.project.clear()
        self.project.addMapLayer(helpers.polygon_layer(
            "Parcele B", [(helpers.square(500000, 400000, 10), [1])]))

    def test_a_run_that_fails_puts_no_layer_into_a_project_opened_meanwhile(self):
        dialog = self.window("gpkg")
        self.arranged(dialog)
        refused = OSError(28, "No space left on device")
        with mock.patch.object(cgxml_export, "write_vector", side_effect=refused):
            ok, _task = self.run_now(dialog, before=self.other_project)
        self.assertFalse(ok)
        self.assertEqual([row[1] for row in self.tree()], ["Parcele B"])

    def test_a_canceled_run_puts_no_layer_into_a_project_opened_meanwhile(self):
        dialog = self.window("gpkg")
        self.arranged(dialog)

        def meanwhile(task):
            self.other_project()
            task.cancel()
        ok, _task = self.run_now(dialog, before=meanwhile)
        self.assertFalse(ok)
        self.assertEqual([row[1] for row in self.tree()], ["Parcele B"])

    def test_a_run_stopped_by_unloading_the_plugin_puts_the_layers_back_as_they_were(self):
        dialog = self.window("gpkg")
        before = self.arranged(dialog)
        dialog.start_task = lambda task, message="": None
        dialog._run()
        self.assertEqual([row[1] for row in self.tree()], ["Limite"])
        # what the plugin does with each of its windows when it is unloaded
        dialog.dispose()
        self.assertEqual(self.tree(), before)

    def test_layers_put_back_on_unloading_come_back_after_the_run_has_moved_its_files(self):
        from cadex.services import tasks
        dialog = self.window("gpkg")
        self.arranged(dialog)
        # the run goes to the task manager, on a thread of its own
        del dialog.start_task
        moving, moved = threading.Event(), threading.Event()
        put_in_place = cgxml_export._put_in_place

        def slow(*args, **kwargs):
            moving.set()
            time.sleep(0.5)
            try:
                put_in_place(*args, **kwargs)
            finally:
                moved.set()
        put_back = dialog._put_back
        # whether the run had moved its files when each layer came back
        after_move = []
        dialog._put_back = lambda described: (after_move.append(moved.is_set()),
                                              put_back(described))
        with mock.patch.object(cgxml_export, "_put_in_place", slow):
            dialog._run()
            task = dialog._task
            self.assertTrue(helpers.wait(moving.is_set, 30))
            # what the plugin does with each of its windows when it is unloaded
            dialog.dispose()
            tasks.wait_for([task], 10)
        self.assertEqual(after_move, [True])


class DestinationWindowTests(WindowTest):
    """The construcții as a layer for each destinație: chosen in the window, added to the
    project in a group of their own, each in its color, and counted in the result."""

    def setUp(self):
        super().setUp()
        synthetic.write(self.source, "3.cgxml", synthetic.Land(
            rings=[synthetic.square(500150, 400000, 20)], cadgenno="3",
            buildings=[synthetic.Building(1, [synthetic.square(500155, 400005, 5)],
                                          destination="CA")]))

    def window(self, fmt_key, split=True):
        dialog = super().window(fmt_key)
        dialog.split_combo.setCurrentIndex(dialog.split_combo.findData(
            "uses" if split else "one"))
        return dialog

    def test_the_layers_of_the_destinations_are_a_group_in_their_colors(self):
        dialog = self.window("gpkg")
        shown = []
        dialog.show_result = lambda headline, **kwargs: shown.append(kwargs)
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        self.assertEqual([row[:2] for row in self.tree()], [
            ("rezultat", "Imobile rezultat"),
            ("Construcții", "CA - Construcții anexă rezultat"),
            ("Construcții", "CL - Construcții de locuințe rezultat")])
        colors = {layer.name(): layer.renderer().symbol().symbolLayer(0).strokeColor().name()
                  for layer in self.project.mapLayers().values()}
        self.assertEqual(colors["CA - Construcții anexă rezultat"], "#a55200")
        self.assertEqual(colors["CL - Construcții de locuințe rezultat"], "#003fff")
        for layer in self.project.mapLayers().values():
            self.assertEqual(roles.column_of(layer, "id"), "id")
        [result] = shown
        self.assertIn("Construcțiile sunt în câte un layer pentru fiecare destinație: "
                      "CA - Construcții anexă (1), CL - Construcții de locuințe (2).",
                      result["notes"])

    def test_a_run_of_destinations_asks_before_removing_the_one_layer_of_a_run_before(self):
        ok, task = self.run_now(self.window("shp", split=False))
        self.assertTrue(ok, task.error_msg)
        dialog = self.window("shp")
        asked = []
        dialog.confirm = lambda title, question, *args, **kwargs: asked.append(question) or True
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        self.assertTrue(any("rezultat_constructii.shp" in question for question in asked),
                        asked)
        out = os.path.join(self.tmp, "out")
        self.assertFalse(os.path.exists(os.path.join(out, "rezultat_constructii.shp")))
        self.assertEqual([row[1] for row in self.tree()], [
            "Imobile rezultat", "CA - Construcții anexă rezultat",
            "CL - Construcții de locuințe rezultat"])

    def test_a_run_that_replaces_its_files_names_its_group_as_theirs_was_named(self):
        dialog = self.window("gpkg")
        for _run in range(2):
            ok, task = self.run_now(dialog)
            self.assertTrue(ok, task.error_msg)
        self.assertEqual(
            [node.name() for node in self.project.layerTreeRoot().children()], ["rezultat"])
        self.assertEqual(self.placed(), [
            ("rezultat", "Imobile rezultat"),
            ("rezultat/Construcții", "CA - Construcții anexă rezultat"),
            ("rezultat/Construcții", "CL - Construcții de locuințe rezultat")])

    def test_a_group_that_holds_other_layers_too_takes_the_new_layers_before_them(self):
        dialog = self.window("gpkg")
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        self.add_layer("Limite", self.project.layerTreeRoot().findGroup("rezultat"))
        ok, task = self.run_now(dialog)
        self.assertTrue(ok, task.error_msg)
        self.assertEqual(self.placed(), [
            ("rezultat", "Imobile rezultat"),
            ("rezultat/Construcții", "CA - Construcții anexă rezultat"),
            ("rezultat/Construcții", "CL - Construcții de locuințe rezultat"),
            ("rezultat", "Limite")])

    def test_a_failed_run_puts_the_destinations_back_in_their_own_group(self):
        ok, task = self.run_now(self.window("gpkg"))
        self.assertTrue(ok, task.error_msg)
        other = self.window("gpkg")
        other.base_edit.setText("alta")
        ok, task = self.run_now(other)
        self.assertTrue(ok, task.error_msg)
        before = self.placed()
        refused = OSError(28, "No space left on device")
        with mock.patch.object(cgxml_export, "write_vector", side_effect=refused):
            ok, _task = self.run_now(self.window("gpkg"))
        self.assertFalse(ok)
        self.assertEqual(self.placed(), before)

    def test_the_window_names_the_files_of_the_destinations_before_the_run(self):
        dialog = self.window("shp")
        self.assertEqual(dialog.targets_label.text(), (
            "Se vor crea rezultat_imobile.shp și câte un fișier pentru fiecare destinație a "
            "construcțiilor, de exemplu rezultat_cl_constructii_de_locuinte.shp."))
        self.assertFalse(dialog.split_legend.isHidden())
        self.assertIn("CL - Construcții de locuințe", dialog.split_legend.text())

    def test_excel_has_no_layers_of_destinations_and_a_drawing_no_name_for_them(self):
        dialog = self.window("xlsx")
        self.assertFalse(dialog.split_combo.isEnabled())
        self.assertTrue(dialog.split_legend.isHidden())
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("dxf"))
        self.assertTrue(dialog.split_combo.isEnabled())
        self.assertFalse(dialog.name_constructii.isEnabled())
        dialog.split_combo.setCurrentIndex(dialog.split_combo.findData("one"))
        self.assertTrue(dialog.name_constructii.isEnabled())

    def test_an_imobile_layer_named_as_a_destination_is_refused(self):
        dialog = self.window("gpkg")
        warned = []
        dialog.warn = lambda message, widget=None: warned.append((message, widget))
        dialog.name_imobile.setText("CL Construcții de locuințe")
        dialog.start_task = lambda task, message="": self.fail("the run started")
        dialog._run()
        [(message, widget)] = warned
        self.assertIs(widget, dialog.name_imobile)
        self.assertIn("CL - Construcții de locuințe", message)


def tearDownModule():
    helpers.stop_qgis()


if __name__ == "__main__":
    helpers.main()
