# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 RYXLAB SOFT TECH SRL (RyxLabs)
# SPDX-License-Identifier: GPL-2.0-or-later
"""The construcții of a conversion as one layer for each destinație, named and colored as
CADex online names and colors them: "CL - Construcții de locuințe" in blue, a code of no known
destinație in violet, the construcții without one in "Construcții fără destinație"."""

import os
import re
import unicodedata
from dataclasses import dataclass

from . import codes
from .roles import normalize

# the colors of CADex online
COLORS = {"CL": "#003FFF", "CA": "#A55200", "CIE": "#7CA500", "CAS": "#00A5A5"}
OTHER_COLOR = "#7C52A5"
UNDETERMINED = "NEDETERMINAT"
# the code of the construcții without a destinație
NONE = "FARA_DESTINATIE"
# a code becomes part of file, table and drawing layer names
LONGEST = 20
_NOT_CODE = re.compile(r"[^A-Z0-9]+")
_NAMES = {UNDETERMINED: "Construcții cu destinație nedeterminată",
          NONE: "Construcții fără destinație"}
_OTHER = "Construcții cu altă destinație"


def plain(text) -> str:
    """text without diacritics, its case kept."""
    decomposed = unicodedata.normalize("NFD", str(text or ""))
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


@dataclass(frozen=True)
class Use:
    code: str
    # the name of its layer: "CL - Construcții de locuințe"
    title: str
    # "#rrggbb"
    color: str

    @property
    def cad_name(self) -> str:
        """The name of its layer in a DXF drawing, without diacritics: the format keeps a
        letter beyond ASCII as a code with a backslash, which some programs show as it is."""
        return plain(self.title)


def code_of(value) -> str:
    """The code of a destinație as it names layers and files, where CL and cl are one name: in
    capitals, without diacritics, with _ for anything but letters and digits, at most LONGEST
    long; NONE without a code."""
    code = _NOT_CODE.sub("_", plain(value).upper())[:LONGEST].strip("_")
    return code or NONE


def use_of(code) -> Use:
    """The Use of a code_of() code."""
    if code in _NAMES:
        title = _NAMES[code] if code == NONE else f"{code} - {_NAMES[code]}"
    else:
        title = f"{code} - {codes.BUILDINGDESTINATION.get(code, _OTHER)}"
    return Use(code, title, COLORS.get(code, OTHER_COLOR))


# the layers every conversion of a destinație known by name can give
KNOWN = tuple(use_of(code) for code in sorted(codes.BUILDINGDESTINATION) + [UNDETERMINED, NONE])


def split(records) -> list:
    """[(Use, its records)], in the order of the codes, the construcții without a destinație
    last."""
    groups = {}
    for record in records:
        groups.setdefault(code_of(record.get("destinatie")), []).append(record)
    return [(use_of(code), groups[code])
            for code in sorted(groups, key=lambda code: (code == NONE, code))]


def shapefile_name(base, use) -> str:
    return f"{base}_{normalize(use.title)}.shp"


def shapefiles(folder, base) -> list:
    """The Shapefiles in folder that a conversion named base wrote for a destinație: those of
    KNOWN and those of a code of no known destinație. Lists the folder; [] when it cannot."""
    known = {shapefile_name(base, use).lower() for use in KNOWN}
    # a code_of() code in lower case
    code = r"[a-z0-9](?:[a-z0-9_]{0,%d}[a-z0-9])?" % (LONGEST - 2)
    other = re.compile(re.escape(base.lower()) + "_" + code + "_"
                       + re.escape(normalize(_OTHER)) + r"\.shp")
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return [os.path.join(folder, name) for name in sorted(names)
            if name.lower() in known or other.fullmatch(name.lower())]
