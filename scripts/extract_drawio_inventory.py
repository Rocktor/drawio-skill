#!/usr/bin/env python3
"""Extract a detailed inventory from a draw.io XML file.

Usage:
  python3 extract_drawio_inventory.py <file.drawio.xml> [--output path] [--format md|json]
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from drawio_utils import (
    FONT_SIZE_RE,
    NODE_SIG_KEYS,
    clean_label,
    get_geometry,
    normalize_style,
    parse_drawio,
    parse_style,
    style_signature,
)


def extract_inventory(path: Path) -> dict:
    root, model = parse_drawio(path)

    diagram = root.find("diagram")
    diagram_info = {
        "name": diagram.attrib.get("name", "") if diagram is not None else "",
        "id": diagram.attrib.get("id", "") if diagram is not None else "",
    }

    model_info = model.attrib if model is not None else {}

    nodes = []
    edges = []
    edge_labels = []

    # UserObject nodes
    for obj in root.findall(".//UserObject"):
        label_html = obj.attrib.get("label", "")
        label_text = clean_label(label_html)
        tags = obj.attrib.get("tags", "")
        cell = obj.find("mxCell")
        style = cell.attrib.get("style", "") if cell is not None else ""
        style_dict = parse_style(style)
        geom = get_geometry(cell)

        entry = {
            "id": obj.attrib.get("id", ""),
            "type": "user_object",
            "label": label_text,
            "label_html": label_html,
            "tags": tags,
            "style": style,
            "style_dict": style_dict,
            "geometry": geom,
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
            style = cell.attrib.get("style", "")
            style_dict = parse_style(style)
            geom = get_geometry(cell)
            nodes.append({
                "id": cell.attrib.get("id", ""),
                "type": "vertex",
                "label": label_text,
                "label_html": label_html,
                "tags": "",
                "style": style,
                "style_dict": style_dict,
                "geometry": geom,
            })

    # edges
    for cell in root.findall(".//mxCell"):
        if cell.attrib.get("edge") == "1":
            style = cell.attrib.get("style", "")
            style_dict = parse_style(style)
            edges.append({
                "id": cell.attrib.get("id", ""),
                "source": cell.attrib.get("source", ""),
                "target": cell.attrib.get("target", ""),
                "style": style,
                "style_dict": style_dict,
            })

    # palette and groups
    fill_colors = Counter()
    stroke_colors = Counter()
    font_sizes = Counter()
    style_groups = defaultdict(list)

    for node in nodes:
        sd = node["style_dict"]
        fill = sd.get("fillColor")
        stroke = sd.get("strokeColor")
        if fill:
            fill_colors[fill] += 1
        if stroke:
            stroke_colors[stroke] += 1
        sizes = FONT_SIZE_RE.findall(node.get("label_html", ""))
        for size in sizes:
            font_sizes[size] += 1

        normalized = normalize_style(sd)
        sig = style_signature(normalized, NODE_SIG_KEYS)
        style_groups[sig].append(node)

    edge_groups = defaultdict(list)
    for edge in edges:
        normalized = normalize_style(edge["style_dict"])
        sig = style_signature(normalized)
        edge_groups[sig].append(edge)

    edge_label_groups = defaultdict(list)
    for label in edge_labels:
        normalized = normalize_style(label["style_dict"])
        sig = style_signature(normalized)
        edge_label_groups[sig].append(label)

    return {
        "diagram": diagram_info,
        "model": model_info,
        "nodes": nodes,
        "edges": edges,
        "edge_labels": edge_labels,
        "fill_colors": fill_colors,
        "stroke_colors": stroke_colors,
        "font_sizes": font_sizes,
        "style_groups": style_groups,
        "edge_groups": edge_groups,
        "edge_label_groups": edge_label_groups,
    }


def format_markdown(path: Path, inventory: dict) -> str:
    diagram = inventory["diagram"]
    model = inventory["model"]

    lines = []
    lines.append(f"# draw.io Inventory: {path.name}")
    lines.append("")
    lines.append("## Diagram")
    lines.append("")
    lines.append(f"- Name: {diagram.get('name', '')}")
    lines.append(f"- ID: {diagram.get('id', '')}")
    lines.append("")
    lines.append("## Page Settings")
    lines.append("")
    for key in [
        "dx", "dy", "grid", "gridSize", "guides", "tooltips", "connect",
        "arrows", "fold", "page", "pageScale", "pageWidth", "pageHeight",
        "math", "shadow",
    ]:
        if key in model:
            lines.append(f"- {key}: {model.get(key)}")
    lines.append("")

    # palette
    lines.append("## Color Palette")
    lines.append("")
    lines.append("### Fill Colors")
    for color, count in inventory["fill_colors"].most_common():
        lines.append(f"- {color}: {count}")
    lines.append("")
    lines.append("### Stroke Colors")
    for color, count in inventory["stroke_colors"].most_common():
        lines.append(f"- {color}: {count}")
    lines.append("")

    lines.append("## Font Sizes")
    lines.append("")
    for size, count in inventory["font_sizes"].most_common():
        lines.append(f"- {size}px: {count}")
    lines.append("")

    # style groups
    lines.append("## Node Style Groups")
    lines.append("")
    for idx, (sig, items) in enumerate(
        sorted(inventory["style_groups"].items(), key=lambda x: len(x[1]), reverse=True),
        start=1,
    ):
        lines.append(f"### SG-{idx:02d} ({len(items)} nodes)")
        sig_dict = {k: v for k, v in sig}
        if sig_dict:
            lines.append("- Signature:")
            for key, value in sig_dict.items():
                lines.append(f"  - {key}: {value}")
        labels = [item["label"] for item in items if item.get("label")]
        if labels:
            lines.append("- Sample labels: " + ", ".join(labels[:10]))
        sizes = Counter(
            (item["geometry"].get("width", ""), item["geometry"].get("height", ""))
            for item in items
        )
        size_list = [f"{w}x{h}" for (w, h), _ in sizes.most_common(5) if w or h]
        if size_list:
            lines.append("- Common sizes: " + ", ".join(size_list))
        lines.append("")

    # edge styles
    lines.append("## Edge Style Groups")
    lines.append("")
    for idx, (sig, items) in enumerate(
        sorted(inventory["edge_groups"].items(), key=lambda x: len(x[1]), reverse=True),
        start=1,
    ):
        lines.append(f"### EG-{idx:02d} ({len(items)} edges)")
        sig_dict = {k: v for k, v in sig}
        if sig_dict:
            lines.append("- Signature:")
            for key, value in sig_dict.items():
                lines.append(f"  - {key}: {value}")
        lines.append("")

    lines.append("## Edge Label Style Groups")
    lines.append("")
    for idx, (sig, items) in enumerate(
        sorted(inventory["edge_label_groups"].items(), key=lambda x: len(x[1]), reverse=True),
        start=1,
    ):
        lines.append(f"### EL-{idx:02d} ({len(items)} labels)")
        sig_dict = {k: v for k, v in sig}
        if sig_dict:
            lines.append("- Signature:")
            for key, value in sig_dict.items():
                lines.append(f"  - {key}: {value}")
        labels = [item["label"] for item in items if item.get("label")]
        if labels:
            lines.append("- Labels: " + ", ".join(labels))
        lines.append("")

    # nodes list
    lines.append("## Node Inventory")
    lines.append("")
    lines.append("| ID | Type | Label | X | Y | W | H |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for node in inventory["nodes"]:
        geom = node["geometry"]
        lines.append(
            f"| {node['id']} | {node['type']} | {node['label']}"
            f" | {geom.get('x', '')} | {geom.get('y', '')}"
            f" | {geom.get('width', '')} | {geom.get('height', '')} |"
        )
    lines.append("")

    lines.append("## Edge Inventory")
    lines.append("")
    lines.append("| ID | Source | Target |")
    lines.append("| --- | --- | --- |")
    for edge in inventory["edges"]:
        lines.append(f"| {edge['id']} | {edge['source']} | {edge['target']} |")
    lines.append("")

    lines.append("## Edge Label Inventory")
    lines.append("")
    lines.append("| ID | Label |")
    lines.append("| --- | --- |")
    for label in inventory["edge_labels"]:
        lines.append(f"| {label['id']} | {label['label']} |")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract draw.io inventory.")
    parser.add_argument("file", type=Path, help="Path to draw.io XML file")
    parser.add_argument("--output", type=Path, default=None, help="Output file path")
    parser.add_argument("--format", choices=["md", "json"], default="md")
    args = parser.parse_args()

    inventory = extract_inventory(args.file)

    if args.format == "json":
        output = json.dumps(
            {
                "diagram": inventory["diagram"],
                "model": inventory["model"],
                "nodes": inventory["nodes"],
                "edges": inventory["edges"],
                "edge_labels": inventory["edge_labels"],
            },
            ensure_ascii=False,
            indent=2,
        )
    else:
        output = format_markdown(args.file, inventory)

    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        print(output)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
