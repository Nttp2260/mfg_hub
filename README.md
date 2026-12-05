# mfg_hub

Django backend shared by small manufacturing apps. Each app lives in `apps/<name>/` and is served under `/api/<name>/`.

| App | Frontend | API prefix |
|---|---|---|
| `accounts` (shared) | sign-in for every app | `/api/accounts/` |
| `rolling` | `D:\Project\rolling-tracker` | `/api/rolling/` |

## Sign-in and access
- `POST /api/accounts/login` `{username, password}` → `{token, member}`; then send `Authorization: Token <token>`. `GET /api/accounts/me`, `POST /api/accounts/logout`.
- Login goes to Active Directory (same AD as PMS-PLUS-BE; set `AD_*` in `.env`). An AD user is created on first login with **no access**. Superusers and members marked *local password* sign in with their own password instead.
- Access is **per app**: give a member an *App role* (app, role, production areas) in `/admin/` → Members. No row = no access to that app. Roles: User 1, Staff 2, Supervisor 3, Manager 4, Administrator 99. Superusers are Administrator everywhere.
- In an app's views: `permission_classes = [HasAppRole("<app>", read=RoleLevel.USER, write=RoleLevel.STAFF)]` (`apps/core/permissions.py`); `area_ids(user, "<app>")` gives the areas a member may see.
- **Production areas belong to one app** (`ProductionArea.app`); each app keeps its own list. An app's Administrators manage its areas, members and local accounts from the app itself (rolling: Settings page; API in `apps/accounts/members.py` and `app_settings.py`).
- **rolling** is split by production area: every upload has an area, members only see uploads of their areas (others answer 404), and pins are per area and month.

## Run (development)
Uses the shared environment `D:\Project\.django-env` (`pip install -r requirements.txt` there).
```bash
D:\Project\.django-env\Scripts\activate
python manage.py migrate
python manage.py createsuperuser   # for /admin/ (fields: username, emp_id, password)
python manage.py runserver 8000    # then the frontend: npm run dev -> http://localhost:5173/rolling/
python manage.py test
```
Copy `.env.example` to `.env` and fill in the AD values. Frontends reach the API through their Vite dev proxy
(`/rolling/api` → `127.0.0.1:8000/api`, with `X-Forwarded-Prefix`), exactly like IIS, so there is no CORS.
Admin locally: http://localhost:5173/rolling/admin/ (or http://127.0.0.1:8000/admin/ directly).

## Deploy (THBPOWARROOM IIS Setup & Deployment Guide)
| App | Path | Backend | Internal port | NSSM service | Cookies |
|---|---|---|---|---|---|
| Rolling Tracker | `/rolling/` | mfg_hub (Django) | `20100` | `THB-MFG-Hub-BE` | `mfg_sessionid`, `mfg_csrftoken` |

- Folders: `D:\Backend\mfg-hub-be` (this repo), `D:\Backend\.django-env`, `D:\Frontend\Rolling Tracker` (frontend `dist/`).
- Prefix: **option A** (`config/middleware_prefix.py`, from `X-Forwarded-Prefix`), not `FORCE_SCRIPT_NAME`, because several frontends with different prefixes share this backend.
- `.env` on the server: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=0`, `DJANGO_ALLOWED_HOSTS=thbpowarroom.deltaww.com,thbpowarroom,localhost,127.0.0.1`, `CSRF_TRUSTED_ORIGINS=http://thbpowarroom,https://thbpowarroom,https://thbpowarroom.deltaww.com`, `AD_*`.
- Prepare (3.3): `pip install -r requirements.txt`, `manage.py check`, `migrate`, `collectstatic --noinput`.
- Service (3.4): `deploy\install-service.ps1` (uvicorn `config.asgi:application` on 127.0.0.1:20100).
- Static (3.5): `static\web.config` (with `<clear />`) is in the repo; in IIS add Virtual Directory `static` under `/rolling` → `D:\Backend\mfg-hub-be\static`.
- **No `media` Virtual Directory**: uploaded workbooks are only downloaded through the API, which checks role and area.
- Frontend (5.x): rolling-tracker `npm run build` → `robocopy dist "D:\Frontend\Rolling Tracker" /MIR`; its `web.config` proxies `/rolling/api|admin` to 20100.
- Updates (6): `deploy-backend.ps1 -App mfg-hub-be -Service THB-MFG-Hub-BE -Python D:\Backend\.django-env\Scripts\python.exe -Django`.

## Settings (environment variables)
`DJANGO_SECRET_KEY`, `DJANGO_DEBUG` (`1`/`0`), `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` (comma separated), `AD_SERVER`, `AD_DOMAIN`, `AD_BASE_DN`.
Database is SQLite (`db.sqlite3`); uploaded files go to `media/` (served only through the API, never directly).

## Adding an app
```bash
mkdir apps\<name>
python manage.py startapp <name> apps\<name>
```
Set `name = "apps.<name>"` in its `apps.py`, add it to `INSTALLED_APPS` and `HUB_APPS`, and include its urls in `config/urls.py` under `api/<name>/`.

## Not done yet
- **Token expiry**: tokens last until sign-out.
- **Database**: SQLite. PMS uses PostgreSQL; switch before real data piles up if you want the same.
