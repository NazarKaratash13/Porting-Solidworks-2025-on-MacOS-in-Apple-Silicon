# sw-drawing

Turns a SOLIDWORKS drawing (`.slddrw`) into a vector PDF without SOLIDWORKS: one page per sheet, at the paper size.

SOLIDWORKS stores in every drawing what it drew last, for all sheets and not only for the open one. This crate reads
that display data; it never rebuilds a view from the model. So the PDF shows the drawing as it was last saved.

    cargo run --release -- [--fonts DIR]... [--sheets N] drawing.slddrw out.pdf

Other languages use the static library and `include/sw_drawing.h`. In the app the crate is part of `port-core`: the
launcher's "Save as PDF…" and the service "Save Drawing as PDF" of Finder's right click call `drawing.save_pdf`.

## What is in the file

| Stream | Used for |
|---|---|
| `Contents/DisplayLists` | line fonts, layers; per sheet: format, tables (bill of materials, revisions); per view: dimensions, notes, symbols, hatching, and where the view lies |
| `Contents/VBLists` | per view: projected edges, split into visible, hidden, tangent, hatch, detail border and explode lines; a broken view has an empty entry and one more for each piece |
| `OleItemInformation/*` | pictures on sheets, Excel design tables of views (as pictures) |

Lengths are metres. Line patterns are in units of 0.2 inch, as in `Swlines.lin`. The parser is driven by the counts in
the file; an unknown record stops it, and the caller is told that the drawing cannot be drawn (it should then show the
640×480 picture the file also has) instead of getting a sheet with holes.

## Limits

- Shaded views are drawn as lines. A shaded section or shaded detail stores no outline at all, only its hatch: the PDF
  lacks that outline and `skipped` counts the view. The shading itself is in `VBLists` as triangles and is not read yet.
- An Excel design table is the picture SOLIDWORKS keeps of it, not text.
- Files of SOLIDWORKS 2019 (`_DL_VERSION_12000`) name symbols without drawing them; only diameter, degree and
  plus-minus are known, others are counted in `skipped`.
- Files saved by SOLIDWORKS 2014 or older use another container and are refused.
- Fields such as the property links of the title block show the value of the last save.
- A font that is not on the computer is replaced by a similar one, stretched to the stored width of the text. Give the
  Windows fonts of the SOLIDWORKS prefix with `--fonts` to get the original ones.
- Line weights are the ones SOLIDWORKS ships with (0.18, 0.25, 0.35 … mm), not those of the printer dialog.

## Tests

`cargo test` builds small drawings in memory. `SW_DRAWING_SAMPLES=dir cargo test --test samples` reads real ones.
