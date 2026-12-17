# Radhashyam pre-order site

Pre-orders for the stall. Customers order without an account. The owner manages orders, prep, menu and pickup dates at `/dashboard/`.

## Run locally (Windows / PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # then edit .env (set a SECRET_KEY)
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

- Shop: http://127.0.0.1:8000/
- Owner dashboard: http://127.0.0.1:8000/dashboard/
- Developer admin: http://127.0.0.1:8000/admin/

Run tests: `python manage.py test`

## Settings (`.env`)

| Variable | Meaning |
|---|---|
| `DEBUG` | `1` locally, empty on the live site |
| `SECRET_KEY` | Long random string. Different for the live site. |
| `ALLOWED_HOSTS` | Comma-separated, e.g. `yourname.pythonanywhere.com` |
| `OWNER_WHATSAPP` | Digits only with country code, e.g. `60123456789` |
| `PICKUP_HOURS_TEXT` | Shown on checkout and the receipt |

| `SHOP_NAME`, `SHOP_TAGLINE` | Shown in the shop header |

Images are static files. Replace them, keeping the filenames:
- `orders/static/orders/duitnow-qr.png`: DuitNow QR shown on the receipt
- `orders/static/orders/banner.jpg`: shop cover banner (wide, about 3:1, e.g. 1200×400). The logo covers its bottom-left corner.
- `orders/static/orders/logo.png`: shop logo (square; shown as a circle)

On PythonAnywhere, run `python manage.py collectstatic` after replacing them.

## Pickup rules (`orders/pickup.py`)

- Customers can only pick dates the owner has opened in Dashboard › Pickup dates (any day of the week).
- Each opened date has its own cutoff ("Stop orders at"), set by the owner. It must be in the future and no later than the end of the pickup day.
- A date takes orders until its cutoff (Asia/Kuala_Lumpur time). This is checked again on submit, not just in the dropdown.
- Removing a pickup date stops new orders for it; existing orders are kept.

## Deploy to PythonAnywhere

Django 6.1 needs Python 3.12 or newer.

1. **Get the code.** Open a Bash console and run:
   ```bash
   git clone <your repo url> radhashyam
   cd radhashyam
   python3.13 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   nano .env    # DEBUG empty, new SECRET_KEY, ALLOWED_HOSTS=yourname.pythonanywhere.com, real WhatsApp number
   python manage.py migrate
   python manage.py collectstatic
   python manage.py createsuperuser   # her dashboard account, with a strong password
   ```
2. **Create the web app.** On the **Web** tab, choose **Add a new web app**, then **Manual configuration**, with the same Python version.
3. **Set the virtualenv** to `/home/yourname/radhashyam/.venv`.
4. **Edit the WSGI file** (linked on the Web tab) and replace its contents with:
   ```python
   import os, sys
   path = '/home/yourname/radhashyam'
   if path not in sys.path:
       sys.path.insert(0, path)
   os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
   from django.core.wsgi import get_wsgi_application
   application = get_wsgi_application()
   ```
   `settings.py` loads `.env` itself, so nothing else is needed here.
5. **Add static file mappings** on the Web tab:
   - `/static/` → `/home/yourname/radhashyam/staticfiles`
   - `/media/` → `/home/yourname/radhashyam/media` (menu photos)
6. **Turn on "Force HTTPS"** on the Web tab. This covers the two HTTPS warnings that `python manage.py check --deploy` shows.
7. **Reload** the web app.

**Updating later:** run `git pull`, then `pip install -r requirements.txt`, `python manage.py migrate` and `python manage.py collectstatic`, then press **Reload** on the Web tab.

**Backups:** all orders live in `db.sqlite3`. Download a copy from the **Files** tab now and then.
