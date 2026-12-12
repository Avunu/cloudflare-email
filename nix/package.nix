# cloudflare-email-lmtp: one standard-library Python file, tested as it is built.
{
  lib,
  stdenvNoCC,
  python3,
}:
stdenvNoCC.mkDerivation {
  pname = "cloudflare-email-lmtp";
  version = "0.1.0";

  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../receiver
      ../spec
    ];
  };

  buildInputs = [ python3 ]; # patchShebangs points the script at it
  nativeCheckInputs = [ python3 ];
  dontBuild = true;

  doCheck = true;
  checkPhase = ''
    runHook preCheck
    (cd receiver && python3 -m unittest -q test_cloudflare_email_lmtp)
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 receiver/cloudflare_email_lmtp.py $out/bin/cloudflare-email-lmtp
    runHook postInstall
  '';

  meta = {
    description = "Deliver the Cloudflare email relay's signed pushes to a mail server over LMTP";
    homepage = "https://github.com/Avunu/cloudflare-email";
    license = lib.licenses.mit;
    mainProgram = "cloudflare-email-lmtp";
    platforms = lib.platforms.linux;
  };
}
