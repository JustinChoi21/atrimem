# Security policy

## Reporting a vulnerability

Please report vulnerabilities **privately**, not in a public issue, pull request or discussion.

1. Open this repository's **Security** tab and choose **Report a vulnerability** (GitHub private
   vulnerability reporting).
2. Describe the problem, the affected version or commit, how to reproduce it, and what an attacker gains.
   A minimal proof of concept helps. Use synthetic data only — never send real pages, tokens or passwords.

You will get an acknowledgement within 7 days. We will keep you informed while we work on a fix, agree on a
disclosure date with you, and credit you in the advisory unless you prefer otherwise. This is a small,
volunteer-run project: there is no bug bounty.

## Supported versions

Security fixes go into the latest release and the `dev` branch. Older releases are not patched; upgrade
to the latest release.

## Scope

In scope: the server and console (`atrium/`), the MCP endpoint and its OAuth and token handling, backups and
restores, and the deployment files in `ops/deploy/`.

Out of scope:

- Vulnerabilities in dependencies — report them to the project concerned (we still want to hear if AtriMem
  uses a dependency in an unsafe way).
- Problems that need an already compromised host, data folder or admin account.
- Your own deployment choices, such as exposing the server without HTTPS or listing untrusted addresses in
  `trusted_proxies`.
- Findings from automated scanners without a demonstrated impact.

## Deployment notes

- The server listens on `127.0.0.1` by default. Expose it only through HTTPS (a tunnel or reverse proxy), set
  `[server] base_url` to that address and list the proxy in `trusted_proxies`.
- Personal access tokens and the data folder's `secrets/` give full access within their scope — keep them out
  of repositories and chat logs, and revoke any token you no longer use (`atrimem token revoke`).
- `[docs] enabled` serves the repository's `docs/` folder inside the console; leave it off on a server
  that others use unless you trust every document in that folder.
