# Soundcheck Inventory

Equipment inventory and loans backed by Google Sheets (inventory and transactions), Google Drive (image uploads), and Google Cloud Storage (image serving).

## Google Cloud setup

Do these steps once when standing up a new project. Order matters.

### 1. Project and gcloud

Create a GCP project in the Console, then:

```bash
gcloud auth login
gcloud config set project PROJECT_ID
gcloud config set run/region us-east1
```

If switching from another account or project, revoke old Application Default Credentials first:

```bash
gcloud auth application-default revoke
```

### 2. Enable APIs

```bash
gcloud services enable run.googleapis.com storage.googleapis.com
```

In Console → **APIs & Services → Library**, also enable **Google Drive API** and **Google Sheets API**.

### 3. Create the spreadsheet, images folder, and GCS bucket

1. Create a Google Sheet with three tabs:
   - **Inventory** — columns listed in [Inventory columns](#inventory-columns). See [`data.example/inventory.csv`](data.example/inventory.csv) for a template.
   - **Transactions** — header row from [Transactions tab](#transactions-tab) (data rows can be empty at first).
   - **Admins** — header row from [Admins tab](#admins-tab), with at least your own kerberos. The site cannot load without this tab.

2. Create a Drive folder for **images** and upload the image files referenced by the inventory sheet (see [`data.example/images/`](data.example/images/)).

3. Create a **Cloud Storage bucket** for serving images (e.g. `soundcheck-images-PROJECT_ID`):
   - Region: same as Cloud Run (e.g. `us-east1`)
   - Enable **Uniform bucket-level access**
   - Grant **Public access** — add principal `allUsers` with role **Storage Object Viewer** (images are public URLs in the UI)

Note the spreadsheet ID, images folder ID, and bucket name.

### 4. Deploy to Cloud Run

First deploy may fail on the build step; it still creates resources (including the default compute service account):

```bash
gcloud run deploy soundcheck --source . --allow-unauthenticated
```

Grant the compute service account build permissions (IAM → edit `PROJECT_NUMBER-compute@developer.gserviceaccount.com`):

- Artifact Registry Writer
- Logs Writer
- Storage Admin

Redeploy:

```bash
gcloud run deploy soundcheck --source . --allow-unauthenticated
```

**Public access** — use `--allow-unauthenticated` on every deploy. The app itself requires an MIT login; Cloud Run's own access control only supports Google accounts. If users see `Forbidden` / “request was not authenticated”, enable **Allow unauthenticated invocations** under Cloud Run → soundcheck → Security, or:

```bash
gcloud run services add-iam-policy-binding soundcheck \
  --member=allUsers \
  --role=roles/run.invoker
```

(Org policies may block `allUsers`; ask an admin if the binding fails.)

### 5. Share data with the service account

The app reads Sheets and Drive as the Cloud Run **service account**, not your user account.

Find that email:

```bash
gcloud run services describe soundcheck \
  --format='value(spec.template.spec.serviceAccountName)'
```

If empty, the default is `PROJECT_NUMBER-compute@developer.gserviceaccount.com` (IAM → Service Accounts).

Share the spreadsheet as **Editor** and the images folder as **Viewer** with that email.

Grant the service account **Storage Object Admin** on the images bucket (bucket → Permissions → Grant access, or):

```bash
gcloud storage buckets add-iam-policy-binding gs://BUCKET_NAME \
  --member="serviceAccount:SERVICE_ACCOUNT_EMAIL" \
  --role="roles/storage.objectAdmin"
```

### 6. Cloud Run environment variables

Console → Cloud Run → soundcheck → **Edit & deploy new revision → Variables & Secrets**:

| Variable | Required | Description |
|----------|----------|-------------|
| `GOOGLE_DRIVE_IMAGES_FOLDER_ID` | yes | Drive folder ID for image uploads |
| `GCS_IMAGES_BUCKET` | yes | GCS bucket name for serving images |
| `GOOGLE_SHEET_ID` | yes | Spreadsheet ID |
| `GOOGLE_SHEET_RANGE` | no | Default `Inventory!A:J` |
| `GOOGLE_TRANSACTIONS_RANGE` | no | Default `Transactions!A:K` |
| `GCS_IMAGES_BASE_URL` | no | Custom base URL for images (e.g. Cloud CDN); default `https://storage.googleapis.com/{bucket}` |
| `GOOGLE_ADMINS_RANGE` | no | Default `Admins!A:B` |
| `PUBLIC_BASE_URL` | yes | Public address, `https://soundcheck.mit.edu`. Used for MIT login and QR codes; visitors on other addresses are redirected here |
| `OIDC_CLIENT_ID` | yes | From MIT IS&T, see [MIT login](#7-mit-login-touchstone) |
| `OIDC_CLIENT_SECRET` | yes | From MIT IS&T. Never commit it |
| `OIDC_ISSUER` | no | Default `https://okta.mit.edu` |
| `OIDC_KERBEROS_CLAIM` | no | Login field holding the kerberos username; default `preferred_username` |
| `CONTACT_EMAIL` | no | Contact address shown in the footer; default `davisama@mit.edu` |
| `SECRET_KEY` | yes | Long random value that signs login cookies. Changing it signs everyone out |

The app refuses to start if a required login variable is missing.

Cloud Run uses Application Default Credentials automatically at runtime; no JSON keys.

### 7. MIT login (Touchstone)

Every page requires an MIT Kerberos login through Touchstone, which runs on Okta and uses OpenID Connect. Apps are registered by IS&T (`touchstone-support@mit.edu`), who provide the client ID and secret. The registered sign-in redirect URI must be exactly:

```
https://soundcheck.mit.edu/auth/callback
```

Logins last 30 days. Signing out ends the Soundcheck login only, not Touchstone.

If a login fails with "MIT did not tell us your kerberos username", the Cloud Run log lists the field names MIT sent. Set `OIDC_KERBEROS_CLAIM` to the right one.

### 8. Local development access (optional)

To run the app on your machine, impersonate the same service account. An admin must grant **your** Google user **Service Account Token Creator** on that service account (service account → Permissions → Grant access, or):

```bash
gcloud iam service-accounts add-iam-policy-binding SERVICE_ACCOUNT_EMAIL \
  --member="user:YOUR_EMAIL@example.com" \
  --role="roles/iam.serviceAccountTokenCreator"
```

Without this, `gcloud auth application-default login --impersonate-service-account=...` fails with `Permission 'iam.serviceAccounts.getAccessToken' denied`.

This is separate from step 5: sharing gives the service account access to data; Token Creator lets you act as that account locally.

---

## Run locally

Complete [Google Cloud setup](#google-cloud-setup) first.

### Install

```bash
conda create -n soundcheck python=3.14
conda activate soundcheck
pip install -r requirements.txt
```

### Environment variables

Set the same IDs as on Cloud Run:

```bash
export GOOGLE_DRIVE_IMAGES_FOLDER_ID=your-images-folder-id
export GCS_IMAGES_BUCKET=your-images-bucket-name
export GOOGLE_SHEET_ID=your-spreadsheet-id
export GOOGLE_SHEET_RANGE='Inventory!A:J'
export GOOGLE_TRANSACTIONS_RANGE='Transactions!A:K'
export DEV_FAKE_USER='kerberos:Full Name'
```

MIT login does not work on `localhost`, so `DEV_FAKE_USER` signs you in as that person instead. Use a kerberos from the Admins tab to test as an admin. It only works with `flask --debug`, and the app refuses to start if it is set on Cloud Run. Actions still write to the sheet in `GOOGLE_SHEET_ID`, so use a copy for testing.

Optional: put exports in a local `localenv.sh` (not committed) and `source localenv.sh` before running.

### Authenticate

Use the Google account that was granted Token Creator in [step 8](#8-local-development-access-optional):

```bash
gcloud auth application-default login \
  --impersonate-service-account=SERVICE_ACCOUNT_EMAIL \
  --scopes=https://www.googleapis.com/auth/drive,https://www.googleapis.com/auth/spreadsheets
```

If scopes or account are wrong, revoke and retry:

```bash
gcloud auth application-default revoke
```

A `403` with `ACCESS_TOKEN_SCOPE_INSUFFICIENT` means re-run the login command with the scopes above.

### Start the app

```bash
conda activate soundcheck
flask --app src/app run --debug
```

Open http://127.0.0.1:5000/

### Run the tests

```bash
python -m unittest discover tests
```

Inventory and transactions are cached after the first load. The inventory and item pages return immediately with a loading spinner and then fetch their data asynchronously, so the first request to a cold-started instance shows something right away. Images are served directly from GCS. After uploading or changing images in Drive, or editing the sheet externally, use **Admin → Refresh inventory** to sync images Drive → GCS and reload data.

---

## Deploy updates

After the initial setup, redeploy with:

```bash
gcloud run deploy soundcheck --source . --allow-unauthenticated
```

Keep `--allow-unauthenticated`; the app handles login itself.

---

## Data layout

```
Google Sheet
  Inventory tab                  # inventory rows
  Transactions tab               # append-only log for all items
  Admins tab                     # who can use the Admin menu
Google Drive images folder/
  {filename}                     # image uploads (source of truth)
GCS bucket/
  {filename}                     # downscaled/recompressed copies served to browsers
  _images-version                # cache-bust marker (refresh timestamp)

data.example/                    # committed template for column layout
  inventory.csv
  images/
```

## Inventory columns

Every column must be present in the header. All columns require a non-empty value on every row.

| Column | Description |
|--------|-------------|
| `item_id` | Unique key (must be unique across all rows) |
| `brand` | Manufacturer (e.g. Shure) |
| `model` | Model name (e.g. SM-58) |
| `number` | Copy number when multiple units share brand/model (use `1` for a single unit). The combination of brand, model, and number must be unique. |
| `serial` | Manufacturer serial on the item (use `n/a` if unknown) |
| `category` | Type (e.g. microphone) |
| `location` | Storage location (e.g. maker space) |
| `shelf` | Shelf within that location (e.g. `2A`) |
| `components` | Semicolon-separated list (e.g. `microphone; XLR cable`) |
| `image` | Filename in the Drive images folder (e.g. `sm58.png`) |

**Display name** (shown in the UI, not stored in the sheet):

```
{brand} {model} #{number}
```

**Location label** (shown on item pages and QR stickers, not stored in the sheet):

```
{location} / {shelf}
```

## Transactions tab

All items share one append-only log on the **Transactions** tab. Rows are appended at the bottom in chronological order; per-item history is shown oldest first on the item page.

Timestamps are stored in UTC as `YYYY-MM-DD HH:MM:SS`; the item page shows them in US Eastern time. Dates use `YYYY-MM-DD`, and "today" is the US Eastern date.

| Column | Description |
|--------|-------------|
| `item_id` | Item this row belongs to |
| `timestamp` | Required on every row |
| `action` | `checkout`, `checkin`, `change_condition`, `reserve`, `cancel_reservation` |
| `name` | Person who did the action, from their MIT login (blank on older cancellations) |
| `kerberos` | Kerberos ID when `name` is set |
| `projected_return_date` | Checkout only |
| `condition` | `ok`, `component_missing`, or `problem` (checkin, change_condition) |
| `condition_description` | Required when `condition` is not `ok` |
| `reservation_id` | Set by the app on `reserve`; referenced on `cancel_reservation` |
| `reserve_start` | Reservation start date |
| `reserve_end` | Reservation end date |

**Derived state** (replay rows in sheet order, once per item):

- **Custody:** `checkout` checks out; `checkin` returns to available.
- **Condition:** Updated on `checkin` and `change_condition` (allowed while checked out).
- **Reservations:** `reserve` adds; `cancel_reservation` removes. Only reservations with `reserve_end` on or after today are active (past reservations are ignored). Checkout is allowed during your own reservation (matching kerberos), but the checkout period (today through projected return) cannot overlap any other active reservation.
- **Checkout limit:** the projected return can be at most 30 days after today (`MAX_CHECKOUT_DAYS` in [`transactions.py`](src/transactions.py)). To keep an item longer, check it in and then out again.

Each transaction append writes **one row** via the Sheets API (`values.append`); the app does not rewrite the whole tab. Concurrent appends use per-item locks in the app (single-server).

## Admins tab

| Column | Description |
|--------|-------------|
| `kerberos` | Kerberos ID of an admin |
| `name` | For people reading the sheet; not used by the app |

The list is read with the other tabs and kept in memory. After changing it, redeploy or have an existing admin run **Admin → Refresh inventory**.

## Using the app

**Item operations** — Open an item from the inventory list to check out, check in, change condition, reserve, or cancel a reservation. Each action appends a row to the Transactions tab with the name and kerberos of whoever is logged in. Anyone can check in an item or cancel a reservation.

**Finding items by status** — The Status menu above the inventory table shows items that are Available, Checked out, Overdue, Reserved (now or later), Needs attention (component missing or problem), or Mine (checked out or reserved by you). It combines with search, category and location, and the selection is part of the page address, so `/?status=overdue` can be bookmarked or shared.

**Admin** (inventory page → Admin menu, shown only to people in the [Admins tab](#admins-tab)):

- **Refresh inventory** — sync images from Drive to GCS, reload both sheet tabs, and update image URLs (use after external sheet or image changes). Only images whose Drive source changed are re-processed, so refreshes are fast when most images are unchanged. Progress streams to a live progress bar in the browser instead of blocking on a single request.
- **Print QR codes** — print 1.5″ × 1.5″ stickers (name, location, components, QR link). Items are listed newest-first.

**Adding items** — Add a row to the inventory tab and upload the image to the Drive folder, then **Admin → Refresh inventory**.

**Changing images** — Replace the file in the Drive folder (same filename is fine), then **Admin → Refresh inventory**. All image URLs share a `?v=` query param set to the refresh timestamp (stored in GCS as `_images-version`), so browsers fetch updated images after a refresh.

## Image optimization

On **Admin → Refresh inventory**, each image is downscaled and recompressed before it is stored in GCS (via [Pillow](https://python-pillow.org/)):

- Longest edge capped at 1600px (smaller images are left as-is).
- JPEGs re-encoded at quality 80; PNGs re-optimized. The original format and filename are preserved, so the sheet `image` column and public URLs never change.
- Formats Pillow cannot process (e.g. SVG) and any result that would be larger than the original are uploaded unchanged.

To decide what to re-upload, the app compares the Drive file's MD5 against the source MD5 recorded on the GCS object's metadata (not the recompressed bytes), skipping images whose Drive source is unchanged. Bumping `PROCESSOR_VERSION` in [`imaging.py`](src/imaging.py) forces every image to be reprocessed on the next refresh.
