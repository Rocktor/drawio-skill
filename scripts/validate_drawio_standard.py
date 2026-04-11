#!/usr/bin/env python3
"""Validate a draw.io XML file against the usecase template standard.

Usage:
  python3 validate_drawio_standard.py <file.drawio.xml> [--template path] [--strict] [--fix]
"""

import argparse
import copy
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from drawio_utils import (
    ACTOR_SHAPE_PREFIX,
    CONTAINER_COLORS,
    EDGE_LABEL_SIG_KEYS,
    EDGE_SIG_KEYS,
    EXPECTED_PAGE_SETTINGS,
    FONT_SIZE_RE,
    FONT_SIZE_NAN_RE,
    NODE_SIG_KEYS,
    PREFIX_COLOR_RULES,
    USECASE_SHAPE_PREFIX,
    build_style_string,
    clean_label,
    extract_elements,
    get_geometry,
    is_actor_shape,
    is_usecase_shape,
    normalize_style,
    parse_drawio,
    parse_style,
    should_check_size,
    style_signature,
)

# ---------------------------------------------------------------------------
# Violation severity levels
# ---------------------------------------------------------------------------
ERROR = "ERROR"
WARNING = "WARNING"


class Violation:
    """A single validation violation."""

    __slots__ = ("severity", "kind", "label", "node_id", "expected", "actual", "fix_hint")

    def __init__(self, severity, kind, label, node_id, expected="", actual="", fix_hint=""):
        self.severity = severity
        self.kind = kind
        self.label = label
        self.node_id = node_id
        self.expected = expected
        self.actual = actual
        self.fix_hint = fix_hint

    def __repr__(self):
        return f"Violation({self.severity}, {self.kind}, {self.node_id})"


# ===== Template baseline extraction ========================================

def extract_template_baseline(template_path: Path):
    root, model = parse_drawio(template_path)
    nodes, edge_labels, edges, parent_map = extract_elements(root)

    node_signatures = set()
    node_sizes = defaultdict(set)
    edge_signatures = set()
    edge_label_signatures = set()
    font_sizes = set()

    for node in nodes:
        sig = style_signature(node["style"], NODE_SIG_KEYS)
        node_signatures.add(sig)
        geom = node["geometry"]
        if geom.get("width") or geom.get("height"):
            node_sizes[sig].add((geom.get("width", ""), geom.get("height", "")))
        sizes = FONT_SIZE_RE.findall(node.get("label_html", ""))
        for size in sizes:
            font_sizes.add(size)

    for label in edge_labels:
        sig = style_signature(label["style"], EDGE_LABEL_SIG_KEYS)
        edge_label_signatures.add(sig)
        sizes = FONT_SIZE_RE.findall(label.get("label_html", ""))
        for size in sizes:
            font_sizes.add(size)

    for edge in edges:
        sig = style_signature(edge["style"], EDGE_SIG_KEYS)
        edge_signatures.add(sig)

    return {
        "node_signatures": node_signatures,
        "node_sizes": node_sizes,
        "edge_signatures": edge_signatures,
        "edge_label_signatures": edge_label_signatures,
        "font_sizes": font_sizes,
    }


# ===== Container helpers ===================================================

def extract_containers(nodes):
    containers = []
    for node in nodes:
        style = node["style"]
        fill = style.get("fillColor", "").lower()
        if fill in CONTAINER_COLORS:
            geom = node["geometry"]
            try:
                x = float(geom.get("x", 0) or 0)
                y = float(geom.get("y", 0) or 0)
                w = float(geom.get("width", 0) or 0)
                h = float(geom.get("height", 0) or 0)
            except ValueError:
                continue
            if w and h:
                containers.append({"fill": fill, "geom": (x, y, w, h)})
    return containers


def pick_container(containers, point):
    px, py = point
    matches = []
    for container in containers:
        x, y, w, h = container["geom"]
        if x <= px <= x + w and y <= py <= y + h:
            matches.append((w * h, container["fill"]))
    if not matches:
        return None
    matches.sort(key=lambda item: item[0])
    return matches[0][1]


# ===== Connectivity helpers ================================================

def build_connectivity(edges, nodes, parent_map):
    """Build sets of node IDs that have at least one edge connection.

    Also expands connectivity to group members: if any member of a group
    is connected, all members of that group are considered connected.
    """
    connected_ids = set()
    edge_source_target = []
    for edge in edges:
        src = edge.get("source", "")
        tgt = edge.get("target", "")
        if src:
            connected_ids.add(src)
        if tgt:
            connected_ids.add(tgt)
        edge_source_target.append((src, tgt))

    # Build reverse map: parent -> children
    children_of = {}
    for child_id, par_id in parent_map.items():
        if par_id not in ("", "0", "1"):
            children_of.setdefault(par_id, set()).add(child_id)

    # Expand: if any group member is connected, mark all siblings + parent
    expanded = set(connected_ids)
    for par_id, children in children_of.items():
        group_ids = children | {par_id}
        if group_ids & connected_ids:
            expanded |= group_ids

    return expanded, edge_source_target


# ===== Validation ==========================================================

def validate(target_path: Path, template_path: Path, *, strict: bool = False):
    """Run all validation checks and return a list of Violation objects."""
    baseline = extract_template_baseline(template_path)
    root, model = parse_drawio(target_path)
    nodes, edge_labels, edges, parent_map = extract_elements(root)
    containers = extract_containers(nodes)
    connected_ids, edge_pairs = build_connectivity(edges, nodes, parent_map)

    violations = []

    # --- Page settings check ---
    if model is not None:
        for key, expected in EXPECTED_PAGE_SETTINGS.items():
            actual = model.attrib.get(key)
            if actual is not None and actual != expected:
                violations.append(Violation(
                    ERROR, "page-settings", key, "mxGraphModel",
                    expected=f"{key}={expected}",
                    actual=f"{key}={actual}",
                    fix_hint=f"Set {key} to {expected}",
                ))

    # --- Node checks ---
    all_node_ids = {n["id"] for n in nodes}
    actor_ids = set()
    usecase_ids = set()

    for node in nodes:
        node_id = node["id"]
        style = node["style"]
        label = node.get("label", "")

        # Identify actor / usecase nodes
        if is_actor_shape(style):
            actor_ids.add(node_id)
        if is_usecase_shape(style):
            usecase_ids.add(node_id)

        # Style signature check
        sig = style_signature(style, NODE_SIG_KEYS)
        if sig not in baseline["node_signatures"]:
            sig_diff = _format_sig_diff(sig, baseline["node_signatures"])
            violations.append(Violation(
                ERROR, "node-style", label, node_id,
                expected="template whitelist",
                actual=sig_diff,
                fix_hint="Use format painter from template",
            ))
        else:
            # Size check for usecase/actor shapes
            if should_check_size(style):
                allowed_sizes = baseline["node_sizes"].get(sig, set())
                geom = node["geometry"]
                size = (geom.get("width", ""), geom.get("height", ""))
                if allowed_sizes and size not in allowed_sizes:
                    expected_str = " or ".join(f"{w}x{h}" for w, h in sorted(allowed_sizes))
                    violations.append(Violation(
                        ERROR, "node-size", label, node_id,
                        expected=expected_str,
                        actual=f"{size[0]}x{size[1]}",
                        fix_hint=f"Resize to {expected_str}",
                    ))

        # Font size check (fixed: no longer reports font-missing when no inline style)
        label_html = node.get("label_html", "")
        label_text = node.get("label", "")
        if label_text:
            # Check for NaN font sizes first
            if FONT_SIZE_NAN_RE.search(label_html):
                violations.append(Violation(
                    ERROR, "font-size-nan", label_text, node_id,
                    expected="valid font size",
                    actual="NaNpx",
                    fix_hint="Change NaN to 15px",
                ))
            sizes_found = FONT_SIZE_RE.findall(label_html)
            # Only check explicitly set font sizes; missing = default (OK)
            for size in sizes_found:
                if size not in baseline["font_sizes"]:
                    closest = _find_closest_font_size(size, baseline["font_sizes"])
                    violations.append(Violation(
                        ERROR, "font-size", label_text, node_id,
                        expected=f"one of {sorted(baseline['font_sizes'])}",
                        actual=f"{size}px",
                        fix_hint=f"Change to {closest}px" if closest else "",
                    ))

        # Prefix-color check
        if label_text:
            for prefix, allowed_colors in PREFIX_COLOR_RULES:
                if label_text.startswith(prefix):
                    geom = node["geometry"]
                    try:
                        x = float(geom.get("x", 0) or 0)
                        y = float(geom.get("y", 0) or 0)
                        w = float(geom.get("width", 0) or 0)
                        h = float(geom.get("height", 0) or 0)
                    except ValueError:
                        violations.append(Violation(
                            ERROR, "prefix-color", label_text, node_id,
                            expected=str(allowed_colors),
                            actual="invalid-geometry",
                        ))
                        break
                    center = (x + w / 2, y + h / 2)
                    fill = pick_container(containers, center)
                    if fill not in allowed_colors:
                        violations.append(Violation(
                            ERROR, "prefix-color", label_text, node_id,
                            expected=str(allowed_colors),
                            actual=str(fill),
                            fix_hint=f"Move to container with background {sorted(allowed_colors)[0]}",
                        ))
                    break

    # --- Structural checks ---

    # Actor must have at least one edge (skip icon-only actors with empty labels)
    for actor_id in actor_ids:
        if actor_id not in connected_ids:
            actor_label = _find_label(nodes, actor_id)
            # Skip icon-only actor shapes (no label) — they're grouped with a
            # label sibling and the group-level connectivity is what matters
            if not actor_label:
                continue
            violations.append(Violation(
                ERROR, "actor-no-edge", actor_label, actor_id,
                expected="at least 1 edge",
                actual="0 edges",
                fix_hint="Draw a connector from this actor to a use case",
            ))

    # Isolated usecase nodes (no edges)
    for uc_id in usecase_ids:
        if uc_id not in connected_ids:
            uc_label = _find_label(nodes, uc_id)
            violations.append(Violation(
                ERROR, "isolated-node", uc_label, uc_id,
                expected="at least 1 edge",
                actual="0 edges",
                fix_hint="Connect this use case to an actor or another use case",
            ))

    # Actor grouping check: actor icon (26x33) should share parent with a text label
    for node in nodes:
        if is_actor_shape(node["style"]):
            parent = node.get("parent", "")
            # A properly grouped actor has a parent that is a group (not root "1")
            if parent in ("", "0", "1"):
                violations.append(Violation(
                    WARNING, "actor-not-grouped", node.get("label", ""), node["id"],
                    expected="grouped with label",
                    actual=f"parent={parent}",
                    fix_hint="Select actor icon + label -> Right click -> Group",
                ))

    # --- Naming convention (WARNING, only with --strict) ---
    if strict:
        for uc_id in usecase_ids:
            uc_label = _find_label(nodes, uc_id)
            if uc_label and not _is_chinese_verb_phrase(uc_label):
                violations.append(Violation(
                    WARNING, "naming-convention", uc_label, uc_id,
                    expected="Chinese verb-object phrase",
                    actual=uc_label,
                    fix_hint="Rename to a verb-object phrase (e.g. '录入客户信息')",
                ))

    # --- Edge label checks ---
    for label in edge_labels:
        sig = style_signature(label["style"], EDGE_LABEL_SIG_KEYS)
        if sig not in baseline["edge_label_signatures"]:
            sig_diff = _format_sig_diff(sig, baseline["edge_label_signatures"])
            violations.append(Violation(
                ERROR, "edge-label-style", label["label"], label["id"],
                expected="template whitelist",
                actual=sig_diff,
                fix_hint="Use format painter from template edge label",
            ))

        label_html = label.get("label_html", "")
        label_text = label.get("label", "")
        if label_text:
            sizes_found = FONT_SIZE_RE.findall(label_html)
            for size in sizes_found:
                if size not in baseline["font_sizes"]:
                    closest = _find_closest_font_size(size, baseline["font_sizes"])
                    violations.append(Violation(
                        ERROR, "font-size", label_text, label["id"],
                        expected=f"one of {sorted(baseline['font_sizes'])}",
                        actual=f"{size}px",
                        fix_hint=f"Change to {closest}px" if closest else "",
                    ))

    # --- Edge checks ---
    for edge in edges:
        sig = style_signature(edge["style"], EDGE_SIG_KEYS)
        if sig not in baseline["edge_signatures"]:
            sig_diff = _format_sig_diff(sig, baseline["edge_signatures"])
            violations.append(Violation(
                ERROR, "edge-style", edge["id"], edge["id"],
                expected="template whitelist",
                actual=sig_diff,
                fix_hint="Use format painter from template edge",
            ))

    return violations


# ===== Auto-fix =============================================================

FIXABLE_KINDS = {"node-size", "font-size", "font-size-nan", "page-settings"}


def apply_fixes(target_path: Path, template_path: Path, violations: list[Violation]) -> tuple[list[str], list[Violation]]:
    """Apply automatic fixes to the target file for fixable violations.

    Returns (fixed_messages, remaining_violations).
    """
    tree = ET.parse(target_path)
    root = tree.getroot()
    baseline = extract_template_baseline(template_path)
    fixed = []
    remaining = []

    # Index elements by id for quick lookup
    cell_by_id = {}
    for obj in root.findall(".//UserObject"):
        obj_id = obj.attrib.get("id", "")
        cell = obj.find("mxCell")
        if obj_id and cell is not None:
            cell_by_id[obj_id] = ("UserObject", obj, cell)
    for cell in root.findall(".//mxCell"):
        cell_id = cell.attrib.get("id", "")
        if cell_id and cell_id not in cell_by_id:
            cell_by_id[cell_id] = ("mxCell", cell, cell)

    model = root.find(".//mxGraphModel")

    for v in violations:
        if v.kind == "page-settings" and model is not None:
            key = v.label
            expected = EXPECTED_PAGE_SETTINGS.get(key, "")
            old_val = model.attrib.get(key, "")
            if expected:
                model.attrib[key] = expected
                fixed.append(f"[{v.kind}] {key}: {old_val} -> {expected}")
                continue

        elif v.kind == "node-size" and v.node_id in cell_by_id:
            elem_type, elem, cell = cell_by_id[v.node_id]
            geom = cell.find("mxGeometry")
            if geom is not None:
                # Pick first allowed size
                style_dict = normalize_style(parse_style(cell.attrib.get("style", "")))
                sig = style_signature(style_dict, NODE_SIG_KEYS)
                allowed = baseline["node_sizes"].get(sig, set())
                if allowed:
                    target_size = sorted(allowed)[0]
                    old_w = geom.attrib.get("width", "")
                    old_h = geom.attrib.get("height", "")
                    geom.attrib["width"] = target_size[0]
                    geom.attrib["height"] = target_size[1]
                    fixed.append(f"[{v.kind}] {v.node_id} ({v.label}): {old_w}x{old_h} -> {target_size[0]}x{target_size[1]}")
                    continue

        elif v.kind == "font-size-nan" and v.node_id in cell_by_id:
            elem_type, elem, cell = cell_by_id[v.node_id]
            if elem_type == "UserObject":
                old_html = elem.attrib.get("label", "")
                new_html = old_html.replace("font-size:NaNpx", "font-size:15px")
                if new_html != old_html:
                    elem.attrib["label"] = new_html
                    fixed.append(f"[{v.kind}] {v.node_id} ({v.label}): NaNpx -> 15px")
                    continue
            else:
                old_html = cell.attrib.get("value", "")
                new_html = old_html.replace("font-size:NaNpx", "font-size:15px")
                if new_html != old_html:
                    cell.attrib["value"] = new_html
                    fixed.append(f"[{v.kind}] {v.node_id} ({v.label}): NaNpx -> 15px")
                    continue

        elif v.kind == "font-size" and v.node_id in cell_by_id:
            elem_type, elem, cell = cell_by_id[v.node_id]
            # Skip font-size fix for Actor nodes — they use 12px inline labels
            raw_style = cell.attrib.get("style", "")
            if ACTOR_SHAPE_PREFIX in raw_style:
                remaining.append(v)
                continue
            # Fix inline font-size in label HTML
            old_size = v.actual.replace("px", "")
            closest = _find_closest_font_size(old_size, baseline["font_sizes"])
            if closest:
                if elem_type == "UserObject":
                    old_html = elem.attrib.get("label", "")
                    new_html = old_html.replace(f"font-size:{old_size}px", f"font-size:{closest}px")
                    if new_html != old_html:
                        elem.attrib["label"] = new_html
                        fixed.append(f"[{v.kind}] {v.node_id} ({v.label}): {old_size}px -> {closest}px")
                        continue
                else:
                    old_html = cell.attrib.get("value", "")
                    new_html = old_html.replace(f"font-size:{old_size}px", f"font-size:{closest}px")
                    if new_html != old_html:
                        cell.attrib["value"] = new_html
                        fixed.append(f"[{v.kind}] {v.node_id} ({v.label}): {old_size}px -> {closest}px")
                        continue

        remaining.append(v)

    if fixed:
        tree.write(target_path, xml_declaration=True, encoding="utf-8")

    return fixed, remaining


# ===== Helpers ==============================================================

def _find_label(nodes, node_id):
    for n in nodes:
        if n["id"] == node_id:
            return n.get("label", "")
    return ""


def _find_closest_font_size(size_str, allowed_sizes):
    """Find the closest allowed font size to the given size."""
    try:
        target = float(size_str)
    except ValueError:
        return None
    if not allowed_sizes:
        return None
    closest = min(allowed_sizes, key=lambda s: abs(float(s) - target))
    return closest


def _format_sig_diff(sig, allowed_sigs):
    """Format a signature difference for readable output."""
    sig_dict = {k: v for k, v in sig}
    diffs = []
    for k, v in sig_dict.items():
        if v:
            diffs.append(f"{k}={v}")
    return ", ".join(diffs) if diffs else str(sig)


def _is_chinese_verb_phrase(text: str) -> bool:
    """Heuristic check: text should contain Chinese characters and
    look like a verb-object phrase (at least 2 Chinese chars)."""
    chinese_chars = re.findall(r"[\u4e00-\u9fff]", text)
    return len(chinese_chars) >= 2


# ===== Output formatting ===================================================

def format_violations(violations: list[Violation], strict: bool = False) -> str:
    """Format violations into a readable report."""
    if not violations:
        return "OK: style validation passed"

    errors = [v for v in violations if v.severity == ERROR]
    warnings = [v for v in violations if v.severity == WARNING]

    lines = []

    total = len(errors) + (len(warnings) if strict else 0)
    if total > 0:
        lines.append(f"FAIL: {total} issue(s) found")
    else:
        lines.append("OK: style validation passed (with warnings)")

    if errors:
        lines.append("")
        lines.append(f"--- ERRORS ({len(errors)}) ---")
        for v in errors:
            lines.append("")
            lines.append(f"[{v.kind}] id={v.node_id} label=\"{v.label}\"")
            if v.expected:
                lines.append(f"  expected: {v.expected}")
            if v.actual:
                lines.append(f"  actual:   {v.actual}")
            if v.fix_hint:
                lines.append(f"  fix:      {v.fix_hint}")

    if warnings:
        lines.append("")
        lines.append(f"--- WARNINGS ({len(warnings)}) ---")
        for v in warnings:
            lines.append("")
            lines.append(f"[{v.kind}] id={v.node_id} label=\"{v.label}\"")
            if v.expected:
                lines.append(f"  expected: {v.expected}")
            if v.actual:
                lines.append(f"  actual:   {v.actual}")
            if v.fix_hint:
                lines.append(f"  fix:      {v.fix_hint}")

    return "\n".join(lines)


def format_fix_report(fixed_msgs: list[str], remaining: list[Violation]) -> str:
    """Format the auto-fix report."""
    lines = []
    if fixed_msgs:
        lines.append(f"AUTO-FIXED: {len(fixed_msgs)} issue(s)")
        for msg in fixed_msgs:
            lines.append(f"  {msg}")
    if remaining:
        lines.append("")
        lines.append(f"REMAINING: {len(remaining)} issue(s) (need manual fix)")
        for v in remaining:
            lines.append(f"  [{v.kind}] {v.node_id}: {v.label}")
            if v.fix_hint:
                lines.append(f"    hint: {v.fix_hint}")
    if not fixed_msgs and not remaining:
        lines.append("Nothing to fix.")
    return "\n".join(lines)


# ===== Main =================================================================

def main() -> int:
    parser = argparse.ArgumentParser(description="Validate draw.io XML against template.")
    parser.add_argument("file", type=Path, help="Target draw.io XML file")
    parser.add_argument(
        "--template",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "assets" / "usecase-template.drawio.xml",
        help="Template draw.io XML file",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as errors (also enables naming-convention check)",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="Automatically fix fixable violations (node-size, font-size, page-settings)",
    )
    args = parser.parse_args()

    violations = validate(args.file, args.template, strict=args.strict)

    # Detect Visio-imported file
    try:
        _raw = args.file.read_text(encoding="utf-8", errors="ignore")
        if "vsdxID" in _raw:
            print("NOTE: This file was imported from Visio (.vsdx). "
                  "Semantic colors and direct-line edges are preserved as-is.")
    except Exception:
        pass

    if args.fix:
        # Backup: use .bak.orig for first-ever backup, never overwrite it
        orig_backup = args.file.with_suffix(args.file.suffix + ".bak.orig")
        backup_path = args.file.with_suffix(args.file.suffix + ".bak")
        if not orig_backup.exists():
            shutil.copy2(args.file, orig_backup)
            print(f"Original backup saved to {orig_backup}")
        shutil.copy2(args.file, backup_path)
        print(f"Backup saved to {backup_path}")

        fixable = [v for v in violations if v.kind in FIXABLE_KINDS]
        non_fixable = [v for v in violations if v.kind not in FIXABLE_KINDS]

        if fixable:
            fixed_msgs, still_broken = apply_fixes(args.file, args.template, fixable)
            remaining = non_fixable + still_broken
            print(format_fix_report(fixed_msgs, remaining))

            # Re-validate to confirm
            re_violations = validate(args.file, args.template, strict=args.strict)
            if re_violations:
                errors = [v for v in re_violations if v.severity == ERROR]
                warnings = [v for v in re_violations if v.severity == WARNING]
                error_count = len(errors) + (len(warnings) if args.strict else 0)
                if error_count > 0:
                    print(f"\nPost-fix validation: {error_count} issue(s) remain")
                    return 1
            print("\nPost-fix validation: OK")
            return 0
        else:
            print("No auto-fixable violations found.")
            print(format_violations(violations, strict=args.strict))
            errors = [v for v in violations if v.severity == ERROR]
            return 1 if errors else 0

    # Normal validation mode
    print(format_violations(violations, strict=args.strict))

    errors = [v for v in violations if v.severity == ERROR]
    warnings = [v for v in violations if v.severity == WARNING]
    fail_count = len(errors) + (len(warnings) if args.strict else 0)
    return 1 if fail_count > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
