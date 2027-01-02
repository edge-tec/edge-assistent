"""Read text locally without running document macros or loading external links."""
import io
import subprocess
import zipfile
from xml.etree import ElementTree


def extract(name, data):
    if len(data) > 8_000_000:
        raise ValueError("সর্বোচ্চ ৮ MB ফাইল দিন।")
    kind = name.lower().split(".")[-1]
    if kind == "pdf":
        try:
            result = subprocess.run(["pdftotext", "-enc", "UTF-8", "-", "-"],
                                    input=data, capture_output=True, timeout=15, check=True)
            text = result.stdout.decode("utf8")
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("PDF খুলতে পারিনি। পাসওয়ার্ড ও সার্ভারের poppler-utils পরীক্ষা করুন।") from exc
    elif kind == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as doc:
                with doc.open("word/document.xml") as stream:
                    xml = stream.read(4_000_001)
            if len(xml) > 4_000_000 or "<!DOCTYPE" in xml.decode("utf-8-sig") or b"\x00" in xml:
                raise ValueError("অসমর্থিত Word ফাইল।")
            root = ElementTree.fromstring(xml)
            text = "\n".join("".join(t.text or "" for t in p.iterfind(".//{*}t"))
                             for p in root.iterfind(".//{*}p"))
        except (zipfile.BadZipFile, KeyError, RuntimeError, ElementTree.ParseError, LookupError) as exc:
            raise ValueError("DOCX খুলতে পারিনি।") from exc
    elif kind in ("txt", "md"):
        text = data.decode("utf-8-sig")
    else:
        raise ValueError("PDF, DOCX, TXT বা MD দিন।")
    if not text.strip() or len(text) > 60000 or "\x00" in text:
        raise ValueError("১–৬০,০০০ অক্ষরের লেখা দিন। স্ক্যান করা পৃষ্ঠায় আগে OCR করুন।")
    return text.strip()
