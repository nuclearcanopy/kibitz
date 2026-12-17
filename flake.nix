{
  description = "nixchess: terminal chess coach built on Stockfish + Maia";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "aarch64-darwin" "x86_64-darwin" ];
      forAll = f: nixpkgs.lib.genAttrs systems (sys: f nixpkgs.legacyPackages.${sys});
      pyDeps = p: [ p.chess p.anthropic p.textual ];
      # nixpkgs builds Stockfish for baseline x86-64 (SSE2). BMI2 is several times
      # faster and runs on Haswell+/Zen; use nixchess-portable on older CPUs.
      stockfishFor = pkgs:
        if pkgs.stdenv.hostPlatform.isx86_64 && pkgs.stdenv.hostPlatform.isLinux then
          pkgs.stockfish.overrideAttrs (o: {
            makeFlags = map (f: if pkgs.lib.hasPrefix "ARCH=" f then "ARCH=x86-64-bmi2" else f) o.makeFlags;
          })
        else pkgs.stockfish;
      mkNixchess = pkgs: stockfish: pkgs.python3Packages.buildPythonApplication {
        pname = "nixchess";
        version = "0.1.0";
        pyproject = true;
        src = ./.;
        build-system = [ pkgs.python3Packages.setuptools ];
        dependencies = pyDeps pkgs.python3Packages;
        nativeCheckInputs = [ pkgs.python3Packages.pytestCheckHook pkgs.python3Packages.pytest-asyncio stockfish pkgs.lc0 ];
        # Engines on PATH so `nixchess` works without extra setup.
        makeWrapperArgs = [ "--prefix" "PATH" ":" (pkgs.lib.makeBinPath [ stockfish pkgs.lc0 ]) ];
        meta = { mainProgram = "nixchess"; license = pkgs.lib.licenses.agpl3Plus; };
      };
    in {
      packages = forAll (pkgs: rec {
        stockfish = stockfishFor pkgs;
        nixchess = mkNixchess pkgs stockfish;
        nixchess-portable = mkNixchess pkgs pkgs.stockfish;
        default = nixchess;
      });

      apps = forAll (pkgs: {
        default = { type = "app"; program = "${self.packages.${pkgs.stdenv.hostPlatform.system}.default}/bin/nixchess"; };
      });

      devShells = forAll (pkgs: {
        default = pkgs.mkShell {
          packages = [
            (pkgs.python3.withPackages (p: pyDeps p ++ [ p.pytest p.pytest-asyncio ]))
            (stockfishFor pkgs)
            pkgs.lc0
          ];
          shellHook = ''export PYTHONPATH="$PWD/src''${PYTHONPATH:+:$PYTHONPATH}"'';
        };
      });
    };
}
