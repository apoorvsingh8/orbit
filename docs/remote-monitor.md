# Private mobile monitoring

The mobile monitor is a separate HTTPS listener for one initialized workspace. It shows project mode, usage, reservations, and inbox counts. Setup and the regular dashboard stay on loopback. Opening the mobile page does not install a service or change a provider, budget, approval, or credential.

## Prepare the private connection

Connect the computer and phone to the same trusted private network or device VPN. Restrict the VPN or firewall rule to the phone's private IP and the monitor port. Use the computer's literal private interface address for the bind. Each peer is an exact IP address checked from the TCP socket. A VPN address can stay stable when the phone changes networks.

Use a TLS certificate whose DNS name or IP address matches the link you will open. The phone must already trust its issuing CA. Supply the certificate chain and a matching regular PEM key readable only by the server user. Keep both files under your existing certificate management. The listener requires TLS 1.2 or later. [Python TLS reference](https://docs.python.org/3/library/ssl.html) For private DNS, configure the certified name to resolve to the computer's chosen private interface.

## Enable a bearer for this workspace

Generate a dedicated random token in your password manager or locally in an owner-only file. Give the phone the token through the password manager. Pass only its SHA-256 hex digest to Project OS. Use a short expiry and a different token for each workspace.

For example, run the following to create an owner-only file and print its digest. Replace the file path with the location you intend to use. The command refuses to overwrite an existing file.

```sh
python3 -B - "$HOME/monitor-token.txt" <<'PY'
from hashlib import sha256
import os
from secrets import token_urlsafe
import sys

token = token_urlsafe(32).encode("ascii")
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "wb") as output:
    output.write(token + b"\n")
print(sha256(token).hexdigest())
PY
```

From the locally installed toolkit send the digest and a future UTC expiry using the normal command interface.

```sh
./project-os --root "/path/to/workspace" command <<'JSON'
{"action":"governance.monitor","request_id":"enable-mobile-1","payload":{
  "enabled":true,
  "token_digest":"REPLACE_WITH_64_HEX_DIGEST",
  "expires":"REPLACE_WITH_FUTURE_UTC_TIMESTAMP"
}}
JSON
```

## Open the phone view

Run the listener in the foreground from the toolkit. Replace the addresses, DNS name and file paths with your private setup. Repeat `--peer` only for other approved devices. For a certificate issued to the bind IP, omit `--host`.

```sh
cd "$HOME/.local/share/project-os"
./project-os remote-monitor serve \
  --root "/path/to/workspace" \
  --bind 100.64.0.10 --peer 100.64.0.11 \
  --host monitor.example.test --port 8843 \
  --cert "/path/to/certificate-chain.pem" --key "/path/to/private-key.pem"
```

Open the printed HTTPS URL on the phone and enter the token. The mobile page keeps it in memory for refreshes. Select **Disconnect** to clear the session. If the network address changes, restart the listener with its new peer address. If the browser cannot verify the certificate, correct the certificate or trust configuration before connecting.

Stop the foreground listener with Ctrl+C. To revoke access from the local toolkit, send a new command with action `governance.monitor` and payload `{"enabled":false}`. Rotation replaces the configured digest and immediately invalidates the previous bearer for subsequent requests.

The dedicated listener exposes the mobile page and `GET /api/monitor`. It accepts only the configured private interface and peers, requires TLS, and validates the bearer independently of local command authorization. Keep the port on the private network.

## Scoped portfolio actions

Use a second private listener for management actions. Generate a distinct bearer and configure it locally with `portfolio.remote` through commands/v1. Its `enabled`, `token_digest`, `expires`, `projects`, and `actions` fields bind one digest to exact project IDs and allowed operations. Use `{"enabled":false}` to revoke access. The status API returns references and fingerprints without exposing question text or an unrestricted project view.

Start a separate port with `project-os remote-monitor serve --portfolio-actions`, using the same `--root`, `--bind`, `--peer`, `--host`, `--cert`, and `--key` options as above. The management server accepts `GET /api/portfolio` and JSON POST requests to `/api/portfolio/approve`, `/api/portfolio/answer`, and `/api/portfolio/acknowledge`. Send the management bearer in `Authorization: Bearer TOKEN`. Each POST takes `{project, request_id, payload}`. Approval requires `{id, fingerprint, expires}`, an answer requires `{id, question_sha256, answer}`, and acknowledgment requires `{id}`. Review the bound question or request through the authorized workspace before sending an action. Retry an interrupted request with the same ID and body so the local portfolio journal can distinguish a replay from a different request.
