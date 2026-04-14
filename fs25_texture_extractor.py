"""
FS25 Texture Combination Extractor
Scans a Farming Simulator 2025 map directory, parses all .i3d files,
and extracts grouped tileable texture sets into named subfolders.
"""

import hashlib
import re
import shutil
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path
from xml.etree import ElementTree as ET
from collections import defaultdict
from threading import Thread

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ---------------------------------------------------------------------------
# Texture slot detection
# ---------------------------------------------------------------------------

TAG_SLOTS = {
    "Texture":         "diffuse",
    "Normalmap":       "normal",
    "Glossmap":        "gloss",
    "Specularmap":     "specular",
    "Heightmap":       "height",
    "Displacementmap": "displacement",
    "Aomap":           "ao",
}

CUSTOM_NAME_SLOTS = {
    "normalMap":        "normal",
    "normalmap":        "normal",
    "glossMap":         "gloss",
    "glossmap":         "gloss",
    "specularMap":      "specular",
    "specularmap":      "specular",
    "heightMap":        "height",
    "heightmap":        "height",
    "displacementMap":  "displacement",
    "aoMap":            "ao",
    "ao":               "ao",
}

SUFFIX_SLOTS = [
    (re.compile(r"(_diffuse|_albedo|_col\b|_color\b|_d\b)", re.I), "diffuse"),
    (re.compile(r"(_normal|_nrm|_nml|_n\b|_ddna\b)", re.I),        "normal"),
    (re.compile(r"(_gloss|_roughness)", re.I),                      "gloss"),
    (re.compile(r"(_spec\b|_specular)", re.I),                      "specular"),
    (re.compile(r"(_height\b|_heightmap)", re.I),                   "height"),
    (re.compile(r"(_disp\b|_displacement)", re.I),                  "displacement"),
    (re.compile(r"(_ao\b)", re.I),                                  "ao"),
]

IMAGE_EXTS = {".dds", ".png", ".jpg", ".jpeg", ".tga", ".bmp"}

_SIBLING_SUFFIXES: dict[str, list[str]] = {
    "normal":       ["_normal", "_nrm", "_nml", "_ddna", "_n"],
    "gloss":        ["_gloss", "_roughness"],
    "specular":     ["_specular", "_spec"],
    "height":       ["_height", "_heightmap"],
    "displacement": ["_displacement", "_disp"],
    "ao":           ["_ao"],
}

# ---------------------------------------------------------------------------
# Tileability detection
# ---------------------------------------------------------------------------

_NON_TILEABLE_VARIATIONS = re.compile(
    r"treeSeasonal|SEASONAL|alphaMesh|foliage|Foliage|billboard|Billboard",
    re.I,
)
_TILEABLE_VARIATIONS = re.compile(
    r"terrain|Terrain|parallax|Parallax|terrainFormat|customParallax",
    re.I,
)
_TILEABLE_SURFACE_KEYWORDS = re.compile(
    r"brick|concrete|wood|asphalt|metal|grass|soil|ground|gravel|stone|tile"
    r"|plank|sand|dirt|road|cobble|corrugat|roof|fence|wall|floor|paint"
    r"|stucco|plaster|shingle|tarmac|rock|slate|marble|timber|rust|galvanise"
    r"|fabric|cloth|leather|rubber|pebble|mud|snow|ice|hay|straw|thatch",
    re.I,
)


def _parse_uv_scale(value: str) -> bool:
    try:
        return any(float(v) != 0.0 for v in value.split())
    except (ValueError, AttributeError):
        return False


def is_tileable_material(mat_el: ET.Element, diffuse_filename: str) -> bool:
    variation = mat_el.get("customShaderVariation", "")
    alpha_blend = mat_el.get("alphaBlending", "false").lower() == "true"

    if variation and _NON_TILEABLE_VARIATIONS.search(variation):
        return False
    if alpha_blend and not (variation and _TILEABLE_VARIATIONS.search(variation)):
        return False
    for child in mat_el:
        if child.tag == "CustomParameter" and child.get("name") == "uvScale":
            if _parse_uv_scale(child.get("value", "0 0 0 0")):
                return True
    if variation and _TILEABLE_VARIATIONS.search(variation):
        return True
    for child in mat_el:
        if child.tag == "Custommap" and child.get("name") == "mMaskMap":
            return True
    stem = Path(diffuse_filename).stem
    base = re.sub(
        r"(_diffuse|_albedo|_col|_normal|_nrm|_nml|_gloss|_roughness"
        r"|_spec|_specular|_height|_heightmap|_disp|_displacement|_ao)\b",
        "", stem, flags=re.I,
    ).rstrip("_- ")
    return bool(_TILEABLE_SURFACE_KEYWORDS.search(base))


def is_tileable_by_filename(filename: str) -> bool:
    stem = Path(filename).stem
    base = re.sub(
        r"(_diffuse|_albedo|_col|_normal|_nrm|_nml|_gloss|_roughness"
        r"|_spec|_specular|_height|_heightmap|_disp|_displacement|_ao)\b",
        "", stem, flags=re.I,
    ).rstrip("_- ")
    return bool(_TILEABLE_SURFACE_KEYWORDS.search(base))


def slot_from_suffix(path: str) -> str | None:
    stem = Path(path).stem
    for pattern, slot in SUFFIX_SLOTS:
        if pattern.search(stem):
            return slot
    return None


# ---------------------------------------------------------------------------
# Sibling-file slot search
# ---------------------------------------------------------------------------

def _diffuse_base_stem(diffuse_path: Path) -> str:
    stem = diffuse_path.stem
    cleaned = re.sub(
        r"(_diffuse|_albedo|_col\b|_color\b|_d\b)$", "", stem, flags=re.I
    ).rstrip("_- ")
    return cleaned if cleaned else stem


def _find_sibling_slot(diffuse_path: Path, slot: str) -> Path | None:
    suffixes = _SIBLING_SUFFIXES.get(slot)
    if not suffixes:
        return None
    directory = diffuse_path.parent
    base = _diffuse_base_stem(diffuse_path)
    candidates: list[str] = []
    for suf in suffixes:
        for ext in (".dds", ".png", ".jpg", ".jpeg", ".tga"):
            candidates.append(f"{base}{suf}{ext}")
            candidates.append(f"{base}{suf.upper()}{ext}")
    if slot == "normal":
        for ext in (".dds", ".png"):
            candidates.append(f"NormalMap{base}{ext}")
            candidates.append(f"normalmap{base}{ext}")
    for name in candidates:
        p = directory / name
        if p.exists():
            return p
    return None


# ---------------------------------------------------------------------------
# Content-hash helpers
# ---------------------------------------------------------------------------

def _file_hash(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def _slot_count(combo: dict) -> int:
    return len(combo["textures"])


# ---------------------------------------------------------------------------
# i3d parser
# ---------------------------------------------------------------------------

def parse_i3d(i3d_path: Path, map_root: Path) -> list[dict]:
    try:
        tree = ET.parse(i3d_path)
    except ET.ParseError:
        return []

    root = tree.getroot()
    i3d_dir = i3d_path.parent

    file_map: dict[str, str] = {}
    files_el = root.find("Files")
    if files_el is not None:
        for f in files_el.findall("File"):
            fid = f.get("fileId")
            fname = f.get("filename", "")
            if fid and fname:
                file_map[fid] = fname

    def resolve_path(raw: str) -> Path | None:
        if not raw:
            return None
        if raw.startswith("$data/") or raw.startswith("$pdlc/"):
            return None
        if Path(raw).suffix.lower() not in IMAGE_EXTS:
            return None
        for base in (i3d_dir, map_root):
            p = (base / raw).resolve()
            if p.exists():
                return p
        return None

    def file_id_to_path(fid: str) -> Path | None:
        raw = file_map.get(fid)
        return resolve_path(raw) if raw else None

    combos: list[dict] = []
    seen_diffuse_paths: set[str] = set()

    materials_el = root.find("Materials")
    if materials_el is not None:
        for mat in materials_el.findall("Material"):
            mat_name = mat.get("name", "").strip()
            textures: dict[str, Path] = {}

            for child in mat:
                tag = child.tag
                fid = child.get("fileId")
                if not fid:
                    continue
                if tag in TAG_SLOTS:
                    slot = TAG_SLOTS[tag]
                    p = file_id_to_path(fid)
                    if p and slot not in textures:
                        textures[slot] = p
                elif tag == "Custommap":
                    cname = child.get("name", "")
                    slot = CUSTOM_NAME_SLOTS.get(cname)
                    if slot is None:
                        raw = file_map.get(fid, "")
                        slot = slot_from_suffix(raw) if raw else None
                    if slot and slot not in ("mask", "alpha"):
                        p = file_id_to_path(fid)
                        if p and slot not in textures:
                            textures[slot] = p

            if "diffuse" not in textures:
                continue

            diffuse_raw = file_map.get(_find_texture_fid(mat), str(textures["diffuse"]))
            if not is_tileable_material(mat, diffuse_raw):
                continue

            diff_key = str(textures["diffuse"])
            if diff_key in seen_diffuse_paths:
                continue
            seen_diffuse_paths.add(diff_key)

            for slot in ("normal", "gloss", "specular", "height", "displacement", "ao"):
                if slot not in textures:
                    sibling = _find_sibling_slot(textures["diffuse"], slot)
                    if sibling:
                        textures[slot] = sibling

            textures = _dedup_slots_by_hash(textures)
            name = _clean_material_name(mat_name) or textures["diffuse"].stem
            combos.append({"name": name, "textures": textures})

    loose_groups: dict[str, dict[str, Path]] = defaultdict(dict)
    for fid, raw in file_map.items():
        p = resolve_path(raw)
        if p is None or str(p) in seen_diffuse_paths:
            continue
        slot = slot_from_suffix(raw)
        if slot is None or slot in ("mask", "alpha"):
            continue
        stem = p.stem
        base = re.sub(
            r"(_diffuse|_albedo|_col|_normal|_nrm|_nml|_gloss|_roughness"
            r"|_spec|_specular|_height|_heightmap|_disp|_displacement|_ao)\b",
            "", stem, flags=re.I,
        ).rstrip("_- ") or stem
        if slot not in loose_groups[base]:
            loose_groups[base][slot] = p

    for base, textures in loose_groups.items():
        if "diffuse" not in textures:
            continue
        if not is_tileable_by_filename(str(textures["diffuse"])):
            continue
        diff_key = str(textures["diffuse"])
        if diff_key in seen_diffuse_paths:
            continue
        seen_diffuse_paths.add(diff_key)
        textures = _dedup_slots_by_hash(textures)
        combos.append({"name": base, "textures": textures})

    return combos


def _dedup_slots_by_hash(textures: dict[str, Path]) -> dict[str, Path]:
    PRIORITY = ["diffuse", "normal", "gloss", "specular", "height", "displacement", "ao"]
    seen: set[str] = set()
    result: dict[str, Path] = {}
    for slot, path in sorted(
        textures.items(),
        key=lambda kv: PRIORITY.index(kv[0]) if kv[0] in PRIORITY else 99,
    ):
        try:
            h = _file_hash(path)
        except OSError:
            result[slot] = path
            continue
        if h not in seen:
            seen.add(h)
            result[slot] = path
    return result


def _find_texture_fid(mat_el: ET.Element) -> str:
    tex = mat_el.find("Texture")
    return tex.get("fileId", "") if tex is not None else ""


def _clean_material_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    return name.strip(". ")[:80]


# ---------------------------------------------------------------------------
# Extraction orchestration
# ---------------------------------------------------------------------------

def extract_all(map_dir: str, output_dir: str, log_fn) -> None:
    map_root = Path(map_dir).resolve()
    out_root = Path(output_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    i3d_files = list(map_root.rglob("*.i3d"))
    log_fn(f"Found {len(i3d_files)} .i3d file(s) under {map_root}")

    all_combos: dict[str, dict] = {}
    name_counts: dict[str, int] = defaultdict(int)
    dedup_merges = 0

    for i3d_path in i3d_files:
        log_fn(f"  Parsing {i3d_path.relative_to(map_root)}")
        try:
            combos = parse_i3d(i3d_path, map_root)
        except Exception as exc:
            log_fn(f"    WARNING: Could not parse {i3d_path.name}: {exc}")
            continue

        for combo in combos:
            try:
                diff_hash = _file_hash(combo["textures"]["diffuse"])
            except OSError:
                diff_hash = str(combo["textures"]["diffuse"])

            if diff_hash not in all_combos:
                base_name = combo["name"]
                name_counts[base_name] += 1
                unique_name = (
                    f"{base_name}_{name_counts[base_name]}"
                    if name_counts[base_name] > 1 else base_name
                )
                combo["folder_name"] = unique_name
                all_combos[diff_hash] = combo
            else:
                existing = all_combos[diff_hash]
                if _slot_count(combo) > _slot_count(existing):
                    combo["folder_name"] = existing["folder_name"]
                    all_combos[diff_hash] = combo
                    log_fn(f"    dedup: '{combo['name']}' replaced '{existing['name']}' (richer set)")
                else:
                    log_fn(f"    dedup: '{combo['name']}' merged into '{existing['name']}'")
                dedup_merges += 1

    log_fn(
        f"\nExtracted {len(all_combos)} unique tileable combination(s)"
        f" ({dedup_merges} duplicate(s) eliminated). Copying files...\n"
    )

    copied = skipped = 0
    for combo in all_combos.values():
        folder = out_root / combo["folder_name"]
        folder.mkdir(parents=True, exist_ok=True)
        for src_path in combo["textures"].values():
            if not src_path.exists():
                skipped += 1
                continue
            dest = folder / src_path.name
            if not dest.exists():
                shutil.copy2(src_path, dest)
                copied += 1

    log_fn(f"Done — {copied} file(s) copied, {skipped} missing reference(s) skipped.")
    log_fn(f"Output: {out_root}")


# ---------------------------------------------------------------------------
# Review data loader
# ---------------------------------------------------------------------------

def _load_review_data(output_dir: str) -> list[tuple[str, list[Path]]]:
    out = Path(output_dir)
    entries: list[tuple[str, list[Path]]] = []
    if not out.is_dir():
        return entries
    for child in sorted(out.iterdir()):
        if child.is_dir():
            files = sorted(child.iterdir())
            if files:
                entries.append((child.name, files))
    return entries


# ---------------------------------------------------------------------------
# Thumbnail helpers
# ---------------------------------------------------------------------------

THUMB_SIZE = 150  # pixels — each thumbnail fits within this square


def _load_thumbnail(path: Path, size: int = THUMB_SIZE) -> "ImageTk.PhotoImage | None":
    """
    Open *path* with Pillow and return a PhotoImage scaled to fit within
    *size* × *size*. Returns None if Pillow is unavailable or the file
    cannot be decoded.
    """
    if not HAS_PIL:
        return None
    try:
        img = Image.open(path)
        img = img.convert("RGBA")
        img.thumbnail((size, size), Image.LANCZOS)
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# GUI colours & constants
# ---------------------------------------------------------------------------

DARK_BG     = "#0d1117"
PANEL_BG    = "#161b22"
ACCENT      = "#58a6ff"
ACCENT_DARK = "#1f6feb"
TEXT        = "#c9d1d9"
MUTED       = "#8b949e"
SUCCESS     = "#3fb950"
WARNING     = "#d29922"
DANGER      = "#f85149"
BORDER      = "#30363d"
BUTTON_BG   = "#21262d"

CARD_BG     = "#1c2128"
CARD_BORDER = "#30363d"

_DESCRIPTION = (
    "Scans a Farming Simulator 25 map folder, reads every .i3d file, and copies "
    "related texture sets (diffuse · normal · gloss · specular · height…) into "
    "named subfolders.\n"
    "Only tileable (seamlessly repeating) textures are included. "
    "Masks and alpha maps are excluded. Duplicate files are automatically merged."
)

_SLOT_LABELS: dict[str, str] = {
    "diffuse":      "Diffuse",
    "normal":       "Normal",
    "gloss":        "Gloss",
    "specular":     "Specular",
    "height":       "Height",
    "displacement": "Displacement",
    "ao":           "AO",
}


def _guess_slot(filename: str) -> str:
    slot = slot_from_suffix(filename)
    return _SLOT_LABELS.get(slot, "Other") if slot else "Other"


def _truncate(text: str, max_len: int = 18) -> str:
    return text if len(text) <= max_len else text[:max_len - 1] + "…"


# ---------------------------------------------------------------------------
# Review frame
# ---------------------------------------------------------------------------

class ReviewFrame(tk.Frame):
    """
    Full-height frame shown during review mode. Displays a thumbnail gallery
    for each texture combination and lets the user keep or delete it.
    """

    def __init__(self, parent: tk.Widget, on_done_cb):
        super().__init__(parent, bg=DARK_BG)
        self._on_done_cb = on_done_cb
        self._entries: list[tuple[str, list[Path]]] = []
        self._output_dir = ""
        self._index = 0
        self._deleted: set[int] = set()
        # PhotoImage cache — key: str(path), value: PhotoImage or None
        self._thumb_cache: dict[str, object] = {}
        self._build()

    # ── Construction ──────────────────────────────────────────────────

    def _build(self):
        # Header
        hdr = tk.Frame(self, bg=PANEL_BG, pady=10)
        hdr.pack(fill="x")
        tk.Label(
            hdr, text="Review Extracted Textures",
            font=("Segoe UI", 13, "bold"),
            bg=PANEL_BG, fg=ACCENT,
        ).pack(side="left", padx=18)
        self._progress_lbl = tk.Label(
            hdr, text="", font=("Segoe UI", 9),
            bg=PANEL_BG, fg=MUTED,
        )
        self._progress_lbl.pack(side="left", padx=8)
        tk.Button(
            hdr, text="✓  Done",
            font=("Segoe UI", 9, "bold"),
            bg=BUTTON_BG, fg=SUCCESS,
            activebackground=BORDER, activeforeground=SUCCESS,
            relief="flat", cursor="hand2", padx=12, pady=4,
            command=self._finish,
        ).pack(side="right", padx=18)

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")

        # Main card area
        card_outer = tk.Frame(self, bg=DARK_BG, padx=20, pady=14)
        card_outer.pack(fill="both", expand=True)

        # Folder name + deleted badge on same row
        name_row = tk.Frame(card_outer, bg=DARK_BG)
        name_row.pack(fill="x", pady=(0, 6))
        self._name_lbl = tk.Label(
            name_row, text="",
            font=("Segoe UI", 13, "bold"),
            bg=DARK_BG, fg=TEXT, anchor="w",
        )
        self._name_lbl.pack(side="left")
        self._deleted_badge = tk.Label(
            name_row, text="  DELETED  ",
            font=("Segoe UI", 8, "bold"),
            bg=DANGER, fg="#ffffff", padx=6, pady=2,
        )
        # badge packed on demand

        # No-Pillow warning (shown only if PIL unavailable)
        if not HAS_PIL:
            tk.Label(
                card_outer,
                text="⚠  Install Pillow for image previews:  pip install pillow",
                font=("Segoe UI", 8),
                bg=DARK_BG, fg=WARNING, anchor="w",
            ).pack(fill="x", pady=(0, 6))

        # Gallery: canvas + horizontal scrollbar
        gallery_frame = tk.Frame(card_outer, bg=DARK_BG)
        gallery_frame.pack(fill="both", expand=True)

        self._gallery_canvas = tk.Canvas(
            gallery_frame,
            bg=DARK_BG, highlightthickness=0,
            height=THUMB_SIZE + 60,  # image + labels below
        )
        self._gallery_hscroll = ttk.Scrollbar(
            gallery_frame, orient="horizontal",
            command=self._gallery_canvas.xview,
        )
        self._gallery_canvas.configure(
            xscrollcommand=self._gallery_hscroll.set
        )
        self._gallery_hscroll.pack(side="bottom", fill="x")
        self._gallery_canvas.pack(side="top", fill="both", expand=True)

        # Inner frame that holds the cards — embedded in the canvas
        self._gallery_inner = tk.Frame(self._gallery_canvas, bg=DARK_BG)
        self._canvas_window = self._gallery_canvas.create_window(
            (0, 0), window=self._gallery_inner, anchor="nw"
        )
        self._gallery_inner.bind(
            "<Configure>",
            lambda e: self._gallery_canvas.configure(
                scrollregion=self._gallery_canvas.bbox("all")
            ),
        )
        # Allow mouse-wheel horizontal scrolling
        self._gallery_canvas.bind(
            "<MouseWheel>",
            lambda e: self._gallery_canvas.xview_scroll(
                -1 if e.delta > 0 else 1, "units"
            ),
        )

        # Button row
        btn_row = tk.Frame(self, bg=DARK_BG, pady=10)
        btn_row.pack(fill="x", padx=20)

        tk.Button(
            btn_row, text="◀  Prev",
            font=("Segoe UI", 10),
            bg=BUTTON_BG, fg=TEXT,
            activebackground=BORDER, activeforeground=TEXT,
            relief="flat", cursor="hand2", padx=16, pady=6,
            command=self._go_prev,
        ).pack(side="left")

        self._delete_btn = tk.Button(
            btn_row, text="✗  Delete",
            font=("Segoe UI", 10, "bold"),
            bg="#3d1a1a", fg=DANGER,
            activebackground="#5a2222", activeforeground=DANGER,
            relief="flat", cursor="hand2", padx=20, pady=6,
            command=self._delete_current,
        )
        self._delete_btn.pack(side="left", padx=10)

        self._keep_btn = tk.Button(
            btn_row, text="✓  Keep",
            font=("Segoe UI", 10, "bold"),
            bg="#1a3d1a", fg=SUCCESS,
            activebackground="#225a22", activeforeground=SUCCESS,
            relief="flat", cursor="hand2", padx=20, pady=6,
            command=self._keep_current,
        )
        self._keep_btn.pack(side="left")

        tk.Button(
            btn_row, text="Next  ▶",
            font=("Segoe UI", 10),
            bg=BUTTON_BG, fg=TEXT,
            activebackground=BORDER, activeforeground=TEXT,
            relief="flat", cursor="hand2", padx=16, pady=6,
            command=self._go_next,
        ).pack(side="left", padx=10)

        self._stats_lbl = tk.Label(
            btn_row, text="",
            font=("Segoe UI", 9),
            bg=DARK_BG, fg=MUTED,
        )
        self._stats_lbl.pack(side="right")

    # ── Public API ────────────────────────────────────────────────────

    def load(self, entries: list[tuple[str, list[Path]]], output_dir: str) -> None:
        self._entries = entries
        self._output_dir = output_dir
        self._index = 0
        self._deleted = set()
        self._thumb_cache.clear()
        if entries:
            self._show_current()

    # ── Navigation ────────────────────────────────────────────────────

    def _go_prev(self):
        if self._index > 0:
            self._index -= 1
            self._show_current()

    def _go_next(self):
        if self._index < len(self._entries) - 1:
            self._index += 1
            self._show_current()

    def _keep_current(self):
        self._go_next()

    def _delete_current(self):
        if self._index in self._deleted:
            return
        folder_name, _ = self._entries[self._index]
        folder_path = Path(self._output_dir) / folder_name
        try:
            shutil.rmtree(folder_path)
        except OSError:
            pass
        self._deleted.add(self._index)
        self._show_current()
        if self._index < len(self._entries) - 1:
            self._index += 1
            self._show_current()

    def _finish(self):
        kept = len(self._entries) - len(self._deleted)
        self._on_done_cb(kept, len(self._deleted))

    # ── Gallery rendering ─────────────────────────────────────────────

    def _get_thumbnail(self, path: Path) -> "ImageTk.PhotoImage | None":
        key = str(path)
        if key not in self._thumb_cache:
            self._thumb_cache[key] = _load_thumbnail(path)
        return self._thumb_cache[key]

    def _render_gallery(self, files: list[Path], is_deleted: bool) -> None:
        # Destroy old cards
        for widget in self._gallery_inner.winfo_children():
            widget.destroy()

        dim_bg = "#1a1a1a"  # darkened background for deleted state

        for fpath in files:
            photo = self._get_thumbnail(fpath)
            slot_label = _guess_slot(fpath.name)

            card = tk.Frame(
                self._gallery_inner,
                bg=dim_bg if is_deleted else CARD_BG,
                padx=6, pady=6,
                highlightthickness=1,
                highlightbackground=BORDER,
            )
            card.pack(side="left", padx=6, pady=4)

            if photo is not None:
                img_lbl = tk.Label(
                    card,
                    image=photo,
                    bg=dim_bg if is_deleted else CARD_BG,
                    width=THUMB_SIZE,
                    height=THUMB_SIZE,
                )
                img_lbl.image = photo  # keep reference — prevents GC
                img_lbl.pack()
            else:
                # Placeholder when image cannot be decoded
                placeholder = tk.Frame(
                    card,
                    bg="#21262d",
                    width=THUMB_SIZE,
                    height=THUMB_SIZE,
                )
                placeholder.pack()
                placeholder.pack_propagate(False)
                tk.Label(
                    placeholder,
                    text="⬜\nNo preview",
                    font=("Segoe UI", 8),
                    bg="#21262d", fg=MUTED,
                ).place(relx=0.5, rely=0.5, anchor="center")

            slot_colour = MUTED if is_deleted else ACCENT
            tk.Label(
                card,
                text=slot_label,
                font=("Segoe UI", 8, "bold"),
                bg=dim_bg if is_deleted else CARD_BG,
                fg=slot_colour,
            ).pack(pady=(4, 0))

            tk.Label(
                card,
                text=_truncate(fpath.name, 20),
                font=("Consolas", 7),
                bg=dim_bg if is_deleted else CARD_BG,
                fg=MUTED,
            ).pack()

        # Reset scroll to left when switching combos
        self._gallery_canvas.xview_moveto(0)

    # ── Full update ───────────────────────────────────────────────────

    def _show_current(self):
        total = len(self._entries)
        if total == 0:
            return

        idx = self._index
        folder_name, files = self._entries[idx]
        is_deleted = idx in self._deleted

        # Progress
        self._progress_lbl.configure(
            text=f"{idx + 1} / {total}  ·  {len(self._deleted)} deleted"
        )

        # Folder name
        self._name_lbl.configure(
            text=folder_name,
            fg=MUTED if is_deleted else TEXT,
        )

        # Deleted badge
        if is_deleted:
            self._deleted_badge.pack(side="left", padx=(10, 0))
        else:
            self._deleted_badge.pack_forget()

        # Gallery
        self._render_gallery(files, is_deleted)

        # Button states
        state = "disabled" if is_deleted else "normal"
        self._delete_btn.configure(state=state)
        self._keep_btn.configure(state=state)

        # Stats
        remaining = total - idx - 1
        self._stats_lbl.configure(
            text=f"Kept: {total - len(self._deleted)}   "
                 f"Deleted: {len(self._deleted)}   "
                 f"Remaining: {remaining}"
        )


# ---------------------------------------------------------------------------
# Main application
# ---------------------------------------------------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("FS25 Texture Extractor")
        self.configure(bg=DARK_BG)
        self.resizable(True, True)
        self.minsize(700, 580)
        self._last_output_dir = ""
        self._build_ui()
        self.center_window(860, 680)

    def center_window(self, w: int, h: int):
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

    def _build_ui(self):
        # Shared title bar
        title_frame = tk.Frame(self, bg=PANEL_BG, pady=12)
        title_frame.pack(fill="x")
        tk.Label(
            title_frame,
            text="FS25 Texture Combination Extractor",
            font=("Segoe UI", 15, "bold"),
            bg=PANEL_BG, fg=ACCENT,
        ).pack(side="left", padx=18)

        # Main frame (extraction UI)
        self.main_frame = tk.Frame(self, bg=DARK_BG)
        self.main_frame.pack(fill="both", expand=True)
        self._build_main_frame()

        # Review frame (hidden until triggered)
        self.review_frame = ReviewFrame(self, on_done_cb=self._exit_review_mode)

    def _build_main_frame(self):
        mf = self.main_frame

        # Description
        desc_frame = tk.Frame(mf, bg=DARK_BG, padx=18, pady=10)
        desc_frame.pack(fill="x")
        tk.Label(
            desc_frame, text=_DESCRIPTION,
            font=("Segoe UI", 9), bg=DARK_BG, fg=MUTED,
            justify="left", wraplength=780,
        ).pack(anchor="w")

        tk.Frame(mf, bg=BORDER, height=1).pack(fill="x")

        # Directory inputs
        form = tk.Frame(mf, bg=DARK_BG, padx=18, pady=12)
        form.pack(fill="x")
        self.map_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self._dir_row(form, "Map Directory",    self.map_var, self._browse_map)
        self._dir_row(form, "Output Directory", self.out_var, self._browse_out)

        # Button row
        btn_frame = tk.Frame(mf, bg=DARK_BG, pady=6)
        btn_frame.pack(fill="x", padx=18)

        self.run_btn = tk.Button(
            btn_frame, text="▶  Extract Textures",
            font=("Segoe UI", 11, "bold"),
            bg=ACCENT_DARK, fg="#ffffff",
            activebackground=ACCENT, activeforeground="#ffffff",
            relief="flat", cursor="hand2", padx=20, pady=8,
            command=self._run,
        )
        self.run_btn.pack(side="left")

        tk.Button(
            btn_frame, text="🔍  Review Existing Output",
            font=("Segoe UI", 9),
            bg=BUTTON_BG, fg=TEXT,
            activebackground=BORDER, activeforeground=TEXT,
            relief="flat", cursor="hand2", padx=12, pady=8,
            command=self._review_existing,
        ).pack(side="left", padx=10)

        self.status_lbl = tk.Label(
            btn_frame, text="", font=("Segoe UI", 9),
            bg=DARK_BG, fg=MUTED,
        )
        self.status_lbl.pack(side="left", padx=14)

        # Review Results button (appears after successful extraction)
        self._review_btn_frame = tk.Frame(mf, bg=DARK_BG, padx=18, pady=4)
        self._review_btn_frame.pack(fill="x")
        self.review_btn = tk.Button(
            self._review_btn_frame,
            text="▶  Review Results",
            font=("Segoe UI", 10, "bold"),
            bg="#1a2d1a", fg=SUCCESS,
            activebackground="#225a22", activeforeground=SUCCESS,
            relief="flat", cursor="hand2", padx=16, pady=6,
            command=lambda: self._enter_review_mode(self._last_output_dir),
        )

        # Log area
        tk.Frame(mf, bg=BORDER, height=1).pack(fill="x")
        log_frame = tk.Frame(mf, bg=DARK_BG, padx=18, pady=10)
        log_frame.pack(fill="both", expand=True)
        tk.Label(
            log_frame, text="Log", font=("Segoe UI", 9, "bold"),
            bg=DARK_BG, fg=MUTED,
        ).pack(anchor="w")
        text_frame = tk.Frame(log_frame, bg=BORDER, bd=1, relief="flat")
        text_frame.pack(fill="both", expand=True, pady=(4, 0))
        self.log_text = tk.Text(
            text_frame, font=("Consolas", 9),
            bg=PANEL_BG, fg=TEXT, insertbackground=TEXT,
            relief="flat", bd=0, wrap="word", state="disabled",
        )
        sb = ttk.Scrollbar(text_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_text.pack(fill="both", expand=True, padx=6, pady=6)
        self.log_text.tag_configure("warn",    foreground=WARNING)
        self.log_text.tag_configure("success", foreground=SUCCESS)
        self.log_text.tag_configure("accent",  foreground=ACCENT)

    def _dir_row(self, parent, label: str, var: tk.StringVar, browse_cmd):
        row = tk.Frame(parent, bg=DARK_BG, pady=5)
        row.pack(fill="x")
        tk.Label(
            row, text=label, font=("Segoe UI", 9), width=16, anchor="w",
            bg=DARK_BG, fg=TEXT,
        ).pack(side="left")
        tk.Entry(
            row, textvariable=var, font=("Consolas", 9),
            bg=BUTTON_BG, fg=TEXT, insertbackground=TEXT,
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground=BORDER, highlightcolor=ACCENT,
        ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        tk.Button(
            row, text="Browse…", font=("Segoe UI", 9),
            bg=BUTTON_BG, fg=TEXT,
            activebackground=BORDER, activeforeground=TEXT,
            relief="flat", cursor="hand2", padx=10, pady=4,
            command=browse_cmd,
        ).pack(side="left")

    def _browse_map(self):
        d = filedialog.askdirectory(title="Select Map Directory")
        if d:
            self.map_var.set(d)

    def _browse_out(self):
        d = filedialog.askdirectory(title="Select Output Directory")
        if d:
            self.out_var.set(d)

    # ── Extraction ────────────────────────────────────────────────────

    def _log(self, msg: str):
        self.log_text.configure(state="normal")
        tag = ""
        if "WARNING" in msg or "WARN" in msg:
            tag = "warn"
        elif msg.startswith("Done") or "copied" in msg.lower():
            tag = "success"
        elif msg.startswith("Found") or msg.startswith("Output") or "Extracted" in msg:
            tag = "accent"
        self.log_text.insert("end", msg + "\n", tag)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        self.update_idletasks()

    def _run(self):
        map_dir = self.map_var.get().strip()
        out_dir = self.out_var.get().strip()
        if not map_dir:
            self._log("ERROR: Please select a Map Directory.")
            return
        if not out_dir:
            self._log("ERROR: Please select an Output Directory.")
            return
        if not Path(map_dir).is_dir():
            self._log(f"ERROR: Map directory does not exist: {map_dir}")
            return

        self.run_btn.configure(state="disabled", text="⏳  Running…")
        self.review_btn.pack_forget()
        self.status_lbl.configure(text="Extraction in progress…", fg=WARNING)
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

        def worker():
            try:
                extract_all(map_dir, out_dir, self._log)
                self.after(0, self._on_done, True, out_dir)
            except Exception as exc:
                self._log(f"FATAL: {exc}")
                self.after(0, self._on_done, False, out_dir)

        Thread(target=worker, daemon=True).start()

    def _on_done(self, success: bool, out_dir: str):
        self.run_btn.configure(state="normal", text="▶  Extract Textures")
        if success:
            self.status_lbl.configure(text="Extraction complete.", fg=SUCCESS)
            self._last_output_dir = out_dir
            self.review_btn.pack(side="left")
        else:
            self.status_lbl.configure(text="Extraction failed — see log.", fg=WARNING)

    # ── Review mode ───────────────────────────────────────────────────

    def _review_existing(self):
        d = filedialog.askdirectory(title="Select Output Directory to Review")
        if d:
            self._enter_review_mode(d)

    def _enter_review_mode(self, output_dir: str):
        if not output_dir or not Path(output_dir).is_dir():
            messagebox.showerror("Error", "Output directory not found.")
            return
        entries = _load_review_data(output_dir)
        if not entries:
            messagebox.showinfo("Nothing to Review", "No texture subfolders found.")
            return
        confirmed = messagebox.askokcancel(
            "Review Mode",
            f"Found {len(entries)} texture combination(s).\n\n"
            "Cycle through them and delete any you don't want.\n"
            "Deletions are permanent and cannot be undone.\n\nContinue?",
        )
        if not confirmed:
            return
        self.main_frame.pack_forget()
        self.review_frame.load(entries, output_dir)
        self.review_frame.pack(fill="both", expand=True)

    def _exit_review_mode(self, kept: int, deleted: int):
        self.review_frame.pack_forget()
        self.main_frame.pack(fill="both", expand=True)
        self._log(f"Review complete — kept {kept}, deleted {deleted}.")
        self.status_lbl.configure(
            text=f"Review complete — kept {kept}, deleted {deleted}.",
            fg=SUCCESS,
        )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app = App()
    app.mainloop()
