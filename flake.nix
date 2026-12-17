{
  description = "nixchess: minimal terminal opening trainer (Stockfish coach, Maia opponent)";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "aarch64-darwin" "x86_64-darwin" ];
      forAll = f: nixpkgs.lib.genAttrs systems (sys: f nixpkgs.legacyPackages.${sys});
      # nixpkgs builds Stockfish for baseline x86-64 (SSE2). BMI2 is several times
      # faster and runs on Haswell+/Zen; use nixchess-portable on older CPUs.
      stockfishFor = pkgs:
        if pkgs.stdenv.hostPlatform.isx86_64 && pkgs.stdenv.hostPlatform.isLinux then
          pkgs.stockfish.overrideAttrs (o: {
            makeFlags = map (f: if pkgs.lib.hasPrefix "ARCH=" f then "ARCH=x86-64-bmi2" else f) o.makeFlags;
          })
        else pkgs.stockfish;
      mkNixchess = pkgs: stockfish: pkgs.rustPlatform.buildRustPackage {
        pname = "nixchess";
        version = "0.2.0";
        src = ./.;
        cargoLock.lockFile = ./Cargo.lock;
        nativeBuildInputs = [ pkgs.makeWrapper ];
        # Engine test drives the real app against Stockfish.
        nativeCheckInputs = [ stockfish ];
        # Engines on PATH so `nixchess` works without extra setup.
        postInstall = ''
          wrapProgram $out/bin/nixchess --prefix PATH : ${pkgs.lib.makeBinPath [ stockfish pkgs.lc0 ]}
        '';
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
          packages = [ pkgs.cargo pkgs.rustc pkgs.clippy pkgs.rustfmt pkgs.rust-analyzer (stockfishFor pkgs) pkgs.lc0 ];
        };
      });
    };
}
