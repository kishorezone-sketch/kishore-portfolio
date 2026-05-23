#!/usr/bin/env python3
"""
Export raster assets from the MPOS slides frame in Figma into media/MPOS/

Figma REST API (requires Personal Access Token):
  https://www.figma.com/developers/api#access-tokens

Usage:
  export FIGMA_ACCESS_TOKEN="your_token"
  python3 scripts/export_mpos_figma_assets.py

Optional:
  python3 scripts/export_mpos_figma_assets.py --discover-only
      → writes scripts/mpos_figma_discovered.json (node ids + names, no download)

  python3 scripts/export_mpos_figma_assets.py --rename-map scripts/mpos_figma_rename.json
      → JSON map of "node-id-string": "filename.jpg" overrides auto-naming

This script cannot run without a token. Cursor Figma MCP was unavailable (Starter plan limits).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

FILE_KEY = "NjACsJCDTB1P2XdLhYl6Iu"
ROOT_NODE = "636:281"
API_BASE = "https://api.figma.com/v1"

# Filenames referenced by mpos-revamp.html (order used as fallback when matching by name)
TARGET_NAMES = [
    "cover-1.jpg",
    "cover-2.jpg",
    "cover-3.jpg",
    "persona-overview-1.jpg",
    "persona-overview-2.jpg",
    "persona-overview-3.jpg",
    "persona-overview-4.jpg",
    "customer-type-1.jpg",
    "customer-type-2.jpg",
    "customer-type-3.jpg",
    "customer-type-4.jpg",
    "pitch-before-1.jpg",
    "pitch-before-2.jpg",
    "pitch-before-3.jpg",
    "pitch-after-1.jpg",
    "pitch-after-2.jpg",
    "pitch-after-3.jpg",
    "persona-1.jpg",
    "persona-2.jpg",
    "persona-3.jpg",
    "persona-4.jpg",
    "promoter-1-1.jpg",
    "promoter-1-2.jpg",
    "promoter-2-1.jpg",
    "promoter-2-2.jpg",
    "dealer-1.jpg",
    "dealer-2.jpg",
    "customer-1-1.jpg",
    "customer-1-2.jpg",
    "customer-2-1.jpg",
    "customer-2-2.jpg",
]

# Substrings (lowercase) → preferred filename (first match wins)
NAME_HINTS: list[tuple[list[str], str]] = [
    (["cover", "tile", "1"], "cover-1.jpg"),
    (["cover", "tile", "2"], "cover-2.jpg"),
    (["cover", "tile", "3"], "cover-3.jpg"),
    (["cover", "left"], "cover-1.jpg"),
    (["cover", "center", "mid"], "cover-2.jpg"),
    (["cover", "right"], "cover-3.jpg"),
    (["persona overview", "1"], "persona-overview-1.jpg"),
    (["persona overview", "2"], "persona-overview-2.jpg"),
    (["persona overview", "3"], "persona-overview-3.jpg"),
    (["persona overview", "4"], "persona-overview-4.jpg"),
    (["customer type", "strong yes"], "customer-type-1.jpg"),
    (["customer type", "strong no"], "customer-type-2.jpg"),
    (["customer type", "maybe"], "customer-type-3.jpg"),
    (["customer type", "confus"], "customer-type-4.jpg"),
    (["pitch", "before", "1"], "pitch-before-1.jpg"),
    (["pitch", "before", "2"], "pitch-before-2.jpg"),
    (["pitch", "before", "3"], "pitch-before-3.jpg"),
    (["pitch", "after", "1"], "pitch-after-1.jpg"),
    (["pitch", "after", "2"], "pitch-after-2.jpg"),
    (["pitch", "after", "3"], "pitch-after-3.jpg"),
    (["persona", "1"], "persona-1.jpg"),
    (["persona", "2"], "persona-2.jpg"),
    (["persona", "3"], "persona-3.jpg"),
    (["persona", "4"], "persona-4.jpg"),
    (["promoter", "1"], "promoter-1-1.jpg"),
    (["promoter", "2"], "promoter-2-1.jpg"),
    (["dealer"], "dealer-1.jpg"),
    (["customer facing", "1"], "customer-1-1.jpg"),
    (["customer facing", "2"], "customer-2-1.jpg"),
]


def api_get(path: str, token: str) -> dict[str, Any]:
    req = urllib.request.Request(
        API_BASE + path,
        headers={"X-Figma-Token": token},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode())


def has_image_fill(node: dict[str, Any]) -> bool:
    fills = node.get("fills")
    if not isinstance(fills, list):
        return False
    for f in fills:
        if isinstance(f, dict) and f.get("type") == "IMAGE" and f.get("visible", True):
            return True
    return False


def walk_collect_exportable(node: dict[str, Any], out: list[dict[str, Any]]) -> None:
    """Collect nodes that are likely standalone bitmaps (image fills on shapes)."""
    nid = node.get("id")
    name = (node.get("name") or "").strip()
    typ = node.get("type")
    if nid and typ in ("RECTANGLE", "ELLIPSE", "VECTOR", "BOOLEAN_OPERATION"):
        if has_image_fill(node):
            box = node.get("absoluteBoundingBox") or {}
            out.append(
                {
                    "id": nid,
                    "name": name,
                    "type": typ,
                    "x": box.get("x", 0),
                    "y": box.get("y", 0),
                    "w": box.get("width", 0),
                    "h": box.get("height", 0),
                }
            )
    for ch in node.get("children") or []:
        if isinstance(ch, dict):
            walk_collect_exportable(ch, out)


def walk_collect_named_frames(node: dict[str, Any], out: list[dict[str, Any]]) -> None:
    """Collect FRAME/GROUP/COMPONENT that might represent composed mocks (export whole frame)."""
    nid = node.get("id")
    typ = node.get("type")
    name = (node.get("name") or "").strip()
    if nid and typ in ("FRAME", "GROUP", "COMPONENT", "INSTANCE"):
        box = node.get("absoluteBoundingBox") or {}
        w, h = box.get("width", 0), box.get("height", 0)
        lower = name.lower()
        if any(
            k in lower
            for k in (
                "mock",
                "iphone",
                "device",
                "screen",
                "dashboard",
                "pitch",
                "cover",
                "persona",
                "customer",
                "before",
                "after",
                "slide",
            )
        ):
            if w >= 120 and h >= 120:
                out.append(
                    {
                        "id": nid,
                        "name": name,
                        "type": typ,
                        "x": box.get("x", 0),
                        "y": box.get("y", 0),
                        "w": w,
                        "h": h,
                    }
                )
    for ch in node.get("children") or []:
        if isinstance(ch, dict):
            walk_collect_named_frames(ch, out)


def normalize_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def guess_filename(node_name: str, used: set[str]) -> str | None:
    nk = normalize_key(node_name)
    for keywords, fname in NAME_HINTS:
        if all(normalize_key(k) in nk for k in keywords):
            if fname not in used:
                return fname
    for target in TARGET_NAMES:
        base = target.replace(".jpg", "").replace("-", " ")
        if normalize_key(base) in nk and target not in used:
            return target
    return None


def batch_export_images(
    token: str,
    ids: list[str],
    fmt: str,
    scale: float,
) -> dict[str, str]:
    """Returns map node_id -> temporary download URL."""
    if not ids:
        return {}
    # Figma allows many ids; stay under ~200 per request
    result: dict[str, str] = {}
    chunk = 180
    for i in range(0, len(ids), chunk):
        part = ",".join(ids[i : i + chunk])
        q = urllib.parse.urlencode(
            {"ids": part, "format": fmt, "scale": str(scale)}
        )
        data = api_get(f"/images/{FILE_KEY}?{q}", token)
        ims = data.get("images") or {}
        result.update({k: v for k, v in ims.items() if v})
    return result


def download_url(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=120) as resp:
        dest.write_bytes(resp.read())


def main() -> int:
    parser = argparse.ArgumentParser(description="Export MPOS images from Figma via REST API")
    parser.add_argument(
        "--token",
        default=os.environ.get("FIGMA_ACCESS_TOKEN", ""),
        help="Figma personal access token (or set FIGMA_ACCESS_TOKEN)",
    )
    parser.add_argument("--format", default="jpg", choices=["jpg", "png", "svg", "pdf"])
    parser.add_argument("--scale", type=float, default=2.0)
    parser.add_argument("--out-dir", type=Path, default=Path("media/MPOS"))
    parser.add_argument("--discover-only", action="store_true")
    parser.add_argument("--rename-map", type=Path, default=None)
    parser.add_argument(
        "--mode",
        choices=["image-fills", "frames", "both"],
        default="both",
        help="Export image-fill layers only, named frames only, or both (may duplicate)",
    )
    args = parser.parse_args()
    token = args.token.strip()
    if not token:
        print(
            "ERROR: No Figma token. Create one at "
            "https://www.figma.com/developers/api#access-tokens\n"
            "  export FIGMA_ACCESS_TOKEN='...'\n"
            "  python3 scripts/export_mpos_figma_assets.py",
            file=sys.stderr,
        )
        return 1

    root = Path(__file__).resolve().parents[1]
    os.chdir(root)

    try:
        nodes_resp = api_get(f"/files/{FILE_KEY}/nodes?ids={urllib.parse.quote(ROOT_NODE)}", token)
    except urllib.error.HTTPError as e:
        print(f"HTTP error from Figma API: {e.code} {e.reason}", file=sys.stderr)
        print(e.read().decode()[:2000], file=sys.stderr)
        return 1

    nodes = nodes_resp.get("nodes") or {}
    entry = nodes.get(ROOT_NODE) or nodes.get(ROOT_NODE.replace(":", "-"))
    if not entry:
        print(f"Could not find node {ROOT_NODE} in API response.", file=sys.stderr)
        return 1

    doc = entry.get("document") or {}
    fills_nodes: list[dict[str, Any]] = []
    frame_nodes: list[dict[str, Any]] = []
    walk_collect_exportable(doc, fills_nodes)
    walk_collect_named_frames(doc, frame_nodes)

    rename_overrides: dict[str, str] = {}
    if args.rename_map and args.rename_map.is_file():
        rename_overrides = json.loads(args.rename_map.read_text())

    discovered_path = Path("scripts/mpos_figma_discovered.json")
    discovered = {
        "root": ROOT_NODE,
        "image_fill_layers": fills_nodes,
        "named_frames": frame_nodes,
    }
    discovered_path.parent.mkdir(parents=True, exist_ok=True)
    discovered_path.write_text(json.dumps(discovered, indent=2))
    print(f"Wrote {discovered_path} ({len(fills_nodes)} image fills, {len(frame_nodes)} named frames)")

    if args.discover_only:
        print("Discover-only: no downloads.")
        return 0

    candidates: list[dict[str, Any]] = []
    if args.mode in ("image-fills", "both"):
        candidates.extend(fills_nodes)
    if args.mode in ("frames", "both"):
        candidates.extend(frame_nodes)

    # De-dupe by id
    seen: set[str] = set()
    uniq: list[dict[str, Any]] = []
    for c in sorted(candidates, key=lambda x: (x.get("y", 0), x.get("x", 0))):
        i = c.get("id")
        if i and i not in seen:
            seen.add(i)
            uniq.append(c)

    used_names: set[str] = set()
    jobs: list[tuple[str, str]] = []
    for c in uniq:
        nid = c["id"]
        if nid in rename_overrides:
            fname = rename_overrides[nid]
        else:
            fname = guess_filename(c.get("name", ""), used_names)
            if not fname:
                safe = re.sub(r"[^\w\-.]+", "_", c.get("name", "asset"))[:80]
                fname = f"figma-{nid.replace(':', '-')}-{safe}.jpg"
        used_names.add(fname)
        jobs.append((nid, fname))

    ids = [j[0] for j in jobs]
    urls = batch_export_images(token, ids, args.format, args.scale)
    out_dir: Path = args.out_dir
    manifest: list[dict[str, str]] = []

    for nid, fname in jobs:
        url = urls.get(nid)
        if not url:
            manifest.append({"id": nid, "file": fname, "status": "missing_url"})
            continue
        dest = out_dir / fname
        # Avoid overwriting wrong extension if fname from override
        if dest.suffix.lower() not in (".jpg", ".jpeg", ".png", ".svg", ".pdf"):
            dest = dest.with_suffix("." + args.format)
        try:
            download_url(url, dest)
            manifest.append({"id": nid, "file": str(dest), "status": "ok"})
            print("OK", dest)
        except Exception as e:
            manifest.append({"id": nid, "file": str(dest), "status": f"error:{e}"})
            print("FAIL", dest, e, file=sys.stderr)

    (out_dir / "manifest-export.json").write_text(json.dumps(manifest, indent=2))
    print(f"Done. Manifest: {out_dir / 'manifest-export.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
