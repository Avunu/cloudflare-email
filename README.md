# Cloudflare Email

**Documentation:** [docs.avunu.net/cloudflare-email/](https://docs.avunu.net/cloudflare-email/)

Business email without SMTP credentials or IMAP polling, for Frappe and ERPNext, Odoo and WordPress, built on Cloudflare. Incoming mail goes through Cloudflare Email Routing to a relay Worker, which stores every message in R2 before it delivers it to the system that owns the recipient's domain as a signed HTTPS request. Odoo and Frappe send through the same Worker with the same secret, and WordPress can send through it too; each can also call the Cloudflare Email Sending API itself.

This repository is the suite's home. It holds:

| Path | What it is |
| --- | --- |
| [`docs/`](docs/README.md) | The suite's documentation: how it works, deploying the relay, connecting each system, troubleshooting, the ops API and the inbound and outbound contracts. Published at [docs.avunu.net/cloudflare-email/](https://docs.avunu.net/cloudflare-email/) by [Avunu/site-docs](https://github.com/Avunu/site-docs). |
| [`spec/`](spec) | The [inbound](spec/inbound-contract.json) and [outbound](spec/outbound-contract.json) contracts' shared test vectors, as data. |
| [`tools/check-vectors.py`](tools/check-vectors.py) | Checks the vectors, and that every project that signs or verifies a request still pins them in its tests. |
| [`receiver/`](receiver/cloudflare_email_lmtp.py) | `cloudflare-email-lmtp`: the relay's inbound URL for a mail server of your own (Stalwart, Dovecot, Postfix). It verifies each push and delivers it over LMTP. One standard-library Python file. See [Mail servers](docs/adapters/mail-servers.md). |
| [`flake.nix`](flake.nix), [`nix/`](nix/module.nix) | The receiver's package and NixOS module (`nixosModules.lmtp`), with a VM test. |
| `projects/` | Each project of the suite, as a Git submodule. |

## The projects

Each project keeps its own repository, releases, issue tracker and documentation, because each is installed from its own repository: a Frappe app with `bench get-app`, an Odoo addons repository on the addons path, a WordPress plugin from its releases or Packagist, an npm package from GitHub Packages.

| Submodule | Project | Tracks |
| --- | --- | --- |
| `projects/email-relay-worker` | [email-relay-worker](https://github.com/Avunu/email-relay-worker): the multi-tenant Worker, inbound and outbound | `main` |
| `projects/cloudflare_email_delivery` | [cloudflare_email_delivery](https://github.com/Avunu/cloudflare_email_delivery): the Frappe and ERPNext app | `develop` |
| `projects/mail-addons` | [mail-addons](https://github.com/Avunu/mail-addons): the Odoo module `mail_cloudflare` (beside the Twilio modules it shares the repository with) | `develop` |
| `projects/wordpress-cloudflare-email` | [wordpress-cloudflare-email](https://github.com/Avunu/wordpress-cloudflare-email): the WordPress plugin, send-only | `main` |

Each submodule tracks the project's development branch. Dependabot moves the pins daily; a pin that moves is checked by CI before it merges.

```sh
git clone --recurse-submodules https://github.com/Avunu/cloudflare-email.git
# or, in an existing checkout:
git submodule update --init
```

Work on a project in its own repository, or inside its submodule on a branch of that repository: a pull request to a project goes to that project, never here.

## Checks

```sh
python3 tools/check-vectors.py                                   # needs the submodules checked out
(cd receiver && python3 -m unittest test_cloudflare_email_lmtp)  # the receiver's unit tests
nix flake check -L                                               # those again, and the module's VM test
```

Pull requests that touch `docs/` are also checked exactly as the documentation site will build them, by the shared workflow of Avunu/site-docs.

## Need it set up?

[Avunu](https://avunu.net) runs this suite for clients and can wire it into an Odoo, ERPNext or WordPress site.

## License

[MIT](LICENSE). The projects carry their own licences: the relay, the Frappe app and the WordPress plugin are MIT, and the Odoo modules are AGPL-3.0-or-later.
