# soundfonts/

Drop extra `.sf2` / `.sf3` files here and reference them from genre docs
by filename (without extension), e.g. `"soundfont": "my-rhodes"` for
`soundfonts/my-rhodes.sf2`.

Two General MIDI sets ship via the nix shell and need nothing here:

- `generaluser` — GeneralUser GS (default; balanced, free for commercial use)
- `fluid` — FluidR3 GM (MIT licensed)

Good sources for more: https://musical-artifacts.com (check licenses —
for YouTube you want "commercial use allowed", which both built-ins are).

The files themselves are gitignored; this README documents what to put here.
