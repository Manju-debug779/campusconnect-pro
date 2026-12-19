CAMPUSCONNECT PRO - OTP MODES

LOCAL DEVELOPMENT
OTP_MODE defaults to demo locally. In PowerShell:
$env:OTP_MODE = "demo"
python app.py
The generated six-digit OTP is printed in the terminal and expires after 5 minutes.

REAL EMAIL OTP
Set:
$env:OTP_MODE = "email"
$env:BREVO_API_KEY = "YOUR_BREVO_API_KEY"
$env:MAIL_SENDER_EMAIL = "YOUR_VERIFIED_SENDER_EMAIL"
python app.py

PRODUCTION / RENDER
APP_ENV=production (or Render's RENDER=true) makes email OTP the default. Production
requires FLASK_SECRET_KEY. Keep OTP_MODE=email. Configure Brevo values in the host's
secret environment variables. Never commit API keys.

OTP is a random six-digit code, expires after 5 minutes, and is delivered through the
existing Brevo integration in email mode.
