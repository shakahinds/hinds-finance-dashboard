# 012: The dashboard as an iPhone app

Issue: #12 · Status: Draft · Planner model: Claude Fable 5.2

## Goal

Shaka and Candy open the dashboard from an icon on the iPhone home screen, full
screen like an app, from anywhere, while every number stays on the Mac mini.
This first deliverable makes the existing page installable and safe to use that
way: a home-screen icon and name, a header that fits a phone, a session cookie
and cache rules suited to HTTPS, and a sign-in gate that comes back after the
app has sat in the background.

## Recommendation: a home-screen web app over Tailscale Serve

The phone needs two things: a way to reach the Mac, and something to show.

### How the phone reaches the Mac

| Option | Verdict |
|---|---|
| **Tailscale Serve** (tailnet only): the Mac's Tailscale daemon terminates HTTPS on the Mac's `*.ts.net` name and proxies to `127.0.0.1:8010` | **Use this.** Works from anywhere, encrypted end to end between the phone and the Mac, a real certificate (so the cookie can be `Secure` and iOS trusts the page), and the server keeps listening on loopback only. A lost phone is cut off by removing it from the tailnet. |
| Bind the server to the home Wi-Fi (`0.0.0.0`) | No. Plain HTTP, home only, and every guest and gadget on the Wi-Fi can reach the login page. A self-signed certificate would need a trust profile on each phone. |
| Tailscale Funnel, Cloudflare Tunnel, or a forwarded router port | No. Each puts the login page on the public internet, which contradicts the local-only brief. |
| Host a copy in the cloud | No. The data must stay on the Mac. |

Serve is already set up. `tailscale serve status` on the Mac on 2026-12-10
reports one tailnet-only HTTPS proxy to `http://127.0.0.1:8010`, Funnel is off,
and the tailnet has iOS devices on it. So the page can already be opened in
Safari on a phone that has Tailscale on. Rendered at iPhone size on the demo
data (393 px wide, in Chromium emulating an iPhone 15, not on a real phone), it
works but is not an app:

- There is no manifest or icon (`/manifest.webmanifest` and
  `/apple-touch-icon.png` return 404), so the home screen gets a generic tile.
- The sticky header stacks the six tabs vertically and is 290 px tall, a third
  of the screen, on every tab.
- The Investments tab scrolls sideways (448 px of content in a 393 px page).
- Between 7 and 35 fields per tab, and the username box, use text under 16 px,
  which makes iOS zoom the page when one is tapped.
- The session cookie has no `Secure` attribute over HTTPS, and API responses
  carry no cache rule.
- The 5-minute idle logout runs on page timers, which iOS freezes in the
  background, so the last screen is still showing when the app is reopened.

### What the phone shows

| | Home-screen web app (recommended) | WebView wrapper (Swift shell around the same page) | Native SwiftUI client on the same API |
|---|---|---|---|
| Cost | $0 | $99 a year (Apple Developer Program) | $99 a year |
| Getting it on the phones | Safari, Share, Add to Home Screen, once per phone | TestFlight; each build stops working after 90 days, so a rebuild and upload at least quarterly. Without the program, a reinstall from Xcode every 7 days. The App Store is not realistic: guideline 4.2 rejects repackaged websites, and a reviewer cannot sign in to a server on a private tailnet. | Same as the wrapper |
| Build effort | Small: this spec | Medium: an Xcode project, signing, a release routine. The Mac has only the command-line tools, so Xcode first. | Large: rebuild six tabs and the charts in Swift against 37 endpoints, then build every later feature twice |
| Fits this pipeline | Yes: Python tests, one page | Partly: the shell needs macOS CI and a simulator | No: a second codebase the Python tests and the verifier cannot reach |
| Updates | Restart the server; the phone gets the new page | Page: same. Shell: new TestFlight build. | New TestFlight build for every change |
| Offline | No. Needs the Mac awake and Tailscale on. | No | Only by keeping financial data on the phone |
| Data on the phone | No financial data stored once this spec ships: figures exist only in the open page, and the session behind the cookie ends after 5 idle minutes. The PIN sits in the iOS keychain if the person lets iOS save it. | Same | A cache of balances unless built not to |
| Face ID | iOS password autofill fills the username and PIN after Face ID. A passkey is a follow-up. | App lock with Face ID | App lock with Face ID |
| Cover in the app switcher | Best effort only | Yes | Yes |

A home-screen web app costs nothing, needs no Apple account, ships through the
pipeline as it stands, and stores no financial data on the phone. What it gives
up is a guaranteed privacy cover in the app switcher, a Face ID app lock, and
offline use. The first two are the only reasons to pay for a wrapper later, and
a wrapper would show this same page, so none of this work is lost. Offline
viewing would mean keeping the family's balances on a phone, which the brief
rules out. A native client is not worth a second codebase for two users.

## Non-goals

- No native app, Xcode project, Apple Developer Program, TestFlight, or App
  Store listing.
- No service worker, no offline use, no push notifications, and no financial
  data stored on the phone.
- No full phone layout. Tables stay tables, and charts, forms, and the login
  box keep their design. That is issue #8; this spec changes only the header,
  sideways overflow, and field text size at phone width.
- No Face ID or passkey sign-in. Username and PIN stay the only sign-in.
- No change to the idle timeout (5 minutes), the session lifetime (14 days),
  the bind address (`127.0.0.1`), or the port. `tests/test_idle_timeout.py`
  passes unchanged.
- No change to CORS, login throttling, the `/docs` pages, or where Chart.js
  loads from. Those are follow-ups below.
- Agents do not run `tailscale` commands that change the Mac's Serve
  configuration, and do not touch port 8010. Phone setup is the owner's.
- No browser test tooling and no new Python dependencies.

## Acceptance criteria

### API (stage 3 writes the acceptance tests for these)

"Without a session" means a client that has not logged in and sends no cookie.

1. **Given** no session, **when** `GET /manifest.webmanifest` is requested,
   **then** the status is 200, `Content-Type` starts with
   `application/manifest+json`, and the body is JSON with exactly these values:
   `name` `"Hinds Finance Dashboard"`, `short_name` `"Finance"`, `id` `"/"`,
   `start_url` `"/"`, `scope` `"/"`, `display` `"standalone"`,
   `background_color` `"#121214"`, `theme_color` `"#121214"`.
2. **Given** the same manifest, **then** `icons` contains an entry with `src`
   `"/icons/icon-192.png"`, `sizes` `"192x192"`, `type` `"image/png"`, and an
   entry with `src` `"/icons/icon-512.png"`, `sizes` `"512x512"`, `type`
   `"image/png"`.
3. **Given** no session, **when** each of `/apple-touch-icon.png`,
   `/icons/icon-192.png`, and `/icons/icon-512.png` is requested, **then** the
   status is 200, `Content-Type` is `image/png`, and the body is a PNG whose
   width and height are both 180, 192, and 512 pixels respectively.
4. **Given** no session, **when** `GET /` is requested, **then** the HTML
   contains each of these elements with these attribute values:

   | Element | Attributes |
   |---|---|
   | `<link rel="manifest">` | `href="/manifest.webmanifest"` |
   | `<link rel="apple-touch-icon">` | `href="/apple-touch-icon.png"` |
   | `<meta name="apple-mobile-web-app-capable">` | `content="yes"` |
   | `<meta name="apple-mobile-web-app-title">` | `content="Finance"` |
   | `<meta name="apple-mobile-web-app-status-bar-style">` | `content="black-translucent"` |
   | `<meta name="theme-color">` | `content="#121214"` |

5. **Given** the same page, **then** it has exactly one
   `<meta name="viewport">`, and its `content`, split on commas and trimmed,
   includes `width=device-width` and `viewport-fit=cover` and has no
   `user-scalable` or `maximum-scale` entry.
6. **Given** no session, **when** `GET /` is requested, **then** the response
   has the header `Cache-Control: no-cache`.
7. **Given** any request to a path that starts with `/api/`, **then** the
   response has the header `Cache-Control: no-store`. Check at least:
   `GET /api/accounts` and `GET /api/networth` with a session (200),
   `GET /api/accounts` without a session (401), `POST /api/auth/login` with
   the right password (200) and with a wrong one (401),
   `GET /api/does-not-exist` with a session (404), and
   `PATCH /api/transactions/not-a-number` with a session and the JSON body
   `{}` (422).
8. **Given** a login request that carries the header
   `X-Forwarded-Proto: https`, **when** `POST /api/auth/login` succeeds,
   **then** the `Set-Cookie` header for `session_token` has the attributes
   `Secure`, `HttpOnly`, `SameSite=lax`, `Path=/`, and `Max-Age=1209600`
   (attribute names and values compared without regard to case).
9. **Given** a login request with no `X-Forwarded-Proto` header, or with
   `X-Forwarded-Proto: http`, **when** login succeeds, **then** the
   `session_token` cookie has `HttpOnly`, `SameSite=lax`, `Path=/`, and
   `Max-Age=1209600`, and no `Secure` attribute. (Already true; it must stay
   true so that signing in at `http://127.0.0.1:8010` on the Mac keeps
   working.)
10. **Given** no session or a session, **when** `/.env`, `/data/finance.db`,
    `/backend/main.py`, `/icons/`, and `/icons/%2e%2e/%2e%2e/.env` are
    requested, **then** none returns 200. (Already true; it must stay true once
    files are served from disk.)

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a browser set to a 393 × 852 viewport with touch and an iPhone user agent,
on the demo database at port 8112, signed in as `shaka` / `demo`. Criteria 11
to 13 hold at every viewport width up to 600 px.

11. **Given** the phone viewport, **when** the user signs in, **then** the
    header (`.dash-header`) is at most 120 px tall and stays pinned while the
    page scrolls. The six tab buttons sit on one line (all six `.tab-btn`
    elements have the same `offsetTop`), and the ones past the right edge are
    reached by swiping the tab strip sideways.
12. **Given** the phone viewport, **when** each tab is opened (by a tap, or as
    Spending is after sign-in), **then** its button is the active one and lies
    fully inside the viewport (`getBoundingClientRect()` has `left >= 0` and
    `right <= window.innerWidth`).
13. **Given** the phone viewport and the demo data, **when** each of the six
    tabs and the login gate is shown, **then** the page does not scroll
    sideways: `document.documentElement.scrollWidth <=
    document.documentElement.clientWidth`. A table wider than its card scrolls
    inside the card, and every column can be reached. Every visible `input`,
    `select`, and `textarea`, including the two login fields, has a computed
    `font-size` of at least 16 px.
14. **Given** a 1280 × 800 viewport, **then** the header and each tab look the
    same as on `main` (title and six tabs on one row in a header 69 px tall,
    nothing scrolls sideways). Attach a screenshot of the Spending tab from
    `main` and from this branch.
15. **Given** a signed-in page whose session has expired on the server (rewind
    it with `UPDATE sessions SET last_active_at = '2020-01-01T00:00:00'` in the
    demo database), **when** the page is hidden and shown again without any
    tap or key (switch to another browser tab and back), **then** within two
    seconds the login gate is showing and `#app` is not displayed.
16. **Given** a signed-in page with a live session, **when** the page is
    hidden and shown again within five minutes, **then** the user is still
    signed in and no gate appears. While the page stays visible and untouched
    it sends no requests on a timer, so the server's idle clock still runs out
    after five minutes.

### Phone (the owner checks these on an iPhone; no agent can)

These need a real iPhone on the tailnet with Tailscale on. "Phone setup" below
has the steps, including how to check against the demo data before merging.

17. Opening the Mac's `https://….ts.net` address in Safari loads the page with
    no certificate warning, and signing in works.
18. Share, then Add to Home Screen, offers the icon and the name "Finance".
    The icon opens the dashboard full screen with no Safari address bar.
19. In the home-screen app the clock and battery stay readable, the header
    starts below the notch or Dynamic Island, the last card clears the home
    indicator, and the "Signing out soon" banner is not hidden under the
    status bar. Tapping a field does not zoom the page.
20. After the app has been in the background, or the phone locked, for five
    minutes or more, reopening it shows the sign-in gate at once and none of
    the earlier figures, including when Tailscale is off on the phone.
21. Signing in at `http://127.0.0.1:8010` in a browser on the Mac still works
    and stays signed in across tabs.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a logged-in FastAPI `TestClient` on a
  fresh temporary database (user `shaka`, password `test-pin-1234`), and
  `test_db`, which prepares that database. Do not import from `backend.main`
  at module level.
- For a client without a session, or to log in with extra headers, take the
  `test_db` fixture and build a fresh client inside the test:

  ```python
  def test_example(test_db):
      from fastapi.testclient import TestClient
      from backend.main import app

      with TestClient(app) as anon:
          resp = anon.post(
              "/api/auth/login",
              json={"username": "shaka", "password": "test-pin-1234"},
              headers={"X-Forwarded-Proto": "https"},
          )
  ```

- Read the cookie's attributes from `resp.headers["set-cookie"]`. Do not rely
  on the client sending a `Secure` cookie back: the test client talks plain
  http and will hold it back.
- A PNG starts with the eight bytes `\x89PNG\r\n\x1a\n`. Its width and height
  are the big-endian 32-bit integers at bytes 16 to 20 and 20 to 24.
- Parse the page with `html.parser.HTMLParser` and compare attributes, not raw
  strings, because attribute order and spacing are the implementer's choice.
- Today the manifest and icon paths return 404, the head has none of the new
  tags, and no response has a `Cache-Control` header. Assert on status codes
  and header values so each test fails on an assertion.

## API and data changes

No database columns and no migration.

- `GET /manifest.webmanifest` (new, no session needed): the manifest in
  criteria 1 and 2, served as `application/manifest+json`.
- `GET /apple-touch-icon.png`, `GET /icons/icon-192.png`,
  `GET /icons/icon-512.png` (new, no session needed): PNG files committed
  under `frontend/`. iOS fetches the manifest and icons without the session
  cookie, so they must stay outside the session check, and they hold nothing
  about the household beyond the app's name.
- `GET /`: adds `Cache-Control: no-cache`, so the phone revalidates the page
  on each launch (the existing `ETag` still allows a 304). A home-screen app
  has no reload button, so a stale cached page would otherwise outlive a
  deploy.
- Every `/api/` response: adds `Cache-Control: no-store`, including the 401
  the session check returns and error responses, so the phone writes no
  balances to its disk cache.
- `POST /api/auth/login`: the `session_token` cookie gains `Secure` when the
  request's `X-Forwarded-Proto` header is `https` (trimmed, any case), which
  is what Tailscale Serve sends. Nothing else about the cookie or the session
  changes.

## UI changes

No new controls. All in `frontend/index.html`, plus the icon files.

- **Head.** The tags in criteria 4 and 5.
- **Icon.** One simple mark on the page's background colour `#121214`, in the
  dashboard's existing accent or green: square, edge to edge, no transparency,
  no rounded corners (iOS rounds them), with the mark inside the middle 80%.
  The same artwork at 180, 192, and 512 px. Draw it with any local tool and
  commit only the PNG files.
- **Header at 600 px wide and below.** The title and a one-line tab strip that
  scrolls sideways, at most 120 px tall, still sticky. Opening a tab scrolls
  its button into view. Above 600 px nothing changes.
- **Overflow at 600 px wide and below.** Any table wider than its card scrolls
  inside the card. On the demo data only the Investments tab's "Investment
  Accounts" table needs this today.
- **Field text at 600 px wide and below.** Inputs, selects, and textareas use
  at least 16 px text, so iOS does not zoom on focus.
- **Safe areas.** With `viewport-fit=cover` and the translucent status bar the
  page draws under the status bar and the home indicator. The header, the
  login gate, the idle banner, the toast, and the bottom of the page pad
  themselves with `env(safe-area-inset-*)`.
- **Coming back to the foreground.** When the page becomes visible again while
  signed in: if five minutes or more have passed since the last activity, by
  the page's own clock, show the login gate at once, as the idle logout does.
  Otherwise ask the server (`GET /api/auth/me`) and show the gate on a 401,
  and restart the idle timers on success.

## Risks for the reviewer

- **`Secure` must follow the request.** Setting it always would break the Mac,
  because some browsers refuse a `Secure` cookie over plain
  `http://127.0.0.1`. Trusting `X-Forwarded-Proto` is acceptable here: the
  server listens on loopback only, and a client that forges the header changes
  only its own cookie.
- **`no-store` on early exits.** The 401 comes from the session middleware
  before any route runs, and 404, 422, and 500 responses under `/api/` take
  other paths. Each needs the header.
- **Serving files.** Whatever serves the icons must not expose `data/`,
  `.env`, or the source tree, including through `..` or `%2e%2e` segments, and
  must not shadow `/` or `/api/`.
- **No keep-alive.** The foreground check runs only when the page becomes
  visible. A check on a timer would refresh `last_active_at` forever and
  defeat the 5-minute idle logout.
- **Frozen timers.** iOS suspends page timers in the background and the page
  cannot count on them firing at the right moment afterwards. The foreground
  check must compare timestamps, and must work when the Mac cannot be reached.
- **Hiding instead of fixing overflow.** `overflow-x: hidden` on the page
  would satisfy a width check while cutting columns off. Each wide table must
  scroll in its own container. A scrolling ancestor can also break the
  header's `position: sticky`.
- **Zoom.** Disabling zoom in the viewport tag (`user-scalable=no`,
  `maximum-scale=1`) is not an acceptable way to stop focus zoom. Criterion 5
  forbids it.
- **Desktop.** Every phone rule belongs inside a `max-width: 600px` query. The
  safe-area padding must be zero where there are no insets.
- **Icon caching.** iOS copies the icon and name when the app is added. A
  later change shows only after the icon is removed and added again.
- **Live data.** No migration. Sessions that exist at deploy keep working, and
  a phone gets the `Secure` cookie at its next sign-in.

## Phone setup (owner)

Nothing here is built by the pipeline.

1. On each iPhone: install Tailscale, sign in to the family tailnet, and leave
   it connected. The app's VPN On Demand setting can connect it automatically
   by network, for example whenever the phone is away from the home Wi-Fi.
2. On the Mac: `tailscale serve status` should show the tailnet-only proxy to
   `http://127.0.0.1:8010`. If it is ever missing: `tailscale serve --bg 8010`.
3. In Safari on the phone, open the `https://….ts.net` address that command
   prints, sign in once, and let iOS save the password. Then Share, Add to
   Home Screen, leave "Open as Web App" on, Add.
4. To check criteria 17 to 20 on the demo data before merging, point a second
   Serve port at the branch's demo server and remove it afterwards:
   `tailscale serve --bg --https=8443 8112`, open the same address with
   `:8443`, then `tailscale serve --https=8443 off`. An app added from `:8443`
   is separate from the real one; delete it when done.
5. If a phone is lost, remove it from the tailnet in the Tailscale admin
   console. It can no longer reach the Mac.

## Proposed follow-up issues

In the order I would do them. Each is its own pass through the pipeline.

1. **Harden sign-in and the API for tailnet access.** Slow down or lock out
   repeated wrong PINs (there is no limit today), replace the wildcard CORS
   rule with same-origin, put `/docs`, `/openapi.json`, and `/redoc` behind
   the session, and add a content security policy and no-framing headers.
   Serve is already live, so this matters now, with or without the phone app.
2. **Serve Chart.js from the Mac.** The page loads whatever version
   `cdn.jsdelivr.net/npm/chart.js` serves that day, with no pin or integrity
   check, into a page showing the family's finances. Commit a pinned copy.
   Needed before follow-up 3.
3. **A "can't reach the Mac" screen.** When Tailscale is off or the Mac is
   asleep, the home-screen app shows a blank error with no reload button. A
   service worker that caches only the page shell, never `/api/`, can show
   "Turn on Tailscale" with a Retry button, and the header gains a reload
   control.
4. **Mobile-friendly layout pass (issue #8, exists).** Tables as stacked rows,
   chart sizes, form layouts, and the login box at phone width. This spec
   covers only the header, overflow, and field text size; #8 can assume them.
5. **Sign in with Face ID (passkey).** Register a passkey per person and
   device, so the phone signs in with Face ID and no typed PIN. Needs a
   credentials table, and ties sign-in to the Mac's `ts.net` name.
6. **Cover the screen when the app goes to the background.** Blur or hide the
   figures when the page is hidden, so the app switcher shows less. Best
   effort in a web app. If this or follow-up 5 proves not good enough on the
   phones, that is the point to reconsider the paid WebView wrapper.

## Open questions for the owner

1. **Web app, no App Store.** Is a home-screen web app acceptable, at $0 and
   with no Apple developer account, given what it lacks: no guaranteed cover
   in the app switcher, Face ID only through password autofill until
   follow-up 5, and no offline use?
2. **Serve is already on.** The Mac already proxies the live dashboard to the
   tailnet. Was that deliberate, and should it stay? Every device on the
   tailnet, and anyone the Mac is shared with, can reach the login page. Do
   you want a Tailscale access rule that limits it to the two of you?
3. **Name and icon.** The home screen label is "Finance", which fits under an
   icon and keeps the family name off the home screen. The icon is left to the
   implementer within the limits above. Do you want a different name or a
   specific icon?
4. **Who checks the phone.** Criteria 17 to 21 need a person with an iPhone.
   Will you check them on the demo data before merging (step 4 of the setup),
   or on the live dashboard after merging?
5. **The Mac's name is public.** Tailscale's HTTPS certificates are logged in
   the public Certificate Transparency record, which includes the Mac's
   machine name and tailnet name (not its address, and it gives no access). If
   the machine name is one you would rather not publish, rename the machine in
   Tailscale; the address changes with it.
6. **What comes next.** I recommend follow-up 1 before any more phone work.
   Do you agree with the order?
