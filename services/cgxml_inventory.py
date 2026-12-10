# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 RYXLAB SOFT TECH SRL (RyxLabs)
# SPDX-License-Identifier: GPL-2.0-or-later
"""The imobile of a conversion and the problems found during it, for the panel beside the map.
Built on the task's thread from the records and warnings of cgxml_export; holds no widget."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Tuple

from . import cgxml_reader
from .roles import fold

ERROR = "error"
WARNING = "warning"

# kinds besides those of cgxml_reader
UNREADABLE = "unreadable"   # a file that could not be read
OTHER = "other"             # a warning without a kind

# an error leaves the imobil, the construcție or the whole file out of the map, or is one
# eTerra refuses in a delivery (a cgxml_reader.Remark marked as an error)
ERRORS = frozenset((UNREADABLE, cgxml_reader.UNBUILT))

# the order of the kinds in a list of problems: errors first
KINDS = (UNREADABLE, cgxml_reader.UNBUILT, cgxml_reader.INVALID, cgxml_reader.OVERLAP,
         cgxml_reader.OUTSIDE, cgxml_reader.BUILDING_OVERLAP, cgxml_reader.AREA,
         cgxml_reader.DUPLICATE, cgxml_reader.NOT_A_NUMBER, cgxml_reader.UNLINKED, OTHER)

# what the element of a problem is called when it is the imobil or its file
ON_IMOBIL = "Imobil"
ON_FILE = "Fișier"

_WORD = re.compile(r"[0-9a-z]+")


def sort_key(text):
    """Natural order: "2" before "10", "C2" before "C10"."""
    return cgxml_reader._natural_key(text)


def search_words(text) -> list:
    """The words a search text is made of, without case and diacritics."""
    return _WORD.findall(fold(text))


@dataclass
class Problem:
    kind: str
    file: str
    text: str
    # the index of its imobil in Inventory.imobile, None for a file that could not be read
    imobil: Optional[int] = None
    # ON_IMOBIL, ON_FILE or the number of the construcție, "C1"
    element: str = ON_FILE
    # what the map shows besides the imobil, in Stereo 70: the area the problem is about, such
    # as the overlap of two outlines, else the outline of the construcție it is about; None
    # for a problem of the imobil or its file without such an area
    geometry: object = None
    # (x, y) in Stereo 70 of the place it names, None when it names none
    point: Optional[Tuple[float, float]] = None
    # one that eTerra refuses in a delivery
    error: bool = False

    @property
    def severity(self) -> str:
        return ERROR if self.error or self.kind in ERRORS else WARNING


@dataclass
class Imobil:
    file: str
    # its LANDID, which no column shows
    land: str
    # ID and IE as the file writes them
    id: str
    ie: str
    sector: Optional[int]
    tarla: str
    parcels: str
    # the measured area its file declares, m²
    area: Optional[float]
    owners: str
    buildings: int = 0
    # QgsGeometry in Stereo 70, None when the file gives no outline
    geometry: object = None
    # without geometry: True when the file has points from which none could be built
    has_points: bool = False
    # indexes into Inventory.problems
    problems: List[int] = field(default_factory=list)
    errors: int = 0
    warnings: int = 0
    # the words a search can start with
    words: Tuple[str, ...] = ()

    @property
    def title(self) -> str:
        """"ID 10188", "IE 50124" without an ID, the file without either."""
        if self.id:
            return f"ID {self.id}"
        if self.ie:
            return f"IE {self.ie}"
        return self.file

    def matches(self, words) -> bool:
        """Whether every one of words starts one of the imobil's own."""
        return all(any(own.startswith(word) for own in self.words) for word in words)


@dataclass
class Inventory:
    # the name of the run, as its files and its group of layers are named: "cgxml_livrare"
    name: str
    imobile: List[Imobil]
    problems: List[Problem]
    # files that could not be read
    unread: int = 0
    finished: datetime = field(default_factory=datetime.now)

    def flagged(self) -> int:
        """Imobile with at least one problem."""
        return sum(1 for imobil in self.imobile if imobil.problems)


def _words(record) -> tuple:
    words = set()
    for key in ("id_text", "ie_text", "nr_tarla", "nr_parcele", "propr", "fisier"):
        words.update(search_words(record.get(key)))
    # "T12" finds tarla 12, "S3" sector 3, as their DXF labels write them
    words.update("t" + word for word in search_words(record.get("nr_tarla")))
    if record.get("sector") is not None:
        words.add(f"s{record['sector']}")
    # "ID 10188" finds the imobil with that ID
    if record.get("id_text"):
        words.add("id")
    if record.get("ie_text"):
        words.add("ie")
    return tuple(sorted(words))


def build(imobile, constructii, errors, warnings, run_name="") -> Inventory:
    """The Inventory of a conversion: the finalized records of cgxml_export.read_all, each with
    its "_geometry", and the run's errors and warnings, [(file, message)]. A warning that is a
    cgxml_reader.Remark goes to the imobil or construcție it names; one about a whole file, or
    without a kind, goes to every imobil of its file."""
    entries = []
    by_land = {}
    by_file = defaultdict(list)
    for record in imobile:
        index = len(entries)
        entries.append(Imobil(
            file=record.get("fisier") or "", land=record.get("_land") or "",
            id=record.get("id_text") or "", ie=record.get("ie_text") or "",
            sector=record.get("sector"), tarla=record.get("nr_tarla") or "",
            parcels=record.get("nr_parcele") or "", area=record.get("sup_mas"),
            owners=record.get("propr") or "", geometry=record.get("_geometry"),
            has_points=bool(record.get("_has_points")), words=_words(record)))
        by_land[(entries[-1].file, entries[-1].land)] = index
        by_file[entries[-1].file].append(index)

    buildings = {}
    for record in constructii:
        owner = by_land.get((record.get("fisier") or "", record.get("_land") or ""))
        if owner is None:
            continue
        entries[owner].buildings += 1
        buildings[(record.get("fisier") or "", record.get("_building") or "")] = (
            owner, record.get("nr_constr") or "construcție", record.get("_geometry"))

    problems = []

    def add(problem):
        problems.append(problem)
        if problem.imobil is not None:
            entry = entries[problem.imobil]
            entry.problems.append(len(problems) - 1)
            if problem.severity == ERROR:
                entry.errors += 1
            else:
                entry.warnings += 1

    for name, text in errors:
        add(Problem(UNREADABLE, name, str(text)))
    for name, text in warnings:
        kind = getattr(text, "kind", OTHER)
        target = getattr(text, "target", None)
        point = getattr(text, "point", None)
        shape = getattr(text, "shape", None)
        error = getattr(text, "error", False)
        place = (name, target[1]) if target else None
        if target and target[0] == "L" and place in by_land:
            add(Problem(kind, name, str(text), by_land[place], ON_IMOBIL, shape, point, error))
        elif target and target[0] == "B" and place in buildings:
            owner, number, geometry = buildings[place]
            add(Problem(kind, name, str(text), owner, number,
                        shape if shape is not None else geometry, point, error))
        else:
            for index in by_file.get(name) or [None]:
                add(Problem(kind, name, str(text), index, ON_FILE, shape, point, error))
    return Inventory(run_name, entries, problems, unread=len(errors))
