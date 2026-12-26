# Fix profiles

The launcher starts three kinds of programs. Each runs with its own set of fixes (a *profile*); the catalog entry of a product names its profile (`profile` in `launcher2/catalog/products.json`).

| Profile | Programs | Started by | What it sets |
|---|---|---|---|
| `solidworks` | SOLIDWORKS 2019–2027 | `launch.py` | The full set: CADMetalGL flags, the Wine fixes for SOLIDWORKS (`SW_COMPAT`), the menu bridge, window-tree cache, warm-up, the prefix lock |
| `ansys` | ANSYS Student (experimental) | `sw-setup ansys` and the native runner | Its own prefix, the ANSYS installer and Workbench launch |
| `generic` | Any other Windows program the user adds ("Other Program…") | `sw-setup programs run` | CADMetalGL flags, transactions, Mac commit, window-tree cache, exec tracking, flush try-lock; the CADMetalGL OpenGL modules through `WINEDLLPATH` and DLL overrides. **No** SOLIDWORKS-specific fixes |

## Using the generic profile

- **Launch without a file → arrow → Other Program…** asks for an `.exe`, adds it to the Programs page (right-click → *Remove from the List*) and starts it.
- The program runs in the Wine environment (prefix) of the default SOLIDWORKS. If the `.exe` is outside that prefix, its folder gets a temporary drive letter while it runs, and the letter is removed afterwards.
- The program takes the prefix lock, so it cannot run at the same time as SOLIDWORKS in the same prefix.
- Quitting the program in the launcher stops it and what it started.

## Limits

- It is meant to *start* the program. Nothing guarantees that a game or a CAD program works; it was tried only with Wine's own Notepad.
- Warm-up (`warmup.py`) is for SOLIDWORKS only. Other programs are not warmed up. AOT compilation is not part of this release.
- Programs share one prefix. Install what a program needs (redistributables, fonts) into that prefix yourself.

## Adding a profile

1. Put the environment in `sw-setup/src/wine.rs` (see `GENERIC_PROFILE`) or in the product's own starter.
2. Give the product `"profile": "<name>"` in `products.json`; `catalog.rs` has a test that lists the allowed names.
3. Start it from `NativeEngine.launch` (launcher2) by product id.
