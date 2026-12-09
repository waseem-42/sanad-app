# Security policy

Report vulnerabilities privately through this repository's **Security → Report a
vulnerability** page. If that option is unavailable, ask the maintainer for a private
reporting channel without posting exploit details, credentials, or personal data in
a public issue. Include the affected version, impact, and a minimal reproduction with
synthetic data. Do not test against someone else's PC or network.

Security boundaries in scope include:

- The LAN-only hub and admin page, including origin/Host checks and Tailscale membership
  checks. The admin page has no password; trusted LAN access can control the PC.
- Sanad Remote authentication, device sessions, and consent to screen streaming.
- Public Drive links: authorization, path traversal, uploads, previews, and file access.
- Brain profile and search endpoints: these must stay **loopback only**, with sharing
  controls and secret filtering. LAN and Tailscale clients must be refused.
- Accidental disclosure of credentials, private files, or personal state in exports,
  builds, logs, or pages.

**Never port-forward hub port 8765.** Use Tailscale for access away from home. Only the
separate Drive link server is intended to expose link pages publicly. Screen capture
must happen only on request or during an authenticated, open Remote session.

Windows releases are unsigned. Release checksums detect changed downloads when checked
against a trusted copy of the manifest; they do not establish publisher identity.
