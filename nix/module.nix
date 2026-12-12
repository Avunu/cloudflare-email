# services.cloudflare-email-lmtp: the relay's inbound URL for a mail server on this host.
#
# The service listens for the relay's signed pushes on a unix socket (or host:port) and hands each
# message to the mail server's LMTP listener. Put the socket behind the host's existing HTTPS (a
# Cloudflare Tunnel, Caddy, nginx) at a path ending in /inbound/<key>; nothing listens publicly.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.cloudflare-email-lmtp;
  inherit (lib) mkOption types;
in
{
  options.services.cloudflare-email-lmtp = {
    enable = lib.mkEnableOption "the Cloudflare email relay's LMTP receiver";

    package = mkOption {
      type = types.package;
      default = pkgs.callPackage ./package.nix { };
      defaultText = lib.literalMD "the package from Avunu/cloudflare-email";
      description = "The cloudflare-email-lmtp package.";
    };

    listen = mkOption {
      type = types.str;
      default = "/run/cloudflare-email-lmtp/http.sock";
      example = "127.0.0.1:8025";
      description = ''
        Where to accept the relay's requests: a unix socket path, or host:port. The socket is
        mode 0660 in a directory of mode 0750, both owned by {option}`group`: add the reverse
        proxy's user to that group.
      '';
    };

    lmtp = mkOption {
      type = types.str;
      example = "/run/stalwart/lmtp.sock";
      description = "The mail server's LMTP listener: a unix socket path, or host:port (port 24 if omitted).";
    };

    domains = mkOption {
      type = types.nonEmptyListOf types.str;
      example = [
        "example.com"
        "*.example.com"
      ];
      description = ''
        The recipient domains delivered here. `*.example.com` matches every subdomain but not
        the apex. A push for any other domain is refused with 422, which parks it on the relay.
      '';
    };

    keyFile = mkOption {
      type = types.path;
      description = ''
        File holding the key in the inbound URL (`https://<host>/inbound/<key>`), at least 32
        characters. Read through systemd's LoadCredential, so it may be readable by root only.
      '';
    };

    secretFile = mkOption {
      type = types.path;
      description = ''
        File holding the tenant's signing secret, the relay's `secret`, at least 32 characters.
        Read through systemd's LoadCredential.
      '';
    };

    group = mkOption {
      type = types.str;
      default = "cloudflare-email-lmtp";
      description = "Group owning the listening socket.";
    };

    supplementaryGroups = mkOption {
      type = types.listOf types.str;
      default = [ ];
      example = [ "stalwart" ];
      description = "Extra groups for the service, such as the one that may open the LMTP socket.";
    };

    extraArgs = mkOption {
      type = types.listOf types.str;
      default = [ ];
      example = [ "--max-bytes=10485760" ];
      description = "Extra command-line arguments.";
    };
  };

  config = lib.mkIf cfg.enable {
    users.users.cloudflare-email-lmtp = {
      isSystemUser = true;
      group = cfg.group;
    };
    users.groups.${cfg.group} = { };

    systemd.services.cloudflare-email-lmtp = {
      description = "Cloudflare email relay receiver (LMTP)";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      serviceConfig = {
        ExecStart = lib.escapeShellArgs (
          [
            (lib.getExe cfg.package)
            "--listen=${cfg.listen}"
            "--lmtp=${cfg.lmtp}"
            "--key-file=%d/key"
            "--secret-file=%d/secret"
            "--state=%S/cloudflare-email-lmtp/delivered.sqlite"
          ]
          ++ map (domain: "--domain=${domain}") cfg.domains
          ++ cfg.extraArgs
        );
        LoadCredential = [
          "key:${cfg.keyFile}"
          "secret:${cfg.secretFile}"
        ];
        User = "cloudflare-email-lmtp";
        Group = cfg.group;
        SupplementaryGroups = cfg.supplementaryGroups;
        StateDirectory = "cloudflare-email-lmtp";
        RuntimeDirectory = "cloudflare-email-lmtp";
        RuntimeDirectoryMode = "0750";
        Restart = "on-failure";

        CapabilityBoundingSet = "";
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        NoNewPrivileges = true;
        PrivateDevices = true;
        PrivateTmp = true;
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHome = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectProc = "invisible";
        ProtectSystem = "strict";
        RestrictAddressFamilies = [
          "AF_UNIX"
          "AF_INET"
          "AF_INET6"
        ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        SystemCallArchitectures = "native";
        SystemCallFilter = [ "@system-service" ];
        UMask = "0007";
      };
    };
  };
}
