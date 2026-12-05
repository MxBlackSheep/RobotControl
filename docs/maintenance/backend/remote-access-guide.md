# Remote access (Cloudflare Tunnel)

RobotControl is used remotely through a Cloudflare Tunnel (`cloudflared`) from the lab's
N100 computer. This guide covers what the tunnel changes, how to configure it and what a
remote session can do.

## What a remote session can do

A request is local only from a browser on the RobotControl computer itself (loopback, no
proxy headers). Everything through the tunnel is remote, by design.

| Remote sessions can | Only on the RobotControl computer |
| --- | --- |
| Overview, robot status, recovery state | Recovery and Resume actions |
| Read schedules, history, calendar | Create, edit, delete schedules; Methods |
| Camera live view and recordings | Create a backup; Restore for non-admins |
| Tables, stored procedures, Data retrieval | Operations, Manage packages, Database settings |
| Logs (admins: RobotControl logs) | Tip tracking and Cytomat edits, HxRun maintenance mode |

Pages list the sections they hide from remote sessions ("On the RobotControl computer
only: …"). The rule lives in `get_connection_context` (`backend/api/dependencies.py`):
a loopback peer carrying `cf-connecting-ip`, `cf-ray`, `true-client-ip`, `x-real-ip`,
`forwarded` or a non-loopback `X-Forwarded-For` entry is remote.

## Tunnel configuration

- Run `cloudflared` as a Windows service on the RobotControl computer
  (`cloudflared service install <token>`), so the tunnel survives sign-out and restarts.
- Add a public hostname to the tunnel and point it at `http://localhost:8006`, the
  dedicated loopback tunnel entrance. If RobotControl is launched with `--tunnel-port`,
  use that port. Use the same hostname for the page and API so both share one origin.
- WebSockets: on (Network settings). Live view uses `wss://<host>/api/camera/streaming/video/…`.
- Cache: add a Cache Rule "Bypass cache" for `/api/*`. Hashed files under `/assets/` are
  immutable and cache safely; `index.html` is sent `no-cache`.
- Put **Cloudflare Access** in front of the hostname. RobotControl checks the signed
  Cloudflare identity and applies its own account and permission rules.
- Security level / Bot Fight Mode: exempt `/api/*` from browser challenges (a WAF skip rule).
  A challenge page answers API calls with HTML 403; the app treats that as a connection
  problem and keeps the sign-in, but the request still fails.

## Deploy Cloudflare Access and the Worker

Use two hostnames in the same Cloudflare account. For example, `robot.example.com` is
the tunnel hostname and `access.example.com` is the Worker's custom domain.

1. In **Zero Trust → Access controls → Policies → Rule groups**, create a dedicated
   group for RobotControl remote users. Use individual email Include rules for approved
   members. Keep the group's UUID and the Cloudflare account ID. If needed, find the
   UUID in the response from the [List Access groups API](https://developers.cloudflare.com/api/resources/zero_trust/subresources/access/subresources/groups/methods/list/).
   Create an account-scoped API token with **Access: Groups Write** so the Worker can
   read and update that group's email list. [Cloudflare rule groups](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/groups/)
2. In **Zero Trust → Access controls → Applications**, create a self-hosted application
   for the entire tunnel hostname. Add an Allow policy whose Include rule selects the
   dedicated group. Enable the lab's identity provider or one-time PIN. Record this
   application's **Application Audience (AUD) Tag** from **Additional settings**.
   [Cloudflare self-hosted applications](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/)
3. Create a second self-hosted application for the Worker hostname with paths `/approve`
   and `/approve/*` on the same application. Allow only the owner's email and record its
   separate AUD tag. The Worker checks the owner email and audience on approval requests.
   Keep the rest of the Worker hostname public so visitors can load the request form
   and RobotControl can reach the key-protected change feed. [Cloudflare Worker Access](https://developers.cloudflare.com/workers/configuration/cloudflare-access/)
4. In **Turnstile**, create a widget for the Worker hostname. Record its site key and
   secret. The Worker checks that each public request's Turnstile token came from this
   hostname. [Cloudflare Turnstile widgets](https://developers.cloudflare.com/turnstile/get-started/widget-management/dashboard/)
5. From the RobotControl checkout, sign in to Wrangler and create the D1 database.

   ```powershell
   Set-Location access_worker
   npx wrangler login
   npx wrangler d1 create robotcontrol-access
   ```

   Set `database_name` and `database_id` in `wrangler.toml` to the returned name and
   UUID. Keep the `DB` binding, `APPROVALS` Durable Object binding and migration, and
   `ASSETS` configuration. Fill `[vars]` with these values. [Cloudflare D1 setup](https://developers.cloudflare.com/d1/get-started/)

   | Variable | Value |
   | --- | --- |
   | `TEAM_DOMAIN` | Your `team.cloudflareaccess.com` domain, without `https://` |
   | `OWNER_AUDIENCE` | AUD tag for the Worker approval application |
   | `OWNER_EMAIL` | Email allowed to approve and remove members |
   | `ACCOUNT_ID` | Cloudflare account ID |
   | `GROUP_ID` | UUID of the dedicated remote-user group |
   | `TURNSTILE_SITE_KEY` | Public site key for the Worker hostname |
   | `ROBOTCONTROL_URL` | HTTPS origin of the tunnel, for example `https://robot.example.com` |

   Add a custom domain route to `wrangler.toml` using your Worker hostname.
   [Cloudflare Worker custom domains](https://developers.cloudflare.com/workers/configuration/routing/custom-domains/)

   ```toml
   [[routes]]
   pattern = "access.example.com"
   custom_domain = true
   ```

6. Apply the checked-in schema to the remote D1 database. Set the secrets and deploy.
   At the prompts, enter a generated high-entropy shared key for `ROBOTCONTROL_KEY`,
   the Turnstile secret for `TURNSTILE_SECRET`, and the account API token for
   `ACCESS_API_TOKEN`. Wrangler may offer to create the Worker when you set its first
   secret. [Cloudflare Wrangler commands](https://developers.cloudflare.com/workers/wrangler/commands/workers/#secret-put)

   ```powershell
   npx wrangler d1 execute robotcontrol-access --remote --file=./schema.sql
   npx wrangler secret put ROBOTCONTROL_KEY
   npx wrangler secret put TURNSTILE_SECRET
   npx wrangler secret put ACCESS_API_TOKEN
   npx wrangler deploy
   ```

7. On the RobotControl workstation, sign in as an administrator and open **Admin →
   Settings → Access from home**. Save the **Team domain**, the tunnel application's
   AUD tag as **Application audience**, the Worker's HTTPS origin as **Worker address**,
   and the same `ROBOTCONTROL_KEY` as **Worker key**.
   [Cloudflare application audience](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/#get-your-aud-tag)
8. From a remote browser, open the Worker root and submit a request with a test email.
   Confirm that the test email cannot open the tunnel yet, and that it cannot open
   `/approve`. Sign in as the owner at `/approve`, approve the test request, then
   use the test email to sign in through the tunnel.

## Limits to know

- Cloudflare returns error 524 when the origin exceeds its proxy read timeout. Backup creation and package
  upload are local-only. Administrators can restore remotely, but a restore can take up to
  10 minutes: through the tunnel the page then reports "Restore outcome unknown" while the
  server continues. Run restores on the RobotControl computer.
  [Cloudflare error 524](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-524/)
- Uploads through Cloudflare are limited to 100 MB per request.
- Remote sign-in uses a Cloudflare Access session. Password sign-in is available on the
  workstation. Replacing `data/config/token-secrets.json` invalidates local password sessions.
- The packaged app does not publish `/docs`, `/openapi.json`, source maps or the bundle
  report. Development builds keep `/docs`; run `npm --prefix frontend run build -- --sourcemap` for a build with source maps,
  or run `npm --prefix frontend run bundle-analyze` for the bundle report. Never package
  such a build.

## Troubleshooting

| Symptom | Cause and action |
| --- | --- |
| Status bar: "Connection to RobotControl lost · retrying" | Requests fail without a RobotControl answer (tunnel down, 52x, offline). Check `cloudflared` service status and the computer's network. Clears on the next successful request. |
| Sign-in says "The connection to RobotControl was interrupted (530)" | Tunnel not connected (Cloudflare 1033/530). Restart the `cloudflared` service. |
| Sign-in says "(403)" | A Cloudflare challenge or Access policy blocked the API call. Add the WAF skip rule or sign in to Access again (reload the page). |
| "Sign-in database is missing" | Follow the [offline restore instructions](sqlite-safety-maintenance-guide.md#offline-restore) on the workstation. |
| Live view stops after a few seconds | WebSockets disabled on the hostname, or the connection is too slow; see the camera guide. |
| A page shows "This page could not load" | Its file failed to download (connection drop, or the server was upgraded while the page was open). Reload. |
