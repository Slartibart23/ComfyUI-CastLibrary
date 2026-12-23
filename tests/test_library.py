"""
Tests for the library helpers and the node.

Run from the ComfyUI folder with ComfyUI's Python, e.g.
    ..\\python_embeded\\python.exe -m unittest discover -s custom_nodes/ComfyUI-CastLibrary/tests -v
"""

import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from io import BytesIO

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
PACK = os.path.dirname(HERE)
COMFY = os.path.dirname(os.path.dirname(PACK))
sys.path.insert(0, PACK)
sys.path.insert(0, COMFY)

from cast_library import library as lib  # noqa: E402


def png_bytes(size=(64, 48), color=(200, 50, 50, 255), mode="RGBA"):
    buf = BytesIO()
    Image.new(mode, size, color[: len(mode)]).save(buf, "PNG")
    return buf.getvalue()


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "user", "cast_library")
        lib.set_root(self.root)
        # minimal folder_paths stub for the MaskEditor bridge
        fp = types.ModuleType("folder_paths")
        fp.get_temp_directory = lambda: os.path.join(self.tmp, "temp")
        fp.get_input_directory = lambda: os.path.join(self.tmp, "input")
        fp.get_user_directory = lambda: os.path.join(self.tmp, "user")
        self._fp = sys.modules.get("folder_paths")
        sys.modules["folder_paths"] = fp
        # deleting goes to a test trash instead of the real recycle bin
        self.trashed = []
        self._to_trash = lib._to_trash

        def fake_trash(paths):
            for path in paths:
                self.trashed.append(lib.to_rel(path))
                shutil.move(path, os.path.join(self.tmp, f"trash{len(self.trashed)}"))
        lib._to_trash = fake_trash

    def tearDown(self):
        lib.set_root(None)
        lib._to_trash = self._to_trash
        if self._fp is not None:
            sys.modules["folder_paths"] = self._fp
        else:
            sys.modules.pop("folder_paths", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_defaults_and_nested_tree(self):
        t = lib.tree()["tree"]
        self.assertEqual((t["path"], t["name"]), ("", "Cast Library"))
        self.assertEqual([c["name"] for c in t["children"]], ["#TEMP", "ACCESSORIES", "BACKGROUNDS", "CLOTHES", "PERSONS"])
        # any depth is listed (images used to vanish below the second level)
        deep = "PERSONS/Susanne/Gesicht/close"
        os.makedirs(lib.resolve(deep))
        p1 = lib.save_upload(deep, "face.png", png_bytes())
        p2 = lib.save_upload(deep, "face.png", png_bytes())
        self.assertEqual((p1, p2), (f"{deep}/face.png", f"{deep}/face (1).png"))
        node = lib.tree()["tree"]
        for name in deep.split("/"):
            node = next(c for c in node["children"] if c["name"] == name)
        self.assertEqual((node["path"], node["count"]), (deep, 2))
        self.assertEqual([i["name"] for i in lib.list_images(deep)], ["face.png", "face (1).png"])
        self.assertEqual(lib.describe(p1), (deep, "close"))
        self.assertEqual(lib.describe("hat.png"), ("", ""))
        self.assertTrue(os.path.isfile(lib.thumbnail(p1)))
        # an existing library is left as it is (no default folders added)
        lib.set_root(os.path.join(self.tmp, "other"))
        os.makedirs(os.path.join(self.tmp, "other", "Personen"))
        self.assertEqual([c["name"] for c in lib.tree()["tree"]["children"]], ["Personen"])

    def test_folder_management(self):
        self.assertEqual(lib.create_folder("PERSONS", "Anna"), "PERSONS/Anna")
        self.assertEqual(lib.create_folder("PERSONS/Anna", "Face"), "PERSONS/Anna/Face")
        self.assertEqual(lib.create_folder("", "EXTRA"), "EXTRA")
        with self.assertRaises(lib.LibraryError):
            lib.create_folder("PERSONS", "Anna")
        img = lib.save_upload("PERSONS/Anna/Face", "a.png", png_bytes())
        Image.new("L", (64, 48), 255).save(lib.mask_path(lib.image_file(img)))

        self.assertEqual(lib.rename_folder("PERSONS/Anna", "Anna B"), "PERSONS/Anna B")
        self.assertEqual(lib.rename_folder("PERSONS/Anna B", "anna b"), "PERSONS/anna b")  # case only
        self.assertEqual(lib.move_folder("PERSONS/anna b", "EXTRA"), "EXTRA/anna b")
        self.assertTrue(os.path.isfile(lib.mask_path(lib.image_file("EXTRA/anna b/Face/a.png"))))
        for bad in (lambda: lib.move_folder("EXTRA", "EXTRA/anna b"),   # into itself
                    lambda: lib.move_folder("EXTRA", "EXTRA"),
                    lambda: lib.rename_folder("", "x"),                 # root
                    lambda: lib.delete_folder(""),
                    lambda: lib.rename_folder("EXTRA", "PERSONS")):     # exists
            with self.assertRaises(lib.LibraryError):
                bad()
        self.assertEqual(lib.move_folder("EXTRA/anna b", "EXTRA"), "EXTRA/anna b")  # same place: no-op
        lib.delete_folder("EXTRA")
        self.assertEqual(self.trashed, ["EXTRA"])
        self.assertFalse(os.path.exists(lib.resolve("EXTRA")))

    def test_move_and_delete_images_with_sidecars(self):
        a = lib.save_upload("#TEMP", "a.png", png_bytes())
        full = lib.image_file(a)
        Image.new("L", (64, 48), 255).save(lib.mask_path(full))
        Image.new("RGBA", (64, 48)).save(lib.paint_path(full))
        lib.write_shape(full, {"rect": [0, 0, 1, 1]})
        lib.save_upload("PERSONS", "a.png", png_bytes())  # name taken in the target

        moved = lib.move_images([a], "PERSONS")
        self.assertEqual(moved, {"#TEMP/a.png": "PERSONS/a (1).png"})
        new_full = lib.image_file("PERSONS/a (1).png")
        for side in (lib.mask_path, lib.paint_path, lib.shape_path):
            self.assertTrue(os.path.isfile(side(new_full)))
        self.assertEqual(os.listdir(lib.resolve("#TEMP")), [])
        self.assertEqual(lib.move_images(["PERSONS/a (1).png"], "PERSONS"), {})  # same folder

        lib.delete_images(["PERSONS/a (1).png"])
        self.assertEqual(sorted(self.trashed), sorted(["PERSONS/a (1).png", "PERSONS/a (1).mask.png",
                                                       "PERSONS/a (1).paint.png", "PERSONS/a (1).shape.json",
                                                       "PERSONS/a (1).origin.json"]))
        self.assertEqual([i["name"] for i in lib.list_images("PERSONS")], ["a.png"])
        with self.assertRaises(lib.LibraryError):
            lib.delete_images(["PERSONS/missing.png"])

    def test_rejects_bad_paths_and_names(self):
        for bad in ("../x", "PERSONS/../../x", ".thumbs/a"):
            with self.assertRaises(lib.LibraryError):
                lib.resolve(bad)
        for bad in ("", "a/b", "con:", ".hidden", "x" * 81):
            with self.assertRaises(lib.LibraryError):
                lib.create_folder("", bad)
        with self.assertRaises(lib.LibraryError):
            lib.save_upload("ACCESSORIES", "x.txt", b"hello")
        with self.assertRaises(lib.LibraryError):
            lib.save_upload("ACCESSORIES", "x.png", b"not an image")
        with self.assertRaises(lib.LibraryError):
            lib.save_upload("MISSING", "x.png", png_bytes())
        self.assertEqual(lib.save_upload("ACCESSORIES", "x.mask.png", png_bytes()), "ACCESSORIES/x_mask.png")

    def test_shape_and_mask_editor_roundtrip(self):
        rel = lib.save_upload("ACCESSORIES", "hat.png", png_bytes((40, 30), mode="RGB"))
        full = lib.image_file(rel)
        lib.write_shape(full, {"rect": [0.1, 0.1, 0.5, 0.5]})
        self.assertEqual(lib.read_shape(full), {"rect": [0.1, 0.1, 0.5, 0.5]})
        self.assertTrue(lib.list_images("ACCESSORIES")[0]["shape"])
        lib.write_shape(full, {})
        self.assertFalse(os.path.exists(lib.shape_path(full)))

        # MaskEditor source without mask / paint: fully opaque, empty colour layer,
        # in input/cast_library and named so that the MaskEditor loads its layers
        ref = lib.mask_editor_source(rel)
        self.assertEqual((ref["subfolder"], ref["type"]), ("cast_library", "input"))
        self.assertRegex(ref["filename"], r"^clipspace-painted-masked-\d+\.png$")
        n = ref["filename"][len("clipspace-painted-masked-"):-4]
        src_dir = os.path.join(self.tmp, "input", "cast_library")
        self.assertEqual(Image.open(os.path.join(src_dir, f"clipspace-mask-{n}.png")).getchannel("A").getextrema(), (255, 255))
        self.assertEqual(Image.open(os.path.join(src_dir, f"clipspace-paint-{n}.png")).getchannel("A").getextrema(), (0, 0))

        # simulate a MaskEditor save: left half masked (alpha 0), a red square painted
        clip = os.path.join(self.tmp, "input", "clipspace")
        os.makedirs(clip)
        alpha = np.full((30, 40), 255, np.uint8)
        alpha[:, :20] = 0
        rgba = Image.new("RGB", (40, 30)).convert("RGBA")
        rgba.putalpha(Image.fromarray(alpha))
        rgba.save(os.path.join(clip, "clipspace-mask-123.png"))
        paint = Image.new("RGBA", (40, 30), (0, 0, 0, 0))
        paint.paste((255, 0, 0, 255), (30, 0, 40, 10))
        paint.save(os.path.join(clip, "clipspace-paint-123.png"))
        self.assertEqual(lib.import_mask_editor_result(rel, "clipspace-painted-masked-123.png"), {"mask": True, "paint": True})
        mask = np.asarray(lib.load_mask(full, (40, 30)))
        self.assertEqual(mask[:, :20].min(), 255)
        self.assertEqual(mask[:, 20:].max(), 0)
        info = lib.list_images("ACCESSORIES")[0]
        self.assertTrue(info["mask"] and info["paint"])
        self.assertEqual(lib.load_paint(full, (40, 30)).getpixel((35, 5)), (255, 0, 0, 255))
        self.assertTrue(os.path.isfile(lib.thumbnail(rel)))

        # the new source carries mask (alpha) and colour layer for re-editing
        ref2 = lib.mask_editor_source(rel)
        self.assertNotEqual(ref, ref2)
        n2 = ref2["filename"][len("clipspace-painted-masked-"):-4]
        a2 = np.asarray(Image.open(os.path.join(src_dir, f"clipspace-mask-{n2}.png")).getchannel("A"))
        self.assertEqual(a2[:, :20].max(), 0)
        self.assertEqual(a2[:, 20:].min(), 255)
        self.assertEqual(Image.open(os.path.join(src_dir, f"clipspace-paint-{n2}.png")).getpixel((35, 5)), (255, 0, 0, 255))

        with self.assertRaises(lib.LibraryError):
            lib.import_mask_editor_result(rel, "../evil.png")

        # empty mask and empty colour remove both sidecars (frontend 1.55: layers directly in input/)
        Image.new("RGBA", (40, 30), (0, 0, 0, 255)).save(os.path.join(self.tmp, "input", "clipspace-mask-124.png"))
        Image.new("RGBA", (40, 30), (0, 0, 0, 0)).save(os.path.join(self.tmp, "input", "clipspace-paint-124.png"))
        self.assertEqual(lib.import_mask_editor_result(rel, "clipspace-painted-masked-124.png", ""), {"mask": False, "paint": False})
        self.assertIsNone(lib.load_mask(full, (40, 30)))
        self.assertIsNone(lib.load_paint(full, (40, 30)))

    def test_multi_frame_file_loads_first_frame(self):
        try:
            from cast_library.node import CastLibraryLoadImage
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        # phone photos are MPO: a main image plus a smaller second frame
        main = Image.new("RGB", (80, 60), (255, 0, 0))
        extra = Image.new("RGB", (40, 30), (0, 255, 0))
        buf = BytesIO()
        main.save(buf, "MPO", save_all=True, append_images=[extra])
        with Image.open(BytesIO(buf.getvalue())) as check:
            self.assertEqual(getattr(check, "n_frames", 1), 2)
        rel = lib.save_upload("BACKGROUNDS", "phone.jpg", buf.getvalue())
        img, mask, w, h, *_ = CastLibraryLoadImage().load_image(rel, False, 512, 512, False, 32, "lanczos")
        self.assertEqual((tuple(img.shape), tuple(mask.shape), w, h), ((1, 60, 80, 3), (1, 60, 80), 80, 60))
        self.assertGreater(float(img[0, 30, 40, 0]), 0.9)

    def test_compose(self):
        try:
            from cast_library.node import CastLibraryLoadImage
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        import json
        red = lib.save_upload("PERSONS", "red.png", png_bytes((100, 200), color=(255, 0, 0, 255), mode="RGB"))
        blue = lib.save_upload("CLOTHES", "blue.png", png_bytes((100, 100), color=(0, 0, 255, 255), mode="RGB"))
        sky = lib.save_upload("BACKGROUNDS", "sky.png", png_bytes((50, 50), color=(0, 255, 0, 255), mode="RGB"))
        # half of a transparent cut-out shows what is below it
        cut = Image.new("RGBA", (40, 40), (255, 255, 0, 255))
        cut.paste((0, 0, 0, 0), (0, 0, 20, 40))
        buf = BytesIO()
        cut.save(buf, "PNG")
        cutout = lib.save_upload("ACCESSORIES", "cut.png", buf.getvalue())
        comp = {
            "canvas": {"w": 400, "h": 200},
            "background": {"color": "#ffffff", "image": None},
            "layers": [
                {"path": red, "x": 0, "y": 0, "w": 100, "h": 200, "crop": [0, 0, 1, 1]},
                # right half of the blue image, 50x100 shown as 100x200
                {"path": blue, "x": 200, "y": 0, "w": 100, "h": 200, "crop": [0.5, 0, 0.5, 1]},
                {"path": cutout, "x": 0, "y": 0, "w": 40, "h": 40, "crop": [0, 0, 1, 1]},
            ],
        }
        node = CastLibraryLoadImage()
        img, mask, w, h, fname, folder, folder_name, text = node.load_image(
            "", False, 512, 512, False, 32, "lanczos", compose=True, compose_data=json.dumps(comp),
            text="two\nlines")
        self.assertEqual(text, "two\nlines")
        self.assertEqual((tuple(img.shape), w, h), ((1, 200, 400, 3), 400, 200))
        px = lambda x, y: [round(float(v), 2) for v in img[0, y, x]]
        self.assertEqual(px(50, 100), [1.0, 0.0, 0.0])     # red
        self.assertEqual(px(150, 100), [1.0, 1.0, 1.0])    # background between
        self.assertEqual(px(250, 100), [0.0, 0.0, 1.0])    # blue
        self.assertEqual(px(10, 20), [1.0, 0.0, 0.0])      # transparent half of the cut-out
        self.assertEqual(px(30, 20), [1.0, 1.0, 0.0])      # opaque half
        self.assertEqual(float(mask.max()), 0.0)
        self.assertEqual(fname, "red, blue, cut")
        self.assertEqual(folder, "PERSONS, CLOTHES, ACCESSORIES")
        self.assertEqual(folder_name, "PERSONS, CLOTHES, ACCESSORIES")

        # background image covers the canvas; larger canvases are limited to 2048 px
        comp["background"]["image"] = sky
        comp["canvas"] = {"w": 4000, "h": 2000}
        comp["layers"] = [{"path": red, "x": 0, "y": 0, "w": 1000, "h": 2000, "crop": [0, 0, 1, 1]}]
        img, _, w, h, *_ = node.load_image("", False, 512, 512, False, 32, "lanczos",
                                           compose=True, compose_data=json.dumps(comp))
        self.assertEqual((w, h), (2048, 1024))
        self.assertEqual([round(float(v), 2) for v in img[0, 500, 1500]], [0.0, 1.0, 0.0])
        self.assertEqual([round(float(v), 2) for v in img[0, 500, 200]], [1.0, 0.0, 0.0])

        self.assertIs(CastLibraryLoadImage.VALIDATE_INPUTS("", compose=True, compose_data=json.dumps(comp)), True)
        self.assertIsInstance(CastLibraryLoadImage.VALIDATE_INPUTS("", compose=True, compose_data=""), str)
        comp["layers"][0]["path"] = "PERSONS/missing.png"
        self.assertIsInstance(CastLibraryLoadImage.VALIDATE_INPUTS("", compose=True, compose_data=json.dumps(comp)), str)
        with self.assertRaises(ValueError):
            node.load_image("", False, 512, 512, False, 32, "lanczos", compose=True, compose_data="{}")

    def test_compose_paint(self):
        try:
            from cast_library.node import CastLibraryLoadImage
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        import json
        img = lib.save_upload("PERSONS", "white.png", png_bytes((100, 100), color=(255, 255, 255, 255), mode="RGB"))
        comp = {
            "canvas": {"w": 200, "h": 100},
            "background": {"color": "#000000"},
            "layers": [{"path": img, "x": 0, "y": 0, "w": 100, "h": 100, "crop": [0, 0, 1, 1]}],
            "paint": [
                # red line across the whole width, 20 px thick
                {"t": "brush", "c": "#ff0000", "o": 1, "s": 20, "h": 1, "p": [[0, 50], [200, 50]]},
                # half transparent blue filled square on the right
                {"t": "lasso", "c": "#0000ff", "o": 0.5, "s": 1, "h": 1, "p": [[150, 0], [199, 0], [199, 30], [150, 30]]},
                # eraser removes the red line again on the left image, the image stays
                {"t": "erase", "c": "#000000", "o": 1, "s": 30, "h": 1, "p": [[20, 50], [40, 50]]},
                # soft brush: centre full colour, edge faded
                {"t": "brush", "c": "#00ff00", "o": 1, "s": 20, "h": 0, "p": [[100, 85]]},
            ],
        }
        out, *_ = CastLibraryLoadImage().load_image("", False, 512, 512, False, 32, "lanczos",
                                                     compose=True, compose_data=json.dumps(comp))
        px = lambda x, y: [round(float(v), 2) for v in out[0, y, x]]
        self.assertEqual(px(70, 50), [1.0, 0.0, 0.0])    # red over the white image
        self.assertEqual(px(120, 50), [1.0, 0.0, 0.0])   # red over the background
        self.assertEqual(px(30, 50), [1.0, 1.0, 1.0])    # erased: the white image again
        self.assertEqual(px(70, 20), [1.0, 1.0, 1.0])    # untouched image
        self.assertEqual(px(170, 10), [0.0, 0.0, 0.5])   # 50 % blue over black
        green_center, green_edge = float(out[0, 85, 100, 1]), float(out[0, 85, 109, 1])
        self.assertGreater(green_center, 0.5)
        self.assertLess(green_edge, green_center)
        # the 2048 px limit scales the strokes along
        comp["canvas"] = {"w": 4096, "h": 2048}
        comp["layers"] = []
        comp["layers"].append({"path": img, "x": 0, "y": 0, "w": 10, "h": 10, "crop": [0, 0, 1, 1]})
        comp["paint"] = [{"t": "brush", "c": "#ff0000", "o": 1, "s": 40, "h": 1, "p": [[2000, 1000]]}]
        out, _, w, h, *_ = CastLibraryLoadImage().load_image("", False, 512, 512, False, 32, "lanczos",
                                                             compose=True, compose_data=json.dumps(comp))
        self.assertEqual((w, h), (2048, 1024))
        self.assertEqual([round(float(v), 2) for v in out[0, 500, 1000]], [1.0, 0.0, 0.0])
        self.assertEqual([round(float(v), 2) for v in out[0, 500, 1015]], [0.0, 0.0, 0.0])

    def test_original_file_name_is_kept(self):
        # dropped: stored with a hash, the original name (with its case) comes back
        d = lib.save_upload("@drop", "P7190943.JPG", png_bytes())
        self.assertRegex(d, r"^@drop/P7190943_[0-9a-f]{10}\.jpg$")
        self.assertEqual(lib.image_info(lib.image_file(d))["origin"], "P7190943.JPG")
        # dropped before origins were stored: name rebuilt from "<stem>_<hash><ext>"
        os.remove(lib.origin_path(lib.image_file(d)))
        self.assertEqual(lib.image_info(lib.image_file(d))["origin"], "P7190943.jpg")
        lib.save_upload("@drop", "P7190943.JPG", png_bytes())  # same content again: origin written
        self.assertEqual(lib.read_origin(lib.image_file(d)), "P7190943.JPG")
        # library upload with a taken name, origin travels with the image and is deleted with it
        lib.save_upload("PERSONS", "face.png", png_bytes())
        b = lib.save_upload("PERSONS", "face.png", png_bytes())
        self.assertEqual(b, "PERSONS/face (1).png")
        self.assertEqual(lib.image_info(lib.image_file(b))["origin"], "face.png")
        moved = lib.move_images([b], "CLOTHES")[b]
        self.assertEqual(lib.read_origin(lib.image_file(moved)), "face.png")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "user", "cast_library", "PERSONS", "face (1).origin.json")))
        lib.delete_images([moved])
        self.assertFalse(os.path.exists(lib.origin_path(lib.resolve(moved))))
        self.assertEqual([i["name"] for i in lib.list_images("CLOTHES")], [])

    def test_dropped_images_outside_the_library(self):
        a = lib.save_upload("@drop", "photo.png", png_bytes())
        self.assertRegex(a, r"^@drop/photo_[0-9a-f]{10}\.png$")
        self.assertEqual(lib.save_upload("@drop", "photo.png", png_bytes()), a)  # same content: reused
        b = lib.save_upload("@drop", "photo.png", png_bytes(color=(0, 255, 0, 255)))
        self.assertNotEqual(a, b)
        full = lib.image_file(a)
        self.assertEqual(os.path.dirname(full), os.path.join(self.tmp, "input", "cast_library_drops"))
        self.assertEqual(lib.to_rel(full), a)
        self.assertEqual(lib.describe(a), ("", ""))
        self.assertEqual(lib.image_info(full)["path"], a)
        self.assertTrue(os.path.isfile(lib.thumbnail(a)))
        # the node steps through the temp folder with ◀ ▶ (list in gallery order, no sidecars)
        self.assertEqual(sorted(i["path"] for i in lib.list_images("@drop")), sorted([a, b]))
        self.assertEqual(lib.folder_dir("@drop"), os.path.dirname(full))
        # not part of the library tree, and cannot be managed as a folder
        names = [c["name"] for c in lib.tree()["tree"]["children"]]
        self.assertNotIn("@drop", names)
        for bad in (lambda: lib.create_folder("", "@drop"), lambda: lib.rename_folder("@drop", "x"),
                    lambda: lib.delete_folder("@drop"), lambda: lib.resolve("@drop/../x")):
            with self.assertRaises(lib.LibraryError):
                bad()
        try:
            from cast_library.node import CastLibraryLoadImage
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        img, mask, w, h, fname, folder, folder_name, text = CastLibraryLoadImage().load_image(
            a, False, 512, 512, False, 32, "lanczos")
        self.assertEqual(text, "")
        self.assertEqual((w, h, folder, folder_name), (64, 48, "", ""))
        self.assertTrue(fname.startswith("photo_"))

    def test_paint_goes_into_output_image(self):
        try:
            from cast_library.node import CastLibraryLoadImage
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        rel = lib.save_upload("BACKGROUNDS", "sky.png", png_bytes((40, 30), color=(0, 0, 255, 255), mode="RGB"))
        paint = Image.new("RGBA", (40, 30), (0, 0, 0, 0))
        paint.paste((255, 0, 0, 255), (0, 0, 10, 10))
        paint.paste((0, 255, 0, 128), (20, 0, 30, 10))
        paint.save(lib.paint_path(lib.image_file(rel)))
        for mode in ("MaskEditor", "rectangle"):
            img, *_ = CastLibraryLoadImage().load_image(rel, False, 512, 512, False, 32, "lanczos", mode, "yellow", "")
            self.assertEqual([round(float(v), 2) for v in img[0, 5, 5]], [1.0, 0.0, 0.0])
            self.assertEqual([round(float(v), 2) for v in img[0, 5, 25]], [0.0, 0.5, 0.5])
            self.assertEqual([round(float(v), 2) for v in img[0, 20, 5]], [0.0, 0.0, 1.0])

    def test_node_outputs(self):
        try:
            from cast_library.node import CastLibraryLoadImage
        except Exception as e:  # torch / comfy not importable outside ComfyUI
            self.skipTest(f"node import failed: {e}")
        os.makedirs(lib.resolve("PERSONS/Tom/Body"))
        rel = lib.save_upload("PERSONS/Tom/Body", "body.png", png_bytes((50, 40), mode="RGB"))
        full = lib.image_file(rel)
        Image.fromarray(np.pad(np.full((40, 25), 255, np.uint8), ((0, 0), (0, 25)))).save(lib.mask_path(full))
        node = CastLibraryLoadImage()
        self.assertIs(CastLibraryLoadImage.VALIDATE_INPUTS(library_image=rel), True)
        self.assertIsInstance(CastLibraryLoadImage.VALIDATE_INPUTS(library_image=""), str)

        img, mask, w, h, fname, folder, folder_name, text = node.load_image(
            rel, False, 512, 512, False, 32, "lanczos", crop_to_mask=False, text="Anna, smiling")
        self.assertEqual(text, "Anna, smiling")
        self.assertEqual(tuple(img.shape), (1, 40, 50, 3))
        self.assertEqual((w, h, fname, folder, folder_name), (50, 40, "body", "PERSONS/Tom/Body", "Body"))
        self.assertEqual(float(mask[0, :, :25].min()), 1.0)
        self.assertEqual(float(mask[0, :, 25:].max()), 0.0)

        img, mask, w, h, *_ = node.load_image(rel, True, 64, 64, False, 32, "bilinear", "rectangle",
                                              "yellow", '{"rect":[0,0,0.5,0.5]}', False)
        self.assertEqual((w, h), (64, 64))
        self.assertEqual(tuple(mask.shape), (1, 64, 64))
        self.assertGreater(float(mask[0, :32, :32].mean()), 0.9)
        self.assertLess(float(mask[0, 32:, 32:].mean()), 0.1)

        # crop_to_mask (default on) cuts out the mask's bounding box, like Image Crop By Mask
        img, mask, w, h, *_ = node.load_image(rel, False, 512, 512, False, 32, "lanczos")
        self.assertEqual((tuple(img.shape), w, h), ((1, 40, 25, 3), 25, 40))
        self.assertEqual(float(mask.min()), 1.0)
        img, mask, w, h, *_ = node.load_image(rel, False, 512, 512, False, 32, "lanczos", "rectangle",
                                              "yellow", '{"rect":[0.2,0.25,0.4,0.5]}')
        self.assertEqual((w, h), (20, 20))
        # crop first, then resize the cut-out
        _, _, w, h, *_ = node.load_image(rel, True, 64, 64, False, 32, "bilinear", "rectangle",
                                         "yellow", '{"rect":[0.2,0.25,0.4,0.5]}')
        self.assertEqual((w, h), (64, 64))
        # without a mask nothing is cropped
        os.remove(lib.mask_path(full))
        _, mask, w, h, *_ = node.load_image(rel, False, 512, 512, False, 32, "lanczos")
        self.assertEqual((w, h, float(mask.max())), (50, 40, 0.0))

    def test_composer_drops_and_saved_jpg(self):
        # files dropped into the composer go to input/cast_library_drops/Temp_Compose (created on first use)
        a = lib.save_upload(lib.COMPOSE_DROP_DIR, "anna.png", png_bytes((100, 50), color=(255, 0, 0, 255), mode="RGB"))
        self.assertRegex(a, r"^@drop/Temp_Compose/anna_[0-9a-f]{10}\.png$")
        self.assertEqual(os.path.dirname(lib.image_file(a)),
                         os.path.join(self.tmp, "input", "cast_library_drops", "Temp_Compose"))
        self.assertEqual(lib.save_upload(lib.COMPOSE_DROP_DIR, "anna.png",
                                         png_bytes((100, 50), color=(255, 0, 0, 255), mode="RGB")), a)
        try:
            from cast_library import routes
        except Exception as e:
            self.skipTest(f"routes import failed: {e}")
        # small canvas: scaled up to exactly 2048 on the longest side
        comp = {"canvas": {"w": 400, "h": 200}, "background": {"color": "#0000ff", "image": None},
                "layers": [{"path": a, "x": 0, "y": 0, "w": 200, "h": 100, "crop": [0, 0, 1, 1]}],
                "paint": [{"t": "lasso", "c": "#00ff00", "o": 1, "s": 1, "h": 1,
                           "p": [[300, 100], [400, 100], [400, 200], [300, 200]]}]}
        rel = routes.save_composition(comp)
        self.assertRegex(rel, r"^#Temp_Compose/compose_\d{4}-\d{2}-\d{2}_\d{6}\.jpg$")
        full = lib.image_file(rel)
        self.assertEqual(os.path.dirname(full), os.path.join(self.root, "#Temp_Compose"))
        with Image.open(full) as im:
            self.assertEqual((im.format, im.size), ("JPEG", (2048, 1024)))
            px = lambda x, y: im.getpixel((x, y))
            close = lambda c, ref: all(abs(u - v) < 12 for u, v in zip(c, ref))
            self.assertTrue(close(px(500, 250), (255, 0, 0)), px(500, 250))     # the image, scaled up
            self.assertTrue(close(px(1500, 200), (0, 0, 255)), px(1500, 200))   # background
            self.assertTrue(close(px(1800, 800), (0, 255, 0)), px(1800, 800))   # paint
        # a second save never overwrites; a large canvas is scaled down to 2048
        comp["canvas"] = {"w": 3000, "h": 4000}
        rel2 = routes.save_composition(comp)
        self.assertNotEqual(rel2, rel)
        with Image.open(lib.image_file(rel2)) as im:
            self.assertEqual(im.size, (1536, 2048))
        self.assertIn("#Temp_Compose", [c["name"] for c in lib.tree()["tree"]["children"]])
        with self.assertRaises(lib.LibraryError):
            routes.save_composition({"canvas": {"w": 100, "h": 100}, "layers": []})

    def _two_colour(self, folder="PERSONS", name="lr.png", size=(100, 50)):
        """Left half red, right half blue."""
        im = Image.new("RGB", size, (255, 0, 0))
        im.paste((0, 0, 255), (size[0] // 2, 0, size[0], size[1]))
        buf = BytesIO()
        im.save(buf, "PNG")
        return lib.save_upload(folder, name, buf.getvalue())

    def test_rotation_in_the_node(self):
        try:
            from cast_library.node import CastLibraryLoadImage
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        import json
        rel = self._two_colour()
        node = CastLibraryLoadImage()
        load = lambda data, ms="MaskEditor": node.load_image(rel, False, 512, 512, False, 32, "lanczos", mask_source=ms,
                                                             crop_data=json.dumps(data), crop_to_mask=False)
        px = lambda img, x, y: [round(float(v), 2) for v in img[0, y, x]]

        # 90° clockwise: the left half (red) comes to the top
        img, mask, w, h, *_ = load({"rot": {"a": 90}})
        self.assertEqual((w, h), (50, 100))
        self.assertEqual(px(img, 25, 10), [1.0, 0.0, 0.0])
        self.assertEqual(px(img, 25, 90), [0.0, 0.0, 1.0])
        img, *_ = load({"rot": {"a": -90}})
        self.assertEqual(px(img, 25, 10), [0.0, 0.0, 1.0])
        img, _, w, h, *_ = load({"rot": {"a": 180}})
        self.assertEqual((w, h, px(img, 10, 25)), (100, 50, [0.0, 0.0, 1.0]))

        # free angle: larger picture, corners in the fill colour and outside the mask
        lib.write_shape(lib.image_file(rel), {})
        full = lib.image_file(rel)
        Image.new("L", (100, 50), 255).save(lib.mask_path(full))  # everything masked
        img, mask, w, h, *_ = load({"rot": {"a": 30, "fill": "#00ff00"}})
        self.assertEqual((w, h), Image.new("L", (100, 50)).rotate(-30, expand=True).size)
        self.assertEqual(px(img, 0, 0), [0.0, 1.0, 0.0])
        self.assertEqual(float(mask[0, 0, 0]), 0.0)
        self.assertGreater(float(mask[0, h // 2, w // 2]), 0.99)
        # with crop: the largest rectangle without corners
        img, mask, w, h, *_ = load({"rot": {"a": 30, "fill": "#00ff00", "crop": True}})
        cw, ch = lib.inner_rect(100, 50, 30)
        self.assertEqual((w, h), (int(cw), int(ch)))
        for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
            self.assertLess(img[0, y, x, 1].item(), 0.5)  # no green corner
        os.remove(lib.mask_path(full))

        # the rectangle is drawn on the rotated image
        _, mask, w, h, *_ = load({"rot": {"a": 90}, "rect": [0, 0, 0.5, 0.5]}, "rectangle")
        self.assertEqual(tuple(mask.shape), (1, 100, 50))
        self.assertEqual(float(mask[0, :50, :25].min()), 1.0)
        self.assertEqual(float(mask[0, 50:, :].max()), 0.0)
        # without rot nothing changes
        img, _, w, h, *_ = load({})
        self.assertEqual((w, h, px(img, 10, 25)), (100, 50, [1.0, 0.0, 0.0]))

    def test_mask_editor_with_rotation(self):
        rel = self._two_colour("ACCESSORIES", "turn.png")
        full = lib.image_file(rel)
        src_dir = os.path.join(self.tmp, "input", "cast_library")
        # the MaskEditor gets the image turned 90° clockwise (50 x 100, red on top)
        ref = lib.mask_editor_source(rel, {"a": 90})
        self.assertNotEqual(ref, lib.mask_editor_source(rel))
        n = ref["filename"][len("clipspace-painted-masked-"):-4]
        with Image.open(os.path.join(src_dir, f"clipspace-painted-masked-{n}.png")) as shown:
            self.assertEqual(shown.size, (50, 100))
            self.assertEqual(shown.getpixel((25, 10))[:3], (255, 0, 0))
        # masked in the MaskEditor: the top half of the turned image = the left half of the file
        clip = os.path.join(self.tmp, "input", "clipspace")
        os.makedirs(clip)
        alpha = np.full((100, 50), 255, np.uint8)
        alpha[:50, :] = 0
        rgba = Image.new("RGBA", (50, 100))
        rgba.putalpha(Image.fromarray(alpha))
        rgba.save(os.path.join(clip, "clipspace-mask-7.png"))
        self.assertEqual(lib.import_mask_editor_result(rel, "clipspace-painted-masked-7.png", "clipspace", {"a": 90}),
                         {"mask": True, "paint": False})
        mask = np.asarray(lib.load_mask(full, (100, 50)))
        self.assertEqual((mask[:, :50].min(), mask[:, 50:].max()), (255, 0))

        # free angle with crop: only the part that was shown replaces the stored mask
        rot = {"a": 30, "crop": True}
        ref = lib.mask_editor_source(rel, rot)
        n = ref["filename"][len("clipspace-painted-masked-"):-4]
        with Image.open(os.path.join(src_dir, f"clipspace-painted-masked-{n}.png")) as shown:
            size = shown.size
        Image.new("RGBA", size, (0, 0, 0, 255)).save(os.path.join(clip, "clipspace-mask-8.png"))  # nothing masked
        self.assertEqual(lib.import_mask_editor_result(rel, "clipspace-painted-masked-8.png", "clipspace", rot)["mask"], True)
        mask = np.asarray(lib.load_mask(full, (100, 50)))
        self.assertEqual(mask[25, 30], 0)     # shown: cleared
        self.assertEqual(mask[0, 0], 255)     # corner of the file, not shown: kept

    def test_rotated_layer_in_composition(self):
        try:
            from cast_library.node import CastLibraryLoadImage
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        rel = self._two_colour("CLOTHES", "layer.png")
        comp = {"canvas": {"w": 200, "h": 200}, "background": {"color": "#ffffff", "image": None},
                "layers": [{"path": rel, "x": 50, "y": 75, "w": 100, "h": 50, "crop": [0, 0, 1, 1], "r": 90}]}
        image, _ = CastLibraryLoadImage.render_composition(comp)
        px = lambda x, y: [round(float(v), 2) for v in image[y, x]]
        # turned around its centre (100, 100): now 50 wide, 100 high, red on top
        self.assertEqual(px(100, 60), [1.0, 0.0, 0.0])
        self.assertEqual(px(100, 140), [0.0, 0.0, 1.0])
        self.assertEqual(px(60, 100), [1.0, 1.0, 1.0])   # left of it: background
        comp["layers"][0]["r"] = 45
        image, _ = CastLibraryLoadImage.render_composition(comp)
        self.assertEqual(px(100, 70), [1.0, 0.0, 0.0])   # above the unturned box: covered (red half) now
        self.assertEqual(px(100, 55), [1.0, 1.0, 1.0])   # further up: background

    def test_large_images_are_scaled_to_2048(self):
        try:
            from cast_library.node import CastLibraryLoadImage, MAX_SIDE
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        self.assertEqual(MAX_SIDE, 2048)
        node = CastLibraryLoadImage()
        cases = [((3000, 1000), (2048, 683)), ((1200, 4096), (600, 2048)), ((2048, 1024), (2048, 1024)),
                 ((800, 600), (800, 600))]
        for (w, h), expected in cases:
            rel = lib.save_upload("BACKGROUNDS", f"bg_{w}x{h}.png", png_bytes((w, h), mode="RGB"))
            if w == 3000:
                # mask on the left third, must survive the downscale
                m = np.zeros((h, w), np.uint8)
                m[:, :1000] = 255
                Image.fromarray(m).save(lib.mask_path(lib.image_file(rel)))
            img, mask, ow, oh, *_ = node.load_image(rel, False, 512, 512, False, 32, "lanczos", crop_to_mask=False)
            self.assertEqual((ow, oh), expected, (w, h))
            self.assertEqual(tuple(img.shape), (1, expected[1], expected[0], 3))
            self.assertEqual(tuple(mask.shape), (1, expected[1], expected[0]))
            self.assertLessEqual(float(img.max()), 1.0)
            if w == 3000:
                self.assertGreater(float(mask[0, :, :600].mean()), 0.99)
                self.assertLess(float(mask[0, :, 750:].mean()), 0.01)

        # the optional resize still works on top of the limit
        rel = "BACKGROUNDS/bg_3000x1000.png"
        _, _, ow, oh, *_ = node.load_image(rel, True, 1024, 1024, True, 8, "bilinear", crop_to_mask=False)
        self.assertEqual((ow, oh), (1024, 336))
        # with crop_to_mask the 1000x1000 cut-out stays below the limit
        _, _, ow, oh, *_ = node.load_image(rel, False, 512, 512, False, 32, "lanczos")
        self.assertEqual((ow, oh), (1000, 1000))

    # ------------------------------------------------------------ Multi Image

    def _multi(self):
        try:
            from cast_library.multi import CastLibraryMultiImage
        except Exception as e:
            self.skipTest(f"node import failed: {e}")
        return CastLibraryMultiImage

    RESIZE_OFF = {"resize": False, "width": 512, "height": 512, "keep_proportion": False, "divisible_by": 32,
                  "upscale_method": "lanczos"}

    def test_multi_image_outputs(self):
        Multi = self._multi()
        big = lib.save_upload("BACKGROUNDS", "big.png", png_bytes((3000, 1500), mode="RGB"))
        small = lib.save_upload("PERSONS", "small.png", png_bytes((100, 50), (255, 0, 0), "RGB"))
        comp = {"canvas": {"w": 300, "h": 200}, "background": {"color": "#00ff00", "image": None},
                "layers": [{"path": small, "x": 0, "y": 0, "w": 100, "h": 50, "crop": [0, 0, 1, 1]}]}
        slots = json.dumps([
            {"path": big},
            {"path": small, "crop_data": json.dumps({"rot": {"a": 90}})},
            {"compose": True, "compose_data": json.dumps(comp)},
            {"path": small, "on": False},
        ])
        self.assertIs(Multi.VALIDATE_INPUTS(slots), True)
        out = Multi().load_images(slots, text="hello", **self.RESIZE_OFF)
        self.assertEqual(len(out), 6)
        self.assertEqual([tuple(t.shape) if t is not None else None for t in out[:5]],
                         [(1, 1024, 2048, 3), (1, 100, 50, 3), (1, 200, 300, 3), None, None])
        self.assertEqual(out[5], "hello")
        self.assertEqual(Multi.RETURN_NAMES, ("picture_A", "picture_B", "picture_C", "picture_D", "picture_E", "text"))
        self.assertEqual(len(Multi.RETURN_TYPES), len(Multi.RETURN_NAMES))

        # resize: only picture A, and never beyond 2048 px
        settings = dict(self.RESIZE_OFF, resize=True, width=512, height=256, divisible_by=1)
        out = Multi().load_images(slots, **settings)
        self.assertEqual([tuple(t.shape[1:3]) for t in out[:3]], [(256, 512), (100, 50), (200, 300)])
        out = Multi().load_images(slots, **dict(settings, width=8192, height=4096))
        self.assertEqual(tuple(out[0].shape[1:3]), (1024, 2048))

        # nothing to load, broken data, a missing file (named by its slot)
        self.assertIsInstance(Multi.VALIDATE_INPUTS(""), str)
        self.assertIsInstance(Multi.VALIDATE_INPUTS("{oops"), str)
        self.assertIsInstance(Multi.VALIDATE_INPUTS(json.dumps([{"path": small, "on": False}])), str)
        self.assertIn("Picture B", Multi.VALIDATE_INPUTS(json.dumps([{"path": small}, {"path": "PERSONS/gone.png"}])))
        # a missing file in a slot that is off does not matter
        self.assertIs(Multi.VALIDATE_INPUTS(json.dumps([{"path": small}, {"path": "PERSONS/gone.png", "on": False}])), True)

        # runs again when a file of any slot changes
        before = Multi.IS_CHANGED(slots, **self.RESIZE_OFF)
        self.assertEqual(before, Multi.IS_CHANGED(slots, **self.RESIZE_OFF))
        Image.new("RGB", (100, 50), (0, 0, 255)).save(lib.image_file(small))
        self.assertNotEqual(before, Multi.IS_CHANGED(slots, **self.RESIZE_OFF))

    def test_multi_image_fill_outside(self):
        Multi = self._multi()
        rel = lib.save_upload("PERSONS", "fill.png", png_bytes((100, 50), (255, 0, 0), "RGB"))
        render = lambda **s: Multi.render_slot({"path": rel, "fill_color": "blue", **s}, 1)[0]
        px = lambda im, x: [round(float(v), 2) for v in im[25, x]]
        red, blue = [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]
        # no mask: the image stays as it is
        self.assertEqual(px(render(fill_outside=True), 90), red)
        m = np.zeros((50, 100), np.uint8)
        m[:, :50] = 255
        Image.fromarray(m).save(lib.mask_path(lib.image_file(rel)))
        im = render(mask_source="MaskEditor", fill_outside=True)
        self.assertEqual((px(im, 10), px(im, 90)), (red, blue))
        # the mask alone never crops, a rectangle crops with the colour outside the mask
        self.assertEqual(tuple(im.shape), (50, 100, 3))
        im = render(fill_outside=True, crop_data=json.dumps({"rect": [0.25, 0, 0.5, 1]}))
        self.assertEqual(tuple(im.shape), (50, 50, 3))
        self.assertEqual((px(im, 10), px(im, 40)), (red, blue))

    def test_multi_image_crop(self):
        Multi = self._multi()
        from cast_library.routes import save_slot
        rel = lib.save_upload("PERSONS", "crop.png", png_bytes((400, 200), (255, 0, 0), "RGB"))
        size = lambda **s: tuple(Multi.render_slot(s, 1).shape[1:3])
        stroke = {"strokes": [{"t": "lasso", "p": [[0, 0], [0.5, 0], [0.5, 1], [0, 1]]}]}
        rect = {"rect": [0.1, 0.25, 0.5, 0.5]}
        for source in ("MaskEditor", "freehand"):
            # rectangle there: cropped; rectangle gone: whole image
            self.assertEqual(size(path=rel, mask_source=source, crop_data=json.dumps({**stroke, **rect})), (100, 200))
            self.assertEqual(size(path=rel, mask_source=source, crop_data=json.dumps(stroke)), (200, 400))
        # each slot for itself
        slots = json.dumps([{"path": rel, "crop_data": json.dumps(rect)}, {"path": rel}])
        out = Multi().load_images(slots, **self.RESIZE_OFF)
        self.assertEqual([tuple(t.shape[1:3]) for t in out[:2]], [(100, 200), (200, 400)])

        # the same for a composition; saved with 2048 px, the rectangle comes back with the layout
        comp = {"canvas": {"w": 400, "h": 200}, "background": {"color": "#00ff00", "image": None},
                "layers": [{"path": rel, "x": 0, "y": 0, "w": 200, "h": 200, "crop": [0, 0, 1, 1]}]}
        slot = {"compose": True, "compose_data": json.dumps(comp), "compose_crop": [0.25, 0, 0.5, 0.5]}
        im = Multi.render_slot(slot, 1)[0]
        self.assertEqual(tuple(im.shape), (100, 200, 3))
        self.assertEqual([[round(float(v)) for v in im[50, x]] for x in (20, 180)], [[1, 0, 0], [0, 1, 0]])
        for bad in (None, [], [0, 0, 0, 0], "x"):
            self.assertEqual(size(**dict(slot, compose_crop=bad)), (200, 400))
        for crop in ([0.25, 0, 0.5, 0.5], [0.25, 0, 0.125, 0.125]):
            saved = save_slot({"slot": dict(slot, compose_crop=crop), "index": 0, "dir": "PERSONS", "format": "png"})
            with Image.open(lib.image_file(saved)) as pil:
                self.assertEqual(pil.size, (2048, 1024))
            self.assertEqual(lib.read_layout(saved), dict(comp, crop=crop))
        # a large canvas keeps its detail when cropped, up to 2048 px
        comp["canvas"] = {"w": 4000, "h": 2000}
        self.assertEqual(size(**dict(slot, compose_data=json.dumps(comp))), (1000, 2000))

    def test_multi_image_saving_and_layout(self):
        Multi = self._multi()
        from cast_library.routes import save_slot
        rel = lib.save_upload("PERSONS", "anna.png", png_bytes((100, 50), (255, 0, 0), "RGB"))
        lib.create_folder("PERSONS", "Anna")
        request = {"slot": {"path": rel, "crop_data": json.dumps({"rot": {"a": 90}})}, "index": 1,
                   "dir": "PERSONS/Anna", "name": "{name}_{slot}", "format": "png"}
        self.assertEqual(save_slot(request), "PERSONS/Anna/anna_B.png")
        self.assertEqual(save_slot(request), "PERSONS/Anna/anna_B (1).png")  # never overwritten
        with Image.open(lib.image_file("PERSONS/Anna/anna_B.png")) as im:
            self.assertEqual((im.size, im.getpixel((5, 5))), ((50, 100), (255, 0, 0)))
        # names can't leave the folder or look like a sidecar file; unknown braces stay
        self.assertEqual(save_slot(dict(request, name="../x/{oops}.mask")), "PERSONS/Anna/_x_{oops}_mask.png")
        for bad in ({"dir": "@drop"}, {"dir": "../out"}, {"dir": "PERSONS/none"}, {"slot": {}}, {"slot": None}):
            with self.assertRaises(lib.LibraryError):
                save_slot(dict(request, **bad))

        # a composition: 2048 px, its layout next to it, default folder made on first use
        comp = {"canvas": {"w": 400, "h": 200}, "background": {"color": "#ffffff", "image": rel},
                "layers": [{"path": rel, "x": 0, "y": 0, "w": 100, "h": 50, "crop": [0, 0, 1, 1]}]}
        saved = save_slot({"slot": {"compose": True, "compose_data": json.dumps(comp)}, "index": 0,
                           "dir": lib.COMPOSE_SAVE_FOLDER, "name": "", "format": "jpg"})
        self.assertEqual(saved, "#Temp_Compose/compose.jpg")
        with Image.open(lib.image_file(saved)) as im:
            self.assertEqual((im.size, im.format), ((2048, 1024), "JPEG"))
        self.assertEqual(lib.read_layout(saved), comp)
        self.assertTrue(lib.image_info(lib.image_file(saved))["layout"])
        with self.assertRaises(lib.LibraryError):
            lib.read_layout(rel)

        # the layout moves with its image and follows the images it uses
        lib.move_images([rel], "PERSONS/Anna")
        lib.rename_folder("PERSONS/Anna", "Berta")
        saved = lib.move_images([saved], "CLOTHES")[saved]
        layout = lib.read_layout(saved)
        self.assertEqual((layout["layers"][0]["path"], layout["background"]["image"]),
                         ("PERSONS/Berta/anna.png", "PERSONS/Berta/anna.png"))
        lib.move_folder("PERSONS/Berta", "BACKGROUNDS")
        self.assertEqual(lib.read_layout(saved)["layers"][0]["path"], "BACKGROUNDS/Berta/anna.png")
        lib.delete_images([saved])
        self.assertIn("CLOTHES/compose.compose.json", self.trashed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
