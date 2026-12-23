// "Cast Library · Multi Image (5)": five slots, each with its own image or
// composition, masks, rotation and output. The editor is the one of the single
// image node (setupNode in cast_library.js); this file keeps the slots, hands
// the active one to the editor as if its values were widgets, and adds the slot
// bar, the slot settings and the row for saving into the library.

import {
  el, button, notify, getJSON, postJSON, libUrl, baseOf, hasFiles,
  getTree, onTreeChange, flattenTree, onPathsMoved, newFolderDialog,
} from "./cast_library_ui.js";
import { parseComposition, renderComposition, appendLayers } from "./cast_library_compose.js";
import { setupNode, parseData, rotActive, renderRotated, FILL_CSS } from "./cast_library.js";

const { app } = window.comfyAPI.app;

const NODE_NAME = "CastLibrary_MultiImage";
const LETTERS = "ABCDE"; // outputs picture_A ... picture_E
const SLOTS = LETTERS.length;
const SAVE_DIR = "#Temp_Compose"; // same as COMPOSE_SAVE_FOLDER in library.py
const THUMB = 96;
const WIDE = 960;      // size of a new node
const TWO_COLUMNS = 680; // from this width on the controls stand beside the preview
const RESIZE_WIDGETS = ["resize", "width", "height", "keep_proportion", "divisible_by", "upscale_method"];
const MASK_SOURCES = ["MaskEditor", "freehand"];

const emptySlot = () => ({
  on: true, path: "", mask_source: "MaskEditor", fill_color: "yellow", fill_outside: false,
  crop_data: "", compose: false, compose_data: "", compose_crop: null,
});
const defaultSave = () => ({ dir: SAVE_DIR, name: "{name}", format: "jpg", ratio: "free" });

function parseSlots(text) {
  let list = [];
  try { list = JSON.parse(text || "[]"); } catch {}
  if (!Array.isArray(list)) list = [];
  return Array.from({ length: SLOTS }, (_, i) => {
    const s = { ...emptySlot(), ...(list[i] && typeof list[i] === "object" ? list[i] : {}) };
    if (!MASK_SOURCES.includes(s.mask_source)) s.mask_source = "MaskEditor";
    if (!FILL_CSS[s.fill_color]) s.fill_color = "yellow";
    return s;
  });
}

const layerCount = (s) => (s.compose_data ? parseComposition(s.compose_data).layers.length : 0);
const isFilled = (s) => (s.compose ? layerCount(s) > 0 : !!s.path);
const isEmpty = (s) => !s.path && !layerCount(s);

app.registerExtension({
  name: "CastLibrary.MultiImage",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData?.name !== NODE_NAME) return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      setupMulti(this);
      return r;
    };
  },
});

function setupMulti(node) {
  const store = node.widgets?.find((w) => w.name === "slots");
  if (!store) return;
  store.hidden = true;
  node.properties ??= {};

  let slots = parseSlots(store.value);
  let lastStore = store.value;
  let editor = null;     // functions of the editor (see attach in cast_library.js)
  let loadedInfo = null; // /info of the image shown
  let dropAt = null;     // slot under a file drop

  const active = () => Math.min(SLOTS - 1, Math.max(0, Number(node.properties.castSlot) || 0));
  const slot = () => slots[active()];
  // folder, file name, format and rectangle ratio only matter in the editor:
  // kept out of the inputs, so changing them does not run the node again
  function prefs(i = active()) {
    let list = node.properties.castSlots;
    if (!Array.isArray(list)) list = node.properties.castSlots = [];
    list[i] = { ...defaultSave(), ...(list[i] || {}) };
    return list[i];
  }

  function commit() {
    store.value = slots.every((s) => isEmpty(s) && s.on !== false) ? "" : JSON.stringify(slots);
    lastStore = store.value;
    node.setDirtyCanvas?.(true, true);
  }

  // ---------------------------------------------- the active slot as widgets
  const KEYS = {
    library_image: "path", crop_data: "crop_data", compose: "compose", compose_data: "compose_data",
    mask_source: "mask_source", fill_color: "fill_color",
  };
  const virtual = {};
  for (const [name, key] of Object.entries(KEYS)) {
    virtual[name] = {
      name,
      hidden: true,
      get value() { return slot()[key]; },
      set value(v) { if (slot()[key] !== v) { slot()[key] = v; commit(); } },
    };
  }

  // ------------------------------------------------------------------ slot bar
  const stop = (e) => e.stopPropagation();
  const bar = el("div", "display:flex;gap:6px;flex:0 0 auto;font:12px sans-serif;");
  const cards = slots.map((_, i) => {
    // name of the output above the cell; in the cell the picture and below it the file name
    const card = el("div", "flex:1 1 0;min-width:0;cursor:pointer;user-select:none;");
    card.tabIndex = 0;
    const head = el("div", "padding:0 2px 2px;text-align:center;font-weight:bold;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;", `Picture_${LETTERS[i]}`);
    const cell = el("div", "border:2px solid #555;border-radius:6px;background:#222;overflow:hidden;");
    const view = el("div", "position:relative;");
    const canvas = el("canvas", "display:block;width:100%;height:84px;pointer-events:none;");
    canvas.width = canvas.height = 1;
    const label = el("div", "flex:1 1 auto;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#ddd;pointer-events:none;");
    const onOff = button("", "", () => { slots[i].on = slots[i].on === false; commit(); renderBar(); },
      "flex:0 0 auto;width:38px;padding:1px 0;text-align:center;border-radius:9px;font-weight:bold;font-size:11px;");
    onOff.setAttribute("role", "switch");
    const bRemove = button("✕", `Remove the content of Picture_${LETTERS[i]} (nothing is deleted in the library)`, () => clearSlot(i),
      "position:absolute;top:3px;right:3px;width:20px;height:20px;padding:0;text-align:center;font-weight:bold;background:rgba(150,30,30,0.9);color:#fff;");
    const foot = el("div", "display:flex;align-items:center;gap:4px;padding:2px 3px 3px 5px;");
    foot.append(label, onOff);
    view.append(canvas, bRemove);
    cell.append(view, foot);
    card.append(head, cell);
    // click on the picture = choose another one, click on the name = only select,
    // drag onto another slot = swap
    let press = null;
    const mark = (k) => cards.forEach((c, n) => { c.cell.style.outline = n === k ? "2px dashed #4af" : ""; });
    const under = (e) => {
      const hit = document.elementFromPoint(e.clientX, e.clientY);
      return cards.findIndex((c) => c.card.contains(hit));
    };
    card.addEventListener("pointerdown", (e) => {
      stop(e);
      if (e.button !== 0 || onOff.contains(e.target) || bRemove.contains(e.target)) return;
      press = { x: e.clientX, y: e.clientY, moved: false, picture: view.contains(e.target) };
      try { card.setPointerCapture(e.pointerId); } catch {}
    });
    card.addEventListener("pointermove", (e) => {
      if (!press) return;
      stop(e);
      if (Math.hypot(e.clientX - press.x, e.clientY - press.y) > 6) press.moved = true;
      if (!press.moved) return;
      card.style.cursor = "grabbing";
      const k = under(e);
      mark(k === i ? -1 : k);
    });
    const release = (e, cancelled) => {
      if (!press) return;
      stop(e);
      const { moved, picture } = press;
      press = null;
      card.style.cursor = "pointer";
      mark(-1);
      if (cancelled) return;
      if (moved) swap(i, under(e));
      else if (picture) choose(i);
      else select(i);
    };
    card.addEventListener("pointerup", (e) => release(e, false));
    card.addEventListener("pointercancel", (e) => release(e, true));
    card.addEventListener("click", stop);
    card.addEventListener("keydown", (e) => {
      if (e.target === card && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); stop(e); select(i); }
    });
    // image files from the Explorer: the node's own drop handler uploads them
    card.addEventListener("dragover", (e) => { if (hasFiles(e)) { e.preventDefault(); mark(i); } });
    card.addEventListener("dragleave", () => mark(-1));
    card.addEventListener("drop", (e) => { mark(-1); if (hasFiles(e)) dropAt = i; });
    bar.append(card);
    return { card, head, cell, canvas, label, onOff, bRemove, key: null, token: 0 };
  });

  function select(i) {
    if (i === active()) return;
    editor.change(() => { node.properties.castSlot = i; loadedInfo = null; });
    render();
  }

  // another picture for this slot; a composition is changed in the composer
  function choose(i) {
    select(i);
    if (slot().compose) editor.openCompose();
    else editor.showGallery();
  }

  function swap(a, b) {
    if (b < 0 || a === b) return;
    editor.change(() => {
      [slots[a], slots[b]] = [slots[b], slots[a]];
      const pa = prefs(a), pb = prefs(b);
      node.properties.castSlots[a] = pb;
      node.properties.castSlots[b] = pa;
      node.properties.castSlot = b; // the dragged picture stays in view
      loadedInfo = null;
      commit();
    });
    render();
  }

  // one undo step of its own (Ctrl+Z), so a slot emptied by mistake comes back
  // without taking the change before it along
  const undoPoint = () => {
    const t = app.extensionManager?.workflow?.activeWorkflow?.changeTracker;
    try { t?.captureCanvasState ? t.captureCanvasState() : t?.checkState?.(); } catch {}
  };

  function clearSlot(i = active()) {
    undoPoint();
    const clear = () => { slots[i] = { ...emptySlot(), on: slots[i].on }; commit(); };
    if (i === active()) editor.change(() => { clear(); loadedInfo = null; });
    else clear(); // the editor shows another slot and stays there
    undoPoint();
    render();
  }

  function renderBar() {
    cards.forEach((c, i) => {
      const s = slots[i], off = s.on === false, filled = isFilled(s);
      c.cell.style.borderColor = i === active() ? "#4a9eff" : "#555";
      c.head.style.color = i === active() ? "#4a9eff" : off ? "#888" : "var(--input-text,#ddd)";
      c.bRemove.style.display = filled ? "" : "none";
      c.card.setAttribute("aria-pressed", String(i === active()));
      const kind = s.compose ? "Composition" : s.path ? baseOf(s.path) : "empty";
      c.label.textContent = filled ? kind : "empty";
      c.card.title = `Picture_${LETTERS[i]}: ${filled ? (s.compose ? "composition" : s.path) : "empty"}${off ? " (off)" : ""}` +
        `\nClick the picture to ${s.compose ? "open the composer" : "choose an image in the library"}, click the name to only select this slot,` +
        "\ndrag onto another slot to swap, drop image files here";
      c.canvas.style.opacity = off ? "0.25" : "";
      c.label.style.color = off ? "#888" : "#ddd";
      c.onOff.textContent = off ? "OFF" : "ON";
      c.onOff.style.background = off ? "#444" : "#2e7d4f";
      c.onOff.style.color = off ? "#aaa" : "#fff";
      c.onOff.setAttribute("aria-checked", String(!off));
      c.onOff.title = off ? `Picture ${LETTERS[i]} is off: its output gives nothing, the image is kept. Click to switch it on`
        : `Picture ${LETTERS[i]} is on. Click to switch it off without losing it`;
      const { rot, rect } = parseData(s.crop_data);
      const key = s.compose ? `c|${s.compose_data}|${s.compose_crop}` : `i|${s.path}|${JSON.stringify(rot)}|${rect}`;
      if (key !== c.key) { c.key = key; renderThumb(c, s); }
    });
  }

  async function renderThumb(c, s) {
    const token = ++c.token;
    let out = null, crop = null;
    try {
      if (s.compose) {
        const comp = parseComposition(s.compose_data);
        if (comp.layers.length) {
          const k = THUMB / Math.max(comp.canvas.w, comp.canvas.h);
          out = document.createElement("canvas");
          out.width = Math.max(1, Math.round(comp.canvas.w * k));
          out.height = Math.max(1, Math.round(comp.canvas.h * k));
          await renderComposition(out.getContext("2d"), comp, k);
          crop = s.compose_crop;
        }
      } else if (s.path) {
        const inf = await getJSON("/info", { path: s.path });
        const im = new Image();
        im.src = libUrl("/thumb", { path: s.path, v: inf.v });
        await im.decode();
        const { rot, rect } = parseData(s.crop_data);
        crop = rect;
        out = rotActive(rot) ? renderRotated(im, im.naturalWidth, im.naturalHeight, rot, rot.fill) : im;
      }
    } catch { out = null; }
    if (token !== c.token) return;
    const W = 160, H = 108, ctx = c.canvas.getContext("2d");
    c.canvas.width = W;
    c.canvas.height = H;
    c.canvas.style.objectFit = "contain";
    if (!out) {
      ctx.fillStyle = "#777";
      ctx.font = "40px sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(isFilled(s) ? "?" : "+", W / 2, H / 2);
      return;
    }
    const fw = out.width || out.naturalWidth, fh = out.height || out.naturalHeight;
    const [cx, cy, cw, ch] = crop?.[2] > 0 && crop[3] > 0 ? crop : [0, 0, 1, 1];
    const w = Math.max(1, cw * fw), h = Math.max(1, ch * fh);
    const k = Math.min(W / w, H / h);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(out, cx * fw, cy * fh, w, h, (W - w * k) / 2, (H - h * k) / 2, w * k, h * k);
  }

  // ------------------------------------------------------------ slot settings
  const rowCss = "display:flex;flex-wrap:wrap;align-items:center;gap:4px;font:12px sans-serif;color:var(--input-text,#ddd);min-height:22px;flex:0 0 auto;";
  const fieldCss = "padding:1px 3px;background:#222;color:#ddd;border:1px solid #555;border-radius:4px;font:12px sans-serif;";
  const guard = (input) => { for (const ev of ["pointerdown", "keydown", "wheel"]) input.addEventListener(ev, stop); return input; };
  const select_ = (options, title, onChange, css = "") => {
    const s = guard(el("select", fieldCss + css));
    s.title = title;
    for (const [value, text] of options) s.append(Object.assign(el("option", null, text), { value }));
    s.addEventListener("change", () => onChange(s.value));
    return s;
  };
  const set = (key, value) => { slot()[key] = value; commit(); renderSettings(); renderBar(); editor.draw(); };

  const settings = el("div", rowCss);
  const bSingle = button("🖼 Image", "This slot gives a single image", () => setCompose(false));
  const bComp = button("🧩 Composition", "This slot gives a composition of several images", () => setCompose(true));
  const maskSel = select_([["MaskEditor", "Mask: MaskEditor"], ["freehand", "Mask: freehand"]],
    "Where the mask of this image comes from", (v) => set("mask_source", v));
  const bCrop = button("", "", () => editor.toggleCrop());
  const ratioBox = el("span", "display:inline-flex;"); // aspect ratio of the rectangle, from the editor
  const bFill = button("🎨 Fill outside", "", () => set("fill_outside", !slot().fill_outside));
  const colorSel = select_(Object.keys(FILL_CSS).map((k) => [k, k]), "Colour outside the mask", (v) => set("fill_color", v));
  const bLayout = button("🧩 Edit layout", "This image was saved from a composition: open its layout in this slot and go on editing",
    () => openLayout(), "background:#7a4ab0;");
  const bClear = button("✕ Clear slot", "Empty this slot (nothing is deleted in the library)", () => clearSlot());
  settings.append(bSingle, bComp, bCrop, ratioBox, maskSel, bFill, colorSel, bLayout, bClear);

  function setCompose(on) {
    if (slot().compose === on) return;
    set("compose", on);
    editor.refreshPreview();
    if (on && !layerCount(slot())) editor.openCompose();
  }

  async function openLayout() {
    const at = active(), path = slot().path;
    try {
      const layout = await getJSON("/layout", { path });
      if (active() !== at || slot().path !== path) return;
      if (layerCount(slot()) && !window.confirm("This slot already holds a composition. Replace it with the stored layout?")) return;
      const { crop, ...comp } = layout;
      slot().compose_crop = Array.isArray(crop) ? crop : null;
      slot().compose_data = JSON.stringify(comp);
      slot().compose = true;
      commit();
      render();
      editor.refreshPreview();
      editor.openCompose();
    } catch (e) {
      notify(e.message);
    }
  }

  function renderSettings() {
    const s = slot(), single = !s.compose;
    bSingle.style.background = single ? "#2a6db0" : "#333";
    bComp.style.background = single ? "#333" : "#7a4ab0";
    const show = (e, on) => { e.style.display = on ? "" : "none"; };
    show(maskSel, single);
    show(bCrop, isFilled(s));
    show(bFill, single && s.mask_source !== "freehand"); // freehand is always filled
    show(colorSel, single && (s.mask_source === "freehand" || s.fill_outside));
    show(bLayout, single && !!loadedInfo?.layout);
    show(bClear, !isEmpty(s));
    maskSel.value = s.mask_source;
    colorSel.value = s.fill_color;
    const cropped = isFilled(s) && !!editor?.hasCrop();
    show(ratioBox, isFilled(s)); // choosing a ratio also sets the rectangle
    bCrop.textContent = cropped ? "✂ Crop: on" : "✂ Crop: off";
    bCrop.style.background = cropped ? "#2a6db0" : "#333";
    bCrop.title = cropped ? "On: this image is cut to the rectangle. Click to remove the rectangle, then nothing is cropped"
      : "Off: the whole image. Click to set a rectangle (around the mask, if there is one)" + (single ? ", or draw one in the preview" : "");
    bFill.style.background = s.fill_outside ? "#2a6db0" : "#333";
    bFill.title = s.fill_outside ? "On: everything outside the mask gets the colour" : "Off: the image outside the mask stays";
  }

  // ------------------------------------------------------------------- saving
  const saveRow = el("div", rowCss);
  const dirSel = guard(el("select", fieldCss + "flex:1 1 130px;min-width:130px;max-width:100%;"));
  dirSel.title = "Library folder this image is saved in (ComfyUI/user/cast_library)";
  dirSel.addEventListener("change", () => { prefs().dir = dirSel.value; });
  const bNewDir = button("＋", "New folder inside the selected folder", async () => {
    const at = active();
    const parent = flattenTree(tree).some((f) => f.path === dirSel.value) ? dirSel.value : "";
    const path = await newFolderDialog(parent);
    if (path) { prefs(at).dir = path; renderSave(); }
  });
  const nameIn = guard(el("input", fieldCss + "flex:1 1 90px;min-width:90px;"));
  nameIn.placeholder = "{name}";
  nameIn.title = "File name. {name} = name of the image, {slot} = letter of the slot, {date}, {time}. " +
    "An existing file is never overwritten, the new one gets a number";
  nameIn.addEventListener("input", () => { prefs().name = nameIn.value; });
  const formatSel = select_([["jpg", "JPG"], ["png", "PNG"]], "File format: JPG (quality 95) or PNG (lossless)", (v) => { prefs().format = v; });
  const bSave = button("💾 Save in", "Save this image as it comes out of the node (rotated, cropped, filled) in the library. " +
    "A composition is saved with 2048 px on its longest side, together with its editable layout", () => saveSlot(), "background:#2e7d4f;");
  saveRow.append(bSave, dirSel, bNewDir, nameIn, formatSel);

  let tree = null;
  function renderSave() {
    const p = prefs();
    const folders = flattenTree(tree);
    dirSel.textContent = "";
    for (const f of folders) {
      dirSel.append(Object.assign(el("option", null, `${"   ".repeat(f.depth)}${f.depth ? f.name : "🏠 Cast Library"}`), { value: f.path }));
    }
    if (!folders.some((f) => f.path === p.dir)) {
      dirSel.append(Object.assign(el("option", null, `${p.dir} (${p.dir === SAVE_DIR ? "new" : "missing"})`), { value: p.dir }));
    }
    dirSel.value = p.dir;
    if (document.activeElement !== nameIn) nameIn.value = p.name;
    formatSel.value = p.format;
  }

  async function saveSlot() {
    const at = active(), p = prefs();
    if (!isFilled(slot())) { notify("This slot is empty."); return; }
    const W = (name) => node.widgets.find((w) => w.name === name)?.value;
    bSave.disabled = true;
    bSave.textContent = "Saving…";
    try {
      const { path } = await postJSON("/slot/save", {
        slot: slot(), index: at, dir: p.dir, name: p.name, format: p.format,
        resize: at === 0 ? Object.fromEntries(RESIZE_WIDGETS.map((n) => [n, W(n)])) : null,
      });
      notify(`Saved: ${path}`, "success");
      getTree(true);
    } catch (e) {
      notify(e.message);
    } finally {
      bSave.disabled = false;
      bSave.textContent = "💾 Save in";
    }
  }

  function render() {
    renderBar();
    renderSettings();
    renderSave();
  }

  // ----------------------------------------------------------- dropped images
  // one image goes into the slot, several also fill the empty slots after it
  async function place(at, paths) {
    if (!paths.length) return;
    select(at);
    if (slots[at].compose) {
      const target = slots[at];
      const comp = await appendLayers(parseComposition(target.compose_data), paths);
      target.compose_data = JSON.stringify(comp);
      commit();
      if (slot() === target) editor.refreshPreview();
      render();
      return;
    }
    const targets = [at];
    for (let k = 1; k < SLOTS; k++) {
      const i = (at + k) % SLOTS;
      if (isEmpty(slots[i]) && slots[i].on !== false) targets.push(i);
    }
    const used = targets.slice(0, paths.length);
    for (const [k, i] of used.entries()) {
      select(i);
      await editor.pick(paths[k]);
    }
    if (paths.length > used.length) {
      notify(`${paths.length - used.length} image(s) found no empty slot; they are in the folder and can be picked in the gallery.`, "warn");
    }
    select(at);
    render();
  }

  // values of a loaded or copied workflow, before the editor reads them
  const onConfigure = node.onConfigure;
  node.onConfigure = function () {
    const r = onConfigure?.apply(this, arguments);
    slots = parseSlots(store.value);
    lastStore = store.value;
    loadedInfo = null;
    render();
    return r;
  };

  setupNode(node, {
    widget: (name) => virtual[name],
    get ratio() { return prefs().ratio; },
    set ratio(v) { prefs().ratio = v; },
    // slots on top; below them the controls beside the preview, stacked in a narrow node
    mount({ wrapper, pickRow, bar: tools, info, navRow, rotRow, canvasBox }) {
      const body = el("div", "display:flex;gap:8px;flex:1 1 auto;min-height:0;");
      const left = el("div", "display:flex;flex-direction:column;gap:8px;min-width:0;");
      const right = el("div", "display:flex;flex-direction:column;gap:4px;flex:1 1 0;min-width:0;min-height:0;");
      left.append(pickRow, settings, tools, rotRow, saveRow);
      right.append(info, navRow, canvasBox);
      body.append(left, right);
      wrapper.prepend(bar, body);
      const arrange = () => {
        const wide = wrapper.clientWidth >= TWO_COLUMNS;
        body.style.flexDirection = wide ? "row" : "column";
        left.style.flex = wide ? "0 0 320px" : "0 0 auto";
        left.style.overflowY = wide ? "auto" : "";
      };
      new ResizeObserver(arrange).observe(wrapper);
      arrange();
    },
    initialSize() {
      if (!node.properties.castWide) {
        node.properties.castWide = true;
        node.setSize([Math.max(node.size[0], WIDE), 860]);
      } else if (node.size[0] < 420 || node.size[1] < 700) {
        node.setSize([Math.max(node.size[0], 420), Math.max(node.size[1], 700)]);
      }
    },
    get composeCrop() { return Array.isArray(slot().compose_crop) ? slot().compose_crop : null; },
    set composeCrop(v) { slot().compose_crop = v && v.map((x) => Math.round(x * 1e5) / 1e5); },
    shapeChanged(store = false) { if (store) commit(); renderSettings(); renderBar(); },
    fillOutside: () => !!slot().fill_outside && slot().mask_source !== "freehand",
    // resize belongs to picture A only
    visibility(show) {
      const first = active() === 0;
      show.resize = first;
      for (const n of RESIZE_WIDGETS.slice(1)) show[n] = first && show[n];
    },
    loaded(info) { loadedInfo = info; renderSettings(); renderBar(); },
    dropTarget() { const i = dropAt ?? active(); dropAt = null; return i; },
    place,
    attach(functions) { editor = functions; ratioBox.append(functions.ratioSelect); },
  });

  // resize only shows for picture A: below the preview, so the slots stay in place
  const resizeWidgets = node.widgets.filter((w) => RESIZE_WIDGETS.includes(w.name));
  node.widgets = node.widgets.filter((w) => !resizeWidgets.includes(w));
  node.widgets.splice(node.widgets.findIndex((w) => w.name === "cast_library_ui") + 1, 0, ...resizeWidgets);

  // ------------------------------------------------------------------ updates
  const offTree = onTreeChange((t) => { tree = t; renderSave(); });
  // the editor follows moved files for the active slot, the others are done here
  const offMoved = onPathsMoved((remap) => {
    slots.forEach((s, i) => {
      const p = prefs(i), dir = remap(p.dir);
      if (dir) p.dir = dir;
      if (i === active()) return;
      const path = s.path && remap(s.path);
      if (path) s.path = path;
      if (s.compose_data) {
        const comp = parseComposition(s.compose_data);
        let hit = false;
        for (const l of comp.layers) { const np = remap(l.path); if (np) { l.path = np; hit = true; } }
        const bg = comp.background.image && remap(comp.background.image);
        if (bg) { comp.background.image = bg; hit = true; }
        if (hit) s.compose_data = JSON.stringify(comp);
      }
    });
    commit();
    render();
  });
  const timer = setInterval(() => {
    if (!node.graph) return;
    if (store.value !== lastStore) { // set from outside
      editor.change(() => { slots = parseSlots(store.value); lastStore = store.value; loadedInfo = null; });
      renderSettings();
    }
    renderBar();
  }, 400);
  const onRemoved = node.onRemoved;
  node.onRemoved = function () {
    clearInterval(timer);
    offTree();
    offMoved();
    return onRemoved?.apply(this, arguments);
  };

  render();
  getTree().then((t) => { tree = t; renderSave(); }).catch(() => {});
}
