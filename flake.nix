{
  description = "Cloudflare Email: the suite's documentation, inbound contract and LMTP receiver";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAll (pkgs: rec {
        cloudflare-email-lmtp = pkgs.callPackage ./nix/package.nix { };
        default = cloudflare-email-lmtp;
      });

      nixosModules = rec {
        lmtp = ./nix/module.nix;
        default = lmtp;
      };

      checks = forAll (pkgs: {
        inherit (self.packages.${pkgs.system}) cloudflare-email-lmtp; # runs the unit tests
        lmtp-module = pkgs.testers.runNixOSTest (import ./nix/test-module.nix self);
      });

      formatter = forAll (pkgs: pkgs.nixfmt);
    };
}
