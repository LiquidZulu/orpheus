{pkgs ? import <nixpkgs> {}}: let
  python = pkgs.python3.withPackages (ps: [ps.numpy]);
in
  pkgs.mkShell {
    name = "orpheus";
    packages = with pkgs; [
      python
      fluidsynth
      sox
      ffmpeg
      soundfont-fluid
      soundfont-generaluser-gs
    ];

    shellHook = ''
      export ORPHEUS_ROOT="$PWD"
      export PYTHONPATH="$PWD/src''${PYTHONPATH:+:$PYTHONPATH}"
      export PATH="$PWD/bin:$PATH"
      export ORPHEUS_SF2_FLUID="${pkgs.soundfont-fluid}/share/soundfonts/FluidR3_GM2-2.sf2"
      export ORPHEUS_SF2_GENERALUSER="${pkgs.soundfont-generaluser-gs}/share/soundfonts/GeneralUser-GS.sf2"
    '';
  }
