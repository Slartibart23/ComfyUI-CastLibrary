"""
Cast Library: folder tree, listing, organising, sidecar files and thumbnails.

The library is a plain folder tree below ComfyUI's user directory
(``ComfyUI/user/cast_library``), folders can be nested freely. Workflows only
store paths relative to that root, so moving or reinstalling ComfyUI does not
break them. A new library starts with:

    cast_library/
    ├── #TEMP/
    ├── ACCESSORIES/
    ├── BACKGROUNDS/
    ├── CLOTHES/
    └── PERSONS/

Next to every image optional sidecar files can exist (same stem); moving or
deleting an image in the node takes them along:

    anna_01.png
    anna_01.mask.png    mask painted in ComfyUI's MaskEditor (white = masked)
    anna_01.paint.png   colour painted in the MaskEditor (RGBA, drawn over the image)
    anna_01.shape.json  rectangle / freehand shape drawn in the node preview
    anna_01.origin.json original file name of an uploaded or dropped image
"""

import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from io import BytesIO
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageOps

ROOT_NAME = "cast_library"
DEFAULT_FOLDERS = ("#TEMP", "ACCESSORIES", "BACKGROUNDS", "CLOTHES", "PERSONS")

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif")
MASK_SUFFIX = ".mask.png"
PAINT_SUFFIX = ".paint.png"
SHAPE_SUFFIX = ".shape.json"
ORIGIN_SUFFIX = ".origin.json"
LAYOUT_SUFFIX = ".compose.json"  # editable layout of a composition saved by the Multi Image node
SIDECAR_SUFFIXES = (MASK_SUFFIX, PAINT_SUFFIX, SHAPE_SUFFIX, ORIGIN_SUFFIX, LAYOUT_SUFFIX)
THUMB_DIR = ".thumbs"
TRASH_DIR = ".trash"  # deleted files on systems without a reachable recycle bin
THUMB_SIZE = 320
MASK_EDITOR_SUBFOLDER = "cast_library"
# images dropped on a node without saving them in the library live in
# input/cast_library_drops and are addressed as "@drop/<file>"
DROP_PREFIX = "@drop"
DROPS_SUBFOLDER = "cast_library_drops"
# images dropped into the composer window: input/cast_library_drops/Temp_Compose
COMPOSE_DROP_DIR = DROP_PREFIX + "/Temp_Compose"
# compositions saved with "Save JPG" in the composer: library folder #Temp_Compose
COMPOSE_SAVE_FOLDER = "#Temp_Compose"
COMPOSE_SAVE_SIDE = 2048    # longest side of a saved composition
COMPOSE_SAVE_QUALITY = 95   # JPEG quality

_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_CLIPSPACE_PAINTED = re.compile(r"^clipspace-painted-masked-(\d+)\.png$")
_DROP_NAME = re.compile(r"^(.+)_[0-9a-f]{10}(\.[^.]+)$")

_root_override: Optional[str] = None


class LibraryError(Exception):
    """Error with a message that is shown to the user as is."""


# ----------------------------------------------------------------------
# root / paths
# ----------------------------------------------------------------------

def set_root(path: Optional[str]) -> None:
    """Use another root folder (tests)."""
    global _root_override
    _root_override = path


def root_dir() -> str:
    if _root_override:
        return _root_override
    import folder_paths
    return os.path.join(folder_paths.get_user_directory(), ROOT_NAME)


def ensure_root() -> str:
    """Create the root folder; on first creation also the default folders."""
    root = root_dir()
    if not os.path.isdir(root):
        for name in DEFAULT_FOLDERS:
            os.makedirs(os.path.join(root, name), exist_ok=True)
    return root


def natural_key(name: str):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def clean_rel(rel: str) -> str:
    """Normalize a relative library path to 'a/b/c' (forward slashes)."""
    rel = (rel or "").replace("\\", "/").strip().strip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    for p in parts:
        if p == ".." or p.startswith("."):
            raise LibraryError(f"Invalid library path: {rel!r}")
    return "/".join(parts)


def drops_dir() -> str:
    import folder_paths
    return os.path.join(folder_paths.get_input_directory(), DROPS_SUBFOLDER)


def _inside(base: str, full: str) -> bool:
    try:
        return os.path.commonpath([base, full]) == base
    except ValueError:  # other drive
        return False


def resolve(rel: str) -> str:
    """Absolute path for a relative library path ('@drop/...' = dropped images); never leaves its base."""
    rel = clean_rel(rel)
    head, _, rest = rel.partition("/")
    if head == DROP_PREFIX:
        base, rel = os.path.abspath(drops_dir()), rest
        os.makedirs(base, exist_ok=True)
    else:
        base = os.path.abspath(ensure_root())
    full = os.path.abspath(os.path.join(base, *rel.split("/"))) if rel else base
    if not _inside(base, full):
        raise LibraryError(f"Invalid library path: {rel!r}")
    return full


def to_rel(full: str) -> str:
    full = os.path.abspath(full)
    root = os.path.abspath(root_dir())
    if not _inside(root, full):
        drops = os.path.abspath(drops_dir())
        if _inside(drops, full):
            rel = os.path.relpath(full, drops).replace("\\", "/")
            return DROP_PREFIX if rel == "." else f"{DROP_PREFIX}/{rel}"
    rel = os.path.relpath(full, root).replace("\\", "/")
    return "" if rel == "." else rel


def is_dropped(rel: str) -> bool:
    return clean_rel(rel).partition("/")[0] == DROP_PREFIX


def is_image_name(name: str) -> bool:
    low = name.lower()
    return (low.endswith(IMAGE_EXTENSIONS) and not low.endswith((MASK_SUFFIX, PAINT_SUFFIX))
            and not name.startswith("."))


def mask_path(image_full: str) -> str:
    return os.path.splitext(image_full)[0] + MASK_SUFFIX


def paint_path(image_full: str) -> str:
    return os.path.splitext(image_full)[0] + PAINT_SUFFIX


def _mtime(path: str) -> int:
    return int(os.stat(path).st_mtime_ns) if os.path.isfile(path) else 0


def shape_path(image_full: str) -> str:
    return os.path.splitext(image_full)[0] + SHAPE_SUFFIX


def origin_path(image_full: str) -> str:
    return os.path.splitext(image_full)[0] + ORIGIN_SUFFIX


def layout_path(image_full: str) -> str:
    return os.path.splitext(image_full)[0] + LAYOUT_SUFFIX


def read_origin(image_full: str) -> str:
    """Original file name of an uploaded / dropped image, or '' if unknown."""
    try:
        with open(origin_path(image_full), "r", encoding="utf-8") as f:
            name = json.load(f).get("name")
        if isinstance(name, str) and name:
            return name
    except (OSError, ValueError, AttributeError):
        pass
    # dropped before origins were stored: "<stem>_<hash><ext>" gives back the name
    if is_dropped(to_rel(image_full)):
        m = _DROP_NAME.match(os.path.basename(image_full))
        if m:
            return m.group(1) + m.group(2)
    return ""


def write_origin(image_full: str, name: str) -> None:
    with open(origin_path(image_full), "w", encoding="utf-8") as f:
        json.dump({"name": name}, f, ensure_ascii=False)


def check_name(name: str) -> str:
    """Validate a new folder name."""
    name = (name or "").strip()
    if not name:
        raise LibraryError("Please enter a name.")
    if name.startswith(".") or name.endswith(".") or _INVALID_NAME.search(name):
        raise LibraryError(f'"{name}" is not a valid folder name (not allowed: < > : " / \\ | ? * and a leading or trailing dot).')
    if len(name) > 80:
        raise LibraryError("The name is too long (max. 80 characters).")
    if name.lower() == DROP_PREFIX:
        raise LibraryError(f'"{DROP_PREFIX}" is reserved for dropped images.')
    return name


def image_file(rel: str) -> str:
    """Absolute path of an existing library image."""
    full = resolve(rel)
    if not os.path.isfile(full) or not is_image_name(os.path.basename(full)):
        raise LibraryError(f"Image not found in the library: {rel!r}")
    return full


def folder_dir(rel: str) -> str:
    """Absolute path of an existing library folder ('' = the library root)."""
    full = resolve(rel)
    if not os.path.isdir(full):
        raise LibraryError(f"Folder not found in the library: {rel!r}")
    return full


def describe(rel: str) -> Tuple[str, str]:
    """(folder path, folder name) of an image, e.g. ('PERSONS/Anna/Face', 'Face'); dropped images: ('', '')."""
    if is_dropped(rel):
        return "", ""
    folder = clean_rel(rel).rpartition("/")[0]
    return folder, folder.rpartition("/")[2]


# ----------------------------------------------------------------------
# listing
# ----------------------------------------------------------------------

def _subdirs(full: str) -> List[str]:
    try:
        names = [n for n in os.listdir(full) if not n.startswith(".") and os.path.isdir(os.path.join(full, n))]
    except FileNotFoundError:
        return []
    return sorted(names, key=natural_key)


def _image_names(full: str) -> List[str]:
    try:
        names = [n for n in os.listdir(full) if is_image_name(n) and os.path.isfile(os.path.join(full, n))]
    except FileNotFoundError:
        return []
    # by stem first, so "face.png" comes before "face (1).png"
    return sorted(names, key=lambda n: (natural_key(os.path.splitext(n)[0]), n.lower()))


def _folder_entry(full: str) -> dict:
    return {
        "path": to_rel(full),
        "name": os.path.basename(full),
        "count": len(_image_names(full)),
        "children": [_folder_entry(os.path.join(full, d)) for d in _subdirs(full)],
    }


def tree() -> dict:
    """The whole folder tree; the root entry has path '' and holds the top-level folders."""
    root = ensure_root()
    entry = _folder_entry(root)
    entry["name"] = "Cast Library"
    return {"root": root, "tree": entry}


def image_info(full: str) -> dict:
    st = os.stat(full)
    return {
        "name": os.path.basename(full),
        "path": to_rel(full),
        "v": f"{st.st_mtime_ns}-{st.st_size}",
        "mask": _mtime(mask_path(full)),
        "paint": _mtime(paint_path(full)),
        "shape": os.path.isfile(shape_path(full)),
        "layout": os.path.isfile(layout_path(full)),
        "origin": read_origin(full),
    }


def list_images(dir_rel: str) -> List[dict]:
    full = folder_dir(dir_rel)
    return [image_info(os.path.join(full, n)) for n in _image_names(full)]


# ----------------------------------------------------------------------
# organising: folders and images
# ----------------------------------------------------------------------

def _free_name(folder: str, stem: str, ext: str) -> str:
    """'stem.ext' in folder, or 'stem (n).ext' if taken (also by a sidecar of that stem)."""
    candidate, n = stem, 1
    while os.path.exists(os.path.join(folder, candidate + ext)) or any(
            os.path.exists(os.path.join(folder, candidate + s)) for s in SIDECAR_SUFFIXES):
        candidate = f"{stem} ({n})"
        n += 1
    return candidate


def _sidecars(image_full: str) -> List[str]:
    return [p for p in (mask_path(image_full), paint_path(image_full), shape_path(image_full), origin_path(image_full),
                        layout_path(image_full))
            if os.path.isfile(p)]


def _to_trash(paths: List[str]) -> None:
    """Move files / folders to the recycle bin (Windows) or the library's .trash folder."""
    if sys.platform == "win32":
        _windows_recycle(paths)
        return
    trash = os.path.join(ensure_root(), TRASH_DIR, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(trash, exist_ok=True)
    for p in paths:
        stem, ext = os.path.splitext(os.path.basename(p))
        shutil.move(p, os.path.join(trash, _free_name(trash, stem, ext) + ext))


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


def _windows_recycle(paths: List[str]) -> None:
    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = _SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = "".join(os.path.abspath(p) + "\0" for p in paths) + "\0"
    op.fFlags = FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result or op.fAnyOperationsAborted:
        raise LibraryError(f"Could not move to the recycle bin (error {result:#x}). Is a file open in another program?")


def create_folder(parent_rel: str, name: str) -> str:
    full = os.path.join(folder_dir(parent_rel), check_name(name))
    if os.path.exists(full):
        raise LibraryError(f'"{os.path.basename(full)}" already exists.')
    os.makedirs(full)
    return to_rel(full)


def _existing_folder(rel: str) -> str:
    if not clean_rel(rel) or is_dropped(rel):
        raise LibraryError("The library root itself cannot be changed.")
    return folder_dir(rel)


def rename_folder(rel: str, name: str) -> str:
    full = _existing_folder(rel)
    target = os.path.join(os.path.dirname(full), check_name(name))
    if os.path.normcase(target) != os.path.normcase(full) and os.path.exists(target):
        raise LibraryError(f'"{name.strip()}" already exists.')
    old_rel = to_rel(full)
    os.rename(full, target)
    _remap_layouts(_prefix_remap(old_rel, to_rel(target)))
    return to_rel(target)


def move_folder(rel: str, target_rel: str) -> str:
    full = _existing_folder(rel)
    parent = folder_dir(target_rel)
    if os.path.normcase(parent) == os.path.normcase(full) or \
            os.path.normcase(parent).startswith(os.path.normcase(full) + os.sep):
        raise LibraryError("A folder cannot be moved into itself.")
    target = os.path.join(parent, os.path.basename(full))
    if os.path.normcase(target) == os.path.normcase(full):
        return to_rel(full)
    if os.path.exists(target):
        raise LibraryError(f'"{os.path.basename(full)}" already exists in the target folder.')
    old_rel = to_rel(full)
    shutil.move(full, target)
    _remap_layouts(_prefix_remap(old_rel, to_rel(target)))
    return to_rel(target)


def delete_folder(rel: str) -> None:
    _to_trash([_existing_folder(rel)])


def move_images(rels: List[str], target_rel: str) -> Dict[str, str]:
    """Move images (with their sidecars) into a folder. Returns {old path: new path}."""
    target = folder_dir(target_rel)
    moved = {}
    for rel in rels:
        full = image_file(rel)
        if os.path.normcase(os.path.dirname(full)) == os.path.normcase(target):
            continue
        stem, ext = os.path.splitext(os.path.basename(full))
        new_stem = _free_name(target, stem, ext)
        for old in [full] + _sidecars(full):
            suffix = os.path.basename(old)[len(stem):]
            shutil.move(old, os.path.join(target, new_stem + suffix))
        moved[to_rel(full)] = to_rel(os.path.join(target, new_stem + ext))
    if moved:
        _remap_layouts(moved.get)
    return moved


def delete_images(rels: List[str]) -> None:
    paths = []
    for rel in rels:
        full = image_file(rel)
        paths += [full] + _sidecars(full)
    if paths:
        _to_trash(paths)


# ----------------------------------------------------------------------
# upload
# ----------------------------------------------------------------------

def _safe_stem(stem: str) -> str:
    """File name without extension: no forbidden characters, never the name of a sidecar file."""
    stem = _INVALID_NAME.sub("_", stem or "").strip(" .") or "image"
    for marker in (".mask", ".paint"):
        if stem.lower().endswith(marker):
            stem = stem[:-len(marker)] + "_" + marker[1:]
    return stem


def save_upload(dir_rel: str, filename: str, data: bytes) -> str:
    """Store an uploaded image in a library folder; never overwrites. Returns the relative path."""
    if is_dropped(dir_rel):
        os.makedirs(resolve(dir_rel), exist_ok=True)  # e.g. @drop/Temp_Compose on first use
    folder = folder_dir(dir_rel)
    base = os.path.basename((filename or "").replace("\\", "/")).strip()
    stem, ext = os.path.splitext(base)
    stem = _safe_stem(stem)
    ext = ext.lower()
    if ext not in IMAGE_EXTENSIONS:
        raise LibraryError(f"Not a supported image file: {base!r}")
    try:
        with Image.open(BytesIO(data)) as im:
            im.verify()
    except Exception:
        raise LibraryError(f"The file is not a readable image: {base!r}") from None
    if is_dropped(dir_rel):
        # named by content: dropping the same image again reuses the file
        target = os.path.join(folder, f"{stem}_{hashlib.sha1(data).hexdigest()[:10]}{ext}")
        if os.path.isfile(target):
            if not os.path.isfile(origin_path(target)):
                write_origin(target, base)
            return to_rel(target)
    else:
        target = os.path.join(folder, _free_name(folder, stem, ext) + ext)
    with open(target, "wb") as f:
        f.write(data)
    write_origin(target, base)
    return to_rel(target)


def save_result(image: Image.Image, dir_rel: str, pattern: str, fmt: str, name: str, slot: str,
                layout: Optional[dict] = None) -> str:
    """
    Store a slot of the Multi Image node in a library folder; never overwrites.
    pattern: file name with {name}, {slot}, {date}, {time}; fmt: 'jpg' (quality
    95) or 'png'; layout: composition kept next to the image for editing later.
    """
    dir_rel = clean_rel(dir_rel)
    if is_dropped(dir_rel):
        raise LibraryError("Please choose a library folder to save in.")
    if dir_rel == COMPOSE_SAVE_FOLDER:
        os.makedirs(resolve(dir_rel), exist_ok=True)  # the default folder, on first use
    folder = folder_dir(dir_rel)
    values = {"name": name or "image", "slot": slot, "date": time.strftime("%Y-%m-%d"),
              "time": time.strftime("%H%M%S")}
    stem = re.sub(r"\{(name|slot|date|time)\}", lambda m: values[m.group(1)], (pattern or "").strip() or "{name}")
    stem = _safe_stem(stem[:150])
    ext = ".png" if str(fmt).lower() == "png" else ".jpg"
    stem = _free_name(folder, stem, ext)
    target = os.path.join(folder, stem + ext)
    if ext == ".png":
        image.convert("RGB").save(target, "PNG", compress_level=4)
    else:
        image.convert("RGB").save(target, "JPEG", quality=COMPOSE_SAVE_QUALITY, subsampling=0, optimize=True)
    if layout:
        _write_json(layout_path(target), layout)
    return to_rel(target)


def _write_json(target: str, data: dict) -> None:
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, target)


def read_layout(rel: str) -> dict:
    """The editable composition saved with an image."""
    try:
        with open(layout_path(image_file(rel)), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("layers"), list):
        raise LibraryError("No editable composition is stored with this image.")
    return data


def _prefix_remap(old: str, new: str):
    return lambda p: new if p == old else new + p[len(old):] if p.startswith(old + "/") else None


def _remap_layouts(remap) -> None:
    """Images or folders were moved: saved layouts follow them. remap(path) -> new path or None."""
    for folder, dirs, files in os.walk(root_dir()):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for n in files:
            if not n.endswith(LAYOUT_SUFFIX):
                continue
            path = os.path.join(folder, n)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                hit = False
                for layer in data.get("layers") or []:
                    new = remap(layer.get("path") or "")
                    if new:
                        layer["path"], hit = new, True
                background = data.get("background") or {}
                new = remap(background.get("image") or "")
                if new:
                    background["image"], hit = new, True
                if hit:
                    _write_json(path, data)
            except (OSError, ValueError, AttributeError) as e:
                print(f"[CastLibrary] layout {path} not updated: {e}")


def save_composition(image: Image.Image) -> str:
    """Store a rendered composition as JPEG in #Temp_Compose; never overwrites. Returns the relative path."""
    folder = os.path.join(ensure_root(), COMPOSE_SAVE_FOLDER)
    os.makedirs(folder, exist_ok=True)
    stem = _free_name(folder, time.strftime("compose_%Y-%m-%d_%H%M%S"), ".jpg")
    target = os.path.join(folder, stem + ".jpg")
    image.convert("RGB").save(target, "JPEG", quality=COMPOSE_SAVE_QUALITY, subsampling=0, optimize=True)
    return to_rel(target)


# ----------------------------------------------------------------------
# images, masks, shapes
# ----------------------------------------------------------------------

def open_rgb_alpha(full: str) -> Tuple[Image.Image, Optional[Image.Image]]:
    """First frame, EXIF-rotated: (RGB image, alpha channel or None)."""
    with Image.open(full) as im:
        im = ImageOps.exif_transpose(im)
        im.load()
        alpha = None
        if "A" in im.getbands():
            alpha = im.getchannel("A")
        elif im.mode == "P" and "transparency" in im.info:
            alpha = im.convert("RGBA").getchannel("A")
        return im.convert("RGB"), alpha


def load_mask(image_full: str, size: Tuple[int, int]) -> Optional[Image.Image]:
    """The MaskEditor sidecar mask as 'L' image (white = masked) at ``size``, or None."""
    mp = mask_path(image_full)
    if not os.path.isfile(mp):
        return None
    with Image.open(mp) as m:
        m = m.convert("L")
        if m.size != size:
            m = m.resize(size, Image.Resampling.BILINEAR)
        return m


def load_paint(image_full: str, size: Tuple[int, int]) -> Optional[Image.Image]:
    """The colour painted in the MaskEditor as 'RGBA' image at ``size``, or None."""
    pp = paint_path(image_full)
    if not os.path.isfile(pp):
        return None
    with Image.open(pp) as p:
        p = p.convert("RGBA")
        if p.size != size:
            p = p.resize(size, Image.Resampling.BILINEAR)
        return p


def read_shape(image_full: str) -> dict:
    sp = shape_path(image_full)
    if not os.path.isfile(sp):
        return {}
    try:
        with open(sp, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_shape(image_full: str, data: dict) -> None:
    sp = shape_path(image_full)
    clean = {}
    if isinstance(data, dict):
        if isinstance(data.get("rect"), list) and len(data["rect"]) == 4:
            clean["rect"] = data["rect"]
        if isinstance(data.get("strokes"), list) and data["strokes"]:
            clean["strokes"] = data["strokes"]
    if not clean:
        if os.path.isfile(sp):
            os.remove(sp)
        return
    with open(sp, "w", encoding="utf-8") as f:
        json.dump(clean, f, separators=(",", ":"))


def delete_mask(image_full: str) -> None:
    mp = mask_path(image_full)
    if os.path.isfile(mp):
        os.remove(mp)


def delete_paint(image_full: str) -> None:
    pp = paint_path(image_full)
    if os.path.isfile(pp):
        os.remove(pp)


def thumbnail(rel: str) -> str:
    """Path of a cached JPEG thumbnail of a library image."""
    full = image_file(rel)
    st = os.stat(full)
    paint_v = _mtime(paint_path(full))
    key = hashlib.sha1(f"{to_rel(full)}|{st.st_mtime_ns}|{st.st_size}|{paint_v}|{THUMB_SIZE}".encode("utf-8")).hexdigest()
    folder = os.path.join(ensure_root(), THUMB_DIR)
    target = os.path.join(folder, key + ".jpg")
    if os.path.isfile(target):
        return target
    os.makedirs(folder, exist_ok=True)
    if sys.platform == "win32":
        _hide_on_windows(folder)
    rgb, alpha = open_rgb_alpha(full)
    paint = load_paint(full, rgb.size) if paint_v else None
    if paint is not None:
        rgb = Image.alpha_composite(rgb.convert("RGBA"), paint).convert("RGB")
    if alpha is not None:
        bg = Image.new("RGB", rgb.size, (40, 40, 40))
        bg.paste(rgb, mask=alpha)
        rgb = bg
    rgb.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
    tmp = target + ".tmp"
    rgb.save(tmp, "JPEG", quality=85)
    os.replace(tmp, target)
    return target


# ----------------------------------------------------------------------
# rotation (per node: stored in crop_data as "rot": {"a": deg, "fill": "#rrggbb", "crop": bool})
# ----------------------------------------------------------------------
# a = clockwise degrees. Free angles enlarge the picture so nothing is lost
# (the new corners get the fill colour) or, with crop, cut it down to the
# largest rectangle without empty corners. Same geometry as rotGeom() in
# web/cast_library.js.

def normalize_rot(rot) -> dict:
    """{'a': clockwise degrees in (-180, 180], 'fill': '#rrggbb', 'crop': bool}."""
    rot = rot if isinstance(rot, dict) else {}
    try:
        a = float(rot.get("a") or 0.0)
    except (TypeError, ValueError):
        a = 0.0
    if not math.isfinite(a):
        a = 0.0
    a = round(a * 2) / 2 % 360.0  # 0.5° steps
    if a > 180.0:
        a -= 360.0
    fill = str(rot.get("fill") or "#000000")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", fill):
        fill = "#000000"
    return {"a": a, "fill": fill.lower(), "crop": bool(rot.get("crop"))}


def rot_active(rot: dict) -> bool:
    return bool(rot) and rot.get("a", 0.0) != 0.0


def _quarter(a: float) -> Optional[int]:
    """Number of clockwise quarter turns if a is a multiple of 90°, else None."""
    q = a / 90.0
    return int(round(q)) % 4 if abs(q - round(q)) < 1e-9 else None


def inner_rect(w: float, h: float, a: float) -> Tuple[float, float]:
    """Largest axis-aligned rectangle inside a w x h rectangle rotated by a degrees."""
    if w <= 0 or h <= 0:
        return 0.0, 0.0
    rad = math.radians(a)
    sin_a, cos_a = abs(math.sin(rad)), abs(math.cos(rad))
    long_side, short_side = (w, h) if w >= h else (h, w)
    if short_side <= 2.0 * sin_a * cos_a * long_side or abs(sin_a - cos_a) < 1e-10:
        x = 0.5 * short_side
        return (x / sin_a, x / cos_a) if w >= h else (x / cos_a, x / sin_a)
    cos_2a = cos_a * cos_a - sin_a * sin_a
    return (w * cos_a - h * sin_a) / cos_2a, (h * cos_a - w * sin_a) / cos_2a


def hex_rgb(color: str) -> Tuple[int, int, int]:
    c = (color or "#000000").lstrip("#")
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (0, 0, 0)


def _fill_for(mode: str, fill):
    if mode in ("L", "1", "I", "F"):
        return fill if isinstance(fill, (int, float)) else 0
    if mode in ("RGBA", "RGBa", "LA"):
        return tuple(fill) + (255,) if isinstance(fill, tuple) and len(fill) == 3 else (fill or (0, 0, 0, 0))
    return fill if isinstance(fill, tuple) else (0, 0, 0)


def _center_crop(im: Image.Image, w: int, h: int) -> Image.Image:
    left, top = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((left, top, left + w, top + h))


def _resample(mode: str):
    return Image.Resampling.BILINEAR if mode == "L" else Image.Resampling.BICUBIC


def rotate_image(im: Image.Image, rot: dict, fill=None) -> Image.Image:
    """
    Rotate a PIL image as the node shows it. fill: colour of new corners
    (RGB tuple / int for 'L'; None = transparent for RGBA, 0 for L).
    """
    if not rot_active(rot):
        return im
    a = rot["a"]
    q = _quarter(a)
    if q is not None:
        return im.transpose({1: Image.Transpose.ROTATE_270, 2: Image.Transpose.ROTATE_180,
                             3: Image.Transpose.ROTATE_90}[q]) if q else im
    w, h = im.size
    mode = im.mode
    work = im.convert("RGBa") if mode == "RGBA" else im  # premultiplied: no dark fringes
    out = work.rotate(-a, resample=_resample(mode), expand=True,
                      fillcolor=_fill_for(work.mode, fill) if fill is not None or mode != "RGBA" else None)
    if mode == "RGBA":
        out = out.convert("RGBA")
    if rot.get("crop"):
        cw, ch = inner_rect(w, h, a)
        out = _center_crop(out, max(1, int(cw)), max(1, int(ch)))
    return out


def unrotate_image(im: Image.Image, rot: dict, size: Tuple[int, int], fill=None) -> Image.Image:
    """Inverse of rotate_image: back to the original orientation and size."""
    if not rot_active(rot):
        return im if im.size == size else im.resize(size, _resample(im.mode))
    a = rot["a"]
    q = _quarter(a)
    if q is not None:
        back = im.transpose({1: Image.Transpose.ROTATE_90, 2: Image.Transpose.ROTATE_180,
                             3: Image.Transpose.ROTATE_270}[q]) if q else im
        return back if back.size == size else back.resize(size, _resample(im.mode))
    mode = im.mode
    # size of the enlarged picture the forward rotation produced
    exp_w, exp_h = Image.new("L", size).rotate(-a, expand=True).size
    if rot.get("crop") or im.size != (exp_w, exp_h):
        if rot.get("crop"):
            pad = Image.new(mode, (exp_w, exp_h), _fill_for(mode, fill) if fill is not None else 0)
            pad.paste(im, ((exp_w - im.width) // 2, (exp_h - im.height) // 2))
            im = pad
        else:
            im = im.resize((exp_w, exp_h), _resample(mode))
    work = im.convert("RGBa") if mode == "RGBA" else im
    back = work.rotate(a, resample=_resample(mode), expand=True,
                       fillcolor=_fill_for(work.mode, fill) if fill is not None or mode != "RGBA" else None)
    if mode == "RGBA":
        back = back.convert("RGBA")
    return _center_crop(back, *size)


def _hide_on_windows(path: str) -> None:
    try:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)  # FILE_ATTRIBUTE_HIDDEN
    except Exception:
        pass


# ----------------------------------------------------------------------
# ComfyUI MaskEditor bridge
# ----------------------------------------------------------------------
# The MaskEditor only reads images through ComfyUI's /view route. For a
# library image the node points it at input/cast_library/
# clipspace-painted-masked-<n>.png. For files named like that the MaskEditor
# also loads clipspace-mask-<n>.png (image + mask in the alpha channel,
# transparent = masked) and clipspace-paint-<n>.png (the colour layer) from the
# same folder, so a stored mask and stored paint come back for editing.
# After saving, the MaskEditor uploads new clipspace-mask-<ts>.png and
# clipspace-paint-<ts>.png to input/; they become the sidecar files
# <name>.mask.png and <name>.paint.png next to the library image.

def _save_png(img: Image.Image, target: str) -> None:
    tmp = target + ".tmp.png"
    img.save(tmp, "PNG", compress_level=1)
    os.replace(tmp, target)


def _cleanup_editor_folder(folder: str, keep_days: float = 2.0) -> None:
    limit = time.time() - keep_days * 86400
    try:
        for n in os.listdir(folder):
            p = os.path.join(folder, n)
            if n.startswith("clipspace-") and os.path.isfile(p) and os.path.getmtime(p) < limit:
                os.remove(p)
    except OSError:
        pass


def mask_editor_source(rel: str, rot=None) -> dict:
    """The MaskEditor's input for a library image, rotated like the node shows it."""
    import folder_paths
    full = image_file(rel)
    rot = normalize_rot(rot)
    st = os.stat(full)
    rot_key = json.dumps(rot, sort_keys=True) if rot_active(rot) else ""
    key = hashlib.sha1(
        f"{to_rel(full)}|{st.st_mtime_ns}|{st.st_size}|{_mtime(mask_path(full))}|{_mtime(paint_path(full))}|{rot_key}"
        .encode("utf-8")).hexdigest()
    n = int(key[:13], 16)  # digits only: the MaskEditor parses the number
    folder = os.path.join(folder_paths.get_input_directory(), MASK_EDITOR_SUBFOLDER)
    names = {k: f"clipspace-{k}-{n}.png" for k in ("mask", "paint", "painted-masked")}
    if not all(os.path.isfile(os.path.join(folder, v)) for v in names.values()):
        os.makedirs(folder, exist_ok=True)
        _cleanup_editor_folder(folder)
        rgb, alpha = open_rgb_alpha(full)
        mask = load_mask(full, rgb.size)
        if mask is not None:
            alpha = Image.fromarray(255 - np.asarray(mask, dtype=np.uint8))
        elif alpha is None:
            alpha = Image.new("L", rgb.size, 255)
        paint = load_paint(full, rgb.size) or Image.new("RGBA", rgb.size, (0, 0, 0, 0))
        if rot_active(rot):
            rgb = rotate_image(rgb, rot, hex_rgb(rot["fill"]))
            alpha = rotate_image(alpha, rot, 255)  # new corners: not masked
            paint = rotate_image(paint, rot)
        masked = rgb.copy()
        masked.putalpha(alpha)
        painted = Image.alpha_composite(rgb.convert("RGBA"), paint)
        painted.putalpha(alpha)
        _save_png(masked, os.path.join(folder, names["mask"]))
        _save_png(paint, os.path.join(folder, names["paint"]))
        _save_png(painted, os.path.join(folder, names["painted-masked"]))
    return {"filename": names["painted-masked"], "subfolder": MASK_EDITOR_SUBFOLDER, "type": "input"}


def import_mask_editor_result(rel: str, painted_filename: str, subfolder: str = "clipspace", rot=None) -> dict:
    """
    Store the MaskEditor result as sidecar files (mask and colour layer).
    rot: the rotation the MaskEditor was shown; the result is turned back into
    the image's own orientation. With free angles only the part that was
    visible replaces the stored mask / colour.
    Returns {"mask": bool, "paint": bool}: whether each one is kept (empty ones are removed).
    """
    import folder_paths
    full = image_file(rel)
    rot = normalize_rot(rot)
    m = _CLIPSPACE_PAINTED.match(painted_filename or "")
    sub = clean_rel(subfolder or "")
    # frontend 1.55 uploads the layers to input/ itself, older ones to input/clipspace
    if not m or sub not in ("", "clipspace"):
        raise LibraryError(f"Unexpected MaskEditor file: {sub}/{painted_filename}")
    base = os.path.join(folder_paths.get_input_directory(), sub)
    src = os.path.join(base, f"clipspace-mask-{m.group(1)}.png")
    if not os.path.isfile(src):
        raise LibraryError(f"MaskEditor mask not found: {src}")
    with Image.open(full) as orig:
        size = ImageOps.exif_transpose(orig).size

    with Image.open(src) as im:
        alpha = im.convert("RGBA").getchannel("A")
    mask_img = Image.fromarray(255 - np.asarray(alpha, dtype=np.uint8), "L")
    shown = mask_img.size
    cover = None  # how much of each original pixel the MaskEditor showed (free angles)
    if rot_active(rot) and _quarter(rot["a"]) is None:
        cover = np.asarray(unrotate_image(Image.new("L", shown, 255), rot, size, 0), np.float32) / 255.0
    mask_img = unrotate_image(mask_img, rot, size, 0)
    if cover is not None:
        old = load_mask(full, size)
        old = np.asarray(old, np.float32) if old is not None else np.zeros((size[1], size[0]), np.float32)
        merged = old * (1.0 - cover) + np.asarray(mask_img, np.float32) * cover
        mask_img = Image.fromarray(np.clip(merged + 0.5, 0, 255).astype(np.uint8), "L")
    has_mask = bool(np.asarray(mask_img).any())
    if has_mask:
        _save_png(mask_img, mask_path(full))
    else:
        delete_mask(full)

    has_paint = False
    paint_src = os.path.join(base, f"clipspace-paint-{m.group(1)}.png")
    if os.path.isfile(paint_src):
        with Image.open(paint_src) as p:
            paint = p.convert("RGBA")
        if paint.size != shown:
            paint = paint.resize(shown, Image.Resampling.BILINEAR)
        paint = unrotate_image(paint, rot, size)
        if cover is not None:
            old = load_paint(full, size)
            old = np.asarray(old, np.float32) if old is not None else np.zeros((size[1], size[0], 4), np.float32)
            c = cover[..., None]
            merged = old * (1.0 - c) + np.asarray(paint, np.float32) * c
            paint = Image.fromarray(np.clip(merged + 0.5, 0, 255).astype(np.uint8), "RGBA")
        has_paint = bool(np.asarray(paint.getchannel("A")).any())
        if has_paint:
            _save_png(paint, paint_path(full))
        else:
            delete_paint(full)
    return {"mask": has_mask, "paint": has_paint}


# ----------------------------------------------------------------------
# explorer
# ----------------------------------------------------------------------

def open_in_explorer(rel: str) -> None:
    full = resolve(rel)
    if not os.path.exists(full):
        raise LibraryError(f"Not found in the library: {rel!r}")
    if sys.platform == "win32":
        if os.path.isfile(full):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(full)])
        else:
            os.startfile(os.path.normpath(full))  # noqa: S606 - local folder only
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", full] if os.path.isfile(full) else ["open", full])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(full) if os.path.isfile(full) else full])
