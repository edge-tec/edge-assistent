"""Read-only, local assistant routines. Dates follow the ledger's local clock."""
import re
import unicodedata
from datetime import datetime, timedelta

SECTIONS = {
    "finance": ("হিসাব","হিশাব","হিসেব","আয়-ব্যয়", "আয় ব্যয়", "আয় ব্যয়", "আয় খরচ", "আয় খরচ", "hisab", "finance"),
    "bookings": ("বুকিং", "বুকিংগুলো","বুকিং গুলো","বুকিংগুলি", "booking", "bookings"),
    "reminders": ("রিমাইন্ডার", "রিমাইন্ডারগুলো", "reminder", "reminders"),
    "alerts": ("অ্যালার্ট", "এলার্ট", "alert", "alerts"),
}
ALL = tuple(SECTIONS)


def match_request(text):
    """Only handle whole recognized requests. Never swallow a follow-up action."""
    text = unicodedata.normalize("NFC",text or "")
    phrase = re.sub(r"\s+", " ", text.lower().strip(" ।!?.,\n"))
    phrase = re.sub(r"^(?:দয়া করে|অনুগ্রহ করে|প্লিজ) ", "", phrase)
    phrase = re.sub(r"^(?:(?:আমার|আজকের|আজ|amar|ajker|today's|today) )+", "", phrase)
    phrase = re.sub(r" (?:বলো|বোলো|বল|বলুন|দেখাও|দেখান|জানাও|dao|bolo|dekhao|দাও)$", "", phrase)
    phrase = {"হিসাবের রিপোর্ট":"হিসাব","আয় ব্যয়ের রিপোর্ট":"আয় ব্যয়",
              "বুকিংয়ের রিপোর্ট":"বুকিং","বুকিংয়ের রিপোর্ট":"বুকিং",
              "কতগুলো বুকিং আছে":"বুকিং","কী কী রিমাইন্ডার আছে":"রিমাইন্ডার"}.get(phrase,phrase)
    if phrase in ("দৈনিক রিপোর্ট", "রিপোর্ট", "ডেইলি রিপোর্ট", "দৈনিক প্রতিবেদন", "দিনের রিপোর্ট", "daily report", "daily briefing", "দিনের সারাংশ"):
        return ALL if phrase != "রিপোর্ট" or "আজকের" in text else ()
    sections = []
    for part in re.split(r"\s*[,،+]\s*| (?:ও|এবং|আর|তারপর|ar|and) ", phrase):
        section = next((key for key, words in SECTIONS.items() if part in words), None)
        if section is None:
            return ()
        if section not in sections:
            sections.append(section)
    return tuple(sections)


def money(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".") + " টাকা"


def priorities(db, now):
    """Show the most time-sensitive open work from one read transaction."""
    clock=now.strftime("%Y-%m-%d %H:%M")
    end=(now+timedelta(days=1)).date().isoformat()
    lines=[]
    due=db.execute("""SELECT title,due_at FROM assistant_reminders
        WHERE status='pending' AND due_at<=?
        ORDER BY priority='high' DESC,due_at,id LIMIT 1""",(clock,)).fetchone()
    if due:
        lines.append(f"সময় হয়ে গেছে। আগে দেখুন ‘{due[0]}’ ({due[1]})।")
    events=db.execute("""SELECT due_at, title FROM assistant_reminders
        WHERE status='pending' AND due_at>? AND due_at<?
        UNION ALL SELECT event_datetime, 'বুকিং · ' || client_name FROM client_bookings
        WHERE status='confirmed' AND event_datetime>=? AND event_datetime<?
        ORDER BY 1 LIMIT 2""",(clock,end,clock,end)).fetchall()
    for when,title in events:
        lines.append(f"আজ {when[11:16]}-এ {title}।")
    urgent=db.execute("""SELECT title FROM proactive_alerts WHERE acknowledged=0
        AND severity='high' AND alert_type NOT IN ('booking','reminder') ORDER BY id DESC LIMIT 1""").fetchone()
    if urgent:
        lines.append(f"জরুরি সতর্কতা · {urgent[0]}।")
    return lines or ["আজকের জন্য কোনো বাকি রিমাইন্ডার, আসন্ন বুকিং বা অন্য জরুরি সতর্কতা পেলাম না।"]


def daily_summary(db, sections=ALL, now=None, *, offset=0):
    """Use one consistent snapshot and half-open calendar intervals, without list limits."""
    now = now or datetime.now()
    if offset is None:
        return ["গতকালের কথা বলছেন, নাকি আগামীকালের?"]
    label={-1:"গতকাল",0:"আজ",1:"আগামীকাল"}[offset]
    day = now.date()+timedelta(days=offset)
    start, end = day.isoformat(), (day + timedelta(days=1)).isoformat()
    clock = now.strftime("%Y-%m-%d %H:%M")
    lines, advice = [], []
    db.execute("BEGIN")
    if sections==("priorities",):
        return priorities(db,now)
    if sections==("comparison",):
        before=(day-timedelta(days=1)).isoformat()
        rows=db.execute("""SELECT substr(entry_date,1,10),
            sum(CASE entry_type WHEN 'income' THEN amount ELSE -amount END)
            FROM business_ledger WHERE entry_date>=? AND entry_date<?
            AND entry_type IN ('income','expense') GROUP BY 1""",(before,end))
        totals=dict(rows)
        if start not in totals or before not in totals:
            return ["দুই দিনেরই নথিভুক্ত হিসাব পেলে তুলনা করতে পারব।"]
        change=round(totals[start]-totals[before],2)
        diff="দুই দিনের নিট ফল সমান।" if change==0 else f"আজ {money(abs(change))} {'বেশি' if change>0 else 'কম'}।"
        return [f"নথিভুক্ত আয় থেকে খরচ বাদ দিলে আজ {money(totals[start])}, গতকাল {money(totals[before])}।",diff]
    if "finance" in sections:
        amounts = dict(db.execute("""SELECT entry_type, sum(amount) FROM business_ledger
            WHERE entry_date>=? AND entry_date<? GROUP BY entry_type""", (start, end)))
        income, expense = amounts.get("income", 0), amounts.get("expense", 0)
        if amounts:
            lines.append(f"{label} নথিভুক্ত আয় {money(income)}, খরচ {money(expense)}, নিট ফল {money(income-expense)}।")
            if expense > income:
                advice.append(f"{label} খরচের বড় খাতগুলো যাচাই করুন।")
        else:
            lines.append(f"{label} কোনো আয় বা খরচ নথিভুক্ত নেই।")
    if "bookings" in sections:
        count, due, upcoming = db.execute("""SELECT count(*), coalesce(sum(due_amount),0),
            min(CASE WHEN event_datetime>=? THEN event_datetime END)
            FROM client_bookings WHERE status='confirmed' AND event_datetime>=? AND event_datetime<?""",
            (clock, start, end)).fetchone()
        lines.append(f"{label} নিশ্চিত বুকিং {count}টি" + (f", পরেরটি {upcoming[11:16]}-এ" if upcoming else "") +
                     (f", মোট বকেয়া {money(due)}" if due else "") + "।")
        if due:
            advice.append(f"{label} বুকিংয়ের বকেয়ার হিসাব মিলিয়ে নিন।")
    if "reminders" in sections and offset:
        count,first=db.execute("""SELECT count(*),min(due_at) FROM assistant_reminders
            WHERE status='pending' AND due_at>=? AND due_at<?""",(start,end)).fetchone()
        lines.append(f"{label} নির্ধারিত রিমাইন্ডারের মধ্যে {count}টি বাকি" +
                     (f", প্রথমটি {first[11:16]}-এ" if first else "")+"।")
    elif "reminders" in sections:
        overdue, remaining, next_due = db.execute("""SELECT count(CASE WHEN due_at<=? THEN 1 END),
            count(CASE WHEN due_at>? THEN 1 END), min(CASE WHEN due_at>? THEN due_at END)
            FROM assistant_reminders WHERE status='pending' AND due_at<?""",
            (clock, clock, clock, end)).fetchone()
        lines.append(f"সময় হয়েছে বা পেরিয়েছে এমন রিমাইন্ডার {overdue}টি। আজ আরও {remaining}টি" +
                     (f", পরেরটি {next_due[11:16]}-এ" if next_due else "") + "।")
        if overdue:
            advice.insert(0, "প্রথমে সময় পেরিয়ে যাওয়া কাজগুলো দেখুন।")
    if "alerts" in sections and offset:
        if offset<0:
            count=db.execute("SELECT count(*) FROM proactive_alerts WHERE created_at>=? AND created_at<?",(start,end)).fetchone()[0]
            lines.append(f"গতকাল {count}টি সতর্কতা তৈরি হয়েছে।")
        elif len(sections)==1:
            lines.append("আগামীকালের সতর্কতা এখনও জানা যায়নি।")
    elif "alerts" in sections:
        count = db.execute("SELECT count(*) FROM proactive_alerts WHERE acknowledged=0").fetchone()[0]
        lines.append(f"দেখা বাকি অ্যালার্ট {count}টি।")
    if advice:
        lines.append(advice[0])
    return lines
