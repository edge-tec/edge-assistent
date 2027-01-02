# Edge Desktop for Mac and Windows

Use Python 3.12 with a normal user account. Extract the ZIP into a private folder and open a terminal there. Review the code before entering credentials. Install once on the computer that will run the actions.

## macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
python companion.py
```

## Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe companion.py
```

Use only your deployed HTTPS origin and a unique device label. The companion uses the existing admin session in memory. The label routes jobs and is not an authentication credential. Enter your password and optional OTP locally. Sign in again when the session expires. In Task Center → Computer Control choose the same device and action. Answer YES within ten minutes. Ctrl+C exits. Never run multiple clients with the same ID. Interrupted jobs are not replayed. Check local results before requesting another action.

Put trusted files in EdgeDesktop/Inbox under your home folder. Keep this folder private and free of links. Results contains local ZIP snapshots, copies grouped by extension, text exports, email drafts and calendar events. Open EML and ICS files in your preferred apps for review and import. Office processing exports text and cached spreadsheet values. For screenshot OCR save a PNG or JPEG in Inbox and install Tesseract on PATH with the required languages. Set EDGE_OCR to ben+eng for Bengali and English. No screen recording. Backup is local only. Monitor free space and move old ZIPs to independent storage.

Set environment variables **before** starting the companion. EDGE_SITE is a trusted public HTTPS URL for a status request or isolated Chromium page load, title and screenshot. EDGE_LOCAL defaults to http://127.0.0.1:8008/health. EDGE_REPO is a public GitHub owner/repository. GitHub checks report the latest commit. Update listings require softwareupdate on Mac or winget on Windows. App requests cover TextEdit and Calculator on Mac, Notepad and Paint on Windows. Save changes before requesting close. The result confirms the request, not app termination.

Cloud results contain brief status, metrics, counts or commit IDs. Files and document text stay on the device. The server Emergency Stop cancels pending requests. It cannot interrupt local work already authorized.

## Optional local monitoring

Run the same launch command with --watch. Select individual checks locally. Checks run every 15 minutes, with software update listings and optional Inbox snapshots every 24 hours while running. Results appear in the terminal. Browser checks save screenshots on each run. Stop with Ctrl+C. Local monitoring is independent of the cloud session and Emergency Stop. Restart manually after reboot.
