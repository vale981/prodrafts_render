{
  description = "ProDrafts iCloud Converter and Web Interface";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    let
      supportedSystems = [ "x86_64-linux" "aarch64-linux" ];
    in
    flake-utils.lib.eachSystem supportedSystems (system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        python = pkgs.python3;

        blackboxprotobuf = python.pkgs.buildPythonPackage rec {
          pname = "bbpb";
          version = "1.4.2";
          src = pkgs.fetchPypi {
            inherit pname version;
            sha256 = "15ilkmbkvarng7i97dzcqmby2ycr934nr7h4safzq32hpj8nji03";
          };
          doCheck = false;
          propagatedBuildInputs = with python.pkgs; [ six ];
        };

        pyicloud = python.pkgs.pyicloud;
        svgwrite = python.pkgs.svgwrite;

        prodr-pkg = pkgs.stdenv.mkDerivation {
          name = "prodr";
          src = ./.;
          buildInputs = [ (python.withPackages (ps: [ ps.pyicloud ps.svgwrite blackboxprotobuf ])) ];
          installPhase = ''
            mkdir -p $out/bin $out/share/prodr
            cp bulk_convert.py render_pencilkit.py convert_to_xopp.py $out/share/prodr/
            
            makeWrapper ${python.interpreter} $out/bin/prodr-sync \
              --add-flags "$out/share/prodr/bulk_convert.py" \
              --prefix PYTHONPATH : "$PYTHONPATH"

            cat <<EOF > $out/bin/prodr-serve
            #!/bin/sh
            PORT=\$1
            DIR=\$2
            ${pkgs.python3}/bin/python3 -m http.server \$PORT --directory \$DIR/converted_prodrafts
            EOF
            chmod +x $out/bin/prodr-serve
          '';
          nativeBuildInputs = [ pkgs.makeWrapper ];
        };
      in
      {
        packages.default = prodr-pkg;
      }) // {
      nixosModules.default = { config, lib, pkgs, ... }:
        with lib;
        let
          cfg = config.services.prodr;
          prodr-pkg = self.packages.${pkgs.system}.default;
        in
        {
          options.services.prodr = {
            enable = mkEnableOption "ProDrafts iCloud sync service";
            user = mkOption {
              type = types.str;
              default = "prodr";
              description = "User account under which prodr runs.";
            };
            group = mkOption {
              type = types.str;
              default = "prodr";
              description = "Group under which prodr runs.";
            };
            port = mkOption {
              type = types.port;
              default = 8080;
              description = "Port to host the web interface on.";
            };
            interval = mkOption {
              type = types.str;
              default = "1h";
              description = "How often to sync with iCloud (systemd timer format).";
            };
            dataDir = mkOption {
              type = types.path;
              default = "/var/lib/prodr";
              description = "Directory to store converted notes.";
            };
            secretPath = mkOption {
              type = types.nullOr types.path;
              default = null;
              description = "Path to an agenix-managed EnvironmentFile containing ICLOUD_USERNAME and ICLOUD_PASSWORD.";
            };
          };

          config = mkIf cfg.enable {
            users.users = mkIf (cfg.user == "prodr") {
              prodr = {
                isSystemUser = true;
                group = cfg.group;
                home = cfg.dataDir;
                createHome = true;
              };
            };
            users.groups = mkIf (cfg.group == "prodr") {
              prodr = { };
            };

            systemd.services.prodr-sync = {
              description = "ProDrafts iCloud Sync";
              after = [ "network-online.target" ];
              wants = [ "network-online.target" ];
              serviceConfig = {
                Type = "oneshot";
                User = cfg.user;
                Group = cfg.group;
                EnvironmentFile = mkIf (cfg.secretPath != null) cfg.secretPath;
                WorkingDirectory = cfg.dataDir;
                ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p ${cfg.dataDir}";
                ExecStart = "${prodr-pkg}/bin/prodr-sync";
              };
            };

            systemd.timers.prodr-sync = {
              description = "ProDrafts iCloud Sync Timer";
              wantedBy = [ "timers.target" ];
              timerConfig = {
                OnCalendar = "hourly";
                OnUnitActiveSec = cfg.interval;
                Persistent = true;
              };
            };

            systemd.services.prodr-serve = {
              description = "ProDrafts Web Interface";
              after = [ "network.target" ];
              wantedBy = [ "multi-user.target" ];
              serviceConfig = {
                User = cfg.user;
                Group = cfg.group;
                WorkingDirectory = cfg.dataDir;
                ExecStart = "${prodr-pkg}/bin/prodr-serve ${toString cfg.port} ${cfg.dataDir}";
                Restart = "always";
              };
            };
          };
        };
    };
}
