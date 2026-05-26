# Deploying Botivate FMS Bot on Render.com

This guide provides step-by-step instructions to deploy the Botivate Finance Management System (FMS) Bot on [Render](https://render.com) securely without exposing your Google service account credentials or database keys.

---

## Prerequisites

1. A **GitHub** or **GitLab** account with this repository pushed to a private repository (highly recommended to keep your configuration private).
2. A **Render** account.
3. A **Cerebras API Key** (or other LLM keys).
4. The **Google Sheet URL** and your **Google Service Account credentials** (from your local `service_account.json` file).

---

## Why this Setup is Secure

We have optimized the backend code to load Google credentials directly from a `GOOGLE_SERVICE_ACCOUNT_JSON` environment variable as a raw string. 
- **No committed secrets**: You **DO NOT** need to commit your `service_account.json` key to your Git repository.
- **Render native**: Render automatically detects the `.python-version` file at the root and builds using **Python 3.10**.

---

## Step-by-Step Deployment

### Step 1: Push code to Git
Make sure your changes are pushed to your repository (GitHub/GitLab). Verify that `.python-version` is present at the root of the repository.

### Step 2: Create a New Web Service on Render
1. Log in to the [Render Dashboard](https://dashboard.render.com).
2. Click **New +** and select **Web Service**.
3. Connect your Git repository containing the project.

### Step 3: Configure Service Details
Set the following parameters during the Web Service creation:

- **Name**: `botivate-fms-bot` (or any name you prefer)
- **Region**: Select the region closest to you
- **Branch**: `main` (or your active branch)
- **Root Directory**: *(Leave empty)*
- **Runtime**: `Python`
- **Build Command**: 
  ```bash
  pip install -r backend/requirements.txt
  ```
- **Start Command**: 
  ```bash
  python -m uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT
  ```
- **Instance Type**: **Free** (or any paid tier)

---

### Step 4: Configure Environment Variables

Scroll down and click **Advanced** -> **Add Environment Variable** to input the following required values:

| Key | Value | Description |
|---|---|---|
| `PYTHON_VERSION` | `3.10` | Render Python fallback environment variable. |
| `CEREBRAS_API_KEY` | `your-cerebras-key` | Your Cerebras LLM API Key (e.g. `csk-...`). |
| `GOOGLE_SHEET_URL` | `https://docs.google.com/spreadsheets/d/.../edit` | The full browser URL of your Google Sheets instance. |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | `{ ... }` | **The entire raw text contents** of your local `service_account.json` file. Open the file, copy everything, and paste it here directly as a single-line or multi-line string. |

---

### Step 5: Deploy!
1. Click **Create Web Service**.
2. Render will spin up the environment, auto-detect **Python 3.10**, install dependencies, and start the FastAPI backend.
3. Once the logs show `[SUCCESS] Connected to Google Sheet` and `[SUCCESS] Botivate AI agent compiled and ready.`, your application is **Live**!

You can click the unique URL provided by Render (e.g. `https://botivate-fms-bot.onrender.com`) to open the frontend chat widget directly in your browser.
