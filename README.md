# ComfyUI Cast Library

An image library right inside ComfyUI. Keep persons, backgrounds, accessories, clothes
and anything else in your own folder tree, organise it in the node, pick an image in a
gallery and get it into your workflow as **image + mask** with optional crop and resize.

[Deutsche Anleitung](README.de.md)

<table>
<tr>
<td width="50%" align="center" valign="top"><a href="#the-node-cast-library--load--resize-image"><img src="docs/images/single-image.png" alt="The node with a crop rectangle on a living room picture, next to it the cropped output"></a><br>One image with crop and mask</td>
<td width="50%" align="center" valign="top"><a href="#the-second-node-cast-library--multi-image-5"><img src="docs/images/multi-image.png" alt="The Multi Image node with five cells, next to it the outputs picture_A to picture_D"></a><br>Five images or compositions in one node</td>
</tr>
<tr>
<td width="50%" align="center" valign="top"><a href="#the-gallery"><img src="docs/images/gallery.png" alt="The gallery with the folder tree on the left and the pictures of the folder BACKGROUNDS"></a><br>The gallery with your own folders</td>
<td width="50%" align="center" valign="top"><a href="#compose-several-images-in-one-picture"><img src="docs/images/composer.png" alt="The composer with two figures and a plant in front of a beach"></a><br>The composer</td>
</tr>
</table>

<sub>The pictures in the screenshots are drawn examples; the library starts empty.</sub>

## The node: Cast Library · Load & Resize Image

![The node with a crop rectangle on a living room picture, next to it the cropped output](docs/images/single-image.png)

| Control | What it does |
| --- | --- |
| Active / Muted switch | At the top of the node. Mutes the node (the same as Ctrl+M): a muted node is not run and outputs nothing. The node turns green when active and red when muted |
| Folder dropdown | The folder for the gallery and for uploads |
| 🖼 Gallery | Opens the library window (see below). Click an image to use it. While no image is loaded, a click on the empty preview opens it too |
| ⬆ | Upload images into the selected folder. You can also drop files onto the node |
| 📂 | Opens the selected folder in Explorer |
| 📍 Show file | Opens Explorer with the loaded image file selected, where it is stored on disk |
| Original: … 📋 | Original file name of an uploaded or dropped image, to select or copy (browsers do not pass on the folder a file came from) |
| ＋ | New folder inside the selected folder |
| 💾 Drop: save / ⏳ Drop: temp | What happens to images dropped onto the node. **save** (off): they are stored in the selected folder. **temp** (on): they are used without saving them in the library (kept in `input/cast_library_drops`, the same image dropped again is reused). In compose mode dropped images are added to the composition |
| 📂 Temp | Shown with *Drop: temp*: opens `input/cast_library_drops` in Explorer |
| ◀ file name 3 / 12 ▶ | Above the preview: steps to the previous / next image of the folder in the dropdown (in gallery order, after the last comes the first). While a temp image is loaded it steps through the temp folder. Only for a single image of an active node |
| ⛶ | Shows the image large (or double-click the preview in MaskEditor mode). ◀ ▶ or the arrow keys step through the folder there too, Esc closes |
| Rotate ⟲ ⟳ … ° ↺ | Rotates the image: ⟲ ⟳ in 90° steps, the field takes any angle (0.5° steps, clockwise), ↺ resets. **Ctrl + drag** in the preview rotates freely, with Shift in 15° steps. With a free angle, **Corners** sets the colour of the new corners (the picture gets larger, nothing is cut off), or **✂ Crop corners** cuts it to the largest rectangle without empty corners. The rotation belongs to this node (saved in the workflow); the same image stays unrotated in other nodes. Rectangle and freehand are drawn on the rotated image and keep their place when the rotation changes; the MaskEditor gets the rotated image, and its mask is turned back and stored with the image. `width` / `height` give the rotated size; the mask is empty in the new corners |
| resize, width, height, keep_proportion, divisible_by, upscale_method | Optional resize, same as *Load & Resize Image + Filename* |
| mask_source | **MaskEditor**: the mask painted with the *Mask Editor* button (or right-click → Open in MaskEditor), stored with the library image; without one the image's alpha channel. **rectangle**: drag a rectangle in the preview; the ratio menu next to it keeps it at Free, 1:1, 2:3, 3:4, 9:16, 3:2, 4:3 or 16:9 (choosing a ratio adapts an existing rectangle). **freehand**: paint the area to keep (brush, lasso, eraser); outside it the image is filled with `fill_color` |
| crop_to_mask | **on** (default): image and mask are cut to the bounding box of the mask, like KJNodes *Image Crop By Mask*, before the size limit and the resize. Without a mask nothing is cropped. In MaskEditor mode the preview shows the crop as a dashed frame. **off**: full image |
| compose | **on**: the node outputs a composition of several images instead (see below), **🧩 Compose** opens the composer. **off** (default): one image |
| text | Text field at the bottom of the node for any text, e.g. a prompt or a note that belongs to the image. It comes out unchanged at the `text` output; empty gives an empty text. While the node is muted the field is greyed out and ignored |

**Outputs:** `image`, `mask`, `width`, `height`, `filename` (without extension),
`folder` (folder of the image, e.g. `PERSONS/Anna/Face`), `folder_name` (`Face`) and
`text` (the text field). The `text` output is optional: leave it unconnected if you do not
need it.

Settings without effect are hidden to give the preview more room: the resize values
while `resize` is off, `fill_color` outside freehand, and `mask_source`, `fill_color`
and `crop_to_mask` in compose mode. A setting with a link connected stays visible.

**Maximum size:** if the longest side of an image is larger than 2048 px, the node
scales image and mask down proportionally so that the longest side is 2048 px (after the
crop, before the optional resize). The file in the library stays untouched.

**Painting with colour:** in the MaskEditor, the paint brush (second tool) paints
with a solid colour. That colour becomes part of the output image, in every
`mask_source` mode, and is shown in the node preview. *Remove paint* deletes it again.

## Compose: several images in one picture

![The composer with two figures and a plant in front of a beach](docs/images/composer.png)

With `compose` on, **🧩 Compose** (or a click on the preview) opens the composer:

* **＋ Add images** opens the gallery; every click adds an image, from any folder.
* **Drag & drop:** image files dragged from the Explorer into the composer are added where
  you drop them. They are kept outside the library in `input/cast_library_drops/Temp_Compose`
  (the same image dropped again is reused) and survive a ComfyUI restart.
* **Arrange** like *Stitch Images*: **Row** (same height side by side), **Column** (same
  width stacked) or **Grid**, with **Spacing** between the images. The gaps show the
  background.
* Then place freely: drag to move, drag a corner to scale (aspect ratio kept), **✂** (or a
  double-click) crops with the edge handles, **↑/↓** change the stacking order, **×** or
  Del removes.
* **Rotate:** drag the round handle above the selected image (Shift: 15° steps), or use
  **⟲ ⟳** (90°) and the angle field below the image list. A rotated image turns around its
  centre; its corners stay transparent, so the background shows there.
* **Canvas:** 1:1, 3:4, 4:3, 16:9, 9:16, *fit content* (the canvas follows the images)
  or *custom* width × height. **Background:** a colour and/or a library image that
  covers the canvas.
* **🖌 Paint** paints over the composition with solid colours: **Brush**, **Lasso** (fills
  an outline), **Eraser** (removes paint only), **Pipette** (takes a colour from the
  composition), with size, opacity and hardness (soft edges), **Undo** and **Clear**. The
  paint belongs to the canvas, not to an image: arrange first, then paint.
* **💾 Save JPG** saves the composition as it is in the window as a JPG (quality 95) with
  its longest side at exactly 2048 px (smaller canvases are scaled up) in the library
  folder `#Temp_Compose`, named `compose_<date>_<time>.jpg`. Nothing is overwritten.

The composition is rendered from the original files (with colour painted in the
MaskEditor and transparency of PNG cut-outs) plus the paint, its longest side is at most 2048 px, and
the mask output is empty. `filename`, `folder` and `folder_name` list all images,
separated by commas. The layout is saved in the workflow and can be edited again at any
time; it follows images moved in the gallery.

## The second node: Cast Library · Multi Image (5)

![The Multi Image node with five cells, next to it the outputs picture_A to picture_D](docs/images/multi-image.png)

Up to five images or compositions in one node, freely mixed. Outputs: `picture_A` … `picture_E`
(each at most 2048 px) and one `text` output with the text from the node's text field.

| Control | What it does |
| --- | --- |
| Picture_A to Picture_E | The name above each cell is its output. A click selects the slot, to edit it further down. A click on an empty slot also opens the gallery to choose an image. ✕ at the top right removes the image or composition from the slot; nothing is deleted in the library, and the next click opens the gallery. To pick another image for a filled slot, use *🖼 Gallery*. Drag a slot onto another one to swap them. Dropped files go into the slot under the mouse; several files also fill the empty slots |
| ON / OFF on a slot | Switches each slot on or off by itself. The content of a slot that is off is kept |
| 🖼 Image / 🧩 Composition | What this slot gives. Both are kept when you switch |
| ✂ Crop | Each slot has its own rectangle, for an image as well as a composition. While there is a rectangle, the slot is cropped to it; without one it gives the whole picture. The button sets the rectangle (around the mask, if there is one) or removes it; on an image you can also draw it in the preview, and a click outside removes it. Next to it the aspect ratio: Free or a preset; choosing a preset also sets the rectangle |
| Mask | MaskEditor or freehand, for each slot. A mask alone does not crop |
| 🎨 Fill outside | Everything outside the mask gets the chosen colour (MaskEditor; freehand always does) |
| ✕ Clear slot | Empties the selected slot, like the ✕ in its cell; nothing is deleted in the library |
| 💾 Save in | Saves the slot in any library folder (＋ makes a new one), as JPG (quality 95) or PNG, without overwriting. File name with `{name}`, `{slot}`, `{date}`, `{time}`. A single image is saved as it comes out of the node, a composition with 2048 px on its longest side |
| 🧩 Edit layout | A composition saved here keeps its layout (`<name>.compose.json`, marked C in the gallery). Pick the image in any slot to go on editing it |
| resize … | Only for picture A, below the preview, at most 2048 px |

An empty or switched off slot gives nothing, like an output that is not connected: fine for
optional inputs, an input that needs an image reports an error. The controls stand beside the
preview; in a narrow node they move above it. MaskEditor masks are stored with
the library image, so the same image in two slots shares its mask.

## The gallery

![The gallery with the folder tree on the left and the pictures of the folder BACKGROUNDS](docs/images/gallery.png)

* **Folder tree** on the left, any depth. ▾/▸ folds a folder.
* **Folders:** *＋ Folder* creates a sub folder of the shown folder, *Rename*, *Move* and
  *Delete* act on the shown folder. Folders can also be dragged onto another folder.
* **Images:** click uses an image. Ctrl/Shift-click (or the check box) selects images;
  then *Move to…* or *Delete*, or drag them onto a folder in the tree.
* **Adding:** *⬆ Upload*, or drop files from the desktop into the image area or onto a
  folder in the tree.
* **Deleting** asks first and moves the files to the recycle bin (on macOS / Linux into
  the library's hidden `.trash` folder).
* Moving or deleting an image takes its mask, colour and shape files along. Nodes that
  use a moved image follow it to the new place.

Masks and colour are kept with the image, so they come back in every workflow (and
for further editing in the MaskEditor): the MaskEditor mask as `<name>.mask.png`, the
colour as `<name>.paint.png` and the rectangle or freehand shape as
`<name>.shape.json`. The badges **M**, **P** and **S** show which of them an image has.

## Where the library lives

```
ComfyUI/user/cast_library/
├── #TEMP/
├── ACCESSORIES/
├── BACKGROUNDS/
├── CLOTHES/
└── PERSONS/
    └── Anna/
        ├── Face/
        └── Body/
```

The five top folders are created for a new library; everything below is up to you.
Workflows store paths relative to this folder (e.g. `PERSONS/Anna/Face/anna_01.png`),
so they keep working when ComfyUI is moved or reinstalled, as long as you copy the
`user/cast_library` folder along. Folders made in Explorer show up as well. The hidden
`.thumbs` folder is a thumbnail cache and can be deleted at any time.

## Install

Clone into `ComfyUI/custom_nodes` and restart ComfyUI:

```
cd ComfyUI/custom_nodes
git clone https://github.com/Slartibart23/ComfyUI-CastLibrary
```

No extra Python packages are needed.

## Notes

* The 📂 button opens Explorer on the computer that runs ComfyUI.
* The MaskEditor only reads images from ComfyUI's input/output/temp folders. The node
  therefore hands it working copies (in `input/cast_library`, cleaned up after two
  days), and after *Save* it turns the result into `<name>.mask.png` and
  `<name>.paint.png`.
* Tested with ComfyUI 0.41 and frontend 1.55.

## License

GPL-3.0. The resize and mask logic comes from *Load & Resize Image + Filename*, which
is based on [KJNodes](https://github.com/kijai/ComfyUI-KJNodes) LoadAndResizeImage by kijai.
