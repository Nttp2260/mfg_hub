# MFG-Hub-BE

Django backend shared by small manufacturing apps. Each app lives in `apps/<name>/` and is served under `/api/<name>/`.

| App | Frontend | API prefix |
|---|---|---|
| `accounts` (shared) | sign-in for every app | `/api/accounts/` |
| `executive_mfg_dashboard` | `D:\Project\emd-portal` (EMD Portal) | `/api/emd/` |
| `jit` | `D:\Project\MFG-Hub\MFG-FE\JIT-FE` (JIT Inventory) | `/api/jit/` |

## Sign-in and access
- `POST /api/accounts/login` `{username, password}` → `{token, member}`; then send `Authorization: Token <token>`. `GET /api/accounts/me`, `POST /api/accounts/logout`.
- Login goes to Active Directory (same AD as PMS-PLUS-BE; set `AD_*` in `.env`). An AD user is created on first login with **no access**. Superusers and members marked *local password* sign in with their own password instead.
- Access is **per app**: give a member an *App role* (app, role, production areas) in `/admin/` → Members. No row = no access to that app. Roles: User 1, Staff 2, Supervisor 3, Manager 4, Administrator 99. Superusers are Administrator everywhere.
- In an app's views: `permission_classes = [HasAppRole("<app>", read=RoleLevel.USER, write=RoleLevel.STAFF)]` (`apps/core/permissions.py`); `area_ids(user, "<app>")` gives the areas a member may see.
- **Production areas belong to one app** (`ProductionArea.app`); each app keeps its own list. An app's Administrators manage its areas, members and local accounts from the app itself (EMD Portal: Settings page; API in `apps/accounts/members.py` and `app_settings.py`).
- **executive_mfg_dashboard** (EMD Portal) is split by production area: every upload has an area, members only see uploads of their areas (others answer 404), and pins are per area and month.

## Run (development)
Uses the shared environment `D:\Project\.django-env` (`pip install -r requirements.txt` there).
```bash
D:\Project\.django-env\Scripts\activate
python manage.py migrate
python manage.py createsuperuser   # for /admin/ (fields: username, emp_id, password)
python manage.py runserver 8000    # then the frontend: npm run dev -> http://localhost:5173/emd_portal/
python manage.py test
```
Copy `.env.example` to `.env` and fill in the AD values. Frontends reach the API through their Vite dev proxy
(`/emd_portal/api` → `127.0.0.1:8000/api`, with `X-Forwarded-Prefix`), exactly like IIS, so there is no CORS.
Admin locally: http://localhost:5173/emd_portal/admin/ (or http://127.0.0.1:8000/admin/ directly).

## Deploy (THBPOWARROOM IIS Setup & Deployment Guide)
| App | Path | Backend | Internal port | NSSM service | Cookies |
|---|---|---|---|---|---|
| EMD Portal (Executive Manufacturing Dashboard) | `/emd_portal/` | MFG-Hub-BE (Django) | `20100` | `THB-MFG-Hub-BE` | `mfg_sessionid`, `mfg_csrftoken` |
| Invoice Tracking (CNBU4 shipment status) | `/invoice_tracking/` | MFG-Hub-BE (same service) | `20100` | `THB-MFG-Hub-BE` | (token only) |
| JIT Inventory | `/jit/` | MFG-Hub-BE (same service) | `20100` | `THB-MFG-Hub-BE` | (token only) |

- Folders: `D:\Backend\mfg-hub-be` (this repo), `D:\Backend\.django-env`, `D:\Frontend\EMD Portal` (frontend `dist/`).
- Prefix: **option A** (`config/middleware_prefix.py`, from `X-Forwarded-Prefix`), not `FORCE_SCRIPT_NAME`, because several frontends with different prefixes share this backend.
- `.env` on the server: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=0`, `DJANGO_ALLOWED_HOSTS=thbpowarroom.deltaww.com,thbpowarroom,localhost,127.0.0.1`, `CSRF_TRUSTED_ORIGINS=http://thbpowarroom,https://thbpowarroom,https://thbpowarroom.deltaww.com`, `AD_*`.
- Prepare (3.3): `pip install -r requirements.txt`, `manage.py check`, `migrate`, `collectstatic --noinput`.
- Service (3.4): `deploy\install-service.ps1` (uvicorn `config.asgi:application` on 127.0.0.1:20100).
- Static (3.5): `static\web.config` (with `<clear />`) is in the repo; in IIS add Virtual Directory `static` under `/emd_portal` → `D:\Backend\mfg-hub-be\static`.
- **No `media` Virtual Directory**: uploaded workbooks are only downloaded through the API, which checks role and area.
- Frontend (5.x): emd-portal `npm run build` → `robocopy dist "D:\Frontend\EMD Portal" /MIR`; its `web.config` proxies `/emd_portal/api|admin` to 20100.
- Invoice Tracking: Invoice-Tracking-FE `npm run build` → `robocopy dist "D:\Frontend\Invoice Tracking" /MIR`, an IIS application `/invoice_tracking` on that folder (its `web.config` proxies `api|admin` to 20100), Virtual Directory `static` under it like EMD Portal. Daily Task Scheduler job: `python manage.py prune_invoice_changelog` (change history is kept 180 days). Data is split by production area (`ProductionArea` with app `invoice_tracking`): migration 0003 moves existing data and roles to CNBU4; for a new area, add it in Django admin, then give people that area on the app's Members page. Each area uploads its own file.
- JIT Inventory: JIT-FE `npm run build` → `robocopy dist "D:\Frontend\JIT" /MIR`, an IIS application `/jit` on that folder, Virtual Directory `static` under it like EMD Portal. First time: `python manage.py seed_jit --area BP10_CNBU4` adds the area, shift table and material lists; then set the units per hour of each model in the app's Settings. Part photos are in `media/jit/` and are only served through the API; include `media/` in the backups.
- Updates (6): `deploy-backend.ps1 -App mfg-hub-be -Service THB-MFG-Hub-BE -Python D:\Backend\.django-env\Scripts\python.exe -Django`.

## Settings (environment variables)
`DJANGO_SECRET_KEY`, `DJANGO_DEBUG` (`1`/`0`), `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` (comma separated), `AD_SERVER`, `AD_DOMAIN`, `AD_BASE_DN`.
`DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST` (default 127.0.0.1), `DB_PORT` (default 5432).
Database: **PostgreSQL** when `DB_NAME` is set, otherwise SQLite (`db.sqlite3`). Uploaded files go to `media/` (served only through the API, never directly).

## Moving to PostgreSQL
1. In PostgreSQL: `CREATE USER mfg_hub WITH PASSWORD '…' CREATEDB;` and `CREATE DATABASE mfg_hub_db OWNER mfg_hub ENCODING 'UTF8';` (CREATEDB lets `manage.py test` create its test database).
2. Export the SQLite data first (still without `DB_NAME`):
   `python manage.py dumpdata --natural-foreign --natural-primary --exclude contenttypes --exclude auth.permission --exclude admin.logentry --exclude sessions --indent 1 -o backup/sqlite-data.json`
3. Set `DB_NAME`, `DB_USER`, `DB_PASSWORD` in `.env`, then load into the schema the export came from and migrate the rest:
   `python manage.py migrate accounts 0003`, `python manage.py loaddata backup/sqlite-data.json`, `python manage.py migrate` (accounts 0004 renames the app `rolling` → `executive_mfg_dashboard` in the loaded rows; the export has no uploads).
4. `python manage.py test`, then restart the backend. `media/` stays where it is (the database only stores file paths).
5. Server: `deploy\install-service.ps1` sets `DependOnService` to the PostgreSQL service; add `pg_dump -U mfg_hub -F c -f D:\backup\mfg_hub_db.dump mfg_hub_db` to the backups.

## Adding an app
```bash
mkdir apps\<name>
python manage.py startapp <name> apps\<name>
```
Set `name = "apps.<name>"` in its `apps.py`, add it to `INSTALLED_APPS` and `HUB_APPS`, and include its urls in `config/urls.py` under `api/<name>/`.

## Not done yet
- **Token expiry**: tokens last until sign-out.
