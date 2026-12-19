# CampusConnect Pro (`campusconnect-pro`)

Flask-based college academic portal for **Govt First Grade College, Badami**, including student OTP registration, auto-generated Register Numbers (`UUCMS26GFGCB0001`), `/api/student-lookup` auto-fill for Core/Optional subjects, PYQ Hub, internal marks, attendance, UUCMS results/SGPA, and official PDF fee receipts.

## Run Locally
```bash
pip install -r requirements.txt
python app.py
```


## Local AI Hub (Ollama)

The signed-in dashboard navigation includes **AI Hub** with five tools: Campus Assistant, Study Assistant, Performance Analyzer, Attendance Predictor, and Notes Summarizer. The summarizer currently accepts pasted note text (PDF/DOCX file upload extraction is not included). Personal marks and attendance are queried only for the signed-in student's account.

1. Install Ollama for Windows from https://ollama.com/download/windows.
2. In PowerShell run: `ollama pull qwen2.5:3b`
3. Start Ollama (normally it runs in the background; if not, run `ollama serve` in another terminal).
4. Install Python dependencies: `pip install -r requirements.txt`
5. Start the portal: `python app.py`
6. Open the portal and choose **AI Hub** from the navigation.

Optional settings: `OLLAMA_URL` defaults to `http://127.0.0.1:11434`; `OLLAMA_MODEL` defaults to `qwen2.5:3b`. All prompts are sent to the local Ollama server, not a cloud AI API.

## OTP modes

Local testing defaults to demo mode. PowerShell: `$env:OTP_MODE = "demo"` then `python app.py`. The generated six-digit OTP is printed in the VS Code terminal and expires after 5 minutes.

For real email OTP through the existing Brevo integration, set `$env:OTP_MODE = "email"`, `$env:BREVO_API_KEY = "YOUR_BREVO_API_KEY"`, and `$env:MAIL_SENDER_EMAIL = "YOUR_VERIFIED_SENDER_EMAIL"` before running the app. Never commit real credentials. Do not deploy with demo mode enabled.


## Real Email OTP and Render Hosting

OTP is generated as a secure random six-digit code and expires after 5 minutes. Local
development defaults to terminal demo mode; production defaults to Brevo email mode.
Set `OTP_MODE=email`, `BREVO_API_KEY`, and `MAIL_SENDER_EMAIL` for real email delivery.
See `RENDER_DEPLOYMENT_GUIDE.txt` and `render.yaml` for deployment configuration.

The five AI tools use an Ollama-compatible server. On Render, configure `OLLAMA_URL`
to a separately hosted, secure AI server running `qwen2.5:3b`; your local Windows
Ollama instance at `127.0.0.1` is not reachable from Render. Notes Summarizer accepts
plain text pasted into its text box only.
