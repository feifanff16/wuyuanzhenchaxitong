# Project Startup

## Backend

Open a terminal and run:

```powershell
powershell -NoProfile
conda activate pdw_recon
cd E:\design1\项目1\pdwreconfinal\backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Backend URL:

```text
http://127.0.0.1:8001
```

## Frontend

Open another terminal and run:

```powershell
powershell -NoProfile
cd E:\design1\项目1\pdwreconfinal\frontend
npm.cmd run dev
```

Frontend URL is usually:

```text
http://127.0.0.1:5173
```

If Vite chooses another port, use the URL printed in the frontend terminal.

## Notes

Use `powershell -NoProfile` if PowerShell reports that `profile.ps1` cannot be loaded because script execution is disabled.

