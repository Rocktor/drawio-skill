#!/usr/bin/env python3
"""Shared utilities for draw.io XML processing.

Provides common parsing, normalization, and signature functions
used by extract, validate, and auto_line_jumps scripts.
"""

import re
import xml.etree.ElementTree as ET
from html import unescape
from pathlib import Path

FONT_SIZE_RE = re.compile(r"font-size:([0-9.]+)px")
FONT_SIZE_NAN_RE = re.compile(r"font-size:NaNpx")
TAG_STRIP_RE = re.compile(r"<[^>]+>")

USECASE_SHAPE_PREFIX = "stencil(jZFR"
ACTOR_SHAPE_PREFIX = "stencil(rZNB"

# ---------------------------------------------------------------------------
# Keys ignored during style normalization.
#
# These are "volatile" keys whose values change per-instance (position,
# routing, sizing of arrows) and should NOT be compared when grouping
# styles or validating against the template baseline.
# ---------------------------------------------------------------------------
VOLATILE_STYLE_KEYS = {
    "vsdxID",
    "points",
    "labelBackgroundColor",
    "startSize",
    "endSize",
    "exitX",
    "exitY",
    "exitDx",
    "exitDy",
    "exitPerimeter",
    "entryX",
    "entryY",
    "entryDx",
    "entryDy",
    "entryPerimeter",
}

# ---------------------------------------------------------------------------
# Signature key lists for different element types
# ---------------------------------------------------------------------------
NODE_SIG_KEYS = [
    "shape",
    "fillColor",
    "gradientColor",
    "strokeColor",
    "strokeWidth",
    "dashed",
    "dashPattern",
    "rounded",
    "whiteSpace",
    "html",
    "align",
    "verticalAlign",
    "overflow",
]

EDGE_SIG_KEYS = [
    "edgeStyle",
    "dashed",
    "startArrow",
    "endArrow",
    "startFill",
    "endFill",
    "startSize",
    "endSize",
    "strokeWidth",
    "strokeColor",
    "html",
]

EDGE_LABEL_SIG_KEYS = [
    "edgeStyle",
    "dashed",
    "startArrow",
    "endArrow",
    "startSize",
    "endSize",
    "strokeWidth",
    "align",
    "verticalAlign",
    "html",
    "labelBackgroundColor",
]

# ---------------------------------------------------------------------------
# Prefix -> allowed container background colors
# ---------------------------------------------------------------------------
PREFIX_COLOR_RULES = [
    ("MJ_BOSS_OA", {"#dbf5f5"}),
    ("MJ_BOSS_", {"#dbf5ff"}),
    ("MJ_ToB_", {"#fcf9ea"}),
    ("MJ_INT_", {"#fcf9ea"}),
    ("MJ_MID_", {"#fadcdb"}),
    ("MJ_MKT_", {"#d2d6f9"}),
    ("MJ_EX_", {"#e7ebed"}),
    ("EX_CHNL", {"#e7ebed"}),
]

CONTAINER_COLORS = {"#fcf9ea", "#fadcdb", "#dbf5ff", "#dbf5f5", "#d2d6f9", "#e7ebed"}

# ---------------------------------------------------------------------------
# Expected page-level settings (mxGraphModel attributes)
# ---------------------------------------------------------------------------
EXPECTED_PAGE_SETTINGS = {
    "pageWidth": "827",
    "pageHeight": "1169",
    "gridSize": "10",
    "grid": "1",
    "shadow": "0",
    "pageScale": "1",
}


# ===== Parsing helpers =====================================================

def parse_style(style: str) -> dict:
    """Parse a draw.io style attribute string into a dict."""
    data = {}
    if not style:
        return data
    for part in style.split(";"):
        if not part:
            continue
        if "=" in part:
            key, value = part.split("=", 1)
            data[key] = value
        else:
            data[part] = ""
    return data


def build_style_string(style_dict: dict) -> str:
    """Rebuild a draw.io style string from a dict."""
    parts = []
    for key, value in style_dict.items():
        if value == "":
            parts.append(key)
        else:
            parts.append(f"{key}={value}")
    return ";".join(parts) + ";"


def clean_label(label_html: str) -> str:
    """Strip HTML tags from a label and return plain text."""
    if not label_html:
        return ""
    return TAG_STRIP_RE.sub("", unescape(label_html)).strip()


def get_geometry(cell) -> dict:
    """Extract geometry (x, y, width, height) from an mxCell element."""
    geom = cell.find("mxGeometry") if cell is not None else None
    if geom is None:
        return {"x": "", "y": "", "width": "", "height": ""}
    return {
        "x": geom.attrib.get("x", ""),
        "y": geom.attrib.get("y", ""),
        "width": geom.attrib.get("width", ""),
        "height": geom.attrib.get("height", ""),
    }


def normalize_style(style_dict: dict) -> dict:
    """Remove volatile/layout keys for comparison and grouping."""
    return {k: v for k, v in style_dict.items() if k not in VOLATILE_STYLE_KEYS}


def style_signature(style_dict: dict, keys: list | None = None) -> tuple:
    """Create a hashable signature tuple from selected style keys.

    If *keys* is None, uses all keys present in *style_dict* (sorted).
    """
    if keys is None:
        keys = [
            "shape", "fillColor", "gradientColor", "strokeColor", "strokeWidth",
            "dashed", "dashPattern", "rounded", "whiteSpace", "html",
            "align", "verticalAlign", "overflow",
            "edgeStyle", "startArrow", "endArrow", "startFill", "endFill",
        ]
    return tuple((key, style_dict.get(key, "")) for key in keys if key in style_dict)


def should_check_size(style_dict: dict) -> bool:
    """Return True if the node is a usecase or actor shape whose size matters."""
    shape = style_dict.get("shape", "")
    return shape.startswith(USECASE_SHAPE_PREFIX) or shape.startswith(ACTOR_SHAPE_PREFIX)


def is_actor_shape(style_dict: dict) -> bool:
    """Return True if the node uses the Actor stencil."""
    return style_dict.get("shape", "").startswith(ACTOR_SHAPE_PREFIX)


def is_usecase_shape(style_dict: dict) -> bool:
    """Return True if the node uses the Use-Case stencil."""
    return style_dict.get("shape", "").startswith(USECASE_SHAPE_PREFIX)


# ===== XML extraction helpers ==============================================

def parse_drawio(path: Path):
    """Parse a draw.io XML file and return (root, model, all_cells) tuple."""
    root = ET.parse(path).getroot()
    model = root.find(".//mxGraphModel")
    return root, model


def extract_elements(root):
    """Extract nodes, edges, and edge_labels from a parsed draw.io XML tree.

    Returns (nodes, edge_labels, edges) where each is a list of dicts with
    normalized styles.
    """
    nodes = []
    edge_labels = []
    edges = []

    # Track parent relationships (mxCell parent attribute)
    parent_map = {}
    for cell in root.findall(".//mxCell"):
        cell_id = cell.attrib.get("id", "")
        parent_id = cell.attrib.get("parent", "")
        if cell_id:
            parent_map[cell_id] = parent_id

    # UserObject nodes
    for obj in root.findall(".//UserObject"):
        label_html = obj.attrib.get("label", "")
        label_text = clean_label(label_html)
        cell = obj.find("mxCell")
        if cell is None:
            continue
        raw_style = cell.attrib.get("style", "")
        style_dict = normalize_style(parse_style(raw_style))
        geom = get_geometry(cell)
        cell_id = obj.attrib.get("id", "")
        parent_id = cell.attrib.get("parent", "")
        if cell_id:
            parent_map[cell_id] = parent_id

        entry = {
            "id": cell_id,
            "label": label_text,
            "label_html": label_html,
            "style": style_dict,
            "raw_style": raw_style,
            "geometry": geom,
            "parent": parent_id,
        }
        if "edgeStyle" in style_dict:
            edge_labels.append(entry)
        else:
            nodes.append(entry)

    # mxCell vertices with value (not wrapped in UserObject)
    for cell in root.findall(".//mxCell"):
        if cell.attrib.get("vertex") == "1" and cell.attrib.get("value"):
            label_html = cell.attrib.get("value", "")
            label_text = clean_label(label_html)
            raw_style = cell.attrib.get("style", "")
            style_dict = normalize_style(parse_style(raw_style))
            geom = get_geometry(cell)
            cell_id = cell.attrib.get("id", "")
            parent_id = cell.attrib.get("parent", "")
            if cell_id:
                parent_map[cell_id] = parent_id
            nodes.append({
                "id": cell_id,
                "label": label_text,
                "label_html": label_html,
                "style": style_dict,
                "raw_style": raw_style,
                "geometry": geom,
                "parent": parent_id,
            })

    # edges
    for cell in root.findall(".//mxCell"):
        if cell.attrib.get("edge") == "1":
            raw_style = cell.attrib.get("style", "")
            style_dict = normalize_style(parse_style(raw_style))
            cell_id = cell.attrib.get("id", "")
            parent_id = cell.attrib.get("parent", "")
            if cell_id:
                parent_map[cell_id] = parent_id
            edges.append({
                "id": cell_id,
                "source": cell.attrib.get("source", ""),
                "target": cell.attrib.get("target", ""),
                "style": style_dict,
                "raw_style": raw_style,
                "parent": parent_id,
            })

    return nodes, edge_labels, edges, parent_map
