# Plan: Restrict Soundcheck to MIT Kerberos accounts (Touchstone SSO)

Status: deployed to Cloud Run and live at https://soundcheck.mit.edu. Last updated 2026-12-22.

## Goal

- Every page except `robots.txt` and static files requires an MIT login. Anyone not logged in goes straight to MIT Touchstone (`okta.mit.edu`), then comes back to the page they asked for. This includes item pages opened by scanning a QR sticker.
- Any active MIT Kerberos account can use the site.
- The checkout, check-in, change-condition and reserve forms no longer ask for name and kerberos. The server takes both from the login, so the Transactions log records who actually did each operation.
- Anyone can check an item in or cancel a reservation. The log records who did it.
- Admins are listed in a new **Admins** tab of the Google Sheet. Only admins see the Admin menu, and only admins can use the `/admin/*` pages.

## Decisions (settled)

| Topic | Decision |
|---|---|
| Hostname | Already `soundcheck.mit.edu`. No DNS work needed, and existing QR stickers keep working. |
| Who can log in | Any MIT Kerberos account |
| Check-in / cancel reservation | Anyone logged in can do them. The row records who did it. |
| Admins | Listed in an `Admins` tab of the existing Google Sheet. No timed re-reading; redeploy after adding an admin. |
| Staging | None. Test locally with a fake user, then test the real login in production right after deploying. |
| Protocol | OpenID Connect (OIDC) through Touchstone/Okta only. No SAML code or fallback. |
| Secrets / config | Environment variables on the Cloud Run service, as today |

## Background: MIT's SSO today

- Touchstone, MIT's web single sign-on, now runs on **Okta** (login page at `okta.mit.edu`). New apps are set up on the Okta platform.
- Apps are registered by **Touchstone support** (`touchstone-support@mit.edu`). There is no self-service portal, and the old `oidc.mit.edu` pilot has been shut down.
- Okta supports OpenID Connect, the current recommended standard. For a Python app on Cloud Run it needs only a client ID and secret and one Python library (`Authlib`). There are no certificates to manage and no native libraries to add.

## Part 1: MIT IS&T registration (done)

- OIDC is available, and the client ID and secret have been received.
- Discovery document: `https://okta.mit.edu/.well-known/openid-configuration` (checked 2026-12-22). The issuer is `https://okta.mit.edu`.
- IS&T does not register `localhost` addresses, so local development uses a fake user (§2.7).

Confirm before deploying:
- The registered sign-in redirect URI is exactly `https://soundcheck.mit.edu/auth/callback`.
- Which claim carries the kerberos username. The code will assume `preferred_username`, which MIT's discovery document lists as supported. Its format (`user` or `user@mit.edu`) is unconfirmed, so the code accepts both.

## Part 2: Changes to Soundcheck

### 2.1 Configuration

New Cloud Run environment variables, added alongside the existing ones:

| Variable | Required | Notes |
|---|---|---|
| `OIDC_CLIENT_ID` | yes | From IS&T |
| `OIDC_CLIENT_SECRET` | yes | From IS&T. Never commit it. |
| `PUBLIC_BASE_URL` | yes, for login | Set to `https://soundcheck.mit.edu`. See below. |
| `OIDC_ISSUER` | no | Default `https://okta.mit.edu` |
| `OIDC_KERBEROS_CLAIM` | no | Default `preferred_username` |
| `GOOGLE_ADMINS_RANGE` | no | Default `Admins!A:B` |

**`PUBLIC_BASE_URL`:** today it is optional. If unset, the app uses whatever address the visitor's request came in on ([app.py:75](../src/app.py)). That is fine for QR codes but not for login, because Okta accepts only the one registered callback address. Someone arriving through the `*.run.app` address would be refused. So set it explicitly, build the callback from it, and redirect page requests on any other hostname to it before login starts.

**`SECRET_KEY`** is already set on Cloud Run. Make the app refuse to start without it outside debug mode, instead of falling back to `"dev-secret-key"` ([app.py:40](../src/app.py)). With that fallback, anyone could forge a login session.

New dependencies: `Authlib` and `requests`.

### 2.2 Authentication flow

1. A `before_request` hook checks every request. If no one is logged in and the path isn't one of `/static/*`, `/robots.txt`, `/login`, `/auth/callback`, `/logout` or `/signed-out`:
   - **Normal page request:** remember the requested path, then redirect to `/login`, which sends the browser to Okta.
   - **Background `fetch` request** (`item-loader.js`, `list.js`, `refresh-inventory.js`): return **401 JSON** instead of a redirect, because `fetch` can't follow a redirect to Okta. The JS reloads the page when it gets a 401, and the reload goes through login.
   - **Form submission with an expired session:** the submission is lost. After login, return to the item page, not to the form's POST-only address.
2. **`/auth/callback`:** Authlib exchanges the code for tokens and validates the ID token (signature, issuer, audience, nonce). The app then reads kerberos, name and email from Okta's `userinfo` endpoint, because Okta can leave profile details out of the ID token in this flow.
   - If the kerberos claim is missing, show an error page and log the claim names received (not their values), so a wrong claim name is quick to diagnose.
   - Kerberos: if the value looks like `user@mit.edu`, strip the domain. Reject any domain other than `mit.edu`.
   - Store `{kerberos, name, email}` in the Flask session (a signed cookie). Nothing is kept on the server, which suits Cloud Run's stateless instances and cold starts.
   - Redirect to the remembered path. Accept **relative paths only**, so the login can't be used to send people to other sites.
3. **Sign-out:** see §2.2a.
4. **Session cookie:** `Secure` (except in local debug mode, which uses plain HTTP), `HttpOnly`, `SameSite=Lax`, lasting about 30 days, so people scanning QR codes aren't sent to login every time. When the app session expires, Okta's own session usually lets the user through without typing anything.
5. **Proxy fix:** one line of code in `app.py`, with nothing to configure in Cloud Run: `app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=1)`. `ProxyFix` ships with Flask's Werkzeug dependency. Cloud Run handles HTTPS and forwards plain HTTP to the app, along with an `X-Forwarded-Proto` header giving the original scheme. This line makes Flask trust that header, so the addresses it builds start with `https://`.

### 2.2a Sign-out experience

Soundcheck is used mostly on people's own phones, so sign-out is designed for that: rare, and only out of Soundcheck. Because login sessions last 30 days, most people will never sign out at all.

**Sign out of Soundcheck only, not Touchstone.** Ending the Touchstone session on a phone would also sign the user out of Canvas, Atlas and other MIT sites in that browser, and they would have to go through Duo again the next time they open any of them. That's surprising and annoying for a personal device.

1. A low-key **Sign out** link sits in the header next to "Signed in as Name (kerberos)". It is a small POST form rather than a plain link, so a prefetch or a stray link can't sign people out.
2. `/logout` clears the Flask session and redirects to `/signed-out`.
3. `/signed-out` is a separate **public** page, not the index page. The index requires login, so sending people there would bounce them straight back to Touchstone, which would usually log them in again silently and make "Sign out" look broken. The page uses the site's normal layout and shows:
   - Heading: "You've signed out of Soundcheck."
   - A **Sign in again** button that goes to `/login` and then back to the inventory page.
   - If someone who is still logged in opens `/signed-out`, for example from history, redirect them to the inventory page.

Expected behaviour: "Sign in again" usually goes through **without a password prompt**, because Touchstone still remembers the user. On a personal phone that's what people want.

### 2.3 Forms and transactions

- Remove the `name` and `kerberos` inputs from the four forms in `templates/_item_content.html`.
- In the four POST handlers in `app.py`, take `name` and `kerberos` from the session instead of `request.form`, and ignore those fields if a form sends them.
- **Check-in:** anyone may do it. The row's `name`/`kerberos` is the person who checked the item in, who may not be the borrower. The borrower stays visible on the earlier `checkout` row. The pre-filled borrower kerberos on the check-in form goes away.
- **Cancel reservation:** anyone may do it. The `cancel_reservation` row records who cancelled. Today the handler writes neither `name` nor `kerberos`, so add both and show them in the item history. Existing cancel rows have them blank, so don't make them required when reading the sheet.
- **Reserve and checkout:** the rule "checkout is allowed during your own reservation" now matches on the logged-in kerberos, which is more reliable than a typed one.
- Header (`templates/base.html`): "Signed in as Name (kerberos) · Sign out".
- Email: no new sheet column. For MIT accounts the email is almost always `kerberos@mit.edu`. The email from the login is kept in the session in case it's needed later, for example for reminder emails.

### 2.4 Admins tab

- Add a tab named **`Admins`** to the existing spreadsheet with a header row `kerberos | name`. The `name` column is just for people reading the sheet; the app checks only `kerberos`.
- `repository.py` loads it the same way as the Inventory and Transactions tabs. Kerberos values are matched case-insensitively with spaces trimmed.
- **Caching:** the list is read together with the other two tabs and kept in memory, with no timed re-reading. After adding or removing an admin, redeploy. **Admin → Refresh inventory** also picks up the change, since it reloads all the sheet data.
- **Enforcement:**
  - `/api/inventory` returns an `is_admin` flag. The Admin menu starts hidden, and `list.js` shows it only when the flag is true. Checking in the page template instead would make the index page wait for the Google Sheet on a cold start, undoing the instant loading screen.
  - `/admin/refresh-inventory` and `/admin/print-qr` **check admin status on the server** and return 403 to non-admins. Hiding the menu alone is not protection.
- **Create the tab before deploying,** with at least your own kerberos in it. All tabs are read in one request, so a missing `Admins` tab would make the whole inventory fail to load. A tab with only a header row means nobody is an admin.
- The service account already has Editor access to the spreadsheet, so no sharing changes are needed.

### 2.5 Things that stay public on purpose

- **Item images** are served from the public GCS bucket. Their URLs are hard to guess, but anyone who has one can view the image. That's fine for equipment photos.
- **Cloud Run** stays `--allow-unauthenticated`. The app enforces login itself; Cloud Run's own access control works only with Google accounts.

### 2.6 README updates

- New section: "Touchstone (OIDC) setup". Summarize Part 1, the environment variables and the fake user for local development.
- Add the new variables to the environment variable table.
- Document the `Admins` tab next to the Inventory and Transactions tabs.
- Remove the `name`/`kerberos` "typed by user" wording from "Using the app".

### 2.7 Local development

IS&T does not allow `localhost`, so local runs skip Touchstone:

- `DEV_FAKE_USER="kerberos:Full Name"` signs you in as that user. Put it in `localenv.sh`. Use a kerberos that is in the Admins tab to test as an admin, and any other value to test as a regular user.
- Safety: it works only with `flask --debug`. The app refuses to start if it is set without debug mode, or on Cloud Run (detected by the `K_SERVICE` variable Cloud Run always sets).
- `/login` signs the fake user in and `/logout` signs them out, so the redirects, sign-out page and expired-session handling can all be tested locally.
- Local runs still write to whichever Google Sheet `GOOGLE_SHEET_ID` points to. Use a copy of the sheet for testing if you don't want test rows in the real log.
- Not covered locally: the real exchange with Okta. Test the callback code with simulated Okta responses.

### 2.8 Rollout (no staging)

The real Touchstone login can only be tested on `soundcheck.mit.edu`, so the first real login happens in production. Deploy at a quiet time and have the rollback ready.

1. Add the `Admins` tab to the sheet with your kerberos.
2. Implement, then test locally with the fake user:
   - Open an item link while signed out: you come back to that item after login.
   - Each form records the logged-in user. Check-in and cancel work for someone other than the borrower or reserver.
   - A non-admin sees no Admin menu and gets 403 at `/admin/*`. An admin sees the menu, and Refresh and Print QR work.
   - With an expired session, the background fetch gets a 401 and the page reloads.
   - Signing out lands on `/signed-out`, and "Sign in again" returns to the inventory page.
3. Note the name of the current Cloud Run revision, for rollback.
4. Set `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and `PUBLIC_BASE_URL` on Cloud Run, then deploy.
5. Test on the live site straight away:
   - Log in for real, and check that the header shows the right name and kerberos.
   - Scan a printed QR sticker with a phone that isn't logged in.
   - Open the `*.run.app` address: it redirects to `soundcheck.mit.edu`.
   - Sign out and back in.
6. **If something breaks:** in Cloud Run → Revisions, send all traffic back to the revision from step 3. That version is open access. After fixing the problem and deploying again, move traffic to the new revision, because a rollback pins traffic to the old one.

## Sources

- [Touchstone powered by Okta (IS&T)](https://logios.mit.edu/confluence/display/istcontrib/Touchstone+powered+by+Okta)
- [IS&T Touchstone service page](https://ist.mit.edu/touchstone)
- [Touchstone FAQ](https://logios.mit.edu/confluence/display/istcontrib/Touchstone+FAQ)
- [MIT Open Learning: Touchstone how-to](https://pe.ol.mit.edu/handbook/how-to/touchstone/)
- [Petrock](https://petrock.mit.edu/about) (notes that the `oidc.mit.edu` pilot was decommissioned)
