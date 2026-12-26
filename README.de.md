# ComfyUI Cast Library

Eine Bildbibliothek direkt in ComfyUI. Personen, Hintergründe, Accessoires, Kleidung und
alles andere liegen in deinem eigenen Ordnerbaum, den du in der Node verwaltest. Bild in
der Galerie aussuchen, und es kommt als **Bild + Maske** (optional zugeschnitten und
skaliert) in den Workflow.

[English](README.md)

<table>
<tr>
<td width="50%" align="center" valign="top"><a href="#die-node-cast-library--load--resize-image"><img src="docs/images/single-image.png" alt="Die Node mit einem Zuschnitt-Rechteck auf einem Wohnzimmerbild, daneben das zugeschnittene Ergebnis"></a><br>Ein Bild mit Zuschnitt und Maske</td>
<td width="50%" align="center" valign="top"><a href="#die-zweite-node-cast-library--multi-image-5"><img src="docs/images/multi-image.png" alt="Die Multi-Image-Node mit fünf Zellen, daneben die Ausgänge picture_A bis picture_D"></a><br>Fünf Bilder oder Kompositionen in einer Node</td>
</tr>
<tr>
<td width="50%" align="center" valign="top"><a href="#die-galerie"><img src="docs/images/gallery.png" alt="Die Galerie mit dem Ordnerbaum links und den Bildern des Ordners BACKGROUNDS"></a><br>Die Galerie mit eigenen Ordnern</td>
<td width="50%" align="center" valign="top"><a href="#compose-mehrere-bilder-in-einem-bild"><img src="docs/images/composer.png" alt="Der Composer mit zwei Figuren und einer Pflanze vor einem Strand"></a><br>Der Composer</td>
</tr>
</table>

<sub>Die Bilder in den Screenshots sind gezeichnete Beispiele; die Bibliothek ist am Anfang leer.</sub>

## Die Node: Cast Library · Load & Resize Image

![Die Node mit einem Zuschnitt-Rechteck auf einem Wohnzimmerbild, daneben das zugeschnittene Ergebnis](docs/images/single-image.png)

| Element | Funktion |
| --- | --- |
| Schalter Active / Muted | Ganz oben in der Node. Schaltet die Node stumm (wie Strg+M): Eine stummgeschaltete Node wird nicht ausgeführt und gibt nichts aus. Die Node ist grün, wenn sie aktiv ist, und rot, wenn sie stumm ist |
| Ordner-Auswahl | Der Ordner für Galerie und Upload |
| 🖼 Gallery | Öffnet das Bibliotheksfenster (siehe unten). Ein Klick übernimmt ein Bild. Ist kein Bild geladen, öffnet es auch ein Klick auf die leere Vorschau |
| ⬆ | Bilder in den gewählten Ordner hochladen. Dateien können auch auf die Node gezogen werden |
| 📂 | Öffnet den gewählten Ordner im Explorer |
| 📍 Show file | Öffnet den Explorer mit der geladenen Bilddatei markiert, dort wo sie auf der Festplatte liegt |
| Original: … 📋 | Ursprünglicher Dateiname eines hochgeladenen oder per Drag & Drop eingefügten Bildes, zum Markieren oder Kopieren (Browser geben den Ordner einer Datei nicht weiter) |
| ＋ | Neuer Unterordner im gewählten Ordner |
| 💾 Drop: save / ⏳ Drop: temp | Was mit Bildern passiert, die auf die Node gezogen werden. **save** (aus): Sie werden im gewählten Ordner gespeichert. **temp** (an): Sie werden verwendet, ohne sie in der Bibliothek zu speichern (abgelegt in `input/cast_library_drops`, dasselbe Bild wird beim erneuten Reinziehen wiederverwendet). Im Compose-Modus kommen reingezogene Bilder in die Komposition |
| 📂 Temp | Erscheint bei *Drop: temp*: öffnet `input/cast_library_drops` im Explorer |
| ◀ Dateiname 3 / 12 ▶ | Über der Vorschau: blättert zum vorigen / nächsten Bild des Ordners aus der Ordner-Auswahl (Reihenfolge wie in der Galerie, nach dem letzten kommt das erste). Ist ein Temp-Bild geladen, wird im Temp-Ordner geblättert. Nur bei einem Einzelbild und aktiver Node |
| ⛶ | Zeigt das Bild groß (oder Doppelklick auf die Vorschau im MaskEditor-Modus). Dort blättern ◀ ▶ oder die Pfeiltasten ebenfalls durch den Ordner, Esc schließt |
| Rotate ⟲ ⟳ … ° ↺ | Dreht das Bild: ⟲ ⟳ in 90°-Schritten, das Feld nimmt jeden Winkel (0,5°-Schritte, im Uhrzeigersinn), ↺ setzt zurück. **Strg + Ziehen** in der Vorschau dreht frei, mit Shift in 15°-Schritten. Bei freiem Winkel legt **Corners** die Farbe der neuen Ecken fest (das Bild wird größer, nichts wird abgeschnitten), oder **✂ Crop corners** schneidet auf das größte Rechteck ohne leere Ecken zu. Die Drehung gehört zu dieser Node (im Workflow gespeichert); dasselbe Bild bleibt in anderen Nodes ungedreht. Rechteck und Freihand werden auf dem gedrehten Bild gezeichnet und bleiben beim Ändern der Drehung an ihrer Stelle; der MaskEditor bekommt das gedrehte Bild, seine Maske wird zurückgedreht und beim Bild gespeichert. `width` / `height` geben die gedrehte Größe aus, in den neuen Ecken ist die Maske leer |
| resize, width, height, keep_proportion, divisible_by, upscale_method | Optionales Skalieren wie bei *Load & Resize Image + Filename* |
| mask_source | **MaskEditor**: die mit dem Button *Mask Editor* (oder Rechtsklick → Open in MaskEditor) gemalte Maske, gespeichert beim Bild in der Bibliothek; ohne Maske der Alphakanal des Bildes. **rectangle**: Rechteck in der Vorschau aufziehen; das Menü daneben hält das Seitenverhältnis fest: Free, 1:1, 2:3, 3:4, 9:16, 3:2, 4:3 oder 16:9 (bei der Auswahl wird ein vorhandenes Rechteck angepasst). **freehand**: den zu behaltenden Bereich malen (Pinsel, Lasso, Radierer), außerhalb wird mit `fill_color` gefüllt |
| crop_to_mask | **on** (Standard): Bild und Maske werden auf das umschließende Rechteck der Maske zugeschnitten, wie mit KJNodes *Image Crop By Mask*, vor Größenbegrenzung und Resize. Ohne Maske wird nichts zugeschnitten. Im MaskEditor-Modus zeigt die Vorschau den Zuschnitt als gestrichelten Rahmen. **off**: ganzes Bild |
| compose | **on**: Die Node gibt stattdessen eine Komposition aus mehreren Bildern aus (siehe unten), **🧩 Compose** öffnet den Composer. **off** (Standard): ein Bild |
| text | Textfeld unten in der Node für beliebigen Text, z. B. einen Prompt oder eine Notiz zum Bild. Er kommt unverändert am Ausgang `text` heraus, ein leeres Feld ergibt einen leeren Text. Ist die Node stummgeschaltet, ist das Feld ausgegraut und wird ignoriert |

**Ausgänge:** `image`, `mask`, `width`, `height`, `filename` (ohne Endung),
`folder` (Ordner des Bildes, z. B. `PERSONS/Anna/Face`), `folder_name` (`Face`) und
`text` (das Textfeld). Der Ausgang `text` ist optional und kann unverbunden bleiben.

Einstellungen ohne Wirkung werden ausgeblendet, damit die Vorschau mehr Platz hat: die
Resize-Werte, solange `resize` aus ist, `fill_color` außerhalb von freehand, und
`mask_source`, `fill_color` und `crop_to_mask` im Compose-Modus. Eine Einstellung mit
angeschlossener Verbindung bleibt sichtbar.

**Maximale Größe:** Ist die längste Seite eines Bildes größer als 2048 px, skaliert die
Node Bild und Maske proportional herunter, sodass die längste Seite 2048 px hat (nach dem
Zuschnitt, vor dem optionalen Resize). Die Datei in der Bibliothek bleibt unverändert.

**Mit Farbe malen:** Im MaskEditor malt der Farbpinsel (zweites Werkzeug) mit einer
Volltonfarbe. Diese Farbe wird Teil des Ausgabebildes, in jedem `mask_source`-Modus,
und ist in der Vorschau der Node zu sehen. *Remove paint* entfernt sie wieder.

## Compose: mehrere Bilder in einem Bild

![Der Composer mit zwei Figuren und einer Pflanze vor einem Strand](docs/images/composer.png)

Ist `compose` an, öffnet **🧩 Compose** (oder ein Klick auf die Vorschau) den Composer:

* **＋ Add images** öffnet die Galerie; jeder Klick fügt ein Bild hinzu, aus beliebigen
  Ordnern.
* **Drag & Drop:** Bilddateien, die aus dem Explorer in den Composer gezogen werden, landen
  dort, wo man sie loslässt. Sie liegen außerhalb der Bibliothek in
  `input/cast_library_drops/Temp_Compose` (dasselbe Bild wird wiederverwendet) und bleiben
  auch nach einem Neustart von ComfyUI erhalten.
* **Arrange** wie bei *Stitch Images*: **Row** (gleiche Höhe nebeneinander), **Column**
  (gleiche Breite untereinander) oder **Grid**, mit **Spacing** zwischen den Bildern. Die
  Abstände zeigen den Hintergrund.
* Danach frei anordnen: ziehen zum Verschieben, an einer Ecke ziehen zum Skalieren
  (Seitenverhältnis bleibt), **✂** (oder Doppelklick) beschneidet mit den Kantengriffen,
  **↑/↓** ändern die Reihenfolge, **×** oder Entf entfernt.
* **Drehen:** am runden Griff über dem markierten Bild ziehen (Shift: 15°-Schritte) oder
  **⟲ ⟳** (90°) und das Winkelfeld unter der Bilderliste verwenden. Ein gedrehtes Bild
  dreht sich um seine Mitte; seine Ecken bleiben durchsichtig, dort ist der Hintergrund zu sehen.
* **Canvas:** 1:1, 3:4, 4:3, 16:9, 9:16, *fit content* (die Fläche richtet sich nach den
  Bildern) oder *custom* Breite × Höhe. **Background:** eine Farbe und/oder ein
  Bibliotheksbild, das die Fläche füllt.
* **🖌 Paint** malt mit Volltonfarben über die Komposition: **Brush**, **Lasso** (füllt
  eine Umrandung), **Eraser** (entfernt nur Farbe), **Pipette** (nimmt eine Farbe aus der
  Komposition), mit Größe, Deckkraft und Härte (weiche Kanten), **Undo** und **Clear**.
  Die Farbe gehört zur Fläche, nicht zu einem Bild: erst anordnen, dann malen.
* **💾 Save JPG** speichert die Komposition so, wie sie gerade im Fenster steht, als JPG
  (Qualität 95) mit genau 2048 px an der längsten Seite (kleinere Flächen werden
  hochskaliert) im Bibliotheksordner `#Temp_Compose`, Name `compose_<Datum>_<Uhrzeit>.jpg`.
  Nichts wird überschrieben.

Die Komposition wird aus den Originaldateien berechnet (mit der im MaskEditor gemalten
Farbe und der Transparenz freigestellter PNGs) samt Malerei, ihre längste Seite ist höchstens
2048 px, und der mask-Ausgang ist leer. `filename`, `folder` und `folder_name` nennen alle
Bilder, durch Komma getrennt. Das Layout wird im Workflow gespeichert, lässt sich
jederzeit wieder bearbeiten und folgt Bildern, die in der Galerie verschoben werden.

## Die zweite Node: Cast Library · Multi Image (5)

![Die Multi-Image-Node mit fünf Zellen, daneben die Ausgänge picture_A bis picture_D](docs/images/multi-image.png)

Bis zu fünf Bilder oder Kompositionen in einer Node, frei gemischt. Ausgänge: `picture_A` … `picture_E`
(je höchstens 2048 px) und ein Ausgang `text` mit dem Text aus dem Textfeld der Node.

| Bedienelement | Funktion |
| --- | --- |
| Picture_A bis Picture_E | Der Name über jeder Zelle ist ihr Ausgang. Ein Klick wählt den Platz aus, bearbeitet wird er weiter unten. Bei einem leeren Platz öffnet der Klick zusätzlich die Galerie, um ein Bild zu wählen. ✕ oben rechts entfernt das Bild oder die Komposition aus dem Platz; in der Bibliothek wird nichts gelöscht, und der nächste Klick öffnet die Galerie. Ein anderes Bild für einen gefüllten Platz wählst du über *🖼 Gallery*. Einen Platz auf einen anderen ziehen tauscht beide. Abgelegte Dateien landen im Platz unter der Maus, mehrere Dateien füllen auch die leeren Plätze |
| ON / OFF am Platz | Schaltet jeden Platz einzeln ein und aus. Der Inhalt eines ausgeschalteten Platzes bleibt erhalten |
| 🖼 Image / 🧩 Composition | Was der Platz ausgibt. Beim Umschalten bleibt beides erhalten |
| ✂ Crop | Jeder Platz hat sein eigenes Viereck, für ein Bild wie für eine Komposition. Solange das Viereck da ist, wird der Platz darauf zugeschnitten; ohne Viereck kommt das ganze Bild. Der Knopf setzt das Viereck (um die Maske, falls es eine gibt) oder entfernt es; bei einem Bild lässt es sich auch in der Vorschau aufziehen, ein Klick daneben entfernt es. Daneben steht das Seitenverhältnis: Free oder ein Preset; die Wahl eines Presets setzt auch gleich das Viereck |
| Mask | MaskEditor oder Freihand, für jeden Platz. Eine Maske allein schneidet nicht zu |
| 🎨 Fill outside | Alles außerhalb der Maske bekommt die gewählte Farbe (MaskEditor; Freihand macht das immer) |
| ✕ Clear slot | Leert den gewählten Platz, wie das ✕ in seiner Zelle; in der Bibliothek wird nichts gelöscht |
| 💾 Save in | Speichert den Platz in einem beliebigen Bibliotheksordner (＋ legt einen neuen an), als JPG (95 %) oder PNG, ohne etwas zu überschreiben. Dateiname mit `{name}`, `{slot}`, `{date}`, `{time}`. Ein Einzelbild wird so gespeichert, wie es aus der Node kommt, eine Komposition mit 2048 px an der längsten Seite |
| 🧩 Edit layout | Eine hier gespeicherte Komposition behält ihr Layout (`<name>.compose.json`, in der Galerie mit C markiert). Bild in einem beliebigen Platz wählen und weiterbearbeiten |
| resize … | Nur für Bild A, unter der Vorschau, höchstens 2048 px |

Ein leerer oder ausgeschalteter Platz gibt nichts aus, wie ein nicht verbundener Ausgang: Bei
optionalen Eingängen ist das in Ordnung, ein Pflichteingang meldet einen Fehler. Die Bedienung
steht neben der Vorschau, in einer schmalen Node darüber. MaskEditor-Masken
liegen beim Bibliotheksbild, dasselbe Bild in zwei Plätzen teilt sich also seine Maske.

## Die Galerie

![Die Galerie mit dem Ordnerbaum links und den Bildern des Ordners BACKGROUNDS](docs/images/gallery.png)

* **Ordnerbaum** links, beliebig tief. ▾/▸ klappt einen Ordner zu und auf.
* **Ordner:** *＋ Folder* legt einen Unterordner im angezeigten Ordner an, *Rename*,
  *Move* und *Delete* wirken auf den angezeigten Ordner. Ordner lassen sich auch auf einen
  anderen Ordner ziehen.
* **Bilder:** Ein Klick übernimmt ein Bild. Strg/Umschalt-Klick (oder das Kästchen)
  wählt Bilder aus; dann *Move to…* oder *Delete*, oder die Auswahl auf einen Ordner im
  Baum ziehen.
* **Hinzufügen:** *⬆ Upload*, oder Dateien vom Desktop in den Bildbereich oder auf einen
  Ordner im Baum ziehen.
* **Löschen** fragt nach und verschiebt in den Papierkorb (unter macOS / Linux in den
  versteckten Ordner `.trash` der Bibliothek).
* Beim Verschieben oder Löschen eines Bildes wandern Masken-, Farb- und Formdateien mit.
  Nodes, die ein verschobenes Bild verwenden, ziehen auf den neuen Pfad um.

Masken und Farbe bleiben beim Bild und stehen in jedem Workflow (und zum
Weiterbearbeiten im MaskEditor) wieder zur Verfügung: die MaskEditor-Maske als
`<name>.mask.png`, die Farbe als `<name>.paint.png`, Rechteck oder Freihand-Form als
`<name>.shape.json`. Die Markierungen **M**, **P** und **S** zeigen, was ein Bild hat.

## Wo die Bibliothek liegt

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

Die fünf Hauptordner werden für eine neue Bibliothek angelegt, alles darunter gestaltest
du selbst. Workflows speichern Pfade relativ zu diesem Ordner (z. B.
`PERSONS/Anna/Face/anna_01.png`). Sie funktionieren also weiter, wenn ComfyUI verschoben
oder neu installiert wird, solange der Ordner `user/cast_library` mitkopiert wird.
Ordner, die du im Explorer anlegst, erscheinen ebenfalls. Der versteckte Ordner `.thumbs`
ist nur ein Vorschaubild-Cache und darf jederzeit gelöscht werden.

## Installation

In `ComfyUI/custom_nodes` klonen und ComfyUI neu starten:

```
cd ComfyUI/custom_nodes
git clone https://github.com/Slartibart23/ComfyUI-CastLibrary
```

Zusätzliche Python-Pakete sind nicht nötig.

## Hinweise

* Der 📂-Button öffnet den Explorer auf dem Rechner, auf dem ComfyUI läuft.
* Der MaskEditor liest Bilder nur aus den input-, output- und temp-Ordnern von
  ComfyUI. Die Node gibt ihm deshalb Arbeitskopien (in `input/cast_library`, nach
  zwei Tagen aufgeräumt) und macht nach *Save* daraus die `<name>.mask.png` und
  die `<name>.paint.png`.
* Getestet mit ComfyUI 0.41 und Frontend 1.55.

## Lizenz

GPL-3.0. Die Skalier- und Maskenlogik stammt aus *Load & Resize Image + Filename*,
das auf [KJNodes](https://github.com/kijai/ComfyUI-KJNodes) LoadAndResizeImage von
kijai basiert.
