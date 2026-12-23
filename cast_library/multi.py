"""
"Cast Library · Multi Image (5)": up to five images or compositions in one node.

Every slot is edited like the single image node (gallery, masks, rotation,
composer) and has its own image output. An empty or switched off slot gives
None, which a node with an optional input treats like an unconnected one.
The slots are JSON in the 'slots' widget, written by web/cast_library_multi.js:
  [{ on, path, mask_source, fill_color, fill_outside, crop_data,
     compose, compose_data, compose_crop }, ...]
A slot is cropped while it has a rectangle: crop_data.rect for the image,
compose_crop for the composition ([x, y, w, h], relative).
"""

import json
import os
from typing import List, Optional

import numpy as np
import torch
from PIL import Image

from . import library as lib
from .node import MAX_SIDE, CastLibraryLoadImage

MULTI_ID = "CastLibrary_MultiImage"
MULTI_NAME = "Cast Library · Multi Image (5)"
LETTERS = "ABCDE"  # one slot and one output each
SLOTS = len(LETTERS)


class CastLibraryMultiImage:

    @classmethod
    def INPUT_TYPES(cls):
        resize = CastLibraryLoadImage.INPUT_TYPES()["required"]
        required = {"slots": ("STRING", {"default": "", "tooltip": "Written by the editor in the node"})}
        for name in ("resize", "width", "height", "keep_proportion", "divisible_by", "upscale_method"):
            kind, options = resize[name] if len(resize[name]) == 2 else (resize[name][0], {})
            options = dict(options)
            if name == "resize":
                options["tooltip"] = f"Resize picture A (at most {MAX_SIDE} px); the other pictures keep their size"
            if name in ("width", "height"):
                options.update(max=MAX_SIDE, tooltip=f"Target {name} of picture A (only used when resize is enabled)")
            required[name] = (kind, options)
        required["text"] = ("STRING", {
            "default": "", "multiline": True, "dynamicPrompts": False,
            "placeholder": "Text for the 'text' output, e.g. about picture A (optional)",
            "tooltip": "Free text, passed on unchanged at the 'text' output",
        })
        return {"required": required}

    RETURN_TYPES = ("IMAGE",) * SLOTS + ("STRING",)
    RETURN_NAMES = tuple(f"picture_{c}" for c in LETTERS) + ("text",)
    OUTPUT_TOOLTIPS = tuple(f"Image or composition {c}, at most {MAX_SIDE} px; nothing while the slot is empty or off"
                            for c in LETTERS) + ("The text from the node's text field",)
    FUNCTION = "load_images"
    CATEGORY = "Cast Library"
    DESCRIPTION = (f"Up to {SLOTS} images or compositions from your Cast Library, each with its own masks, rotation, "
                   f"saving and image output (at most {MAX_SIDE} px), plus one free text output.")

    # ------------------------------------------------------------------
    # slots
    # ------------------------------------------------------------------

    @staticmethod
    def parse_slots(slots: str) -> List[dict]:
        try:
            data = json.loads(slots or "[]")
        except json.JSONDecodeError:
            raise ValueError("slots is not valid JSON; pick the images in the node again") from None
        data = data if isinstance(data, list) else []
        data = [s if isinstance(s, dict) else {} for s in data[:SLOTS]]
        return data + [{} for _ in range(SLOTS - len(data))]

    @staticmethod
    def _layers(slot: dict) -> list:
        comp = CastLibraryLoadImage._parse_compose(slot.get("compose_data") or "")
        return [l for l in comp.get("layers") or [] if isinstance(l, dict) and l.get("path")]

    @classmethod
    def filled(cls, slot: dict) -> bool:
        return bool(cls._layers(slot)) if slot.get("compose") else bool((slot.get("path") or "").strip())

    @classmethod
    def active(cls, slot: dict) -> bool:
        return slot.get("on", True) is not False and cls.filled(slot)

    @staticmethod
    def _resize_args(resize) -> Optional[dict]:
        """Resize settings of picture A, limited to MAX_SIDE with the aspect kept; None = no resize."""
        if not isinstance(resize, dict) or not resize.get("resize"):
            return None
        w, h = max(1, int(resize.get("width") or 512)), max(1, int(resize.get("height") or 512))
        s = min(1.0, MAX_SIDE / max(w, h))
        return {"target_w": max(1, round(w * s)), "target_h": max(1, round(h * s)),
                "keep_proportion": bool(resize.get("keep_proportion")),
                "divisible_by": max(1, int(resize.get("divisible_by") or 1)),
                "method": resize.get("upscale_method") or "lanczos"}

    @staticmethod
    def _render_composition(slot: dict, saving: bool = False):
        """
        (H x W x 3 floats, layout) of the composition, cropped to its rectangle.
        Rendered larger when cropped, so the crop keeps its detail; for saving the
        longest side of the result is COMPOSE_SAVE_SIDE.
        """
        Node = CastLibraryLoadImage
        layout = Node._parse_compose(slot.get("compose_data") or "")
        rect = slot.get("compose_crop")
        if not Node._rect_to_pixels(rect, MAX_SIDE, MAX_SIDE):
            return Node.render_composition(layout, lib.COMPOSE_SAVE_SIDE if saving else None)[0], layout
        canvas = layout.get("canvas") or {}
        cw, ch = max(1, int(canvas.get("w", 1024))), max(1, int(canvas.get("h", 1024)))
        part = max(float(rect[2]) * cw, float(rect[3]) * ch) / max(cw, ch)  # share of the longest side
        side = MAX_SIDE / part if saving else min(max(cw, ch), MAX_SIDE / part)
        image, _ = Node.render_composition(layout, max(1, round(min(side, 2 * MAX_SIDE))))
        box = Node._rect_to_pixels(rect, image.shape[1], image.shape[0])
        if box:
            image = image[box[1]:box[3], box[0]:box[2]]
        h, w = image.shape[:2]
        k = lib.COMPOSE_SAVE_SIDE / max(w, h) if saving else min(1.0, MAX_SIDE / max(w, h))
        if k != 1.0:
            pil = Image.fromarray(np.clip(image * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")
            pil = pil.resize((max(1, round(w * k)), max(1, round(h * k))), Image.Resampling.LANCZOS)
            image = np.asarray(pil, dtype=np.float32) / 255.0
        return image, dict(layout, crop=list(rect))

    @classmethod
    def render_slot(cls, slot: dict, index: int, resize=None):
        """The image tensor of a filled slot; resize only counts for the first one."""
        node = CastLibraryLoadImage()
        if slot.get("compose"):
            image = torch.from_numpy(np.ascontiguousarray(cls._render_composition(slot)[0])).unsqueeze(0)
        else:
            source = "freehand" if slot.get("mask_source") == "freehand" else "MaskEditor"
            image = node._load_single(
                slot["path"], source, slot.get("fill_color") or "yellow", slot.get("crop_data") or "",
                False, bool(slot.get("fill_outside")), crop_rect=True)[0]
        args = cls._resize_args(resize) if index == 0 else None
        return node._resize(image, **args)[0] if args else image

    @classmethod
    def render_for_saving(cls, slot: dict, index: int, resize=None):
        """
        (H x W x 3 floats, name, layout). A single image is stored as it comes
        out of the node, a composition with its longest side at 2048 px like in
        the composer, together with its layout.
        """
        if not cls.filled(slot):
            raise ValueError("This slot is empty: pick an image or arrange a composition first.")
        if slot.get("compose"):
            image, layout = cls._render_composition(slot, saving=True)
            return image, "compose", layout
        image = cls.render_slot(slot, index, resize)[0].cpu().numpy()
        origin = lib.read_origin(lib.image_file(slot["path"])) if lib.is_dropped(slot["path"]) else ""
        return image, os.path.splitext(os.path.basename(origin or slot["path"]))[0], None

    # ------------------------------------------------------------------
    # main
    # ------------------------------------------------------------------

    def load_images(self, slots, resize, width, height, keep_proportion, divisible_by, upscale_method, text=""):
        settings = {"resize": resize, "width": width, "height": height, "keep_proportion": keep_proportion,
                    "divisible_by": divisible_by, "upscale_method": upscale_method}
        images = [self.render_slot(s, i, settings) if self.active(s) else None
                  for i, s in enumerate(self.parse_slots(slots))]
        return (*images, text or "")

    @classmethod
    def IS_CHANGED(cls, slots, **kwargs):
        try:
            state = [CastLibraryLoadImage.IS_CHANGED(s.get("path") or "", bool(s.get("compose")), s.get("compose_data") or "")
                     if cls.active(s) else "" for s in cls.parse_slots(slots)]
        except Exception:
            return float("nan")
        return float("nan") if any(isinstance(s, float) for s in state) else "|".join(state)

    @classmethod
    def VALIDATE_INPUTS(cls, slots):
        try:
            parsed = cls.parse_slots(slots)
            if not any(cls.active(s) for s in parsed):
                return "No image in any slot: open the gallery in the node and pick an image."
            for i, s in enumerate(parsed):
                if not cls.active(s):
                    continue
                state = CastLibraryLoadImage.VALIDATE_INPUTS(
                    s.get("path") or "", bool(s.get("compose")), s.get("compose_data") or "")
                if state is not True:
                    return f"Picture {LETTERS[i]}: {state}"
        except ValueError as e:
            return str(e)
        return True
