# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 RYXLAB SOFT TECH SRL (RyxLabs)
# SPDX-License-Identifier: GPL-2.0-or-later
"""DXF output of Conversie CGXML: a closed polyline per ring and labels inside each polygon.
write() goes through GDAL's DXF driver."""

import colorsys
import heapq
import math
import os
import re
from contextlib import ExitStack, contextmanager

# label text heights in drawing units (metres in Stereo 70)
MAX_TEXT_HEIGHT = 2.5
MIN_TEXT_HEIGHT = 0.3
LINE_SPACING = 1.5  # times the text height
# polygons at least this much longer than wide get the label along their main axis
ROTATE_ASPECT = 2.0
# polylabel precision as a share of the polygon's shorter side, so it scales with the size
POLYLABEL_PRECISION = 0.01
# polylabel refines at most this many cells after the initial grid. Along a long strip a
# whole line of points lies equally far from the edges, and refining all of them to the
# precision takes up to 25,000 cells on real parcels.
POLYLABEL_MAX_CELLS = 2000
# the most cells the initial grid has along the polygon's longer side
POLYLABEL_GRID = 500


def _signed_distance(x, y, rings):
    """Distance to the nearest edge, positive inside the polygon, negative outside."""
    inside = False
    best = math.inf
    # written out in one loop: polylabel calls this thousands of times per polygon
    for ring in rings:
        ax, ay = ring[-1]
        for bx, by in ring:
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
            dx, dy = bx - ax, by - ay
            px, py = x - ax, y - ay
            length = dx * dx + dy * dy
            if length:
                t = (px * dx + py * dy) / length
                if t >= 1:
                    px, py = x - bx, y - by
                elif t > 0:
                    px -= t * dx
                    py -= t * dy
            squared = px * px + py * py
            if squared < best:
                best = squared
            ax, ay = bx, by
    distance = math.sqrt(best)
    return distance if inside else -distance


def _scanline_point(rings, min_y, max_y):
    """A point inside the polygon, as GEOS's pointOnSurface finds it: the middle of the
    widest stretch inside the polygon along a horizontal line that passes near the middle of
    its height and through no vertex. None when the line crosses no edge."""
    middle = (min_y + max_y) / 2.0
    low, high = min_y, max_y
    for ring in rings:
        for _x, y in ring:
            if low < y <= middle:
                low = y
            elif middle < y < high:
                high = y
    y = (low + high) / 2.0
    crossings = []
    for ring in rings:
        ax, ay = ring[-1]
        for bx, by in ring:
            if (ay > y) != (by > y):
                crossings.append(ax + (y - ay) * (bx - ax) / (by - ay))
            ax, ay = bx, by
    crossings.sort()
    stretches = list(zip(crossings[0::2], crossings[1::2]))
    if not stretches:
        return None
    left, right = max(stretches, key=lambda s: s[1] - s[0])
    return ((left + right) / 2.0, y)


def _clearance(x, y, rings, obstacles):
    """Distance to the nearest edge of the polygon or of an obstacle, positive inside the
    polygon and outside every obstacle, negative elsewhere."""
    distance = _signed_distance(x, y, rings)
    for polygon in obstacles:
        distance = min(distance, -_signed_distance(x, y, polygon))
    return distance


def pole_of_inaccessibility(rings, precision=POLYLABEL_PRECISION, obstacles=()):
    """The inner point farthest from the edges (polylabel), within the precision or as near
    as POLYLABEL_MAX_CELLS allows. Unlike the centroid, it is always inside the polygon: the
    search starts from a point on a scan line inside it and only moves to a point farther
    from the edges. The point also stays out of the obstacles, polygons given as lists of
    rings."""
    exterior = rings[0]
    xs = [p[0] for p in exterior]
    ys = [p[1] for p in exterior]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    size = min(max_x - min_x, max_y - min_y)
    if size <= 0:
        return (sum(xs) / len(xs), sum(ys) / len(ys))
    tolerance = size * precision

    counter = 0

    def cell(cx, cy, h):
        nonlocal counter
        d = _clearance(cx, cy, rings, obstacles)
        counter += 1
        # best possible distance within the cell, negated for the min-heap
        return (-(d + h * math.sqrt(2)), counter, cx, cy, h, d)

    # square cells as wide as the shorter side, but at least 1/POLYLABEL_GRID of the longer
    # side, so a very thin polygon starts from at most POLYLABEL_GRID cells along it
    side = max(size, max(max_x - min_x, max_y - min_y) / POLYLABEL_GRID)
    half = side / 2.0
    queue = []
    x = min_x
    while x < max_x:
        y = min_y
        while y < max_y:
            heapq.heappush(queue, cell(x + half, y + half, half))
            y += side
        x += side

    starts = [cell(sum(xs) / len(xs), sum(ys) / len(ys), 0)]
    inside = _scanline_point(rings, min_y, max_y)
    if inside is not None:
        starts.append(cell(inside[0], inside[1], 0))
    best = max(starts + queue, key=lambda c: c[5])
    limit = counter + POLYLABEL_MAX_CELLS
    while queue and counter < limit:
        item = heapq.heappop(queue)
        if item[5] > best[5]:
            best = item
        if -item[0] - best[5] <= tolerance:
            continue
        h = item[4] / 2.0
        for dx in (-h, h):
            for dy in (-h, h):
                heapq.heappush(queue, cell(item[2] + dx, item[3] + dy, h))
    return (best[2], best[3])


def main_axis_angle(ring):
    """Angle of the ring's main axis, -90 to 90 degrees (principal component)."""
    n = len(ring)
    if n < 3:
        return 0.0
    cx = sum(p[0] for p in ring) / n
    cy = sum(p[1] for p in ring) / n
    xx = sum((p[0] - cx) ** 2 for p in ring) / n
    yy = sum((p[1] - cy) ** 2 for p in ring) / n
    xy = sum((p[0] - cx) * (p[1] - cy) for p in ring) / n
    if xx == yy and xy == 0:
        return 0.0
    return math.degrees(0.5 * math.atan2(2 * xy, xx - yy))


def extent_along(ring, angle_deg):
    """(length, width) of the ring along and across the axis."""
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    along = [p[0] * ca + p[1] * sa for p in ring]
    across = [-p[0] * sa + p[1] * ca for p in ring]
    return max(along) - min(along), max(across) - min(across)


def label_layout(lines, rings, obstacles=(), max_height=MAX_TEXT_HEIGHT):
    """(x, y, text height, rotation) of a label whose lines fit inside the polygon. The label
    goes to the part of the polygon the obstacles leave free, when they leave any; its height
    comes from the whole polygon, at most max_height."""
    exterior = rings[0]
    angle = main_axis_angle(exterior)
    length, width = extent_along(exterior, angle)
    if width <= 0 or length / width < ROTATE_ASPECT:
        angle = 0.0
        length, width = extent_along(exterior, 0.0)
    longest = max((len(line) for line in lines), default=1) or 1
    # 0.6: typical character width to height ratio of the default DXF font
    by_length = (length * 0.8) / (longest * 0.6)
    by_width = (width * 0.75) / (len(lines) * LINE_SPACING)
    height = max(min(by_length, by_width, max_height), MIN_TEXT_HEIGHT)
    if obstacles:
        x, y = pole_of_inaccessibility(rings, obstacles=obstacles)
        if _clearance(x, y, rings, obstacles) > 0:
            return x, y, height, angle
    x, y = pole_of_inaccessibility(rings)
    return x, y, height, angle


_NAMED_COLORS = {1: (255, 0, 0), 2: (255, 255, 0), 3: (0, 255, 0), 4: (0, 255, 255),
                 5: (0, 0, 255), 6: (255, 0, 255), 7: (255, 255, 255), 8: (128, 128, 128),
                 9: (192, 192, 192)}


def _index_rgb(index) -> tuple:
    """(r, g, b) of an AutoCAD Color Index: 1 to 9 named; 10 to 249 in 24 hues 15 degrees
    apart, each in five brightnesses, fully and half saturated; 250 to 255 greys."""
    if index in _NAMED_COLORS:
        return _NAMED_COLORS[index]
    if index >= 250:
        grey = (51, 91, 132, 173, 214, 255)[index - 250]
        return grey, grey, grey
    hue = (index // 10 - 1) * 15 / 360.0
    value = (255, 204, 153, 127, 76)[index % 10 // 2]
    saturation = 0.5 if index % 2 else 1.0
    return tuple(int(value * c) for c in colorsys.hsv_to_rgb(hue, saturation, 1.0))


_INDEX_COLORS = [(index, _index_rgb(index)) for index in range(1, 256)]


def color_index(rgb: str) -> int:
    """The AutoCAD Color Index of "#rrggbb" as AutoCAD sets it beside a true color: the nearest
    color, the lowest index of equally near ones. A program without true color shows it."""
    value = int(rgb.lstrip("#"), 16)
    wanted = (value >> 16, value >> 8 & 0xFF, value & 0xFF)
    return min(_INDEX_COLORS,
               key=lambda item: (sum((a - b) ** 2 for a, b in zip(item[1], wanted)),
                                 item[0]))[0]


def cad_layer_name(text: str) -> str:
    """ASCII upper case layer name without the characters DXF forbids."""
    from .roles import fold
    cleaned = "".join(c if (c.isascii() and c.isalnum()) or c in "-_" else "_"
                      for c in fold(text).upper())
    return cleaned.strip("_") or "LAYER"


def _never():
    return False


# a TrueType font of every Windows, with the Romanian letters; a CAD program without it
# draws the labels in its own default font
LABEL_FONT = "Arial"

_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
# GDAL's writer escapes neither brace, and MTEXT reads a pair of them as a group, not as text
_BRACES = str.maketrans("{}", "()")


def label_text(text) -> str:
    """text as one line of a label: line breaks and tabs become a space, braces become
    parentheses, and a character outside the 16-bit range, which GDAL's writer splits in
    two, becomes '?'."""
    text = _CONTROL.sub(" ", str(text)).translate(_BRACES)
    return "".join(c if ord(c) <= 0xFFFF else "?" for c in text).strip()


def _label_style(text, height, angle) -> str:
    """The OGR style string of a label centred on its point (anchor 5), its height in ground
    units. text is a label_text()."""
    quoted = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'LABEL(f:"{LABEL_FONT}",t:"{quoted}",s:{height:.4f}g,a:{angle:.4f},p:5)'


def _pairs(text) -> list:
    """The (group code, value) pairs of the text of a DXF, each code without its spaces."""
    lines = text.split("\n")
    return [(lines[i].strip(), lines[i + 1]) for i in range(0, len(lines) - 1, 2)]


def _settings(pairs, colors, bounds) -> list:
    """pairs, those of a drawing up to its entities, with the color of each layer named in
    colors, {name: (color index, "#rrggbb" or None)}, the metre as the unit of the drawing and
    the opening view on bounds, (min x, min y, max x, max y) or None."""
    result = []
    table = record = name = None
    for index, (code, value) in enumerate(pairs):
        if code == "0":
            record, name = value, None
            if value == "TABLE" and index + 1 < len(pairs):
                table = pairs[index + 1][1]
            elif value == "ENDTAB":
                table = None
        elif table == "LAYER" and record == "LAYER" and code == "2":
            name = value
        elif table == "LAYER" and record == "LAYER" and code == "420" and name in colors:
            # dropped: a layer with a true color gets it again after its index, below
            continue
        elif table == "LAYER" and record == "LAYER" and code == "62" and name in colors:
            color, rgb = colors[name]
            value = f"{color:6d}"
            if rgb:
                # true color; a CAD program that does not read it uses the index
                result += [(code, value), ("420", str(int(rgb.lstrip("#"), 16)))]
                continue
        elif table == "VPORT" and record == "VPORT" and bounds is not None:
            min_x, min_y, max_x, max_y = bounds
            # the drawing opens on the data instead of the origin
            value = {"12": repr((min_x + max_x) / 2.0), "22": repr((min_y + max_y) / 2.0),
                     "40": repr(max(max_x - min_x, max_y - min_y, 1.0) * 1.05)}.get(code, value)
        elif code == "70" and index and pairs[index - 1] == ("9", "$INSUNITS"):
            # 6 is the metre
            value = "     6"
        result.append((code, value))
    return result


def _bounds(groups):
    """(min x, min y, max x, max y) of every ring of the groups' records, None without one."""
    points = [point for _layer, _color, records, *_label in groups for record in records
              for part in record.get("rings") or [] for ring in part for point in ring]
    if not points:
        return None
    xs = [x for x, _y in points]
    ys = [y for _x, y in points]
    return min(xs), min(ys), max(xs), max(ys)


@contextmanager
def _exceptions(*modules):
    """GDAL errors as exceptions on this thread, whatever the rest of QGIS has chosen; gdal
    and ogr each keep their own switch. A GDAL older than 3.7 has none: there a failed call
    returns None or an error code, unless exceptions are on for the whole process."""
    with ExitStack() as stack:
        for module in modules:
            manager = getattr(module, "ExceptionMgr", None)
            if manager is not None:
                stack.enter_context(manager(useExceptions=True))
        yield


def write(path, groups, stop=_never, progress=None) -> bool:
    """Write the DXF. groups: [(cad layer, (color index, "#rrggbb"), records, label_fn)], each
    record with its "rings" parts; label_fn(record) returns the label lines. A group may end
    with label options: {"obstacles": function of a record returning the polygons its label
    must avoid, "max_height": the largest text height of its label}. The outlines of a group
    take the color of their layer, and its labels go on the layer TEXT_<cad layer>. progress
    receives 0 to 1 while the records are drawn. Returns False, leaving no file at path, when
    stop() turns true. Raises OSError, with path as its file name, when the drawing cannot be
    written."""
    from osgeo import gdal, ogr

    # the operating system's own reason when the file cannot be created
    with open(path, "wb"):
        pass
    # two groups given the same layer name share the layer, in the color of the first
    colors = {}
    for layer, color, *_rest in groups:
        colors.setdefault(layer, color)
    for layer in list(colors):
        colors.setdefault(f"TEXT_{layer}", (7, None))
    complete = False
    try:
        with _exceptions(gdal, ogr):
            source = ogr.GetDriverByName("DXF").CreateDataSource(path)
            if source is None:
                raise OSError(None, gdal.GetLastErrorMsg() or "DXF", path)
            drawn = _draw(ogr, source, groups, stop, progress)
            # closing writes the file: GDAL joins its header, the entities and its trailer
            gdal.ErrorReset()
            source = None
            if gdal.GetLastErrorType() >= gdal.CE_Failure:
                raise OSError(None, gdal.GetLastErrorMsg(), path)
            if drawn:
                _finish(path, colors, _bounds(groups))
            complete = drawn
    except RuntimeError as error:
        raise OSError(None, str(error), path) from error
    finally:
        for leftover in (f"{path}.tmp",) + (() if complete else (path,)):
            if os.path.exists(leftover):
                os.remove(leftover)
    return complete


# the entities section; what comes before it is the header and the tables of the drawing
_ENTITIES = re.compile(rb"\n *0\r?\nSECTION\r?\n *2\r?\nENTITIES\r?\n")
# GDAL writes the flags of an LWPOLYLINE (group 70) before its vertex count (group 90), and
# AutoCAD reads the closed flag only after the count: it draws such a polyline open
_FLAGS_THEN_COUNT = re.compile(
    rb"(\n *100\r?\nAcDbPolyline\r?\n)( *70\r?\n[^\r\n]*\r?\n)( *90\r?\n[^\r\n]*\r?\n)")
# the text of an MTEXT: GDAL writes it in pieces of _TEXT_PIECE characters (group 3) and the
# rest (group 1), each space as \~, a space that does not break the line. A CAD program
# searching for "ID 1001" with an ordinary space does not find "ID\~1001".
_MTEXT_TEXT = re.compile(rb"(?<=\n)((?:  3\n[^\n]*\n)*)  1\n([^\n]*)\n")
_TEXT_PIECE = 250
# an escaped backslash is a pair, matched first so that the tilde of "\\~" stays a tilde
_SPACE_CODE = re.compile(rb"\\\\|\\~")


def _finish(path, colors, bounds):
    """Set in the DXF GDAL wrote at path what its writer leaves at their defaults: the color of
    each layer named in colors, {name: (color index, "#rrggbb" or None)}, the metre as the
    unit, the opening view on bounds, the vertex count of each polyline before its flags and
    ordinary spaces in the labels."""
    with open(path, "rb") as fp:
        data = fp.read()
    entities = _ENTITIES.search(data)
    split = entities.start() + 1 if entities else 0
    head = _settings(_pairs(data[:split].decode("latin-1")), colors, bounds)
    body = _FLAGS_THEN_COUNT.sub(rb"\1\3\2", data[split:])
    body = _MTEXT_TEXT.sub(_ordinary_spaces, body)
    with open(path, "wb") as fp:
        fp.write("".join(f"{code:>3}\n{value}\n" for code, value in head).encode("latin-1"))
        fp.write(body)


def _ordinary_spaces(match) -> bytes:
    """The text groups of an _MTEXT_TEXT match with ordinary spaces, in pieces as GDAL writes
    them."""
    text = b"".join(re.findall(rb"  3\n([^\n]*)\n", match.group(1))) + match.group(2)
    if b"\\~" not in text:
        return match.group()
    text = _SPACE_CODE.sub(lambda code: b" " if code.group() == b"\\~" else code.group(), text)
    cut = (len(text) - 1) // _TEXT_PIECE * _TEXT_PIECE
    pieces = [b"  3\n" + text[i:i + _TEXT_PIECE] + b"\n" for i in range(0, cut, _TEXT_PIECE)]
    return b"".join(pieces) + b"  1\n" + text[cut:] + b"\n"


def _draw(ogr, source, groups, stop, progress) -> bool:
    """Add the rings and labels of the groups to the data source. False when stop() turned
    true."""
    layer = source.CreateLayer("entities")
    definition = layer.GetLayerDefn()

    def add(name, geometry, style=None):
        feature = ogr.Feature(definition)
        feature.SetField("Layer", name)
        feature.SetGeometryDirectly(geometry)
        if style:
            feature.SetStyleString(style)
        if layer.CreateFeature(feature) != 0:
            raise RuntimeError(f"CreateFeature: {name}")

    total = max(sum(len(records) for _layer, _color, records, *_label in groups), 1)
    done = 0
    for cad_layer, _color, records, label_fn, *options in groups:
        options = options[0] if options else {}
        obstacles_of = options.get("obstacles")
        max_height = options.get("max_height", MAX_TEXT_HEIGHT)
        text_layer = f"TEXT_{cad_layer}"
        for record in records:
            if stop():
                return False
            done += 1
            if progress is not None:
                progress(done / total)
            parts = record.get("rings") or []
            if not parts:
                continue
            for part in parts:
                for ring in part:
                    # a linear ring becomes a closed polyline of these points; a polygon
                    # would become a hatch
                    outline = ogr.Geometry(ogr.wkbLinearRing)
                    for x, y in ring:
                        outline.AddPoint_2D(x, y)
                    add(cad_layer, outline)
            lines = [line for line in map(label_text, label_fn(record)) if line]
            if not lines:
                continue
            # the label goes in the largest part, which organize_rings puts first
            obstacles = obstacles_of(record) if obstacles_of is not None else ()
            x, y, height, angle = label_layout(lines, parts[0], obstacles, max_height)
            spacing = height * LINE_SPACING
            rad = math.radians(angle + 90)
            nx, ny = math.cos(rad), math.sin(rad)
            top = (len(lines) - 1) * spacing / 2.0
            for i, line in enumerate(lines):
                offset = top - i * spacing
                point = ogr.Geometry(ogr.wkbPoint)
                point.AddPoint_2D(x + nx * offset, y + ny * offset)
                add(text_layer, point, _label_style(line, height, angle))
    return not stop()
