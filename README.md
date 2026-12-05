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

## Run
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser   # for /admin/ (fields: username, emp_id, password)
python manage.py runserver         # http://localhost:8000
python manage.py test              # API tests
```
Copy `.env.example` to `.env` and fill in the AD values. In the frontend, `.env` holds `VITE_API_URL=http://localhost:8000/api`.

## Settings (environment variables)
`DJANGO_SECRET_KEY`, `DJANGO_DEBUG` (`1`/`0`), `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS` (comma separated).
Database is SQLite (`db.sqlite3`); uploaded files go to `media/`.

## Adding an app
```bash
mkdir apps\<name>
python manage.py startapp <name> apps\<name>
```
Set `name = "apps.<name>"` in its `apps.py`, add it to `INSTALLED_APPS` and `HUB_APPS`, and include its urls in `config/urls.py` under `api/<name>/`.

## Not done yet
- **Token expiry**: tokens last until sign-out.
- **Production**: SQLite and `runserver` are for development only.
