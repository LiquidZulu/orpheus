{
  description = "orpheus — deterministic programmatic music for video essays";

  inputs = {
    nixpkgs.url = "https://flakehub.com/f/NixOS/nixpkgs/0.1.0.tar.gz";
    devshell.url = "github:numtide/devshell";
    devshell.inputs.nixpkgs.follows = "nixpkgs";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = {
    nixpkgs,
    devshell,
    flake-utils,
    ...
  }:
    flake-utils.lib.eachDefaultSystem (system: let
      pkgs = import nixpkgs {
        inherit system;
        overlays = [devshell.overlays.default];
      };
      python = pkgs.python3.withPackages (ps: [ps.numpy]);

      # shortcut for `orpheus <sub> ...`; listed in the `menu` banner
      orpheus = name: sub: help: {
        inherit name help;
        category = "orpheus";
        command = ''orpheus ${sub} "$@"'';
      };
    in {
      devShells.default = pkgs.devshell.mkShell {
        name = "orpheus";

        packages = with pkgs; [
          python
          fluidsynth
          cargo # builds native/ on first use
          rustc
          stdenv.cc
          ffmpeg
          nodejs-slim # runs automation written as code (curve-runner.js)
          soundfont-fluid
          soundfont-generaluser-gs
        ];

        env = [
          {
            name = "ORPHEUS_ROOT";
            eval = "$PRJ_ROOT";
          }
          {
            name = "PYTHONPATH";
            prefix = "src";
          }
          {
            name = "PATH";
            prefix = "bin";
          }
          {
            name = "ORPHEUS_SF2_FLUID";
            value = "${pkgs.soundfont-fluid}/share/soundfonts/FluidR3_GM2-2.sf2";
          }
          {
            name = "ORPHEUS_SF2_GENERALUSER";
            value = "${pkgs.soundfont-generaluser-gs}/share/soundfonts/GeneralUser-GS.sf2";
          }
        ];

        commands = [
          (orpheus "catalog" "list" "list genres, videos and soundfonts")
          (orpheus "render" "render" "<video> [--cue id] [-o dir] -> build/<video>/")
          (orpheus "serve" "serve" "[-p 7700] studio UI at http://localhost:7700")
          (orpheus "aux-build" "aux-build" "rebuild the aux renderer after updating auxlang")
          (orpheus "fl-import" "fl-import" "<folder> play the sounds of your own FL Studio")
          (orpheus "check" "check" "<files...> validate genre/video docs")
          (orpheus "new" "new" "genre|video <name> scaffold a doc")
          (orpheus "prompt" "prompt" "genre|video LLM authoring prompt (| wl-copy)")
          (orpheus "instruments" "instruments" "list GM instrument names & drum styles")
        ];
      };
    });
}
