# Google Calendar OAuth 2.0 Setup

This guide creates the Google Cloud project and OAuth client the API needs, then connects a Google account.

## 1. Create a Google Cloud project and enable the Calendar API

With the gcloud CLI:

```bash
gcloud auth login
gcloud projects create <your-project-id> --name="GCal Sync"
gcloud config set project <your-project-id>
gcloud services enable calendar-json.googleapis.com
```

Or in the Console: create a project at https://console.cloud.google.com/projectcreate. Then go to **APIs & Services → Library → Google Calendar API → Enable**.

## 2. Configure the OAuth consent screen (Console only)

Go to **Google Auth Platform → Overview → Get started** (`https://console.cloud.google.com/auth/overview?project=<your-project-id>`).

| Setting | Value |
|---|---|
| App name | any, e.g. `GCal Sync` |
| User support email | your email |
| Audience | **External** |
| Contact email | your email |

Then go to **Data access → Add or remove scopes** and add:

| Scope | Why |
|---|---|
| `openid` | identify the Google user |
| `https://www.googleapis.com/auth/userinfo.email` | read the account e-mail (stored in `google_accounts.email`) |
| `https://www.googleapis.com/auth/calendar.events` | create, read, update and delete events, and register push-notification channels |

### Who can log in
| Publishing status | Who can sign in | Notes |
|---|---|---|
| **Testing** (default) | Only accounts listed under **Audience → Test users** (max 100) | Refresh tokens **expire after 7 days**, after which you must log in again |
| **In production** (**Audience → Publish app**) | Any Google account | Users see "Google hasn't verified this app" and click **Continue**. Unverified apps are limited to 100 users. No 7-day token expiry. |

For evaluation and demos, **publish the app** so reviewers can use their own Gmail. Formal Google verification is not needed.

## 3. Create the OAuth client (Console only)

> The gcloud CLI cannot create this kind of client. `gcloud iam oauth-clients` is for Workforce Identity Federation and does not allow Calendar scopes.

1. Go to **Google Auth Platform → Clients → Create client** (`https://console.cloud.google.com/auth/clients?project=<your-project-id>`).
2. Application type: **Web application**.
3. **Authorized redirect URIs:** `http://localhost:8000/auth/google/callback`. It must match `GOOGLE_REDIRECT_URI` exactly: `http`, `localhost`, no trailing slash.
4. Copy the **Client ID** and **Client secret** into `.env`:

```dotenv
GOOGLE_CLIENT_ID=xxxxxxxx.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-xxxxxxxx
GOOGLE_REDIRECT_URI=http://localhost:8000/auth/google/callback
```

Also generate the two local secrets:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"                               # OAUTH_STATE_SECRET
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # TOKEN_ENCRYPTION_KEY
```

## 4. Public HTTPS URL for push notifications (webhook)

Google only delivers notifications to a public **HTTPS** address.

```bash
ngrok http 8000
# put the https URL into .env:
PUBLIC_BASE_URL=https://xxxx.ngrok-free.app
```

Restart the API after changing `PUBLIC_BASE_URL`. If ngrok gives you a new URL, update `.env` and restart. On startup the channel is re-registered at the new address.

Step-by-step guide (install, free static domain, verification, troubleshooting): [ngrok-setup.md](ngrok-setup.md).

## 5. Connect a Google account

From a **browser**, open `http://localhost:8000/auth/google/login`. Or from Bruno, run **01 Auth → Google Login**, which opens the browser.

1. Choose the Google account.
2. On "Google hasn't verified this app", click **Continue**.
3. Tick the **Calendar** permission and click **Continue**.
4. The callback page returns:

```json
{
  "account_id": "…",
  "email": "you@gmail.com",
  "calendar_id": "primary",
  "webhook_enabled": true,
  "message": "Google Calendar connected. Initial synchronization started."
}
```

Check the connection at any time with `GET /auth/google/status`.

## 6. How OAuth is implemented

| Concern | Implementation |
|---|---|
| Flow | Authorization Code flow, `access_type=offline` + `prompt=consent`, so a refresh token is always issued (`app/lib/google_oauth.py`) |
| CSRF | `state` = `nonce.timestamp.HMAC-SHA256`, verified on callback and valid for 10 minutes (`app/lib/oauth_state.py`) |
| Token storage | Access and refresh tokens are **encrypted with Fernet** (`TOKEN_ENCRYPTION_KEY`) in `google_accounts` (`app/lib/crypto.py`) |
| Access-token expiry | Refreshed automatically 60 s before expiry. If Google still answers `401`, the token is force-refreshed once and the request replayed. A per-account lock prevents parallel refreshes (`app/services/google_auth_service.py`). |
| Revoked access | If the refresh token is rejected (`invalid_grant`), the account is deactivated and the API returns `401 GOOGLE_AUTH_REQUIRED` until you log in again |
| Secrets | Only in environment variables (`.env`, gitignored). `.env.example` has no real values. |

## 7. Troubleshooting

| Error | Cause and fix |
|---|---|
| `Error 400: redirect_uri_mismatch` | The client has no or a different redirect URI. Add exactly `http://localhost:8000/auth/google/callback`. |
| `Access blocked` / `403 access_denied` | The app is in Testing and your account isn't a test user. Add it, or publish the app. |
| Callback says `Invalid OAuth state` | The login link is older than 10 minutes. Start again at `/auth/google/login`. |
| `webhook_enabled: false` | `PUBLIC_BASE_URL` is empty or not https. Start ngrok, set the URL, and restart. |
| `401 GOOGLE_AUTH_REQUIRED` after a week | Testing-mode tokens expire after 7 days. Log in again, or publish the app. |
