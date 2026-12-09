# Webhook Setup with ngrok (running locally)

Changes made directly in Google Calendar reach the database through **Google push notifications (webhooks)**. Google sends them from its own servers, so they can only reach a **public HTTPS** address, never `http://localhost:8000`. [ngrok](https://ngrok.com/) gives your local API that public address.

```
Google Calendar ──POST──► https://<your-domain>.ngrok-free.app/webhooks/google-calendar
                                   │  (ngrok tunnel)
                                   ▼
                          http://localhost:8000/webhooks/google-calendar  (this API)
```

| Without ngrok | With ngrok |
|---|---|
| Google login, `/events` CRUD → Google + DB: ✅ | ✅ |
| Change in Google Calendar → DB: ❌ only at the next API restart | ✅ automatic, ~5–10 s |

ngrok is only needed for the Google → DB direction. When the API is deployed to a server with its own HTTPS domain, skip ngrok and set `PUBLIC_BASE_URL` to that domain.

---

## 1. Install ngrok

```bash
# macOS
brew install ngrok

# Linux (snap)
sudo snap install ngrok

# Windows (winget)
winget install ngrok.ngrok
```
Other options: https://ngrok.com/download. Check the install with `ngrok version`.

## 2. Create a free account and add the authtoken

1. Sign up at https://dashboard.ngrok.com/signup.
2. Copy your token from https://dashboard.ngrok.com/get-started/your-authtoken.
3. Save it once:
   ```bash
   ngrok config add-authtoken <YOUR_AUTHTOKEN>
   ```

## 3. Get your free static domain (recommended)

Free accounts get **one fixed domain**. Without it, the URL changes on every restart and `.env` would have to be updated each time.

1. Open https://dashboard.ngrok.com/domains.
2. Copy your domain, e.g. `your-name.ngrok-free.app`. Create it first if none is listed.

## 4. Start the tunnel

Start the API first (it listens on port 8000), then in **a separate terminal**, from any folder:

```bash
ngrok http 8000 --url=https://your-name.ngrok-free.app
```

Without a static domain, `ngrok http 8000` also works. Copy the `Forwarding https://…` URL it prints.

Keep this terminal open for as long as you want Google → DB sync.

## 5. Point the API at it

In `.env`:

```dotenv
PUBLIC_BASE_URL=https://your-name.ngrok-free.app
```

No trailing slash. The webhook address becomes `PUBLIC_BASE_URL` + `/webhooks/google-calendar`.

`GOOGLE_REDIRECT_URI` can stay `http://localhost:8000/auth/google/callback`. The login runs in your own browser, so it doesn't need ngrok.

**Restart the API.** At startup it registers the webhook with Google at the new address.

## 6. Connect Google (first time) and verify

1. Open http://localhost:8000/auth/google/login and approve access. The callback JSON must show `"webhook_enabled": true`.
2. Check the status:
   ```bash
   curl -s http://localhost:8000/auth/google/status
   ```
   Expect `"webhook_active": true` and a `webhook_expires_at` about 7 days ahead. The API renews it automatically.
3. Live test:
   - Create or edit an event in Google Calendar (web or phone app).
   - Within ~5–10 s the API log shows:
     ```
     Google notification: channel=… state=exists msg=…
     ```
   - `GET /events` shows the change.
4. To see each request Google sends, open the ngrok inspector at http://127.0.0.1:4040.

## 7. Docker

Run ngrok on the **host** exactly as above. `docker-compose.yaml` publishes the API on host port 8000, so `ngrok http 8000` reaches the container. Set `PUBLIC_BASE_URL` in `.env` before running `docker compose up`.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Log: `PUBLIC_BASE_URL is not an https URL; Google -> DB push sync is disabled` | `PUBLIC_BASE_URL` is empty or starts with `http://`. Set the https ngrok URL and restart. |
| Callback shows `"webhook_enabled": false` | Same as above, or ngrok isn't running. Fix it, then restart the API. The channel is registered at startup. |
| Edits in Google never reach the DB | Is ngrok running and pointing at port 8000? Open http://127.0.0.1:4040: no requests means Google can't reach you. Check that `PUBLIC_BASE_URL` matches the current ngrok URL. |
| ngrok inspector shows `502 Bad Gateway` | ngrok is up but the API isn't running on port 8000 |
| The URL changed after restarting ngrok | Use the static domain (step 3), or update `PUBLIC_BASE_URL` and restart the API |
| `ERR_NGROK_4018` / authentication failed | Run step 2 (`ngrok config add-authtoken …`) |
| `ERR_NGROK_108` / endpoint already online | ngrok is already running elsewhere with the same domain. Stop the other one (`pkill ngrok`). |
| Webhook returns `404`/`403` in the inspector | A notification for an old channel, e.g. after the database was reset. It's harmless: old channels expire on their own within 7 days. |

## Alternatives to ngrok

Any HTTPS tunnel works the same way. Set its URL as `PUBLIC_BASE_URL`:

| Tool | Command |
|---|---|
| Cloudflare Tunnel | `cloudflared tunnel --url http://localhost:8000` |
| localtunnel | `npx localtunnel --port 8000` |
| VS Code port forwarding | Ports panel → Forward 8000 → Visibility **Public** |
