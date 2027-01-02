"""Interactive outbound desktop companion. Inputs and documents stay on this device."""
import getpass
import os
import platform
import re
import shutil
import subprocess
import time
import uuid
import zipfile
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlsplit

import requests

HOME = Path.home()/"EdgeDesktop"
BOX = HOME/"Inbox"
OUT = HOME/"Results"
REPO = os.getenv("EDGE_REPO","edge-tec/edge-assistent")
SITE = os.getenv("EDGE_SITE","")
LOCAL = os.getenv("EDGE_LOCAL","http://127.0.0.1:8008/health")
MAC = platform.system()=="Darwin"


def safe(path):
    return not path.is_symlink() and not getattr(path,"is_junction",lambda:False)()


def files():
    for path in BOX.rglob("*"):
        if path.is_file() and path.resolve().is_relative_to(BOX.resolve()) and safe(path):
            yield path


def save(data,suffix):
    path = OUT/(uuid.uuid4().hex+suffix)
    with path.open("xb") as f:
        f.write(data)
    print(path)


def backup():
    dest = OUT/(datetime.now().strftime("%Y-%m-%d")+"-"+uuid.uuid4().hex+".zip")
    partial = dest.with_suffix(".partial")
    with zipfile.ZipFile(partial,"x",zipfile.ZIP_DEFLATED) as archive:
        for path in files():
            archive.write(path,path.relative_to(BOX))
    with zipfile.ZipFile(partial) as archive:
        if archive.testzip():
            raise ValueError("Backup verification failed")
    partial.rename(dest)
    return "Inbox backup verified"


def document(path):
    kind = path.suffix.lower()
    if kind==".pdf":
        from pypdf import PdfReader
        return "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    if kind==".docx":
        from docx import Document
        doc = Document(path)
        return "\n".join([p.text for p in doc.paragraphs]+
                         ["\t".join(c.text for c in row.cells) for t in doc.tables for row in t.rows])
    if kind==".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            return "\n".join(sheet.title+"\n"+"\n".join(
                "\t".join("" if v is None else str(v) for v in row)
                for row in sheet.iter_rows(values_only=True)) for sheet in book)
        finally:
            book.close()
    raise ValueError("Use DOCX, PDF or XLSX")


def monitor(action):
    if action=="Resources":
        import psutil
        return f"CPU {psutil.cpu_percent(1)}% RAM {psutil.virtual_memory().percent}% Disk {psutil.disk_usage(str(HOME)).percent}%"
    if action=="GitHub latest":
        if not re.fullmatch(r"[\w.-]+/[\w.-]+",REPO):
            raise ValueError("Invalid repository")
        response = requests.get(f"https://api.github.com/repos/{REPO}/commits?per_page=1",timeout=10)
        response.raise_for_status()
        return REPO+" "+response.json()[0]["sha"][:12]
    if action=="Check updates":
        cmd = ["/usr/sbin/softwareupdate","-l"] if MAC else ["winget","upgrade","--disable-interactivity"]
        output = subprocess.check_output(cmd,timeout=180)
        print(output.decode(errors="replace"))
        return "Update listing available locally"
    url = LOCAL if action=="Local health" else SITE
    parsed = urlsplit(url)
    if action=="Local health":
        if parsed.hostname not in ("localhost","127.0.0.1","::1") or parsed.scheme not in ("http","https"):
            raise ValueError("Use a loopback health URL")
    elif parsed.scheme!="https" or not parsed.hostname:
        raise ValueError("Set EDGE_SITE to an HTTPS site")
    if action=="Browser check":
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(chromium_sandbox=True)
            page = browser.new_page(accept_downloads=False)
            response = page.goto(url,wait_until="domcontentloaded",timeout=20000)
            print(repr(page.title()))
            page.screenshot(path=str(OUT/(uuid.uuid4().hex+".png")))
            browser.close()
            return f"Browser HTTP {response.status}"
    with requests.get(url,timeout=10,allow_redirects=False,stream=True) as r:
        return f"HTTP {r.status_code} • {round(r.elapsed.total_seconds()*1000)} ms"


CHECKS = ("Resources","Website status","Local health","GitHub latest","Browser check","Check updates")


def execute(action):
    if action in CHECKS:
        return monitor(action)
    if action=="Backup":
        return backup()
    if action in ("Open app","Close app"):
        apps = {"1":"TextEdit","2":"Calculator"} if MAC else {"1":"notepad","2":"mspaint"}
        app = apps[input(f"{apps} Choose number: ").strip()]
        if MAC:
            cmd = ["/usr/bin/open","-a",app] if action=="Open app" else [
                "/usr/bin/osascript","-e",f'tell application "{app}" to quit']
        elif action=="Open app":
            os.startfile(app+".exe")
            return "Open requested"
        else:
            cmd = ["powershell.exe","-NoProfile","-Command",
                   f"Get-Process -Name {app} -ErrorAction Stop | ForEach-Object {{ $_.CloseMainWindow() }}"]
        subprocess.run(cmd,check=True,timeout=60)
        return "Application request sent"
    if action=="Find files":
        term = input("Name contains: ").casefold()
        matches = [str(p.relative_to(BOX)) for p in files() if term in p.name.casefold()]
        print(repr(matches))
        return f"{len(matches)} matches"
    if action=="Organize copies":
        folder = OUT/uuid.uuid4().hex
        for path in files():
            group = path.suffix[1:].lower()
            target = folder/(group if re.fullmatch("[a-z0-9]{1,10}",group) else "other")/path.relative_to(BOX)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,target)
        return "Copies grouped by type"
    if action in ("Extract document","Analyze screenshot"):
        path = (BOX/input("File in Inbox: ")).resolve(strict=True)
        if not path.is_relative_to(BOX.resolve()) or not path.is_file() or path.stat().st_size>20000000:
            raise ValueError("Choose an Inbox file up to 20 MB")
        if action=="Analyze screenshot":
            import pytesseract
            from PIL import Image
            with Image.open(path,formats=["PNG","JPEG"]) as image:
                text = pytesseract.image_to_string(image,lang=os.getenv("EDGE_OCR","eng"),timeout=45)
        else:
            text = document(path)
        if not text.strip():
            raise ValueError("No readable text")
        save(text.encode(),".txt")
    elif action=="Draft email":
        message = EmailMessage()
        message["To"] = input("To: ")
        message["Subject"] = input("Subject: ")
        message["X-Unsent"] = "1"
        message.set_content(input("Message: "))
        save(message.as_bytes(),".eml")
    elif action=="Calendar event":
        from icalendar import Calendar,Event
        cal,event = Calendar(),Event()
        cal.add("version","2.0")
        cal.add("prodid","-//Edge//Calendar//EN")
        event.add("uid",uuid.uuid4().hex+"@edge.local")
        event.add("dtstamp",datetime.now().astimezone())
        event.add("summary",input("Title: "))
        start = datetime.fromisoformat(input("Start YYYY-MM-DD HH:MM: ")).astimezone()
        event.add("dtstart",start)
        event.add("dtend",start+timedelta(minutes=int(input("Minutes: "))))
        cal.add_component(event)
        save(cal.to_ical(),".ics")
    else:
        raise ValueError("Unknown action")
    return "Saved locally"


def prepare():
    for directory in (HOME,BOX,OUT):
        directory.mkdir(mode=0o700,exist_ok=True)
        if not safe(directory):
            raise ValueError("Use real folders")


def watch():
    """Local automation, independently opted in. No uploads."""
    checks = [x for x in CHECKS if input(f"Repeat {x}? [y/N] ")=="y"]
    daily = input("Daily Inbox ZIP to Results? [y/N] ")=="y"
    last = {}
    while daily or checks:
        now = time.time()
        for name in checks+(["Backup"] if daily else []):
            interval = 86400 if name in ("Check updates","Backup") else 900
            if now-last.get(name,0)<interval:
                continue
            last[name] = now
            try:
                if name=="Backup" and any(OUT.glob(datetime.now().strftime("%Y-%m-%d")+"-*.zip")):
                    continue
                print(datetime.now(),name,execute(name),flush=True)
            except Exception as exc:
                print(name,type(exc).__name__,flush=True)
        time.sleep(60)


def connect():
    base = input("Cloud HTTPS origin: ").strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("Use your own HTTPS origin")
    device = input("Device ID [my-pc]: ").strip() or "my-pc"
    session = requests.Session()
    session.trust_env = False

    def post(path,**data):
        response = session.post(base+path,json=data,timeout=15,allow_redirects=False)
        if response.status_code!=200:
            raise RuntimeError(f"HTTP {response.status_code}")
        return response.json()

    token = post("/auth/login",password=getpass.getpass("Admin password: "),
                 code=getpass.getpass("OTP if enabled: "))["access_token"]
    session.headers["Authorization"] = "Bearer "+token

    def poll(**data):
        return post("/tasks/desktop-poll",device=device,**data)

    try:
        while True:
            request = poll()
            if request.get("stop"):
                print("Emergency Stop")
                return
            if "id" not in request:
                time.sleep(10)
                continue
            action, job = request["action"],request["id"]
            approved = input(f"Allow {action!r} once on this computer? Type YES: ")=="YES"
            if not poll(job=job).get("ok"):
                print("Expired or cancelled")
                continue
            status,result = "declined",""
            if approved:
                try:
                    result = execute(action)
                    status = "done"
                except Exception as exc:
                    print(type(exc).__name__,str(exc))
                    status,result = "failed",type(exc).__name__
            print(status,result)
            poll(job=job,status=status,result=result[:240])
    finally:
        session.post(base+"/auth/logout",json={},timeout=10,allow_redirects=False)
        session.close()


if __name__=="__main__":
    import sys
    prepare()
    if "--watch" in sys.argv:
        watch()
    else:
        connect()
