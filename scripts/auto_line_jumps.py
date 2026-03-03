#!/usr/bin/env python3
"""Automatically detect crossing edges in a draw.io file and enable line jumps.

Usage:
  python3 auto_line_jumps.py <file.drawio.xml> [--no-backup]

Detects intersections between edge segments (including non-orthogonal lines)
and sets jumpStyle=arc on edges that cross other edges.
"""

import argparse
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from drawio_utils import parse_style, build_style_string


# ===== Geometry helpers =====================================================

def _cross(ox, oy, ax, ay, bx, by):
    """2D cross product of vectors OA and OB."""
    return (ax - ox) * (by - oy) - (ay - oy) * (bx - ox)


def _on_segment(px, py, qx, qy, rx, ry):
    """Check if point (rx, ry) lies on segment (px,py)-(qx,qy)."""
    return (min(px, qx) <= rx <= max(px, qx) and
            min(py, qy) <= ry <= max(py, qy))


def segments_intersect(p1, p2, p3, p4):
    """Check if segment p1-p2 intersects segment p3-p4 using cross products.

    Returns the intersection point (x, y) or None.
    Each point is (x, y).
    """
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = p3
    x4, y4 = p4

    d1 = _cross(x3, y3, x4, y4, x1, y1)
    d2 = _cross(x3, y3, x4, y4, x2, y2)
    d3 = _cross(x1, y1, x2, y2, x3, y3)
    d4 = _cross(x1, y1, x2, y2, x4, y4)

    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and \
       ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        # Proper intersection - compute point
        denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(denom) < 1e-10:
            return None
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
        ix = x1 + t * (x2 - x1)
        iy = y1 + t * (y2 - y1)
        return (ix, iy)

    # Collinear / touching cases
    if d1 == 0 and _on_segment(x3, y3, x4, y4, x1, y1):
        return (x1, y1)
    if d2 == 0 and _on_segment(x3, y3, x4, y4, x2, y2):
        return (x2, y2)
    if d3 == 0 and _on_segment(x1, y1, x2, y2, x3, y3):
        return (x3, y3)
    if d4 == 0 and _on_segment(x1, y1, x2, y2, x4, y4):
        return (x4, y4)

    return None


def near_endpoint(point, seg_start, seg_end, tolerance=5.0):
    """Check if point is near either endpoint of a segment."""
    px, py = point
    for ex, ey in (seg_start, seg_end):
        if abs(px - ex) <= tolerance and abs(py - ey) <= tolerance:
            return True
    return False


# ===== Edge segment extraction ==============================================

def extract_edge_segments(root):
    """Extract line segments for each edge from the draw.io XML.

    Returns a dict: edge_id -> list of ((x1,y1), (x2,y2)) segments.
    """
    # Build node geometry lookup (for source/target positions)
    node_centers = {}
    for obj in root.findall(".//UserObject"):
        cell = obj.find("mxCell")
        if cell is None:
            continue
        obj_id = obj.attrib.get("id", "")
        geom = cell.find("mxGeometry")
        if geom is not None:
            try:
                x = float(geom.attrib.get("x", 0) or 0)
                y = float(geom.attrib.get("y", 0) or 0)
                w = float(geom.attrib.get("width", 0) or 0)
                h = float(geom.attrib.get("height", 0) or 0)
                node_centers[obj_id] = (x + w / 2, y + h / 2)
            except ValueError:
                pass

    for cell in root.findall(".//mxCell"):
        cell_id = cell.attrib.get("id", "")
        if cell.attrib.get("vertex") == "1":
            geom = cell.find("mxGeometry")
            if geom is not None:
                try:
                    x = float(geom.attrib.get("x", 0) or 0)
                    y = float(geom.attrib.get("y", 0) or 0)
                    w = float(geom.attrib.get("width", 0) or 0)
                    h = float(geom.attrib.get("height", 0) or 0)
                    node_centers[cell_id] = (x + w / 2, y + h / 2)
                except ValueError:
                    pass

    edge_segments = {}

    for cell in root.findall(".//mxCell"):
        if cell.attrib.get("edge") != "1":
            continue

        edge_id = cell.attrib.get("id", "")
        source_id = cell.attrib.get("source", "")
        target_id = cell.attrib.get("target", "")

        geom = cell.find("mxGeometry")
        points = []

        # Start point
        if geom is not None:
            source_pt = geom.find("mxPoint[@as='sourcePoint']")
            if source_pt is not None:
                try:
                    points.append((float(source_pt.attrib.get("x", 0)),
                                   float(source_pt.attrib.get("y", 0))))
                except ValueError:
                    pass
        if not points and source_id in node_centers:
            points.append(node_centers[source_id])

        # Intermediate waypoints
        if geom is not None:
            arr = geom.find("Array[@as='points']")
            if arr is not None:
                for pt in arr.findall("mxPoint"):
                    try:
                        points.append((float(pt.attrib.get("x", 0)),
                                       float(pt.attrib.get("y", 0))))
                    except ValueError:
                        pass

        # End point
        if geom is not None:
            target_pt = geom.find("mxPoint[@as='targetPoint']")
            if target_pt is not None:
                try:
                    points.append((float(target_pt.attrib.get("x", 0)),
                                   float(target_pt.attrib.get("y", 0))))
                except ValueError:
                    pass
        if len(points) < 2 or (geom is not None and geom.find("mxPoint[@as='targetPoint']") is None):
            if target_id in node_centers:
                points.append(node_centers[target_id])

        # Build segments from consecutive points
        segments = []
        for i in range(len(points) - 1):
            segments.append((points[i], points[i + 1]))

        if segments:
            edge_segments[edge_id] = segments

    return edge_segments


# ===== Main logic ===========================================================

def find_crossing_edges(edge_segments: dict) -> set:
    """Find all edge IDs that have at least one crossing with another edge.

    Uses correct iteration that doesn't skip edges due to early break.
    """
    needs_jump = set()
    edge_ids = list(edge_segments.keys())

    for i in range(len(edge_ids)):
        e1 = edge_ids[i]
        for j in range(i + 1, len(edge_ids)):
            e2 = edge_ids[j]
            found = False
            for s1 in edge_segments[e1]:
                for s2 in edge_segments[e2]:
                    inter = segments_intersect(s1[0], s1[1], s2[0], s2[1])
                    if inter is not None:
                        # Filter out intersections near endpoints
                        if near_endpoint(inter, s1[0], s1[1]) and near_endpoint(inter, s2[0], s2[1]):
                            continue
                        needs_jump.add(e1)
                        needs_jump.add(e2)
                        found = True
                        break
                if found:
                    break

    return needs_jump


def apply_line_jumps(root, needs_jump: set) -> int:
    """Set jumpStyle=arc on edges that cross other edges.

    Returns the number of edges modified.
    """
    modified = 0
    for cell in root.findall(".//mxCell"):
        if cell.attrib.get("edge") != "1":
            continue
        edge_id = cell.attrib.get("id", "")
        if edge_id not in needs_jump:
            continue

        style_str = cell.attrib.get("style", "")
        style_dict = parse_style(style_str)

        if style_dict.get("jumpStyle") == "arc":
            continue

        style_dict["jumpStyle"] = "arc"
        style_dict["jumpSize"] = style_dict.get("jumpSize", "6")
        cell.attrib["style"] = build_style_string(style_dict)
        modified += 1

    return modified


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Detect crossing edges and enable line jumps."
    )
    parser.add_argument("file", type=Path, help="draw.io XML file")
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Skip creating a .bak backup file",
    )
    args = parser.parse_args()

    tree = ET.parse(args.file)
    root = tree.getroot()

    edge_segments = extract_edge_segments(root)
    if not edge_segments:
        print("No edges found.")
        return 0

    needs_jump = find_crossing_edges(edge_segments)
    if not needs_jump:
        print("No crossing edges detected.")
        return 0

    print(f"Detected {len(needs_jump)} edge(s) with crossings.")

    # Backup
    if not args.no_backup:
        backup_path = args.file.with_suffix(args.file.suffix + ".bak")
        shutil.copy2(args.file, backup_path)
        print(f"Backup saved to {backup_path}")

    modified = apply_line_jumps(root, needs_jump)
    tree.write(args.file, xml_declaration=True, encoding="utf-8")
    print(f"Applied jumpStyle=arc to {modified} edge(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
