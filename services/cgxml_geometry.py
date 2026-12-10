# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 RYXLAB SOFT TECH SRL (RyxLabs)
# SPDX-License-Identifier: GPL-2.0-or-later
"""The geometry checks of Conversie CGXML, by the rules of Verificare Topologică: outlines that
are invalid or in several parts, imobile that overlap, construcții outside their imobil and
construcții that overlap. Each problem is a cgxml_reader.Remark about its imobil or
construcție. An overlap is reported on each of the two, and once when both are construcții of
the same imobil. Gaps and unsnapped points are left to Verificare Topologică, which checks
whole sectors."""

from dataclasses import dataclass, field
from typing import Dict, List

from qgis.core import Qgis, QgsGeometry  # type: ignore

from . import fmt, topology_check_service as topology
from .cgxml_reader import BUILDING_OVERLAP, INVALID, OUTSIDE, OVERLAP, Remark

# the kinds of problem these checks find
KINDS = (INVALID, OVERLAP, OUTSIDE, BUILDING_OVERLAP)


def _never():
    return False


@dataclass
class Checked:
    # [(file, Remark)]
    remarks: List[tuple] = field(default_factory=list)
    # kind -> problems found, an overlap counted once for its two sides; an outline in several
    # parts that GEOS also finds invalid counts once
    counts: Dict[str, int] = field(default_factory=dict)


def label_of(record) -> str:
    """How an imobil is named in the texts, as Verificare Topologică names one read from a CGXML
    file: its ID, else "IE <its IE>", else its file."""
    if record.get("id_text"):
        return record["id_text"]
    if record.get("ie_text"):
        return f"IE {record['ie_text']}"
    return record.get("fisier") or ""


def copy_key(record):
    """What makes two records one imobil in two files, as cgxml_export.read_all reports them:
    the UAT and the ID, else the IE without an ID; None without either."""
    uat = record.get("uat_siruta") or ""
    if record.get("id") is not None:
        return (uat, "ID", record["id"])
    if record.get("ie") is not None:
        return (uat, "IE", record["ie"])
    return None


def _sentence(text) -> str:
    """A sentence of Verificare Topologică as a remark: without its capital and final stop."""
    text = text.rstrip(".")
    return text[:1].lower() + text[1:]


def _xy(geometry):
    """(x, y) of a point geometry, else of a point inside the polygon; None for an empty one."""
    if geometry is None or geometry.isEmpty():
        return None
    if geometry.type() != Qgis.GeometryType.Point:
        geometry = geometry.pointOnSurface()
        if geometry.isEmpty():
            return None
    point = geometry.asPoint()
    return point.x(), point.y()


def outline_problems(geometry) -> list:
    """[(reason, (x, y) or None)] of an outline that Generare CG refuses: one in several parts,
    which it reads as one polygon whose later rings are holes, and one GEOS finds invalid."""
    found = []
    parts = geometry.constGet().partCount()
    if parts > 1:
        stray = QgsGeometry(geometry.constGet().geometryN(1).clone())
        found.append((f"conturul are {fmt.count(parts, 'parte', 'părți')} separate",
                      _xy(stray)))
    invalid = topology.validity_problem(geometry)
    if invalid is not None:
        reason, where = invalid
        found.append((reason, _xy(where)))
    return found


def check(imobile, constructii, stop=_never, progress=None) -> Checked:
    """The geometry problems of the finalized records of a conversion, each with its
    "_geometry". A construcție is checked against the imobil of its file; one whose imobil
    has no geometry is checked only for its outline. progress receives 0 to 1."""
    report = progress or (lambda _share: None)
    result = Checked(counts={kind: 0 for kind in KINDS})
    labels = {(r.get("fisier"), r.get("_land")): label_of(r) for r in imobile}

    parcels, parcel_records, index_of = [], [], {}
    for record in imobile:
        if record.get("_geometry") is None:
            continue
        index_of[(record.get("fisier"), record.get("_land"))] = len(parcels)
        parcels.append(topology.Parcel(label_of(record),
                                       topology.normalize_sector(record.get("sector")),
                                       record["_geometry"]))
        parcel_records.append(record)
    buildings, building_records = [], []
    for record in constructii:
        if record.get("_geometry") is None:
            continue
        place = (record.get("fisier"), record.get("_land"))
        own = index_of.get(place)
        number = record.get("nr_constr") or ""
        buildings.append(topology.Building(
            f"{labels.get(place, '')} {number}".strip() or "construcție", record["_geometry"],
            parcel=own, sector=parcels[own].sector if own is not None else None))
        building_records.append(record)

    def tell(record, target, text, kind, point=None, shape=None, error=True):
        result.remarks.append((record.get("fisier") or "", Remark(
            text, kind, target, point, shape, error)))

    def on_imobil(n, *args, **kwargs):
        tell(parcel_records[n], ("L", parcel_records[n].get("_land")), *args, **kwargs)

    def on_building(n, *args, **kwargs):
        tell(building_records[n], ("B", building_records[n].get("_building")), *args,
             **kwargs)

    # outlines
    for items, records, say in ((parcels, parcel_records, on_imobil),
                                (buildings, building_records, on_building)):
        for n, item in enumerate(items):
            if stop():
                return result
            problems = outline_problems(item.geometry)
            if not problems:
                continue
            result.counts[INVALID] += 1
            number = records[n].get("nr_constr") if items is buildings else None
            whose = "imobilului" if items is parcels else (
                f"construcției {number}" if number else "construcției")
            for reason, point in problems:
                say(n, f"geometria {whose} este invalidă: {reason}", INVALID, point=point)
    report(0.1)

    # an imobil in two files is reported as such; its copies cover each other
    keys = [copy_key(record) for record in parcel_records]

    def copies(i, j):
        return i != j and keys[i] is not None and keys[i] == keys[j]

    coverage = topology.Coverage(parcels)
    for finding in topology.check_overlaps(coverage, stop=stop,
                                           progress=lambda share: report(0.1 + 0.6 * share)):
        if copies(finding.first, finding.second):
            continue
        result.counts[OVERLAP] += 1
        text = _sentence(finding.detail)
        for n in (finding.first, finding.second):
            on_imobil(n, text, OVERLAP, shape=finding.geometry,
                      error=finding.severity == topology.ERROR)
    if stop():
        return result
    report(0.7)

    placed = [n for n, building in enumerate(buildings) if building.parcel is not None]
    for finding in topology.check_buildings([buildings[n] for n in placed], coverage,
                                            stop=stop):
        n = placed[finding.first]
        if finding.kind == topology.BUILDING_OVERLAP:
            m = placed[finding.second]
            if copies(buildings[n].parcel, buildings[m].parcel):
                continue
            result.counts[BUILDING_OVERLAP] += 1
            text = _sentence(finding.detail)
            # reported once per imobil: the text names both construcții
            same = buildings[n].parcel == buildings[m].parcel
            for k in (n,) if same else (n, m):
                on_building(k, text, BUILDING_OVERLAP, shape=finding.geometry)
        elif finding.kind == topology.BUILDING_OUTSIDE:
            result.counts[OUTSIDE] += 1
            # the vertex that is out of the imobil by the distance in the text; when a side
            # crosses the limit with every vertex inside, the marker goes on the part outside
            where = finding.point if finding.point is not None else finding.geometry
            on_building(n, _sentence(finding.detail), OUTSIDE, point=_xy(where))
        elif finding.kind in (topology.BUILDING_ELSEWHERE, topology.BUILDING_ALONE):
            # the whole construcție is the problem: the panel outlines it
            result.counts[OUTSIDE] += 1
            on_building(n, _sentence(finding.detail), OUTSIDE)
    report(1.0)
    return result


def summary_note(counts) -> str:
    """The sentence for the result window: what the checks found, or that they found
    nothing."""
    parts = []
    for kind, one, many in (
            (INVALID, "contur invalid", "contururi invalide"),
            (OVERLAP, "suprapunere între imobile", "suprapuneri între imobile"),
            (OUTSIDE, "construcție care nu stă în imobilul ei",
             "construcții care nu stau în imobilul lor"),
            (BUILDING_OVERLAP, "suprapunere între construcții",
             "suprapuneri între construcții")):
        if counts.get(kind):
            parts.append(fmt.count(counts[kind], one, many))
    if not parts:
        return "Verificarea geometriei nu a găsit probleme."
    listed = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} și {parts[-1]}"
    return f"Verificarea geometriei a găsit {listed}."
