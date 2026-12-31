{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs =
    inputs:
    let
      inherit (inputs.nixpkgs) lib;
      eachSystem = lib.genAttrs (lib.intersectLists lib.systems.flakeExposed lib.platforms.linux);
      pkgsFor = eachSystem (
        system:
        import inputs.nixpkgs {
          localSystem.system = system;
          overlays = [ inputs.self.overlays.default ];
        }
      );

      # upstream version from the top-level Makefile's `VERSION = ...` line
      version = lib.head (
        lib.defaultTo (throw "could not find `VERSION = ...` in Makefile") (
          builtins.match ".*VERSION = ([^\n]+)\n.*" (builtins.readFile ./Makefile)
        )
      );

      # CUPS driver: PPDs, raster filters, and the bluetooth backend
      cups-phomemo =
        {
          lib,
          stdenv,
          buildPackages,
          cups,
          python3,
        }:
        stdenv.mkDerivation {
          pname = "cups-phomemo";
          inherit version;

          src = lib.fileset.toSource {
            root = ./.;
            fileset = lib.fileset.unions [
              ./cups/Makefile
              ./cups/drv
              ./cups/filter
              ./cups/backend
            ];
          };

          nativeBuildInputs = [ cups ];
          env.CUPS_DATADIR = "${buildPackages.cups}/share/cups";

          buildInputs = [
            (python3.withPackages (ps: [
              ps.pillow
              ps.dbus-python
              ps.pyusb
            ]))
          ];

          # install to $(DESTDIR) instead of $(DESTDIR)/usr
          # `ppdc -z` embeds a timestamp in the gzip header, so compress in postBuild instead
          postPatch = ''
            substituteInPlace cups/Makefile \
              --replace-fail '$(DESTDIR)/usr/' '$(DESTDIR)/' \
              --replace-fail 'ppdc -z' 'ppdc'
          '';

          makeFlags = [
            "-C"
            "cups"
          ];

          postBuild = ''
            gzip -9n cups/ppd/*.ppd
          '';

          installFlags = [ "DESTDIR=${placeholder "out"}" ];

          # .drv sources are redundant with the compiled PPDs
          # and would make CUPS list every printer twice
          postInstall = ''
            rm -r $out/share/cups/drv
          '';

          meta = {
            description = "CUPS driver for Phomemo thermal printers";
            license = lib.licenses.gpl3Only;
            platforms = lib.platforms.linux;
          };
        };

      # tool to convert an image to printer bytes on stdout
      phomemo-filter =
        {
          lib,
          stdenvNoCC,
          python3,
        }:
        stdenvNoCC.mkDerivation {
          pname = "phomemo-filter";
          inherit version;

          src = lib.fileset.toSource {
            root = ./.;
            fileset = ./tools/phomemo-filter.py;
          };

          buildInputs = [
            (python3.withPackages (ps: [ ps.pillow ]))
          ];

          dontBuild = true;

          installPhase = ''
            runHook preInstall

            install -Dm755 tools/phomemo-filter.py $out/bin/phomemo-filter

            runHook postInstall
          '';

          meta = {
            description = "Convert an image to Phomemo printer data";
            license = lib.licenses.gpl3Only;
            platforms = lib.platforms.linux;
            mainProgram = "phomemo-filter";
          };
        };
    in
    {
      overlays = {
        default = final: prev: {
          cups-phomemo = final.callPackage cups-phomemo { };
          phomemo-filter = final.callPackage phomemo-filter { };
        };
      };

      packages = lib.mapAttrs (system: pkgs: {
        default = pkgs.cups-phomemo;
        inherit (pkgs) cups-phomemo phomemo-filter;
      }) pkgsFor;

      devShells = lib.mapAttrs (system: pkgs: {
        default = pkgs.mkShell {
          inputsFrom = [ pkgs.cups-phomemo ];

          env = {
            # `make -C cups` needs this for ppdc
            inherit (pkgs.cups-phomemo) CUPS_DATADIR;
          };
        };
      }) pkgsFor;

      nixosModules.default =
        {
          config,
          lib,
          pkgs,
          ...
        }:
        let
          cfg = config.services.printing.phomemo;
        in
        {
          options.services.printing.phomemo = {
            enable = lib.mkEnableOption "the CUPS driver for Phomemo thermal printers";
            package = lib.mkPackageOption pkgs "cups-phomemo" { };
          };

          config = lib.mkIf cfg.enable {
            nixpkgs.overlays = [ inputs.self.overlays.default ];

            services.printing = {
              enable = lib.mkDefault true;
              drivers = [ cfg.package ];
            };
          };
        };
    };
}
