## AI Portfolio Reviewer

A Django web app that reviews a portfolio website from a full-page screenshot.

You paste your portfolio URL, the app:

1) Opens the site in a headless browser (Selenium)
2) Captures a full-page screenshot
3) Sends the screenshot to an AI provider (Gemini / OpenAI / Voiceflow)
4) Displays a detailed review (good, bad, improvements)
5) Lets the user rate the feedback (Great / Poor)

### Why this is useful

- Fast portfolio feedback without manually asking people
- Consistent review checklist (design, layout, content, readability)
- Screenshot-based analysis (works even when the page content is dynamic)
- Stores reviews + ratings in SQLite for later reference

### Tech stack

- Backend: Python + Django
- Screenshot: Selenium (headless Chrome)
- Frontend: HTML + Tailwind (CDN) + JavaScript
- Database: SQLite

---

## Step-by-step: run locally (Windows)

### 1) Create and activate a virtual environment

```powershell
cd C:\Users\sk\Desktop\ai-portfolio-reviewer-main
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2) Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install Django selenium requests cloudinary python-dotenv
```

### 3) Configure API keys (where they are needed)

There are two separate concerns:

#### A) Screenshot hosting (optional)

- If you set Cloudinary keys, screenshots are uploaded to Cloudinary.
- If you do not set Cloudinary keys, screenshots are saved locally under `media/screenshots/` and served from `/media/...`.

Cloudinary env vars:

- `CLOUDINARY_CLOUD_NAME`
- `CLOUDINARY_API_KEY`
- `CLOUDINARY_API_SECRET`

#### B) AI review generation (choose ONE provider)

You only need **one** of these configured:

- Gemini: `GEMINI_API_KEY` (recommended if you already have a Gemini key)
- OpenAI: `OPENAI_API_KEY`
- Voiceflow: `VOICEFLOW_API_KEY`

Optional overrides:

- `GEMINI_MODEL` (if your account needs a specific model)
- `OPENAI_MODEL` (if your account needs a specific model)

### 4) Put keys into a local `.env` file (recommended)

1) Copy `.env.example` to `.env`
2) Fill in your keys in `.env`

`manage.py` auto-loads `.env` on startup.

### 5) Run migrations

```powershell
python manage.py migrate
```

### 6) Start the server

```powershell
python manage.py runserver 127.0.0.1:8000
```

Open: http://127.0.0.1:8000/

---

## Notes / troubleshooting

- Use a full URL like `https://example.com` (the backend also normalizes `example.com` → `https://example.com`).
- If you see `403 Forbidden (CSRF cookie not set)`, refresh the home page and try again (browser flow should be fine).
- If you previously pasted a real API key into chat, rotate/regenerate it and update your `.env`.
