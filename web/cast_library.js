// "Cast Library · Load & Resize Image": folder picker, gallery, upload,
// Explorer button, preview with rectangle / freehand editor and the bridge to
// ComfyUI's MaskEditor (masks are stored next to the library image).

import {
  el, notify, getJSON, postJSON, libUrl, dirOf, baseOf, folderLabel, hasFiles, button,
  getTree, onTreeChange, flattenTree, onPathsMoved, uploadFiles, pickFiles, openInExplorer,
  newFolderDialog, openGallery, modal, isTopOverlay,
} from "./cast_library_ui.js";
import { openComposer, parseComposition, renderComposition, appendLayers } from "./cast_library_compose.js";

const { app } = window.comfyAPI.app;
const { api } = window.comfyAPI.api;

const NODE_NAME = "CastLibrary_LoadImage";
const HANDLE = 7;
export const FILL_CSS = {
  yellow: "#ffff00", red: "#ff0000", green: "#00ff00",
  blue: "#0000ff", white: "#ffffff", black: "#000000",
};
const CLIPSPACE_RESULT = /^clipspace-painted-masked-\d+\.png$/;
// aspect ratio presets of the rectangle (width / height in pixels)
export const RECT_RATIOS = [
  ["free", "Free", 0],
  ["1:1", "1:1", 1],
  ["2:3", "2:3 portrait", 2 / 3],
  ["3:4", "3:4 portrait", 3 / 4],
  ["9:16", "9:16 portrait", 9 / 16],
  ["3:2", "3:2 landscape", 3 / 2],
  ["4:3", "4:3 landscape", 4 / 3],
  ["16:9", "16:9 landscape", 16 / 9],
];
const MAX_SIDE = 2048; // same as MAX_SIDE in node.py

// size the node outputs before the optional resize (longest side at most MAX_SIDE)
function limitedSize(w, h) {
  const longest = Math.max(w, h);
  if (longest <= MAX_SIDE) return [w, h];
  const s = MAX_SIDE / longest;
  return [Math.max(1, Math.round(w * s)), Math.max(1, Math.round(h * s))];
}

export function parseData(text) {
  try {
    const d = typeof text === "string" ? JSON.parse(text || "{}") : text || {};
    return { rect: Array.isArray(d.rect) ? d.rect : null, strokes: Array.isArray(d.strokes) ? d.strokes : [], rot: normRot(d.rot) };
  } catch {
    return { rect: null, strokes: [], rot: normRot(null) };
  }
}

// ---------------------------------------------------------------- rotation
// stored in crop_data as rot: { a: clockwise degrees, fill: corner colour,
// crop: cut to the largest rectangle without empty corners }; the same
// geometry as rotate_image() in library.py
function normRot(r) {
  r = r && typeof r === "object" ? r : {};
  let a = Number(r.a) || 0;
  a = (((Math.round(a * 2) / 2) % 360) + 360) % 360;
  if (a > 180) a -= 360;
  const fill = /^#[0-9a-f]{6}$/i.test(r.fill || "") ? r.fill.toLowerCase() : "#000000";
  return { a, fill, crop: !!r.crop };
}
export const rotActive = (r) => !!r && r.a !== 0;
const isQuarter = (a) => Math.abs(a / 90 - Math.round(a / 90)) < 1e-9;

function innerRect(w, h, a) {
  const rad = (a * Math.PI) / 180;
  const sin = Math.abs(Math.sin(rad)), cos = Math.abs(Math.cos(rad));
  const [long, short] = w >= h ? [w, h] : [h, w];
  if (short <= 2 * sin * cos * long || Math.abs(sin - cos) < 1e-10) {
    const x = 0.5 * short;
    return w >= h ? [x / sin, x / cos] : [x / cos, x / sin];
  }
  const cos2 = cos * cos - sin * sin;
  return [(w * cos - h * sin) / cos2, (h * cos - w * sin) / cos2];
}

// size of an image w x h after the rotation (ow x oh) and the mapping
// between relative result coordinates and pixels of the original
function rotGeom(w, h, rot) {
  const a = rotActive(rot) ? rot.a : 0;
  const rad = (a * Math.PI) / 180;
  const c = Math.cos(rad), s = Math.sin(rad);
  let ow, oh;
  if (isQuarter(a)) {
    [ow, oh] = Math.round(a / 90) % 2 ? [h, w] : [w, h];
  } else if (rot.crop) {
    [ow, oh] = innerRect(w, h, a).map((v) => Math.max(1, Math.floor(v)));
  } else {
    // as PIL's rotate(expand=True)
    ow = 2 * Math.ceil((Math.abs(w * c) + Math.abs(h * s)) / 2 - 1e-9);
    oh = 2 * Math.ceil((Math.abs(w * s) + Math.abs(h * c)) / 2 - 1e-9);
  }
  return { w, h, a, c, s, ow, oh };
}
const toOrig = (g, u, v) => {
  const x = u * g.ow - g.ow / 2, y = v * g.oh - g.oh / 2;
  return [x * g.c + y * g.s + g.w / 2, -x * g.s + y * g.c + g.h / 2];
};
const fromOrig = (g, X, Y) => {
  const x = X - g.w / 2, y = Y - g.h / 2;
  return [(x * g.c - y * g.s + g.ow / 2) / g.ow, (x * g.s + y * g.c + g.oh / 2) / g.oh];
};

// rectangle / freehand shape drawn under rotation `from` moved to rotation `to`
function transformShapes(d, from, to, w, h) {
  if (from.a === to.a && from.crop === to.crop) return;
  const g1 = rotGeom(w, h, from), g2 = rotGeom(w, h, to);
  const map = ([u, v]) => fromOrig(g2, ...toOrig(g1, u, v));
  if (d.rect) {
    const [x, y, rw, rh] = d.rect;
    const pts = [[x, y], [x + rw, y], [x + rw, y + rh], [x, y + rh]].map(map);
    const xs = pts.map((q) => clamp01(q[0])), ys = pts.map((q) => clamp01(q[1]));
    const x0 = Math.min(...xs), y0 = Math.min(...ys), x1 = Math.max(...xs), y1 = Math.max(...ys);
    d.rect = x1 - x0 > 1e-4 && y1 - y0 > 1e-4 ? [x0, y0, x1 - x0, y1 - y0] : null;
  }
  d.strokes = (d.strokes || []).map((st) => {
    const out = { ...st, p: (st.p || []).map((q) => map(q).map((v) => Math.round(v * 1e4) / 1e4)) };
    if (st.s) out.s = Math.round(((st.s * g1.ow) / g2.ow) * 1e4) / 1e4;
    return out;
  });
}

// the image as the node outputs it (at most maxSide px, naturalWidth/Height
// tell the real size); fill = colour of new corners, null = transparent
export function renderRotated(src, w, h, rot, fill, maxSide = MAX_SIDE) {
  const g = rotGeom(w, h, rot);
  const k = Math.min(1, maxSide / Math.max(g.ow, g.oh));
  const c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(g.ow * k));
  c.height = Math.max(1, Math.round(g.oh * k));
  const ctx = c.getContext("2d");
  if (fill) { ctx.fillStyle = fill; ctx.fillRect(0, 0, c.width, c.height); }
  ctx.imageSmoothingQuality = "high";
  ctx.setTransform(k, 0, 0, k, c.width / 2, c.height / 2);
  ctx.rotate((g.a * Math.PI) / 180);
  ctx.drawImage(src, -w / 2, -h / 2, w, h);
  c.naturalWidth = g.ow;
  c.naturalHeight = g.oh;
  return c;
}
const clamp01 = (v) => Math.min(1, Math.max(0, v));

async function fetchImage(url) {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) {
    let err = `HTTP ${res.status}`;
    try { err = (await res.json()).error || err; } catch {}
    throw new Error(err);
  }
  const blob = await res.blob();
  const im = new Image();
  im.src = URL.createObjectURL(blob);
  try { await im.decode(); } finally { URL.revokeObjectURL(im.src); }
  return im;
}

app.registerExtension({
  name: "CastLibrary.LoadImage",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData?.name !== NODE_NAME) return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      setupNode(this);
      return r;
    };
  },
});

// slots: only for the Multi Image node (cast_library_multi.js). It hands in the
// values of its active slot as if they were widgets (slots.widget) and is told
// about loaded images; without it this is the single image node.
export function setupNode(node, slots = null) {
  const W = (name) => slots?.widget(name) ?? node.widgets?.find((w) => w.name === name);
  const pathWidget = W("library_image");
  const dataWidget = W("crop_data");
  if (!pathWidget || !dataWidget) return;
  pathWidget.hidden = true;
  dataWidget.hidden = true;
  const composeWidget = W("compose");
  const composeDataWidget = W("compose_data");
  if (composeDataWidget) composeDataWidget.hidden = true;
  const composing = () => !!composeWidget?.value && !!composeDataWidget;
  node.properties ??= {};

  // ------------------------------------------------------------------ DOM
  const wrapper = el("div", "display:flex;flex-direction:column;gap:4px;width:100%;height:100%;box-sizing:border-box;overflow:hidden;position:relative;");
  const pickRow = el("div", "display:flex;flex-wrap:wrap;align-items:center;gap:4px;font:12px sans-serif;");
  const selCss = "flex:1 1 90px;min-width:70px;max-width:100%;padding:1px 2px;background:#222;color:#ddd;border:1px solid #555;border-radius:4px;font:12px sans-serif;";
  const folderSelect = el("select", selCss);
  folderSelect.title = "Folder for the gallery and for uploads";
  folderSelect.addEventListener("pointerdown", (e) => e.stopPropagation());
  folderSelect.addEventListener("wheel", (e) => e.stopPropagation());
  const bGallery = button("🖼 Gallery", "Open the library: pick, move and delete images, manage folders", () => showGallery(), "background:#2a6db0;");
  const bUpload = button("⬆", "Upload images into the selected folder (or drop files on the node)", async () => handleUpload(await pickFiles()));
  const bExplorer = button("📂", "Open the selected folder in Explorer", () => openInExplorer(currentDir()));
  const bNew = button("＋", "New folder inside the selected folder", async () => {
    const path = await newFolderDialog(currentDir());
    if (path) setDir(path);
  });
  const bCompose = button("🧩 Compose", "Arrange several library images into one picture", () => openCompose(), "background:#7a4ab0;");
  // drag & drop: save the dropped images in the selected folder, or use them
  // without saving them in the library ("@drop/..." in input/cast_library_drops)
  const dropTemp = () => !!node.properties.castDropTemp;
  const bDrop = button("", "", () => { node.properties.castDropTemp = !dropTemp(); renderDropButton(); });
  const bTemp = button("📂 Temp", "Open the folder of the images used without saving them (input/cast_library_drops)",
    () => openInExplorer("@drop"), "background:#8a6414;");
  function renderDropButton() {
    bDrop.textContent = dropTemp() ? "⏳ Drop: temp" : "💾 Drop: save";
    bDrop.title = dropTemp()
      ? "On: images dropped on the node are used without saving them in the library"
      : "Off: images dropped on the node are saved in the selected folder";
    bDrop.style.background = dropTemp() ? "#8a6414" : "#333";
    bTemp.style.display = dropTemp() ? "" : "none";
  }
  renderDropButton();
  pickRow.append(folderSelect, bGallery, bCompose, bUpload, bExplorer, bNew, bDrop, bTemp);

  const bar = el("div", "display:flex;flex-wrap:wrap;align-items:center;gap:4px;font:12px sans-serif;color:var(--input-text,#ddd);min-height:22px;");
  const info = el("div", "font:11px sans-serif;color:var(--descrip-text,#999);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;");
  // ◀ file name  3 / 12 ▶ ⛶ : step through the images of the folder
  const navRow = el("div", "display:flex;align-items:center;gap:4px;font:12px sans-serif;color:var(--input-text,#ddd);min-height:22px;");
  const bPrev = button("◀", "Previous image in the folder", () => step(-1));
  const bNext = button("▶", "Next image in the folder", () => step(1));
  const navName = el("span", "flex:1 1 auto;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:center;");
  const navCount = el("span", "flex:0 0 auto;font:11px sans-serif;color:var(--descrip-text,#999);");
  const bLarge = button("⛶", "Show the image large (or double-click the preview)", () => openLargeView());
  navRow.append(bPrev, navName, navCount, bNext, bLarge);
  // ⟲ ⟳ angle ↺ (and for free angles: corner colour / crop)
  const rotRow = el("div", "display:flex;flex-wrap:wrap;align-items:center;gap:4px;font:12px sans-serif;color:var(--input-text,#ddd);min-height:22px;");
  const inputCss = "padding:1px 3px;background:#222;color:#ddd;border:1px solid #555;border-radius:4px;font:12px sans-serif;";
  const bRotL = button("⟲", "Rotate 90° counter-clockwise", () => setRot({ ...data.rot, a: data.rot.a - 90 }));
  const bRotR = button("⟳", "Rotate 90° clockwise", () => setRot({ ...data.rot, a: data.rot.a + 90 }));
  const angleIn = el("input", inputCss + "width:58px;");
  Object.assign(angleIn, { type: "number", min: -180, max: 180, step: 0.5, value: 0,
    title: "Free rotation in degrees (clockwise); Ctrl + drag in the preview rotates too, with Shift in 15° steps" });
  angleIn.addEventListener("change", () => setRot({ ...data.rot, a: Number(angleIn.value) || 0 }));
  const bRot0 = button("↺", "No rotation", () => setRot({ ...data.rot, a: 0 }));
  const cornerBox = el("span", "display:inline-flex;align-items:center;gap:4px;");
  const fillIn = el("input", "width:30px;height:20px;padding:0;border:1px solid #555;background:none;");
  Object.assign(fillIn, { type: "color", value: "#000000", title: "Colour of the new corners" });
  fillIn.addEventListener("input", () => setRot({ ...data.rot, fill: fillIn.value }));
  const bCrop = button("", "", () => setRot({ ...data.rot, crop: !data.rot.crop }));
  cornerBox.append(el("span", "font:11px sans-serif;color:var(--descrip-text,#999);", "Corners"), fillIn, bCrop);
  for (const i of [angleIn, fillIn]) for (const ev of ["pointerdown", "keydown", "wheel"]) i.addEventListener(ev, (e) => e.stopPropagation());
  rotRow.append(el("span", "font:11px sans-serif;color:var(--descrip-text,#999);", "Rotate"), bRotL, bRotR, angleIn,
    el("span", null, "°"), bRot0, cornerBox);
  const canvasBox = el("div", "position:relative;flex:1 1 auto;min-height:80px;");
  const canvas = el("canvas", "position:absolute;inset:0;width:100%;height:100%;touch-action:none;");
  canvasBox.appendChild(canvas);
  const dropHint = el("div",
    "position:absolute;inset:0;border:2px dashed #4af;border-radius:6px;background:rgba(40,110,180,0.25);display:none;" +
    "align-items:center;justify-content:center;text-align:center;font:13px sans-serif;color:#fff;pointer-events:none;");
  wrapper.append(pickRow, bar, info, navRow, rotRow, canvasBox, dropHint);
  slots?.mount({ wrapper, pickRow, bar, info, navRow, rotRow, canvasBox });

  const tools = { brush: null, lasso: null, erase: null };
  let tool = node.properties.castTool || "brush";
  let brushPx = node.properties.castBrush || 20;
  const toolButtons = el("span", "display:inline-flex;gap:4px;align-items:center;");
  tools.brush = button("Brush", "Paint the area to keep", () => setTool("brush"));
  tools.lasso = button("Lasso", "Draw an outline, it is filled when you release", () => setTool("lasso"));
  tools.erase = button("Eraser", "Remove painted area", () => setTool("erase"));
  const sizeInput = el("input", "width:70px;");
  Object.assign(sizeInput, { type: "range", min: 2, max: 150, value: brushPx, title: "Brush size" });
  sizeInput.addEventListener("pointerdown", (e) => e.stopPropagation());
  sizeInput.addEventListener("input", () => { brushPx = Number(sizeInput.value); node.properties.castBrush = brushPx; draw(); });
  const undoBtn = button("Undo", "Undo last stroke", () => { data.strokes.pop(); save(); });
  toolButtons.append(tools.brush, tools.lasso, tools.erase, sizeInput, undoBtn);
  const clearBtn = button("Clear", "Remove the rectangle / shape", () => {
    if (mode() === "rectangle") data.rect = null;
    else data.strokes = [];
    save();
  });
  const ratioSelect = el("select", "padding:1px 2px;background:#222;color:#ddd;border:1px solid #555;border-radius:4px;font:12px sans-serif;");
  const storedRatio = () => {
    const key = slots ? slots.ratio : node.properties.castRectRatio;
    return RECT_RATIOS.some(([k]) => k === key) ? key : "free";
  };
  ratioSelect.title = "Aspect ratio of the rectangle";
  for (const [key, text] of RECT_RATIOS) ratioSelect.appendChild(Object.assign(el("option", null, text), { value: key }));
  ratioSelect.value = storedRatio();
  ratioSelect.addEventListener("pointerdown", (e) => e.stopPropagation());
  ratioSelect.addEventListener("wheel", (e) => e.stopPropagation());
  ratioSelect.addEventListener("change", () => {
    if (slots) slots.ratio = ratioSelect.value;
    else node.properties.castRectRatio = ratioSelect.value;
    if (ratio() && base()) {
      setRect(fitRatio(getRect()));
      saveRect();
    } else {
      draw();
    }
  });
  const revealBtn = button("📍 Show file", "Show the loaded image file in Explorer (where it is stored on disk)",
    () => current?.path && openInExplorer(current.path));
  // original file name of an uploaded / dropped image (the browser never tells
  // the folder it came from, only the name)
  const originBox = el("span", "display:inline-flex;align-items:center;gap:3px;font:11px sans-serif;color:var(--descrip-text,#999);");
  const originField = el("input", "width:150px;padding:1px 4px;background:#222;color:#ddd;border:1px solid #555;border-radius:4px;font:11px sans-serif;");
  Object.assign(originField, { readOnly: true, title: "Original file name (the browser does not pass on the folder it came from)" });
  for (const ev of ["pointerdown", "keydown", "wheel", "copy"]) originField.addEventListener(ev, (e) => e.stopPropagation());
  originField.addEventListener("focus", () => originField.select());
  const originCopy = button("📋", "Copy the original file name", async () => {
    try {
      await navigator.clipboard.writeText(originField.value);
    } catch {
      originField.focus();
      originField.select();
      document.execCommand("copy");
    }
    notify(`Copied: ${originField.value}`, "success");
  });
  originBox.append("Original:", originField, originCopy);
  const maskEditBtn = button("Mask Editor", "Paint a mask or colour in ComfyUI's MaskEditor; both are stored with the library image. " +
    "Colour is drawn into the output image in every mask_source mode", () => openMaskEditor());
  const maskDelBtn = button("Remove mask", "Delete the stored MaskEditor mask of this image", () => removeSidecar("mask"));
  const paintDelBtn = button("Remove paint", "Delete the colour painted in the MaskEditor for this image", () => removeSidecar("paint"));
  const modeHint = el("span", "font:11px sans-serif;color:var(--descrip-text,#999);");
  bar.append(toolButtons, ratioSelect, clearBtn, revealBtn, originBox, maskEditBtn, maskDelBtn, paintDelBtn, modeHint);

  function setTool(t) {
    tool = t;
    node.properties.castTool = t;
    draw();
  }

  const uiWidget = node.addDOMWidget("cast_library_ui", "CastLibraryUI", wrapper, {
    serialize: false,
    hideOnZoom: false,
    getMinHeight: () => (slots ? 360 : 260),
  });
  uiWidget.serialize = false; // keep it out of widgets_values

  // ------------------------------------------------------------ mute switch
  // Muting uses ComfyUI's own node mode (the same as Ctrl+M), so a muted node
  // is not run and the mode is saved with the workflow.
  const MODE_ACTIVE = 0; // LiteGraph ALWAYS
  const MODE_MUTED = 2;  // LiteGraph NEVER
  const MODE_BYPASS = 4; // LiteGraph BYPASS
  // inset like the label and value of the widget rows below
  const muteRow = el("div", "display:flex;align-items:center;gap:8px;height:100%;box-sizing:border-box;padding:0 17px 0 31px;font:12px sans-serif;color:var(--input-text,#ddd);cursor:pointer;user-select:none;");
  muteRow.title = "Mute this node (same as Ctrl+M)";
  const muteLabel = el("span", "flex:1 1 auto;");
  const muteTrack = el("span", "position:relative;flex:0 0 auto;width:34px;height:18px;border-radius:9px;transition:background .15s;");
  const muteKnob = el("span", "position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:#fff;transition:left .15s;");
  muteTrack.append(muteKnob);
  muteRow.append(muteLabel, muteTrack);
  for (const ev of ["pointerdown", "wheel", "keydown"]) muteRow.addEventListener(ev, (e) => e.stopPropagation());
  muteRow.addEventListener("click", (e) => {
    e.stopPropagation();
    node.mode = node.mode === MODE_MUTED ? MODE_ACTIVE : MODE_MUTED;
    syncMute();
    draw();
    app.graph?.setDirtyCanvas(true, true);
  });
  let lastMode = null;
  function syncMute() {
    lastMode = node.mode;
    const active = node.mode === MODE_ACTIVE;
    muteLabel.textContent = node.mode === MODE_MUTED ? "Muted" : node.mode === MODE_BYPASS ? "Bypassed" : "Active";
    muteTrack.style.background = active ? "#00FF00" : "#555";
    muteKnob.style.left = active ? "18px" : "2px";
    // node colour follows the state: red when muted, green when active
    const [color, bgcolor] = node.mode === MODE_MUTED ? ["#7a1a1a", "#5a1212"]
      : active ? ["#1f7a1f", "#155015"] : [undefined, undefined];
    node.color = color;
    node.bgcolor = bgcolor;
    // the text field only counts while the node runs: grey it out otherwise
    const textEl = textWidget?.inputEl || textWidget?.element;
    if (textEl) {
      textEl.readOnly = !active;
      textEl.style.opacity = active ? "" : "0.4";
      textEl.title = active ? "" : "Ignored while the node is muted or bypassed";
    }
    node.setDirtyCanvas?.(true, true);
  }
  const muteWidget = node.addDOMWidget("cast_mute", "CastLibraryMute", muteRow, {
    serialize: false,
    hideOnZoom: false,
    margin: 2, // own inset (padding) instead of the default 10 px on every side
    getMinHeight: () => 28, // one line; the rest of the node goes to the preview
    getMaxHeight: () => 28,
  });
  muteWidget.serialize = false;
  node.widgets.splice(node.widgets.indexOf(muteWidget), 1);
  node.widgets.unshift(muteWidget); // first row of the node
  // free text for the "text" output: below the preview, as the last row
  const textWidget = W("text");
  if (textWidget) {
    node.widgets.splice(node.widgets.indexOf(textWidget), 1);
    node.widgets.push(textWidget);
    // a few lines are enough; the room of a taller node goes to the preview
    if (textWidget.options) textWidget.options.getMaxHeight = () => 80;
  }
  syncMute();
  setTimeout(() => {
    if (slots) { slots.initialSize(); return; }
    const minH = 860;
    if (node.size[0] < 420 || node.size[1] < minH) {
      node.setSize([Math.max(node.size[0], 420), Math.max(node.size[1], minH)]);
    }
  }, 0);

  // ---------------------------------------------------------------- state
  let tree = null;
  let data = parseData(dataWidget.value);
  let lastDataValue = dataWidget.value;
  let current = null;       // { path, v, mask, shape } of the loaded library image
  let srcImg = null;        // HTMLImageElement of that image (as stored)
  let srcMask = null;       // its MaskEditor mask (as stored)
  let srcPaint = null;      // its MaskEditor colour (as stored)
  let img = null;           // the image as the node outputs it (rotated canvas or srcImg)
  let maskOverlay = null;   // red canvas of the stored MaskEditor mask
  let maskKeep = null;      // the mask as alpha (Multi Image: colour outside the mask)
  let maskBounds = null;    // its bounding box [x, y, w, h], relative
  let paintLayer = null;    // colour painted in the MaskEditor (part of the output image)
  let message = "";
  let loadToken = 0;
  let wantedPath = null;    // path of the latest load request
  let singleInfo = "";      // info line for the single image
  let navLabel = "";        // file name line above the preview
  let navList = [];         // images of the folder shown by ◀ ▶
  let navDir = null;
  let navToken = 0;
  let composeInfo = "";     // info line for the composition
  let composeCanvas = null; // rendered preview of the composition
  let composeSize = null;   // its real size { naturalWidth, naturalHeight }
  let shapeBox = null;      // bounding box of the freehand shape [x, y, w, h], relative
  let composeToken = 0;
  let lastComposeData = null;
  let drag = null;
  let hover = null;
  let pendingShape = null;  // shape loaded from the library for a freshly picked image
  let meRef = null;         // temp copy shown to ComfyUI's MaskEditor
  let meRot = null;         // the rotation that copy was made with
  let lastImported = "";

  const mode = () => W("mask_source")?.value || "MaskEditor";
  // Multi Image: one rectangle per slot that crops the image (whatever the mask
  // is) or the composition; here the rectangle belongs to mask_source = rectangle
  const rectShown = () => !!slots || mode() === "rectangle";
  const getRect = () => (composing() ? slots?.composeCrop ?? null : data.rect);
  const setRect = (r) => { if (composing()) slots.composeCrop = r; else data.rect = r; };
  const saveRect = () => { if (composing()) { slots.shapeChanged(true); draw(); } else save(); };
  const base = () => (composing() ? composeCanvas && composeSize : img); // what the rectangle lies on
  function toggleCrop() {
    if (!base()) { notify(composing() ? "The composition is empty." : "Pick an image first."); return; }
    if (getRect()) {
      setRect(null);
    } else {
      // around the mask when there is one
      const start = (composing() ? null : mode() === "freehand" ? shapeBox : maskBounds) || [0.1, 0.1, 0.8, 0.8];
      setRect(fitRatio([...start]));
    }
    saveRect();
  }
  const currentDir = () => node.properties.castDir ?? dirOf(pathWidget.value);

  // ---------------------------------------------------------------- folder
  function setDir(dir) {
    node.properties.castDir = dir;
    renderSelects();
  }

  function renderSelects() {
    const folders = flattenTree(tree);
    let dir = currentDir();
    if (folders.length && node.properties.castDir == null && !pathWidget.value) {
      // nothing chosen yet: start with the first top-level folder (#TEMP)
      node.properties.castDir = dir = folders.find((f) => f.depth === 1)?.path ?? "";
    }
    folderSelect.textContent = "";
    for (const f of folders) {
      const label = `${"   ".repeat(f.depth)}${f.depth ? f.name : "🏠 Cast Library"}${f.count ? `  (${f.count})` : ""}`;
      folderSelect.appendChild(Object.assign(el("option", null, label), { value: f.path }));
    }
    if (!folders.some((f) => f.path === dir)) {
      folderSelect.appendChild(Object.assign(el("option", null, `${dir} (missing)`), { value: dir }));
    }
    folderSelect.value = dir;
    refreshNav();
  }

  folderSelect.addEventListener("change", () => setDir(folderSelect.value));

  async function refreshTree(force = false) {
    try {
      tree = await getTree(force);
    } catch (e) {
      message = `Library not reachable: ${e.message}`;
    }
    renderSelects();
  }
  const offTree = onTreeChange((t) => { tree = t; renderSelects(); refreshNav(true); });
  // images or folders were moved / renamed in a gallery: follow them
  const offMoved = onPathsMoved((remap) => {
    const path = pathWidget.value && remap(pathWidget.value);
    if (path) {
      pathWidget.value = path;
      wantedPath = path;
      if (current) current.path = path;
      meRef = null;
      prepareMaskEditor();
    }
    const dir = node.properties.castDir && remap(node.properties.castDir);
    if (dir) node.properties.castDir = dir;
    if (composeDataWidget?.value) {
      const comp = parseComposition(composeDataWidget.value);
      let hit = false;
      for (const l of comp.layers) { const np = remap(l.path); if (np) { l.path = np; hit = true; } }
      const bg = comp.background.image && remap(comp.background.image);
      if (bg) { comp.background.image = bg; hit = true; }
      if (hit) { composeDataWidget.value = JSON.stringify(comp); renderComposePreview(); }
    }
    node.setDirtyCanvas?.(true, true);
  });

  // ------------------------------------------------------------ compose
  function openCompose() {
    openComposer({
      data: parseComposition(composeDataWidget.value),
      startDir: currentDir(),
      onSave: (comp) => {
        composeDataWidget.value = JSON.stringify(comp);
        composeDataWidget.callback?.(composeDataWidget.value);
        renderComposePreview();
        node.setDirtyCanvas?.(true, true);
      },
    });
  }

  async function renderComposePreview() {
    lastComposeData = composeDataWidget.value;
    const comp = parseComposition(composeDataWidget.value);
    const token = ++composeToken;
    if (!comp.layers.length) {
      composeCanvas = null;
      composeInfo = "Composition is empty – click 🧩 Compose";
      draw();
      return;
    }
    const s = Math.min(1, 1024 / Math.max(comp.canvas.w, comp.canvas.h));
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(comp.canvas.w * s));
    c.height = Math.max(1, Math.round(comp.canvas.h * s));
    await renderComposition(c.getContext("2d"), comp, s);
    if (token !== composeToken) return;
    composeCanvas = c;
    composeSize = { naturalWidth: Math.round(comp.canvas.w), naturalHeight: Math.round(comp.canvas.h) };
    composeInfo = `Composition: ${comp.layers.length} image(s) · output ${Math.round(comp.canvas.w)}×${Math.round(comp.canvas.h)}`;
    draw();
  }

  // ---------------------------------------------------------- picking
  async function pick(path) {
    pathWidget.value = path;
    pathWidget.callback?.(path);
    if (!path.startsWith("@drop/")) node.properties.castDir = dirOf(path);
    renderSelects();
    pendingShape = true; // take the shape stored with the image
    await loadCurrent(true);
    node.setDirtyCanvas?.(true, true);
  }

  function showGallery() {
    openGallery({
      startDir: currentDir(),
      current: pathWidget.value,
      onPick: (path) => pick(path),
      onDirChange: (dir) => setDir(dir),
    });
  }

  // ------------------------------------------------- ◀ ▶ through the folder
  // the folder of the dropdown; while a temp drop is loaded the temp folder
  const navFolder = () => ((pathWidget.value || "").startsWith("@drop/") ? "@drop" : currentDir());
  const navIndex = () => navList.findIndex((i) => i.path === pathWidget.value);

  async function refreshNav(force = false) {
    const dir = navFolder();
    if (!force && dir === navDir) return renderNav();
    navDir = dir;
    const token = ++navToken;
    try {
      const res = await getJSON("/images", { dir });
      if (token !== navToken) return;
      navList = res.images || [];
    } catch {
      if (token !== navToken) return;
      navList = [];
    }
    renderNav();
  }

  function renderNav() {
    const n = navList.length, i = navIndex();
    navCount.textContent = n ? `${i >= 0 ? i + 1 : "–"} / ${n}` : "0 / 0";
    const can = n > 1 || (n === 1 && i < 0);
    for (const b of [bPrev, bNext]) { b.disabled = !can; b.style.opacity = can ? "" : "0.4"; }
    navName.textContent = navLabel;
    navName.title = pathWidget.value || "";
    largeView?.render();
  }

  async function step(d) {
    if (node.mode !== MODE_ACTIVE || composing()) return;
    await refreshNav();
    const n = navList.length;
    if (!n) return;
    const i = navIndex();
    const j = i < 0 ? (d > 0 ? 0 : n - 1) : (i + d + n) % n;
    if (j !== i) await pick(navList[j].path);
  }

  // ------------------------------------------------------- large view
  let largeView = null;
  function openLargeView() {
    if (composing() || !current?.path || !img) { notify("Pick an image first."); return; }
    if (largeView) return;
    const { overlay, panel } = modal("width:94vw;height:94vh;padding:8px;box-sizing:border-box;display:flex;flex-direction:column;gap:6px;");
    const head = el("div", "display:flex;align-items:center;gap:6px;");
    const prev = button("◀", "Previous image (←)", () => step(-1));
    const next = button("▶", "Next image (→)", () => step(1));
    const title = el("span", "flex:1 1 auto;min-width:0;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;");
    const count = el("span", "font:12px sans-serif;color:#999;");
    const close = button("✕", "Close (Esc)", () => done());
    head.append(prev, title, count, next, close);
    const stage = el("div", "position:relative;flex:1 1 auto;min-height:0;");
    const c = el("canvas", "position:absolute;inset:0;width:100%;height:100%;");
    stage.append(c);
    panel.append(head, stage);
    const render = () => {
      const stepping = node.mode === MODE_ACTIVE;
      prev.style.display = next.style.display = stepping ? "" : "none";
      title.textContent = navLabel;
      count.textContent = stepping ? navCount.textContent : "";
      const dpr = window.devicePixelRatio || 1;
      const cw = c.clientWidth, ch = c.clientHeight;
      if (!cw || !ch) return;
      c.width = Math.round(cw * dpr);
      c.height = Math.round(ch * dpr);
      const ctx = c.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cw, ch);
      if (!img) return;
      const s = Math.min(cw / img.naturalWidth, ch / img.naturalHeight);
      const w = img.naturalWidth * s, h = img.naturalHeight * s;
      const x = (cw - w) / 2, y = (ch - h) / 2;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(img, x, y, w, h);
      if (paintLayer) ctx.drawImage(paintLayer, x, y, w, h);
    };
    const ro = new ResizeObserver(render);
    ro.observe(stage);
    const onKey = (e) => {
      if (!isTopOverlay(overlay)) return;
      if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); done(); }
      else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.stopPropagation(); e.preventDefault();
        step(e.key === "ArrowLeft" ? -1 : 1);
      }
    };
    document.addEventListener("keydown", onKey, true);
    overlay.addEventListener("pointerdown", (e) => { if (e.target === overlay) done(); });
    function done() {
      ro.disconnect();
      document.removeEventListener("keydown", onKey, true);
      overlay.remove();
      largeView = null;
    }
    largeView = { render };
    render();
  }

  async function handleUpload(files, dropped = false) {
    if (!files?.length) return;
    try {
      const temp = dropped && dropTemp();
      const at = slots?.dropTarget();
      const paths = await uploadFiles(temp ? "@drop" : currentDir(), files);
      notify(temp ? `${paths.length} image(s) used without saving them in the library`
        : `${paths.length} image(s) added to ${folderLabel(currentDir())}`, "success");
      if (slots) {
        await slots.place(at, paths);
      } else if (composing()) {
        const comp = await appendLayers(parseComposition(composeDataWidget.value), paths);
        composeDataWidget.value = JSON.stringify(comp);
        renderComposePreview();
      } else if (paths.length === 1) {
        await pick(paths[0]);
      }
    } catch (e) {
      notify(e.message);
    }
  }

  // ------------------------------------------------------- loading image
  async function loadCurrent(force = false) {
    const path = pathWidget.value || "";
    if (!force && wantedPath === path) return;
    wantedPath = path;
    const token = ++loadToken;
    if (!path) {
      current = null; img = srcImg = srcMask = srcPaint = null; maskOverlay = null; paintLayer = null; meRef = null;
      message = "No image – click here to choose one";
      singleInfo = "";
      navLabel = "No image";
      setNodeImages(null);
      slots?.loaded(null);
      draw();
      return;
    }
    try {
      const inf = await getJSON("/info", { path });
      if (token !== loadToken) return;
      const sameImage = current?.path === path && current?.v === inf.v && srcImg;
      current = { path, v: inf.v, mask: inf.mask, paint: inf.paint, shape: inf.shape, shapeData: inf.shape_data, origin: inf.origin || "" };
      slots?.loaded(inf);
      if (!sameImage) {
        const im = await fetchImage(libUrl("/view", { path, v: inf.v }));
        if (token !== loadToken) return;
        srcImg = im;
      }
      if (pendingShape) {
        // the shape stored with the image, turned to this node's rotation
        pendingShape = null;
        const stored = parseData(inf.shape_data);
        transformShapes(stored, stored.rot, data.rot, srcImg.naturalWidth, srcImg.naturalHeight);
        stored.rot = data.rot;
        if (slots) stored.rect = null; // cropping starts fresh in every slot
        data = stored;
        writeData();
        slots?.shapeChanged();
      }
      message = "";
      await loadMaskOverlay(token);
      await loadPaintLayer(token);
      applyRot();
      await prepareMaskEditor();
    } catch (e) {
      if (token !== loadToken) return;
      current = { path, v: "", mask: 0, paint: 0, shape: false };
      img = srcImg = srcMask = srcPaint = null; maskOverlay = null; paintLayer = null;
      message = String(e.message || e);
      singleInfo = path;
      navLabel = `${baseOf(path)}: ${message}`;
      setNodeImages(null);
      slots?.loaded(null);
    }
    refreshNav(); // the image may come from another folder (temp drop, set from outside)
    draw();
  }


  async function loadMaskOverlay(token) {
    srcMask = null;
    if (!current?.mask || !srcImg) return;
    try {
      const m = await fetchImage(libUrl("/mask", { path: current.path, v: current.mask }));
      if (token === loadToken) srcMask = m;
    } catch {
      srcMask = null;
    }
  }

  // red overlay of the stored mask in the rotation of the node, and what crop_to_mask cuts out
  function buildMaskOverlay() {
    maskOverlay = null;
    maskKeep = null;
    maskBounds = null;
    if (!srcMask || !srcImg) return;
    try {
      const sw = srcImg.naturalWidth, sh = srcImg.naturalHeight;
      let c;
      if (rotActive(data.rot)) {
        c = renderRotated(srcMask, sw, sh, data.rot, null);
      } else {
        c = document.createElement("canvas");
        c.width = srcMask.naturalWidth; c.height = srcMask.naturalHeight;
        c.getContext("2d").drawImage(srcMask, 0, 0);
      }
      const ctx = c.getContext("2d");
      const px = ctx.getImageData(0, 0, c.width, c.height);
      if (slots) {
        const keep = ctx.createImageData(c.width, c.height);
        for (let i = 0; i < px.data.length; i += 4) keep.data[i + 3] = rotActive(data.rot) ? (px.data[i] * px.data[i + 3]) / 255 : px.data[i];
        maskKeep = document.createElement("canvas");
        maskKeep.width = c.width; maskKeep.height = c.height;
        maskKeep.getContext("2d").putImageData(keep, 0, 0);
      }
      let minX = c.width, minY = c.height, maxX = -1, maxY = -1;
      for (let i = 0; i < px.data.length; i += 4) {
        const a = px.data[i];
        if (a >= 128) {
          const x = (i / 4) % c.width, y = Math.floor(i / 4 / c.width);
          if (x < minX) minX = x;
          if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          if (y > maxY) maxY = y;
        }
        px.data[i] = 255; px.data[i + 1] = 40; px.data[i + 2] = 40; px.data[i + 3] = a * 0.5;
      }
      ctx.putImageData(px, 0, 0);
      maskOverlay = c;
      // what crop_to_mask will cut out (relative)
      maskBounds = maxX < 0 ? null
        : [minX / c.width, minY / c.height, (maxX + 1 - minX) / c.width, (maxY + 1 - minY) / c.height];
    } catch {
      maskOverlay = null;
    }
  }

  async function loadPaintLayer(token) {
    srcPaint = null;
    if (!current?.paint || !srcImg) return;
    try {
      const p = await fetchImage(libUrl("/paint", { path: current.path, v: current.paint }));
      if (token === loadToken) srcPaint = p;
    } catch {
      srcPaint = null;
    }
  }

  // ---------------------------------------------------------- rotation
  // img / paintLayer / maskOverlay follow the rotation of the node; fast =
  // smaller and without the mask while dragging the rotation
  function applyRot(fast = false) {
    if (!srcImg) return;
    const r = data.rot, sw = srcImg.naturalWidth, sh = srcImg.naturalHeight;
    const cap = fast ? 1024 : MAX_SIDE;
    const on = rotActive(r);
    img = on ? renderRotated(srcImg, sw, sh, r, r.fill, cap) : srcImg;
    paintLayer = srcPaint ? (on ? renderRotated(srcPaint, sw, sh, r, null, cap) : srcPaint) : null;
    if (fast) { maskOverlay = null; maskKeep = null; maskBounds = null; } else buildMaskOverlay();
    updateLabels();
    renderRotUI();
  }

  function updateLabels() {
    const path = current?.path;
    if (!img || !path) return;
    const W0 = Math.round(img.naturalWidth), H0 = Math.round(img.naturalHeight);
    const [ow, oh] = limitedSize(W0, H0);
    const scaled = ow !== W0 ? `  → ${ow}×${oh}` : "";
    const turned = rotActive(data.rot) ? `  ⟳${data.rot.a}°` : "";
    const where = path.startsWith("@drop/") ? `⏳ not saved in the library › ${baseOf(path)}` : path.replaceAll("/", " › ");
    singleInfo = `${where}  ${W0}×${H0}${scaled}${turned}`;
    navLabel = `${path.startsWith("@drop/") ? "⏳ " : ""}${baseOf(path)}  ${W0}×${H0}${scaled}${turned}`;
    info.title = path;
  }

  function renderRotUI() {
    const r = data.rot;
    if (document.activeElement !== angleIn) angleIn.value = String(r.a);
    if (fillIn.value !== r.fill) fillIn.value = r.fill;
    bRot0.style.display = r.a ? "" : "none";
    cornerBox.style.display = r.a && !isQuarter(r.a) ? "inline-flex" : "none";
    bCrop.textContent = r.crop ? "✂ Crop corners: on" : "✂ Crop corners: off";
    bCrop.title = r.crop ? "On: cut to the largest rectangle without empty corners"
      : "Off: the picture gets larger, the new corners get the colour";
    bCrop.style.background = r.crop ? "#2a6db0" : "#333";
  }

  let meTimer = null;
  function setRot(next, { fast = false } = {}) {
    next = normRot(next);
    if (srcImg) transformShapes(data, data.rot, next, srcImg.naturalWidth, srcImg.naturalHeight);
    data.rot = next;
    applyRot(fast);
    save();
    clearTimeout(meTimer);
    if (!fast) meTimer = setTimeout(() => prepareMaskEditor(), 400);
  }

  // ---------------------------------------------------------- MaskEditor
  // The MaskEditor reads node.images / node.imgs through ComfyUI's /view
  // route. It gets input/cast_library/clipspace-painted-masked-<n>.png, and
  // with it the stored mask and colour layer (see library.py). After saving
  // it points node.images at its own new clipspace files; those are imported
  // into <image>.mask.png / <image>.paint.png and our source is shown again.
  function setNodeImages(ref) {
    if (!ref) {
      node.images = undefined;
      node.imgs = undefined;
      return;
    }
    node.images = [{ ...ref }];
    const im = new Image();
    im.src = api.apiURL(`/view?${new URLSearchParams(ref)}`);
    node.imgs = [im];
    node.imageIndex = 0;
  }

  let meToken = 0;
  async function prepareMaskEditor() {
    if (!current?.path) return;
    const token = ++meToken;
    try {
      const rot = data.rot;
      const ref = await postJSON("/mask_editor/source", { path: current.path, rot });
      if (slots && token !== meToken) return; // another slot is shown by now
      meRef = ref;
      meRot = rot;
      setNodeImages(meRef);
    } catch (e) {
      meRef = null;
      console.warn("[CastLibrary] MaskEditor source:", e);
    }
  }

  function openMaskEditor() {
    if (!meRef || !node.imgs?.length) {
      notify("Pick an image first.");
      return;
    }
    try {
      app.canvas.selectNode(node);
      app.extensionManager.command.execute("Comfy.MaskEditor.OpenMaskEditor");
    } catch (e) {
      notify(`Could not open the MaskEditor: ${e.message || e}. Use right-click → Open in MaskEditor.`);
    }
  }

  async function importMaskEditorResult(ref) {
    const path = current?.path;
    if (!path) return;
    try {
      const res = await postJSON("/mask_editor/import", { path, filename: ref.filename, subfolder: ref.subfolder || "", rot: meRot || data.rot });
      const parts = [];
      if (res.mask) parts.push(mode() === "MaskEditor" ? "mask" : "mask (used with mask_source = MaskEditor)");
      if (res.paint) parts.push("colour (part of the output image)");
      notify(parts.length ? `Stored with the library image: ${parts.join(", ")}` : "Nothing painted: stored mask and colour removed", "success");
    } catch (e) {
      notify(`MaskEditor result could not be stored: ${e.message}`);
    }
    await loadCurrent(true);
    app.graph?.setDirtyCanvas(true, true);
  }

  async function removeSidecar(kind) {
    if (!current?.path) return;
    try {
      await postJSON(`/${kind}/delete`, { path: current.path });
      notify(kind === "mask" ? "Mask removed" : "Colour removed", "success");
    } catch (e) {
      notify(e.message);
    }
    await loadCurrent(true);
  }

  function watchNodeImages() {
    const ref = node.images?.[0];
    // our own source has the same name pattern but lives in input/cast_library
    if (ref && CLIPSPACE_RESULT.test(ref.filename || "") && ref.subfolder !== meRef?.subfolder &&
        ref.filename !== lastImported) {
      lastImported = ref.filename;
      importMaskEditorResult(ref);
      return;
    }
    if (meRef && (node.images?.[0]?.filename !== meRef.filename || !node.imgs?.length)) setNodeImages(meRef);
  }

  // ------------------------------------------------------- crop data
  function writeData() {
    const clean = {};
    if (data.rect) clean.rect = data.rect.map((v) => Math.round(v * 1e5) / 1e5);
    if (data.strokes.length) clean.strokes = data.strokes;
    const r = data.rot;
    if (r && (r.a || r.crop || r.fill !== "#000000")) clean.rot = { a: r.a, fill: r.fill, crop: r.crop };
    dataWidget.value = Object.keys(clean).length ? JSON.stringify(clean) : "";
    lastDataValue = dataWidget.value;
    return clean;
  }

  let shapeTimer = null;
  let sendShape = null; // not yet stored shape
  function save() {
    const clean = writeData();
    slots?.shapeChanged();
    draw();
    node.setDirtyCanvas?.(true, true);
    const path = current?.path;
    if (!path) return;
    if (slots && srcImg) {
      // the crop belongs to the slot: the library keeps the rectangle of the single image node
      const stored = parseData(current.shapeData);
      transformShapes(stored, stored.rot, data.rot, srcImg.naturalWidth, srcImg.naturalHeight);
      if (stored.rect) clean.rect = stored.rect; else delete clean.rect;
    }
    clearTimeout(shapeTimer);
    sendShape = () => {
      sendShape = null;
      postJSON("/shape", { path, data: clean }).catch((e) => notify(`Shape not stored in the library: ${e.message}`));
    };
    shapeTimer = setTimeout(sendShape, 400);
  }

  function syncFromWidget() {
    if (dataWidget.value !== lastDataValue) {
      lastDataValue = dataWidget.value;
      if (!drag) {
        const before = JSON.stringify(data.rot);
        data = parseData(dataWidget.value);
        if (JSON.stringify(data.rot) !== before) { applyRot(); prepareMaskEditor(); }
      }
      return true;
    }
    return false;
  }

  // ---------------------------------------------------------- geometry
  function imageBox() {
    const cw = canvas.clientWidth, ch = canvas.clientHeight;
    const im = base();
    if (!im || !cw || !ch) return null;
    const s = Math.min(cw / im.naturalWidth, ch / im.naturalHeight);
    const w = im.naturalWidth * s, h = im.naturalHeight * s;
    return { x: (cw - w) / 2, y: (ch - h) / 2, w, h };
  }

  function toRel(e, box) {
    const r = canvas.getBoundingClientRect();
    const sx = canvas.clientWidth / r.width, sy = canvas.clientHeight / r.height;
    const x = (e.clientX - r.left) * sx, y = (e.clientY - r.top) * sy;
    return { x, y, rx: (x - box.x) / box.w, ry: (y - box.y) / box.h };
  }

  function rectHandles(box) {
    const [x, y, w, h] = getRect();
    const L = box.x + x * box.w, T = box.y + y * box.h, R = L + w * box.w, B = T + h * box.h;
    const mx = (L + R) / 2, my = (T + B) / 2;
    return { nw: [L, T], n: [mx, T], ne: [R, T], e: [R, my], se: [R, B], s: [mx, B], sw: [L, B], w: [L, my], L, T, R, B };
  }

  // chosen aspect ratio (width / height in pixels), 0 = free
  function ratio() {
    return RECT_RATIOS.find(([k]) => k === ratioSelect.value)?.[2] || 0;
  }

  // rect [x, y, w, h] (relative) changed to the chosen ratio: same area and
  // centre where possible, kept inside the image; no rect = largest centred one
  function fitRatio(rect) {
    const r = ratio();
    const im = base();
    if (!r || !im) return rect;
    const W = im.naturalWidth, H = im.naturalHeight;
    let cx = 0.5, cy = 0.5, wp = Math.min(W, H * r);
    if (rect && rect[2] > 0 && rect[3] > 0) {
      cx = rect[0] + rect[2] / 2;
      cy = rect[1] + rect[3] / 2;
      wp = Math.sqrt(rect[2] * W * rect[3] * H * r);
    }
    wp = Math.min(wp, W, H * r);
    const w = wp / W, h = wp / r / H;
    const x = Math.min(Math.max(cx - w / 2, 0), 1 - w);
    const y = Math.min(Math.max(cy - h / 2, 0), 1 - h);
    return [x, y, w, h];
  }

  // resize with a fixed ratio: corners keep the opposite corner, edges keep the
  // opposite edge and the centre of the other axis; never leaves the image
  function constrainRect(type, rect, p) {
    const r = ratio();
    const { naturalWidth: W, naturalHeight: H } = base();
    const [x0, y0, w0, h0] = rect;
    const hasX = /[ew]/.test(type), hasY = /[ns]/.test(type);
    const px = clamp01(p.rx), py = clamp01(p.ry);
    let ax = 0, dx = 1, availX, wantX = 0;
    if (hasX) {
      ax = type.includes("w") ? x0 + w0 : x0;
      dx = px === ax ? (type.includes("w") ? -1 : 1) : Math.sign(px - ax);
      availX = dx > 0 ? 1 - ax : ax;
      wantX = Math.abs(px - ax) * W;
    } else {
      ax = x0 + w0 / 2;
      availX = 2 * Math.min(ax, 1 - ax);
    }
    let ay = 0, dy = 1, availY, wantY = 0;
    if (hasY) {
      ay = type.includes("n") ? y0 + h0 : y0;
      dy = py === ay ? (type.includes("n") ? -1 : 1) : Math.sign(py - ay);
      availY = dy > 0 ? 1 - ay : ay;
      wantY = Math.abs(py - ay) * H;
    } else {
      ay = y0 + h0 / 2;
      availY = 2 * Math.min(ay, 1 - ay);
    }
    let wp = hasX && hasY ? Math.max(wantX, wantY * r) : hasX ? wantX : wantY * r;
    wp = Math.min(wp, availX * W, availY * H * r);
    const w = wp / W, h = wp / r / H;
    const x = hasX ? (dx > 0 ? ax : ax - w) : ax - w / 2;
    const y = hasY ? (dy > 0 ? ay : ay - h) : ay - h / 2;
    return [x, y, w, h];
  }

  function hitRect(p, box) {
    if (!rectShown() || !getRect()) return null;
    const hs = rectHandles(box);
    for (const k of ["nw", "ne", "se", "sw", "n", "e", "s", "w"]) {
      const [hx, hy] = hs[k];
      if (Math.abs(p.x - hx) <= HANDLE + 3 && Math.abs(p.y - hy) <= HANDLE + 3) return k;
    }
    if (p.x > hs.L && p.x < hs.R && p.y > hs.T && p.y < hs.B) return "move";
    return null;
  }

  const CURSORS = { nw: "nwse-resize", se: "nwse-resize", ne: "nesw-resize", sw: "nesw-resize", n: "ns-resize", s: "ns-resize", e: "ew-resize", w: "ew-resize", move: "move" };

  // ------------------------------------------------------------ drawing
  function paintStrokes(ctx, box, strokes) {
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (const st of strokes) {
      const pts = st.p || [];
      if (!pts.length) continue;
      ctx.globalCompositeOperation = st.t === "erase" ? "destination-out" : "source-over";
      ctx.fillStyle = ctx.strokeStyle = "#fff";
      if (st.t === "lasso") {
        if (pts.length < 3) continue;
        ctx.beginPath();
        ctx.moveTo(box.x + pts[0][0] * box.w, box.y + pts[0][1] * box.h);
        for (const q of pts.slice(1)) ctx.lineTo(box.x + q[0] * box.w, box.y + q[1] * box.h);
        ctx.closePath();
        ctx.fill();
        continue;
      }
      ctx.lineWidth = Math.max(1, (st.s || 0.02) * box.w);
      ctx.beginPath();
      ctx.moveTo(box.x + pts[0][0] * box.w, box.y + pts[0][1] * box.h);
      if (pts.length === 1) ctx.lineTo(box.x + pts[0][0] * box.w + 0.01, box.y + pts[0][1] * box.h);
      for (const q of pts.slice(1)) ctx.lineTo(box.x + q[0] * box.w, box.y + q[1] * box.h);
      ctx.stroke();
    }
    ctx.globalCompositeOperation = "source-over";
  }

  function drawComposition() {
    const dpr = window.devicePixelRatio || 1;
    const cw = canvas.clientWidth, ch = canvas.clientHeight;
    if (!cw || !ch) return;
    canvas.width = Math.round(cw * dpr);
    canvas.height = Math.round(ch * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);
    if (!composeCanvas) {
      ctx.fillStyle = "#888";
      ctx.font = "12px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(composeInfo || "Loading…", cw / 2, ch / 2);
      return;
    }
    const s = Math.min(cw / composeCanvas.width, ch / composeCanvas.height);
    const w = composeCanvas.width * s, h = composeCanvas.height * s;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(composeCanvas, (cw - w) / 2, (ch - h) / 2, w, h);
    const box = imageBox();
    if (box) drawRect(ctx, box);
  }

  function drawRect(ctx, box) {
    const rect = getRect(), im = base();
    if (!rect || !im) return;
    const hs = rectHandles(box);
    ctx.fillStyle = "rgba(0,0,0,0.55)";
    ctx.beginPath();
    ctx.rect(box.x, box.y, box.w, box.h);
    ctx.rect(hs.L, hs.T, hs.R - hs.L, hs.B - hs.T);
    ctx.fill("evenodd");
    ctx.strokeStyle = "#4af";
    ctx.lineWidth = 1.5;
    ctx.strokeRect(hs.L, hs.T, hs.R - hs.L, hs.B - hs.T);
    ctx.fillStyle = "#4af";
    for (const k of ["nw", "n", "ne", "e", "se", "s", "sw", "w"]) {
      const [hx, hy] = hs[k];
      ctx.fillRect(hx - HANDLE / 2 - 1, hy - HANDLE / 2 - 1, HANDLE + 2, HANDLE + 2);
    }
    const pw = Math.round(rect[2] * im.naturalWidth), ph = Math.round(rect[3] * im.naturalHeight);
    label(ctx, ratio() ? `${pw}×${ph} · ${ratioSelect.value}` : `${pw}×${ph}`, hs.L + 4, hs.T + 4);
  }

  const shapeCanvas = document.createElement("canvas");
  const tintCanvas = document.createElement("canvas");

  function draw() {
    const m = mode();
    const comp = composing();
    bar.style.display = comp ? "none" : "flex";
    bCompose.style.display = comp ? "" : "none";
    info.textContent = comp ? composeInfo : singleInfo;
    // ◀ ▶ only for a single image of an active node; otherwise the info line
    const nav = !comp && node.mode === MODE_ACTIVE;
    navRow.style.display = nav ? "flex" : "none";
    info.style.display = nav ? "none" : "";
    bLarge.style.display = img ? "" : "none";
    rotRow.style.display = !comp && srcImg ? "flex" : "none";
    if (!comp) renderNav();
    if (comp) {
      drawComposition();
      return;
    }
    toolButtons.style.display = m === "freehand" ? "inline-flex" : "none";
    clearBtn.style.display = m === "rectangle" || m === "freehand" ? "" : "none";
    if (!slots) ratioSelect.style.display = m === "rectangle" ? "" : "none";
    revealBtn.style.display = img && current?.path ? "" : "none";
    // only when it differs from the stored name (dropped images get a hash, taken names a " (1)")
    const origin = img && current?.origin && current.origin !== baseOf(current.path) ? current.origin : "";
    originBox.style.display = origin ? "inline-flex" : "none";
    if (originField.value !== origin) originField.value = origin;
    maskEditBtn.style.display = img ? "" : "none";
    maskDelBtn.style.display = m === "MaskEditor" && current?.mask ? "" : "none";
    paintDelBtn.style.display = current?.paint ? "" : "none";
    modeHint.textContent = {
      MaskEditor: current?.mask && !slots?.fillOutside() ? "stored mask shown in red" : "",
      rectangle: "Drag to draw, drag edges/corners to adjust",
      freehand: "",
    }[m] ?? "";
    for (const [k, b] of Object.entries(tools)) b.style.background = k === tool ? "#2a6db0" : "#333";

    const dpr = window.devicePixelRatio || 1;
    const cw = canvas.clientWidth, ch = canvas.clientHeight;
    if (!cw || !ch) return;
    if (canvas.width !== Math.round(cw * dpr) || canvas.height !== Math.round(ch * dpr)) {
      canvas.width = Math.round(cw * dpr);
      canvas.height = Math.round(ch * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);

    const box = imageBox();
    if (!box) {
      ctx.fillStyle = "#888";
      ctx.font = "12px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(message || "Loading…", cw / 2, ch / 2);
      return;
    }
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, box.x, box.y, box.w, box.h);
    if (paintLayer) ctx.drawImage(paintLayer, box.x, box.y, box.w, box.h);

    const outside = slots?.fillOutside() ? FILL_CSS[W("fill_color")?.value] || FILL_CSS.yellow : null;
    if (m === "MaskEditor" && outside && maskKeep) {
      // the picture as it comes out: colour outside the mask
      tintCanvas.width = canvas.width; tintCanvas.height = canvas.height;
      const tctx = tintCanvas.getContext("2d");
      tctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      tctx.fillStyle = outside;
      tctx.fillRect(box.x, box.y, box.w, box.h);
      tctx.globalCompositeOperation = "destination-out";
      tctx.drawImage(maskKeep, box.x, box.y, box.w, box.h);
      tctx.globalCompositeOperation = "source-over";
      ctx.drawImage(tintCanvas, 0, 0, cw, ch);
    } else if (m === "MaskEditor" && maskOverlay) ctx.drawImage(maskOverlay, box.x, box.y, box.w, box.h);
    if (m === "MaskEditor" && maskBounds && W("crop_to_mask")?.value) {
      const [x, y, w, h] = maskBounds;
      ctx.strokeStyle = "#4af";
      ctx.setLineDash([5, 4]);
      ctx.lineWidth = 1.5;
      ctx.strokeRect(box.x + x * box.w, box.y + y * box.h, w * box.w, h * box.h);
      ctx.setLineDash([]);
      label(ctx, `crop ${Math.round(w * img.naturalWidth)}×${Math.round(h * img.naturalHeight)}`, box.x + x * box.w + 4, box.y + y * box.h + 4);
    }

    if (rectShown() && m !== "freehand") drawRect(ctx, box);

    if (m === "freehand") {
      for (const c of [shapeCanvas, tintCanvas]) { c.width = canvas.width; c.height = canvas.height; }
      const sctx = shapeCanvas.getContext("2d");
      sctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      paintStrokes(sctx, box, drag?.stroke ? [...data.strokes, drag.stroke] : data.strokes);

      const fill = FILL_CSS[W("fill_color")?.value] || FILL_CSS.yellow;
      const tctx = tintCanvas.getContext("2d");
      tctx.globalAlpha = 0.65;
      tctx.fillStyle = fill;
      tctx.fillRect(box.x * dpr, box.y * dpr, box.w * dpr, box.h * dpr);
      tctx.globalAlpha = 1;
      tctx.globalCompositeOperation = "destination-out";
      tctx.drawImage(shapeCanvas, 0, 0);
      tctx.globalCompositeOperation = "source-over";

      const bb = drag ? null : shapeBounds(sctx, box, dpr);
      if (bb || drag) {
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.drawImage(tintCanvas, 0, 0);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      }
      if (!drag) shapeBox = bb && [(bb.x - box.x) / box.w, (bb.y - box.y) / box.h, bb.w / box.w, bb.h / box.h];
      if (rectShown()) drawRect(ctx, box); // Multi Image: over the painted shape
      if (bb && !slots) {
        ctx.strokeStyle = "#4af";
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 1.5;
        ctx.strokeRect(bb.x, bb.y, bb.w, bb.h);
        ctx.setLineDash([]);
        const pw = Math.round((bb.w / box.w) * img.naturalWidth), ph = Math.round((bb.h / box.h) * img.naturalHeight);
        label(ctx, `${pw}×${ph}`, bb.x + 4, bb.y + 4);
      }
      if (drag?.stroke?.t === "lasso" && drag.stroke.p.length > 1) {
        const pts = drag.stroke.p;
        ctx.strokeStyle = "#fff";
        ctx.setLineDash([4, 3]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(box.x + pts[0][0] * box.w, box.y + pts[0][1] * box.h);
        for (const q of pts.slice(1)) ctx.lineTo(box.x + q[0] * box.w, box.y + q[1] * box.h);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      if (hover && tool !== "lasso") {
        ctx.strokeStyle = tool === "erase" ? "#f66" : "#fff";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(hover.x, hover.y, brushPx / 2, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  }

  function label(ctx, text, x, y) {
    ctx.font = "11px sans-serif";
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    const w = ctx.measureText(text).width;
    ctx.fillStyle = "rgba(0,0,0,0.65)";
    ctx.fillRect(x - 2, y - 1, w + 4, 14);
    ctx.fillStyle = "#fff";
    ctx.fillText(text, x, y);
  }

  function shapeBounds(sctx, box, dpr) {
    const x0 = Math.floor(box.x * dpr), y0 = Math.floor(box.y * dpr);
    const w = Math.ceil(box.w * dpr), h = Math.ceil(box.h * dpr);
    if (w < 1 || h < 1) return null;
    const px = sctx.getImageData(x0, y0, w, h).data;
    let minX = w, minY = h, maxX = -1, maxY = -1;
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        if (px[(y * w + x) * 4 + 3] > 127) {
          if (x < minX) minX = x;
          if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          if (y > maxY) maxY = y;
        }
      }
    }
    if (maxX < 0) return null;
    return { x: (x0 + minX) / dpr, y: (y0 + minY) / dpr, w: (maxX - minX + 1) / dpr, h: (maxY - minY + 1) / dpr };
  }

  // ------------------------------------------------------------ pointer
  canvas.addEventListener("pointerdown", (e) => {
    const m = mode();
    const box = imageBox();
    if (composing()) {
      if (e.button !== 0) return;
      e.stopPropagation();
      const p = box && toRel(e, box);
      const hit = box && hitRect(p, box);
      if (!hit) { openCompose(); return; }
      e.preventDefault();
      canvas.setPointerCapture(e.pointerId);
      drag = { type: hit, start: p, rect: [...getRect()] };
      return;
    }
    if (e.button !== 0) return;
    if (!pathWidget.value) { e.preventDefault(); e.stopPropagation(); showGallery(); return; } // empty: choose an image
    if (!box) return;
    if (e.ctrlKey && srcImg) {
      e.preventDefault();
      e.stopPropagation();
      const p = toRel(e, box);
      const cx = box.x + box.w / 2, cy = box.y + box.h / 2;
      drag = { type: "rotate", cx, cy, start: Math.atan2(p.y - cy, p.x - cx), a0: data.rot.a };
      try { canvas.setPointerCapture(e.pointerId); } catch {}
      return;
    }
    if (!rectShown() && m !== "freehand") {
      if (!img) { e.stopPropagation(); showGallery(); }
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    canvas.setPointerCapture(e.pointerId);
    const p = toRel(e, box);
    const hit = hitRect(p, box);
    // while painting only the handles belong to the rectangle
    if (m !== "freehand" || (hit && hit !== "move")) {
      if (hit) {
        drag = { type: hit, start: p, rect: [...data.rect] };
      } else {
        const rx = clamp01(p.rx), ry = clamp01(p.ry);
        data.rect = [rx, ry, 0, 0];
        drag = { type: "se", start: { ...p, rx, ry }, rect: [rx, ry, 0, 0] };
      }
    } else {
      const pt = [clamp01(p.rx), clamp01(p.ry)];
      drag = { type: "stroke", stroke: { t: tool, s: brushPx / box.w, p: [pt] } };
      if (tool === "lasso") delete drag.stroke.s;
    }
    draw();
  });

  canvas.addEventListener("pointermove", (e) => {
    const box = imageBox();
    if (!box) { canvas.style.cursor = composing() || !pathWidget.value ? "pointer" : "default"; return; }
    const p = toRel(e, box);
    hover = { x: p.x, y: p.y };
    const m = mode();
    if (!drag) {
      const hit = hitRect(p, box);
      if (composing()) { canvas.style.cursor = CURSORS[hit] || "pointer"; return; }
      if (e.ctrlKey && srcImg) { canvas.style.cursor = "grab"; return; }
      if (rectShown() && (m !== "freehand" || (hit && hit !== "move"))) canvas.style.cursor = CURSORS[hit] || "crosshair";
      else canvas.style.cursor = m === "freehand" ? (tool === "lasso" ? "crosshair" : "none") : "default";
      if (m === "freehand") draw();
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    if (drag.type === "rotate") {
      const d = ((Math.atan2(p.y - drag.cy, p.x - drag.cx) - drag.start) * 180) / Math.PI;
      let a = drag.a0 + d;
      a = e.shiftKey ? Math.round(a / 15) * 15 : Math.round(a * 2) / 2;
      if (normRot({ a }).a !== data.rot.a) setRot({ ...data.rot, a }, { fast: true });
      return;
    }
    if (drag.type === "stroke") {
      const pts = drag.stroke.p;
      const pt = [clamp01(p.rx), clamp01(p.ry)];
      const last = pts[pts.length - 1];
      if (Math.hypot((pt[0] - last[0]) * box.w, (pt[1] - last[1]) * box.h) >= 1.5) pts.push(pt);
      draw();
      return;
    }
    let [x, y, w, h] = drag.rect;
    const dx = p.rx - drag.start.rx, dy = p.ry - drag.start.ry;
    if (drag.type === "move") {
      x = Math.min(Math.max(x + dx, 0), 1 - w);
      y = Math.min(Math.max(y + dy, 0), 1 - h);
    } else if (ratio() && base()) {
      [x, y, w, h] = constrainRect(drag.type, drag.rect, p);
    } else {
      let L = x, T = y, R = x + w, B = y + h;
      if (drag.type.includes("w")) L = clamp01(L + dx);
      if (drag.type.includes("e")) R = clamp01(R + dx);
      if (drag.type.includes("n")) T = clamp01(T + dy);
      if (drag.type.includes("s")) B = clamp01(B + dy);
      x = Math.min(L, R); y = Math.min(T, B);
      w = Math.abs(R - L); h = Math.abs(B - T);
    }
    drag.moved = true;
    setRect([x, y, w, h]);
    draw();
  });

  const endDrag = (e) => {
    if (!drag) return;
    e.stopPropagation();
    if (drag.type === "rotate") {
      drag = null;
      setRot(data.rot); // full quality, mask and MaskEditor copy
      return;
    }
    if (drag.type === "stroke") {
      const st = drag.stroke;
      if (st.t !== "lasso" || st.p.length >= 3) {
        st.p = st.p.map(([x, y]) => [Math.round(x * 1e4) / 1e4, Math.round(y * 1e4) / 1e4]);
        if (st.s) st.s = Math.round(st.s * 1e4) / 1e4;
        data.strokes.push(st);
      }
    } else {
      const r = getRect(), im = base();
      if (r && im && (r[2] * im.naturalWidth < 2 || r[3] * im.naturalHeight < 2)) {
        setRect(drag.type === "se" && drag.rect[2] === 0 ? null : drag.rect);
      }
      if (composing()) {
        const click = !drag.moved;
        drag = null;
        if (click) openCompose(); else saveRect();
        return;
      }
    }
    drag = null;
    save();
  };
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", endDrag);
  canvas.addEventListener("pointerleave", () => { hover = null; if (!drag) draw(); });

  canvas.addEventListener("dblclick", (e) => {
    if (composing() || mode() === "rectangle" || mode() === "freehand") return;
    e.preventDefault();
    e.stopPropagation();
    openLargeView();
  });

  // right-click on the preview opens the node menu (with "Open in MaskEditor")
  canvasBox.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    e.stopPropagation();
    app.canvas.adjustMouseEvent?.(e);
    app.canvas.processContextMenu(node, e);
  });

  // ------------------------------------------------------- drag & drop upload
  let dragDepth = 0;
  const showDrop = (on) => {
    dropHint.style.display = on ? "flex" : "none";
    dropHint.textContent = dropTemp() ? "Use without saving in the library"
      : `Add to ${folderLabel(currentDir()).replaceAll("/", " › ")}`;
  };
  wrapper.addEventListener("dragenter", (e) => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth++; showDrop(true); });
  wrapper.addEventListener("dragover", (e) => { if (hasFiles(e)) { e.preventDefault(); e.stopPropagation(); } });
  wrapper.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; showDrop(false); } });
  wrapper.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.stopPropagation();
    dragDepth = 0;
    showDrop(false);
    handleUpload(e.dataTransfer.files, true);
  });
  // files dropped on the node outside the DOM part
  node.onDragOver = (e) => hasFiles(e);
  node.onDragDrop = (e) => {
    if (!hasFiles(e)) return false;
    handleUpload(e.dataTransfer.files, true);
    return true;
  };

  // ------------------------------------------------------------ updates
  new ResizeObserver(() => draw()).observe(canvasBox);

  // keep ComfyUI's own image preview away (we draw the image ourselves)
  const PREVIEW = "$$canvas-image-preview";
  function hideDefaultPreview() {
    const pw = node.widgets?.find((w) => w.name === PREVIEW);
    if (!pw) {
      node.addCustomWidget({
        name: PREVIEW, type: "cast_hidden_preview", value: "", hidden: true,
        serialize: false, options: { serialize: false },
        draw() {}, computeSize: () => [0, -4],
      });
    } else if (!pw.hidden) {
      pw.hidden = true;
      pw.computeSize = () => [0, -4];
      node.setDirtyCanvas?.(true, true);
    }
  }
  hideDefaultPreview();

  let lastLook = "";
  const timer = setInterval(() => {
    if (!node.graph) return;
    if (node.mode !== lastMode) { syncMute(); draw(); } // also follows Ctrl+M and loaded workflows
    syncWidgetVisibility();
    hideDefaultPreview();
    watchNodeImages();
    const changed = syncFromWidget();
    if ((pathWidget.value || "") !== wantedPath) {
      if (pathWidget.value && !pathWidget.value.startsWith("@drop/") && dirOf(pathWidget.value) !== node.properties.castDir) setDir(dirOf(pathWidget.value));
      loadCurrent();
    }
    if (composeDataWidget && composeDataWidget.value !== lastComposeData) renderComposePreview();
    const look = `${mode()}|${W("fill_color")?.value}|${W("crop_to_mask")?.value}|${composing()}|${current?.mask}|${current?.paint}|${slots?.fillOutside()}`;
    if (changed || look !== lastLook) {
      lastLook = look;
      draw();
    }
  }, 300);

  // files may have been changed in Explorer meanwhile
  const onFocus = () => {
    refreshTree(true);
    refreshNav(true);
    if (current?.path) loadCurrent(true);
  };
  window.addEventListener("focus", onFocus);

  // settings without effect are hidden, so the preview gets the room:
  // the resize values while resize is off, fill_color outside freehand,
  // the single-image settings in compose mode (never a widget with a link)
  const RESIZE_WIDGETS = ["width", "height", "keep_proportion", "divisible_by", "upscale_method"];
  function syncWidgetVisibility() {
    const comp = composing();
    const resize = !!W("resize")?.value;
    const show = { mask_source: !comp, crop_to_mask: !comp, fill_color: !comp && mode() === "freehand" };
    for (const name of RESIZE_WIDGETS) show[name] = resize;
    slots?.visibility(show);
    let changed = false;
    for (const [name, visible] of Object.entries(show)) {
      const w = W(name);
      if (!w) continue;
      const linked = node.inputs?.some((i) => i.widget?.name === name && i.link != null);
      const hide = !visible && !linked;
      if (!!w.hidden !== hide) { w.hidden = hide; changed = true; }
    }
    if (changed) node.setDirtyCanvas?.(true, true);
  }
  syncWidgetVisibility();

  const onConfigure = node.onConfigure;
  node.onConfigure = function () {
    const r = onConfigure?.apply(this, arguments);
    // workflows saved with 1.1.x stored the preview widget's "" where crop_to_mask is now
    const crop = W("crop_to_mask");
    if (crop && typeof crop.value !== "boolean") crop.value = true;
    if (composeWidget && typeof composeWidget.value !== "boolean") composeWidget.value = false;
    data = parseData(dataWidget.value);
    lastDataValue = dataWidget.value;
    applyRot();
    renderRotUI();
    if (pathWidget.value && !pathWidget.value.startsWith("@drop/")) node.properties.castDir = dirOf(pathWidget.value);
    renderSelects();
    renderDropButton();
    syncWidgetVisibility();
    ratioSelect.value = storedRatio();
    return r;
  };

  const onRemoved = node.onRemoved;
  node.onRemoved = function () {
    clearInterval(timer);
    window.removeEventListener("focus", onFocus);
    offTree();
    offMoved();
    return onRemoved?.apply(this, arguments);
  };

  slots?.attach({
    pick, showGallery, handleUpload, openCompose, openMaskEditor, draw, toggleCrop, ratioSelect,
    hasCrop: () => !!getRect(),
    refreshPreview: renderComposePreview,
    // fn makes another slot the active one (or replaces its content)
    change(fn) {
      watchNodeImages(); // a MaskEditor result still belongs to the old slot
      clearTimeout(shapeTimer);
      sendShape?.();
      clearTimeout(meTimer);
      meToken++;
      composeToken++;
      drag = null;
      pendingShape = null;
      fn();
      data = parseData(dataWidget.value);
      lastDataValue = dataWidget.value;
      ratioSelect.value = storedRatio();
      current = null; img = srcImg = srcMask = srcPaint = null;
      maskOverlay = maskKeep = maskBounds = paintLayer = null;
      meRef = null;
      setNodeImages(null);
      message = "";
      singleInfo = navLabel = "";
      composeCanvas = null;
      composeInfo = "";
      shapeBox = null;
      const path = pathWidget.value;
      if (path && !path.startsWith("@drop/")) node.properties.castDir = dirOf(path);
      renderSelects();
      renderRotUI();
      syncWidgetVisibility();
      renderComposePreview();
      loadCurrent(true);
      draw();
    },
  });

  setTool(tool);
  renderRotUI();
  refreshTree();
  loadCurrent(true);
}
