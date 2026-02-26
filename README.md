# Insight

A Django project.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Run

```bash
python manage.py runserver
```

Then open http://127.0.0.1:8000/

**Admin panel:** http://127.0.0.1:8000/admin/  
Create a superuser to log in: `python manage.py createsuperuser` (you’ll be prompted for username, email, and password).

## Commands

- **Create an app:** `python manage.py startapp <app_name>`
- **Migrations:** `python manage.py makemigrations` then `python manage.py migrate`
- **Shell:** `python manage.py shell`
