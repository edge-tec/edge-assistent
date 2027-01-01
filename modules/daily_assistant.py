"""Read-only, local assistant routines. Dates follow the ledger's local clock."""
import re
from datetime import datetime, timedelta

SECTIONS = {
    "finance": ("হিসাব", "আয় ব্যয়", "আয় ব্যয়", "আয় খরচ", "আয় খরচ", "hisab", "finance"),
    "bookings": ("বুকিং", "বুকিংগুলো", "booking", "bookings"),
    "reminders": ("রিমাইন্ডার", "রিমাইন্ডারগুলো", "reminder", "reminders"),
    "alerts": ("অ্যালার্ট", "এলার্ট", "alert", "alerts"),
}
ALL = tuple(SECTIONS)


def match_request(text):
    """Only handle whole recognized requests. Never swallow a follow-up action."""
    phrase = re.sub(r"\s+", " ", (text or "").lower().strip(" ।!?.,\n"))
    phrase = re.sub(r"^(?:(?:আমার|আজকের|আজ|amar|ajker|today's|today) )+", "", phrase)
    phrase = re.sub(r" (?:বলো|বলুন|দেখাও|দেখান|জানাও|dao|bolo|dekhao|দাও)$", "", phrase)
    if phrase in ("দৈনিক রিপোর্ট", "রিপোর্ট", "ডেইলি রিপোর্ট", "daily report", "daily briefing", "দিনের সারাংশ"):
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


def daily_summary(db, sections=ALL, now=None):
    """Use one consistent snapshot and half-open calendar intervals, without list limits."""
    now = now or datetime.now()
    day = now.date()
    start, end = day.isoformat(), (day + timedelta(days=1)).isoformat()
    clock = now.strftime("%Y-%m-%d %H:%M")
    lines, advice = [], []
    db.execute("BEGIN")
    if "finance" in sections:
        amounts = dict(db.execute("""SELECT entry_type, sum(amount) FROM business_ledger
            WHERE entry_date>=? AND entry_date<? GROUP BY entry_type""", (start, end)))
        income, expense = amounts.get("income", 0), amounts.get("expense", 0)
        if amounts:
            lines.append(f"আজকের নথিভুক্ত আয় {money(income)}, খরচ {money(expense)}, নিট ফল {money(income-expense)}।")
            if expense > income:
                advice.append("আজকের খরচের বড় খাতগুলো যাচাই করুন।")
        else:
            lines.append("আজকের আয় বা খরচ এখনও নথিভুক্ত হয়নি।")
    if "bookings" in sections:
        count, due, upcoming = db.execute("""SELECT count(*), coalesce(sum(due_amount),0),
            min(CASE WHEN event_datetime>=? THEN event_datetime END)
            FROM client_bookings WHERE status='confirmed' AND event_datetime>=? AND event_datetime<?""",
            (clock, start, end)).fetchone()
        lines.append(f"আজ নিশ্চিত বুকিং {count}টি" + (f", পরেরটি {upcoming[11:16]}-এ" if upcoming else "") +
                     (f", মোট বকেয়া {money(due)}" if due else "") + "।")
        if due:
            advice.append("আজকের বুকিংয়ের বকেয়ার হিসাব মিলিয়ে নিন।")
    if "reminders" in sections:
        overdue, remaining, next_due = db.execute("""SELECT count(CASE WHEN due_at<=? THEN 1 END),
            count(CASE WHEN due_at>? THEN 1 END), min(CASE WHEN due_at>? THEN due_at END)
            FROM assistant_reminders WHERE status='pending' AND due_at<?""",
            (clock, clock, clock, end)).fetchone()
        lines.append(f"সময় হয়েছে বা পেরিয়েছে এমন রিমাইন্ডার {overdue}টি। আজ আরও {remaining}টি" +
                     (f", পরেরটি {next_due[11:16]}-এ" if next_due else "") + "।")
        if overdue:
            advice.insert(0, "প্রথমে সময় পেরিয়ে যাওয়া কাজগুলো দেখুন।")
    if "alerts" in sections:
        count = db.execute("SELECT count(*) FROM proactive_alerts WHERE acknowledged=0").fetchone()[0]
        lines.append(f"দেখা বাকি অ্যালার্ট {count}টি।")
    if advice:
        lines.append(advice[0])
    return lines
