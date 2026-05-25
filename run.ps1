# Development Launch Script
# This builds the React frontend for the Outlook plugin
# and starts the FastAPI backend over HTTPS (required for Office.js).
# Outlook requires secure HTTPS origin, trusted localhost certificates (mkcert) must be installed.
# The backend runs on https://127.0.0.1:8443.

$ErrorActionPreference = "Stop"

Write-Host "Building frontend to backend/web"
Push-Location "frontend"
npm install
npm run build
Pop-Location

Write-Host "Starting FastAPI over HTTPS https://localhost:8443"
python -m uvicorn backend.main:app `
  --host 127.0.0.1 `
  --port 8443 `
  --ssl-keyfile "backend/certs/localhost+2-key.pem" `
  --ssl-certfile "backend/certs/localhost+2.pem"
