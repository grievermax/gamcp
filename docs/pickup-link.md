# Browser pickup from Workday

Connect to Tailscale on an unrecorded device signed in as the authorized custodian. Open the user creation item in Workday, confirm successful creation and independent account verification, then choose **Collect temporary password after creation**. A current browser with Web Crypto support is sufficient. No SSH setup or custom handler is needed.

Verify the proposal ID, then tap **Reveal once** when ready to deliver the password. Keep the tab open. The private display clears after two minutes, when the tab becomes hidden, or when you press **Clear password**. Avoid screen sharing, screenshots, clipboard sync and browser extensions that record page content. The display cannot be reopened after consumption. If the connection breaks, check the original custody record before taking further action. A lost or expired password requires the normal reset process.

The executor shares the same one-time journal with manual terminal pickup. Only a ready reservation within 24 hours can be collected. Continue with [reporting and verified handoff](workday-production-status.md#controlled-execution-and-handoff). Pickup queues the audit event. The operator runs the report command separately and confirms handoff only after delivery to the verified recipient.

## Test without consuming a password

Append `/#00000000-0000-0000-0000-000000000000` to the configured HTTPS origin and choose **Run test**. This exercises authorization and encryption with a fixed sample message. The all-zero ID bypasses the journal entirely. If access is denied, check the signed-in Tailscale identity and that the device is untagged. Use the system browser if an in-app browser blocks Web Crypto.

## Service boundaries

The broker stores a standard Workday link for each new user creation at submission. The URL fragment contains the native proposal ID. Historical reviews and the manifest stay unchanged. The link can appear before execution or after pickup. Opening it makes no pickup request.

[Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) supplies the identity header. The gateway checks the exact configured login and HTTPS origin on a same-origin JSON POST. The host and its local processes are trusted because they can reach the loopback proxy backend. Keep the backend bound to loopback, keep unrelated containers off its private network and keep Funnel off. Any untagged device signed in to the authorized account can request pickup with the proposal ID.

The browser generates a fresh non-exportable private key per reveal. The gateway forwards the public key and proposal ID over a private Unix socket to a network-disabled custody process. That process wraps the secret using RSA-OAEP with SHA-256 and the proposal ID as label, commits consumption, then returns only ciphertext. The browser decrypts in memory. Neither process has Google credentials. The gateway has no journal or pickup key mount. Keep the serving host, browser and device trusted. A compromised gateway could change the page script.

## Deployment

1. Verify the production onboarding base image pin and its installed Python path in [build](../deploy/pickup/build) and [Dockerfile](../deploy/pickup/Dockerfile). From the checkout run `deploy/pickup/build gamcp-browser:REVIEWED_TAG`.
2. Install [browser.yaml](../deploy/pickup/browser.yaml) as the pickup project's private Compose file. Set `PICKUP_IMAGE`, `PICKUP_ORIGIN` (lowercase HTTPS machine name under the tailnet's ts.net domain, no trailing slash) and `PICKUP_LOGIN` (exact custodian Tailscale login) in a protected adjacent .env file. The default external volumes are live. For isolated testing explicitly override `PICKUP_JOURNAL`, `PICKUP_KEY_VOLUME`, project name and `PICKUP_PORT` with separate synthetic resources.
3. Run `docker compose up -d` in the deployment directory. Check both containers stay up, custody has no network, and only the launcher publishes a loopback port. Check `tailscale serve status` before assigning an unused HTTPS root with `tailscale serve --bg http://127.0.0.1:8879`. Existing launcher deployments reuse that route.
4. Set the broker's optional `pickup_origin` to the same HTTPS origin for new requests. Test the sample on the custodian's device. No Workday deployment is required.
5. To disable browser pickup, stop the pickup Compose project. Leave the external journal and key intact. The manual terminal command remains available. Removing the broker setting only affects new submissions. The previous desktop handler and dedicated SSH authorization are independent and can be retired separately.
