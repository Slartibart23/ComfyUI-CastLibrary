"""
Cast Library · Load & Resize Image

Loads an image from the Cast Library (a free folder tree such as
PERSONS/Anna/Face or BACKGROUNDS), optionally resizes it and outputs a mask:

  * MaskEditor  the mask painted in ComfyUI's MaskEditor, stored next to the
                image (<name>.mask.png); without one the image's alpha channel
  * rectangle   the rectangle drawn in the node preview
  * freehand    the shape painted in the node preview; outside it the image is
                filled with fill_color

Colour painted with the MaskEditor's paint brush is stored next to the image
(<name>.paint.png) and drawn into the output image in every mask_source mode.

Rectangle and freehand shapes are kept in the workflow and next to the image
(<name>.shape.json), so they come back whenever the image is picked again.

With crop_to_mask on, image and mask are cropped to the bounding box of the
mask (like KJNodes "Image Crop By Mask"); without a mask nothing is cropped.

Images whose longest side is larger than MAX_SIDE (2048 px) after the crop are
scaled down proportionally to MAX_SIDE before the optional resize; the file in
the library stays untouched.

With compose on, the node instead outputs a composition of several library
images (arranged like "Stitch Images" or freely placed, cropped and scaled in
the composer window), optionally painted over with solid colours; its longest
side is at most MAX_SIDE and the mask is empty.

Resize and mask logic is taken from "Load & Resize Image + Filename"
(Slartibart23), which is based on KJNodes LoadAndResizeImage by kijai
(https://github.com/kijai/ComfyUI-KJNodes, GPL-3.0). This file is therefore
licensed under the GNU General Public License v3.0 (see LICENSE).
"""

import hashlib
import json
import os
from typing import Optional, Tuple

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFilter

from comfy.utils import common_upscale

from . import library as lib

NODE_ID = "CastLibrary_LoadImage"
NODE_NAME = "Cast Library · Load & Resize Image"
MAX_SIDE = 2048  # longest side of the loaded image, larger images are scaled down

FILL_COLORS = {
    "yellow": (1.0, 1.0, 0.0),
    "red": (1.0, 0.0, 0.0),
    "green": (0.0, 1.0, 0.0),
    "blue": (0.0, 0.0, 1.0),
    "white": (1.0, 1.0, 1.0),
    "black": (0.0, 0.0, 0.0),
}


class CastLibraryLoadImage:

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "library_image": (
                    "STRING",
                    {
                        "default": "",
                        "tooltip": "Library image, relative to ComfyUI/user/cast_library. "
                                   "Pick it with the gallery in the node",
                    },
                ),
                "resize": ("BOOLEAN", {"default": False}),
                "width": ("INT", {"default": 512, "min": 1, "max": 16384, "step": 1,
                                  "tooltip": "Target width (only used when resize is enabled)"}),
                "height": ("INT", {"default": 512, "min": 1, "max": 16384, "step": 1,
                                   "tooltip": "Target height (only used when resize is enabled)"}),
                "keep_proportion": ("BOOLEAN", {"default": False}),
                "divisible_by": ("INT", {"default": 32, "min": 1, "max": 256, "step": 1,
                                         "tooltip": "Round output dimensions to be divisible by this value"}),
                "upscale_method": (["nearest-exact", "bilinear", "area", "bicubic", "lanczos"],
                                   {"default": "lanczos"}),
                "mask_source": (
                    ["MaskEditor", "rectangle", "freehand"],
                    {
                        "default": "MaskEditor",
                        "tooltip": "Which mask comes out at 'mask' (crop with e.g. Image Crop By Mask). "
                                   "MaskEditor: the mask painted via the Mask Editor button / right-click -> "
                                   "Open in MaskEditor, stored with the library image (else the alpha channel). "
                                   "rectangle: the rectangle drawn in the preview. "
                                   "freehand: the shape painted in the preview; outside it the image "
                                   "is filled with fill_color",
                    },
                ),
                "fill_color": (list(FILL_COLORS.keys()), {"default": "yellow",
                                                          "tooltip": "Colour for the area outside the freehand shape"}),
                "crop_data": ("STRING", {"default": "", "tooltip": "Written by the editor in the node preview"}),
                "crop_to_mask": (
                    "BOOLEAN",
                    {
                        "default": True,
                        "label_on": "on",
                        "label_off": "off",
                        "tooltip": "Crop image and mask to the bounding box of the mask (like KJNodes Image Crop "
                                   "By Mask), before the size limit and resize. Without a mask nothing is cropped",
                    },
                ),
                "compose": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "label_on": "on",
                        "label_off": "off",
                        "tooltip": "Output a composition of several library images instead of one image. "
                                   "Arrange it with the Compose button; the mask is empty",
                    },
                ),
                "compose_data": ("STRING", {"default": "", "tooltip": "Written by the composer window"}),
                "text": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": True,
                        "dynamicPrompts": False,
                        "placeholder": "Any text for the 'text' output (optional)",
                        "tooltip": "Free text, passed on unchanged at the 'text' output. Ignored while the "
                                   "node is muted (then the node outputs nothing)",
                    },
                ),
            }
        }

    RETURN_TYPES = ("IMAGE", "MASK", "INT", "INT", "STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("image", "mask", "width", "height", "filename", "folder", "folder_name", "text")
    OUTPUT_TOOLTIPS = (
        "The library image (resized if enabled)",
        "Mask from mask_source",
        "Output width",
        "Output height",
        "File name without extension",
        "Folder of the image inside the library, e.g. 'PERSONS/Anna/Face'",
        "Name of that folder, e.g. 'Face'",
        "The text from the node's text field",
    )
    FUNCTION = "load_image"
    CATEGORY = "Cast Library"
    DESCRIPTION = ("Loads an image from your Cast Library (folders such as PERSONS, BACKGROUNDS, "
                   "ACCESSORIES, ...) with resize and mask (MaskEditor, rectangle or freehand). "
                   f"Images larger than {MAX_SIDE} px on the longest side are scaled down to {MAX_SIDE} px.")

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _pil_to_tensor(pil_img: Image.Image) -> torch.Tensor:
        arr = np.array(pil_img).astype(np.float32) / 255.0
        return torch.from_numpy(arr).unsqueeze(0)

    @staticmethod
    def limited_size(w: int, h: int) -> Tuple[int, int]:
        """(w, h) scaled down so that the longest side is at most MAX_SIDE."""
        longest = max(w, h)
        if longest <= MAX_SIDE:
            return w, h
        scale = MAX_SIDE / longest
        return max(1, round(w * scale)), max(1, round(h * scale))

    @staticmethod
    def _crop_to_mask(image: torch.Tensor, mask: torch.Tensor):
        """Crop to the bounding box of mask >= 0.5 (as Image Crop By Mask rounds); no mask -> unchanged."""
        hit = mask[0] >= 0.5
        rows = torch.where(hit.any(dim=1))[0]
        if len(rows) == 0:
            return image, mask
        cols = torch.where(hit.any(dim=0))[0]
        y0, y1 = int(rows[0]), int(rows[-1]) + 1
        x0, x1 = int(cols[0]), int(cols[-1]) + 1
        return image[:, y0:y1, x0:x1, :], mask[:, y0:y1, x0:x1]

    @classmethod
    def _limit_size(cls, image: torch.Tensor, mask: torch.Tensor):
        """Scale image and mask down proportionally if the longest side exceeds MAX_SIDE."""
        _, h, w, _ = image.shape
        nw, nh = cls.limited_size(w, h)
        if (nw, nh) == (w, h):
            return image, mask
        print(f"[{NODE_ID}] image {w}x{h} is larger than {MAX_SIDE} px, scaled down to {nw}x{nh}")
        image = common_upscale(image.movedim(-1, 1), nw, nh, "lanczos", "disabled").movedim(1, -1).clamp(0.0, 1.0)
        mask = common_upscale(mask.unsqueeze(1), nw, nh, "bilinear", "disabled").squeeze(1).clamp(0.0, 1.0)
        return image, mask

    @staticmethod
    def _resize(tensor: torch.Tensor, target_w: int, target_h: int, keep_proportion: bool,
                divisible_by: int, method: str):
        _, orig_h, orig_w, _ = tensor.shape
        if keep_proportion:
            ratio = min(target_w / orig_w, target_h / orig_h)
            target_w = int(orig_w * ratio)
            target_h = int(orig_h * ratio)
        if divisible_by > 1:
            target_w = max(1, (target_w // divisible_by) * divisible_by)
            target_h = max(1, (target_h // divisible_by) * divisible_by)
        t = tensor.movedim(-1, 1)
        t = common_upscale(t, target_w, target_h, method, "disabled")
        return t.movedim(1, -1), target_w, target_h

    @staticmethod
    def _parse_crop_data(crop_data: str) -> dict:
        if not crop_data or not crop_data.strip():
            return {}
        try:
            data = json.loads(crop_data)
        except json.JSONDecodeError:
            print(f"[{NODE_ID}] ignoring invalid crop_data: {crop_data[:80]!r}")
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _rect_to_pixels(rect, img_w: int, img_h: int) -> Optional[Tuple[int, int, int, int]]:
        try:
            x, y, w, h = (float(v) for v in rect)
        except (TypeError, ValueError):
            return None
        x0 = int(round(min(max(x, 0.0), 1.0) * img_w))
        y0 = int(round(min(max(y, 0.0), 1.0) * img_h))
        x1 = int(round(min(max(x + w, 0.0), 1.0) * img_w))
        y1 = int(round(min(max(y + h, 0.0), 1.0) * img_h))
        if x1 - x0 < 1 or y1 - y0 < 1:
            return None
        return x0, y0, x1, y1

    @staticmethod
    def _render_shape(strokes, img_w: int, img_h: int) -> np.ndarray:
        canvas = Image.new("L", (img_w, img_h), 0)
        draw = ImageDraw.Draw(canvas)
        for stroke in strokes or []:
            if not isinstance(stroke, dict):
                continue
            pts = [(float(p[0]) * img_w, float(p[1]) * img_h) for p in stroke.get("p", []) if len(p) >= 2]
            if not pts:
                continue
            kind = stroke.get("t", "brush")
            if kind == "lasso":
                if len(pts) >= 3:
                    draw.polygon(pts, fill=255)
                continue
            value = 0 if kind == "erase" else 255
            width = max(1.0, float(stroke.get("s", 0.02)) * img_w)
            r = width / 2.0
            if len(pts) > 1:
                draw.line(pts, fill=value, width=int(round(width)))
            for px, py in pts:
                draw.ellipse((px - r, py - r, px + r, py + r), fill=value)
        return np.array(canvas) > 127

    def _apply_mask_source(self, image, mask, mask_source, crop_data, fill_color):
        if mask_source not in ("rectangle", "freehand"):
            return image, mask
        frames, img_h, img_w, _ = image.shape
        data = self._parse_crop_data(crop_data)
        full = torch.ones((frames, img_h, img_w), dtype=mask.dtype, device=mask.device)

        if mask_source == "rectangle":
            box = self._rect_to_pixels(data.get("rect"), img_w, img_h)
            if box is None:
                print(f"[{NODE_ID}] mask_source=rectangle but no rectangle drawn, mask covers the full image")
                return image, full
            x0, y0, x1, y1 = box
            out_mask = torch.zeros_like(full)
            out_mask[:, y0:y1, x0:x1] = 1.0
            return image, out_mask

        shape = self._render_shape(data.get("strokes"), img_w, img_h)
        if not shape.any():
            print(f"[{NODE_ID}] mask_source=freehand but nothing painted, mask covers the full image")
            return image, full
        shape_t = torch.from_numpy(shape).to(image.device)
        out = image.clone()
        color = torch.tensor(FILL_COLORS.get(fill_color, FILL_COLORS["yellow"]), dtype=out.dtype, device=out.device)
        out[:, ~shape_t] = color
        return out, shape_t.to(mask.dtype).unsqueeze(0).repeat(frames, 1, 1)

    # ------------------------------------------------------------------
    # composition
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_compose(compose_data: str) -> dict:
        try:
            data = json.loads(compose_data or "{}")
        except json.JSONDecodeError:
            raise ValueError("compose_data is not valid JSON; open the composer and arrange the images again") from None
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _library_rgba(rel: str) -> Image.Image:
        """Library image as RGBA (alpha kept) with the colour painted in the MaskEditor."""
        full = lib.image_file(rel)
        rgb, alpha = lib.open_rgb_alpha(full)
        img = rgb.convert("RGBA")
        if alpha is not None:
            img.putalpha(alpha)
        paint = lib.load_paint(full, img.size)
        return Image.alpha_composite(img, paint) if paint is not None else img

    @classmethod
    def _compose(cls, compose_data: str):
        """Render the composition; returns (image tensor, list of layer paths)."""
        data = cls._parse_compose(compose_data)
        image, paths = cls.render_composition(data)
        return torch.from_numpy(image).unsqueeze(0), paths

    @classmethod
    def render_composition(cls, data: dict, long_side: Optional[int] = None):
        """
        Render a composition to (H, W, 3 floats, list of layer paths).
        long_side None: canvas size, at most MAX_SIDE; otherwise the longest side
        is exactly long_side (scaled up or down).
        """
        layers = [l for l in data.get("layers") or [] if isinstance(l, dict) and l.get("path")]
        if not layers:
            raise ValueError("compose is on but the composition is empty: open Compose in the node and add images.")
        canvas = data.get("canvas") or {}
        cw, ch = max(1, int(canvas.get("w", 1024))), max(1, int(canvas.get("h", 1024)))
        scale = long_side / max(cw, ch) if long_side else min(1.0, MAX_SIDE / max(cw, ch))
        out_w, out_h = max(1, round(cw * scale)), max(1, round(ch * scale))

        background = data.get("background") or {}
        color = str(background.get("color") or "#ffffff").lstrip("#")
        try:
            rgb = tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            rgb = (255, 255, 255)
        out = Image.new("RGBA", (out_w, out_h), rgb + (255,))
        if background.get("image"):
            bg = cls._library_rgba(background["image"])
            s = max(out_w / bg.width, out_h / bg.height)  # cover the canvas
            bg = bg.resize((max(1, round(bg.width * s)), max(1, round(bg.height * s))), Image.Resampling.LANCZOS)
            left, top = (bg.width - out_w) // 2, (bg.height - out_h) // 2
            out.alpha_composite(bg.crop((left, top, left + out_w, top + out_h)))

        for layer in layers:
            img = cls._library_rgba(layer["path"])
            cx, cy, crop_w, crop_h = (float(v) for v in layer.get("crop") or (0, 0, 1, 1))
            box = (round(cx * img.width), round(cy * img.height),
                   round((cx + crop_w) * img.width), round((cy + crop_h) * img.height))
            if box[2] - box[0] < 1 or box[3] - box[1] < 1:
                continue
            img = img.crop(box)
            w, h = round(float(layer["w"]) * scale), round(float(layer["h"]) * scale)
            if w < 1 or h < 1:
                continue
            img = img.resize((w, h), Image.Resampling.LANCZOS)
            rot = lib.normalize_rot({"a": layer.get("r") or 0})
            if lib.rot_active(rot):
                # turned around the centre of its box, the corners stay transparent
                cx = (float(layer["x"]) + float(layer["w"]) / 2) * scale
                cy = (float(layer["y"]) + float(layer["h"]) / 2) * scale
                img = lib.rotate_image(img, rot)
                out.paste(img, (round(cx - img.width / 2), round(cy - img.height / 2)), img)
            else:
                out.paste(img, (round(float(layer["x"]) * scale), round(float(layer["y"]) * scale)), img)

        image = np.asarray(out.convert("RGB"), dtype=np.float32) / 255.0
        image = cls._apply_paint(image, data.get("paint") or [], scale)
        return image, [l["path"] for l in layers]

    @staticmethod
    def _apply_paint(image: np.ndarray, strokes, scale: float) -> np.ndarray:
        """
        Paint the composer's colour strokes over the image (H, W, 3 floats).
        A stroke: t brush | lasso | erase, c colour '#rrggbb', o opacity, s size and
        p points in canvas pixels, h hardness (1 = hard edge, lower = blurred edge).
        The strokes form one layer above the images; erase only removes paint.
        """
        if not strokes:
            return image
        h_img, w_img = image.shape[:2]
        pm = np.zeros_like(image)                      # premultiplied paint colour
        pa = np.zeros((h_img, w_img, 1), np.float32)   # paint alpha
        for st in strokes:
            if not isinstance(st, dict) or not st.get("p"):
                continue
            kind = st.get("t", "brush")
            size = max(1.0, float(st.get("s", 20)) * scale)
            blur = (1.0 - min(max(float(st.get("h", 1.0)), 0.0), 1.0)) * size * 0.25
            pts = [(float(p[0]) * scale, float(p[1]) * scale) for p in st["p"] if len(p) >= 2]
            if not pts or (kind == "lasso" and len(pts) < 3):
                continue
            # work on the stroke's bounding box only
            pad = size / 2 + 3 * blur + 2
            x0 = max(0, int(min(p[0] for p in pts) - pad))
            y0 = max(0, int(min(p[1] for p in pts) - pad))
            x1 = min(w_img, int(max(p[0] for p in pts) + pad) + 1)
            y1 = min(h_img, int(max(p[1] for p in pts) + pad) + 1)
            if x1 <= x0 or y1 <= y0:
                continue
            region = Image.new("L", (x1 - x0, y1 - y0), 0)
            draw = ImageDraw.Draw(region)
            local = [(x - x0, y - y0) for x, y in pts]
            if kind == "lasso":
                draw.polygon(local, fill=255)
            else:
                r = size / 2
                if len(local) > 1:
                    draw.line(local, fill=255, width=int(round(size)))
                for x, y in local:
                    draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
            if blur > 0.3:
                region = region.filter(ImageFilter.GaussianBlur(blur))
            a = np.asarray(region, np.float32)[..., None] / 255.0 * min(max(float(st.get("o", 1.0)), 0.0), 1.0)
            sl = (slice(y0, y1), slice(x0, x1))
            if kind == "erase":
                pm[sl] *= 1.0 - a
                pa[sl] *= 1.0 - a
            else:
                c = str(st.get("c") or "#000000").lstrip("#")
                try:
                    color = np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], np.float32) / 255.0
                except ValueError:
                    color = np.zeros(3, np.float32)
                pm[sl] = pm[sl] * (1.0 - a) + color * a
                pa[sl] = pa[sl] * (1.0 - a) + a
        return image * (1.0 - pa) + pm

    # ------------------------------------------------------------------
    # main
    # ------------------------------------------------------------------

    def load_image(self, library_image, resize, width, height, keep_proportion, divisible_by,
                   upscale_method, mask_source="MaskEditor", fill_color="yellow", crop_data="", crop_to_mask=True,
                   compose=False, compose_data="", text=""):
        if compose:
            out_image, paths = self._compose(compose_data)
            _, img_h, img_w, _ = out_image.shape
            out_mask = torch.zeros((1, img_h, img_w), dtype=torch.float32)
            described = [lib.describe(p) for p in paths]
            filename_stem = ", ".join(os.path.splitext(os.path.basename(p))[0] for p in paths)
            folder = ", ".join(d[0] for d in described)
            folder_name = ", ".join(d[1] for d in described)
        else:
            out_image, out_mask, filename_stem, folder, folder_name = self._load_single(
                library_image, mask_source, fill_color, crop_data, crop_to_mask)

        if resize:
            out_image, final_w, final_h = self._resize(out_image, width, height, keep_proportion,
                                                       divisible_by, upscale_method)
            mask_4d, _, _ = self._resize(out_mask.unsqueeze(-1), width, height, keep_proportion,
                                         divisible_by, upscale_method)
            out_mask = mask_4d.squeeze(-1)
        else:
            _, final_h, final_w, _ = out_image.shape

        return out_image, out_mask, final_w, final_h, filename_stem, folder, folder_name, text or ""

    def _load_single(self, library_image, mask_source, fill_color, crop_data, crop_to_mask, fill_outside=False,
                     crop_rect=False):
        image_path = lib.image_file(library_image)
        filename_stem = os.path.splitext(os.path.basename(image_path))[0]
        folder, folder_name = lib.describe(library_image)

        # first frame only, like the preview and the MaskEditor; phone photos (MPO)
        # carry extra frames of another size
        rgb, alpha = lib.open_rgb_alpha(image_path)
        img_w, img_h = rgb.size
        rot = lib.normalize_rot(self._parse_crop_data(crop_data).get("rot"))
        stored = lib.load_mask(image_path, (img_w, img_h))
        painted_mask = stored is not None
        paint = lib.load_paint(image_path, (img_w, img_h))

        if lib.rot_active(rot):
            # rotated as set in the node: image with its colour, and the mask; new
            # corners get the fill colour in the image and stay out of the mask
            if paint is not None:
                rgb = Image.alpha_composite(rgb.convert("RGBA"), paint).convert("RGB")
            if stored is None:
                stored = Image.fromarray(255 - np.asarray(alpha, dtype=np.uint8), "L") if alpha is not None else None
            rgb = lib.rotate_image(rgb, rot, lib.hex_rgb(rot["fill"]))
            out_image = self._pil_to_tensor(rgb)
            if stored is not None:
                stored = lib.rotate_image(stored, rot, 0)
                out_mask = torch.from_numpy(np.asarray(stored, dtype=np.float32) / 255.0).unsqueeze(0)
            else:
                out_mask = torch.zeros((1, rgb.height, rgb.width), dtype=torch.float32)
        else:
            out_image = self._pil_to_tensor(rgb)
            # MaskEditor mask stored with the library image replaces the alpha mask
            if stored is not None:
                out_mask = torch.from_numpy(np.asarray(stored, dtype=np.float32) / 255.0).unsqueeze(0)
            elif alpha is not None:
                out_mask = 1.0 - torch.from_numpy(np.asarray(alpha, dtype=np.float32) / 255.0).unsqueeze(0)
            else:
                out_mask = torch.zeros((1, img_h, img_w), dtype=torch.float32)
            # colour painted in the MaskEditor becomes part of the image (in every mask_source mode)
            if paint is not None:
                p = torch.from_numpy(np.asarray(paint, dtype=np.float32) / 255.0).to(out_image.device)
                pa = p[..., 3:4]
                out_image = out_image * (1.0 - pa) + p[..., :3] * pa

        out_image, out_mask = self._apply_mask_source(out_image, out_mask, mask_source, crop_data, fill_color)
        if fill_outside and mask_source == "MaskEditor" and painted_mask:
            # Multi Image node; freehand is always filled, and an alpha channel is no mask to keep
            color = torch.tensor(FILL_COLORS.get(fill_color, FILL_COLORS["yellow"]), dtype=out_image.dtype)
            keep = out_mask.unsqueeze(-1)
            out_image = out_image * keep + color * (1.0 - keep)
        if crop_to_mask:
            out_image, out_mask = self._crop_to_mask(out_image, out_mask)
        if crop_rect:
            # Multi Image node: the rectangle crops whatever the mask is; no rectangle, no crop
            box = self._rect_to_pixels(self._parse_crop_data(crop_data).get("rect"), out_image.shape[2], out_image.shape[1])
            if box:
                x0, y0, x1, y1 = box
                out_image, out_mask = out_image[:, y0:y1, x0:x1, :], out_mask[:, y0:y1, x0:x1]
        out_image, out_mask = self._limit_size(out_image, out_mask)
        return out_image, out_mask, filename_stem, folder, folder_name

    # ------------------------------------------------------------------
    # cache / validation
    # ------------------------------------------------------------------

    @classmethod
    def IS_CHANGED(cls, library_image, compose=False, compose_data="", **kwargs):
        try:
            h = hashlib.sha256()
            if compose:
                # the layout plus the state of every image in it
                h.update((compose_data or "").encode())
                data = cls._parse_compose(compose_data)
                paths = [l.get("path") for l in data.get("layers") or [] if isinstance(l, dict)]
                paths.append((data.get("background") or {}).get("image"))
                for rel in filter(None, paths):
                    full = lib.image_file(rel)
                    for f in (full, lib.paint_path(full)):
                        if os.path.isfile(f):
                            st = os.stat(f)
                            h.update(f"|{f}|{st.st_mtime_ns}|{st.st_size}".encode())
                return h.hexdigest()
            full = lib.image_file(library_image)
            with open(full, "rb") as f:
                h.update(f.read())
            for kind, sidecar in (("mask", lib.mask_path(full)), ("paint", lib.paint_path(full))):
                if os.path.isfile(sidecar):
                    st = os.stat(sidecar)
                    h.update(f"|{kind}|{st.st_mtime_ns}|{st.st_size}".encode())
            return h.hexdigest()
        except Exception:
            return float("nan")

    @classmethod
    def VALIDATE_INPUTS(cls, library_image, compose=False, compose_data="", **kwargs):
        try:
            if compose:
                data = cls._parse_compose(compose_data)
                layers = [l for l in data.get("layers") or [] if isinstance(l, dict) and l.get("path")]
                if not layers:
                    return "compose is on but the composition is empty: open Compose in the node and add images."
                background = (data.get("background") or {}).get("image")
                for rel in [l["path"] for l in layers] + ([background] if background else []):
                    lib.image_file(rel)
                return True
            if not (library_image or "").strip():
                return "No library image selected: open the gallery in the node and pick an image."
            lib.image_file(library_image)
        except (lib.LibraryError, ValueError) as e:
            return str(e)
        return True
