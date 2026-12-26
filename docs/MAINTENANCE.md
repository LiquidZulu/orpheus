# Maintenance

## auxlang has a new version

```sh
cd ~/Documents/github/auxlang
git switch cli-wasm-render      # the branch with the renderer orpheus needs
git fetch && git merge origin/main

cd ~/Documents/github/orpheus
orpheus aux-build
```

Then restart `orpheus serve` if it is running.

Pulling alone changes nothing you can hear: orpheus runs a *built* copy of
auxlang (`apps/cli/dist`), and `aux-build` is what refreshes it. It builds
whatever branch is checked out, then plays a few notes through every patch in
`aux/patches/`, so you find out right away if the update broke one. Affected
stems re-render by themselves.

Once the renderer is merged into auxlang's `main`, skip the branch:
`git switch main && git pull`, then `orpheus aux-build`.

**auxlang moved, or a new machine:** `orpheus aux-build ~/path/to/auxlang`, once.

## FL Studio has a new version

If you play its sounds: `orpheus fl-import <its folder>` again (docs/FL.md).

## Something is wrong

| You see | Do |
|---|---|
| "aux renderer is an old build or did not start" | `orpheus aux-build`. If it says the CLI is missing, auxlang is on the wrong branch. |
| "these patches no longer work" | auxlang changed something they use. Fix them in `aux/patches/`, or go back: `git switch --detach <old commit>` in auxlang and `aux-build` again. |
| merge conflict in auxlang | `git merge --abort` puts everything back; the old version keeps working. |
| songs sound stale or odd after an update | `rm -rf build/cache` (always safe) |

## Disk space

The cache trims itself to about 4 GB. For another size, set
`ORPHEUS_CACHE_GB`. Finished songs in `build/<video>/` are never touched.

## Everything else

- **orpheus itself:** `git pull` is enough. The Rust kernel rebuilds itself.
- **fluidsynth, python, cargo:** `nix flake update`, then re-enter the folder.
  A new fluidsynth can change the sound slightly; clear the cache afterwards.
