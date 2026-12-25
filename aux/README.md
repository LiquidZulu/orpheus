# aux/ — optional auxlang backend

Private code goes here and is **gitignored** (only this README is
tracked). See `docs/AUX.md` for the renderer contract.

```
aux/render        # executable, written by `orpheus aux-build`
aux/patches/*.js  # patch files referenced by genre docs' "aux_patch"
```

Without this directory populated, orpheus renders every part with its
GM `instrument` fallback — nothing breaks.
