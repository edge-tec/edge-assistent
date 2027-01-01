"""Reproducible scoring of saved niche samples. Never impute missing evidence."""
import json
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from unicodedata import normalize

from modules.niche_research import WEIGHTS

LABELS = {"demand":"Audience demand","opportunity":"Small-channel opportunity",
          "momentum":"Growth potential","revenue":"Revenue potential","evergreen":"Evergreen potential",
          "faceless":"Faceless automation","rights":"Licensing feasibility"}
PUBLIC = ("demand","opportunity","momentum")
PROFILES = {
    "Balanced":dict(WEIGHTS),
    "New channel":dict(demand=20,opportunity=30,momentum=15,revenue=10,evergreen=10,faceless=10,rights=5),
    "Fast growth":dict(demand=30,opportunity=15,momentum=25,revenue=10,evergreen=5,faceless=10,rights=5),
    "Evergreen":dict(demand=20,opportunity=15,momentum=10,revenue=15,evergreen=25,faceless=10,rights=5),
    "Faceless automation":dict(demand=20,opportunity=15,momentum=10,revenue=10,evergreen=10,faceless=25,rights=10),
}
ACTIONS = {
    "demand":"বিষয়টি আরও পরিচিত শব্দে খুঁজে দৈনিক ভিউয়ের মধ্যম মান তুলনা করুন।",
    "opportunity":"১০ হাজারের কম সাবস্ক্রাইবারের চ্যানেল কোন নির্দিষ্ট বিষয়ে ভালো করছে দেখুন।",
    "momentum":"৩০ ও ৯০ দিনের নমুনায় নতুন ভিডিওগুলোর ভিউয়ের গতি তুলনা করুন।",
    "revenue":"উৎপাদন খরচের আগে সম্ভাব্য স্পনসর বা পণ্যের চাহিদা যাচাই করুন।",
    "evergreen":"সাম্প্রতিক ঘটনার বাইরেও কাজে লাগবে এমন তিনটি ভিডিওর বিষয় লিখুন।",
    "faceless":"একটি ছোট দৃশ্যে নিজের ভয়েসওভার ও অনুমোদিত ফুটেজ দিয়ে উৎপাদন সময় পরীক্ষা করুন।",
    "rights":"প্রতিটি ফুটেজ, ভয়েস ও অডিওর ব্যবহারের অনুমতি যাচাই করুন।",
}


def validate(weights):
    if (set(weights)!=set(WEIGHTS) or any(type(w) is not int or w<1 for w in weights.values())
            or sum(weights.values())!=100):
        raise ValueError("Assign at least 1 point to each factor and exactly 100 in total.")
    return {field:weights[field] for field in WEIGHTS}


def load_weights(db):
    with db.connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS niche_score_settings(id INTEGER PRIMARY KEY CHECK(id=1), weights TEXT)")
        row = conn.execute("SELECT weights FROM niche_score_settings WHERE id=1").fetchone()
    return validate(json.loads(row[0])) if row else dict(WEIGHTS)


def save_weights(db,weights):
    weights = validate(weights)
    with db.connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS niche_score_settings(id INTEGER PRIMARY KEY CHECK(id=1), weights TEXT)")
        conn.execute("INSERT OR REPLACE INTO niche_score_settings VALUES(1,?)",(json.dumps(weights),))


def profile_name(weights):
    return next((k for k,v in PROFILES.items() if v==weights),"Custom")


def evaluate(row,weights,days):
    weights = validate(weights)
    points = row["points"]
    parts = {}
    for key,cap in WEIGHTS.items():
        if key in points:
            scaled = Decimal(str(points[key])) * weights[key] / cap
            parts[key] = float(scaled.quantize(Decimal("0.1"),rounding=ROUND_HALF_UP))
    missing = [k for k in weights if k not in parts]
    available = sum(weights[k] for k in parts)
    score = round(sum(parts.values()),1) if parts else None
    videos = row["rows"]
    counts = Counter(r["channel_id"] for r in videos)
    recent = sum(r["age"]<=days/2 for r in videos)
    concentration = max(counts.values(),default=0)/max(1,len(videos))
    coverage = row["known"]/max(1,len(counts))
    issues = []
    if len(videos)<10:
        issues.append("Fewer than 10 videos")
    if len(counts)<5:
        issues.append("Fewer than 5 distinct channels")
    if counts and coverage<.6:
        issues.append("Subscriber counts available for under 60% of channels")
    if concentration>.4:
        issues.append("Over 40% of videos come from one channel")
    if parts.get("rights") is not None and points["rights"]<=2:
        issues.append("Review asset licensing before production")
    if missing:
        status = "Incomplete"
    elif issues:
        status = "Review evidence"
    elif score>=75:
        status = "Pilot candidate"
    elif score>=55:
        status = "Test a narrower topic"
    else:
        status = "Lower priority"
    ordered = sorted(parts,key=lambda k:points[k]/WEIGHTS[k])
    public = [k for k in parts if k in PUBLIC]
    ai = [k for k in parts if k not in PUBLIC]
    return dict(name=row["name"],score=score,maximum=available,points=parts,
                public_score=round(sum(parts[k] for k in public),1) if public else None,
                public_max=sum(weights[k] for k in public),
                ai_score=round(sum(parts[k] for k in ai),1) if ai else None,ai_max=sum(weights[k] for k in ai),
                missing=missing,status=status,flags=issues,rank=None,
                strongest=ordered[-1] if ordered else None,weakest=ordered[0] if ordered else None,
                videos=len(videos),channels=len(counts),known=row["known"],small=row["small"],
                recent=recent,older=len(videos)-recent,median_daily=row["median_daily"],ratio=row["ratio"])


def ranking(report,weights):
    rows = [evaluate(r,weights,report["query"]["days"]) for r in report["results"]]
    rows.sort(key=lambda r:(bool(r["missing"]),-r["maximum"],-(r["score"] or 0),r["name"].casefold()))
    prior = None
    for i,item in enumerate(rows,1):
        if item["missing"]:
            continue
        if prior is None or prior["score"]!=item["score"]:
            item["rank"] = i
        else:
            item["rank"] = prior["rank"]
        prior = item
    return rows


def history_for(reports,key,name,weights):
    selected = reports[key]
    def match(report):
        q = report["query"]
        return (q["region"],q["language"],q["days"],report.get("scoring_version",1))
    def canonical(value):
        return " ".join(normalize("NFC",value).casefold().split())
    history = []
    for k,report in sorted(reports.items()):
        if k>key or match(report)!=match(selected):
            continue
        for row in report["results"]:
            if canonical(row["name"])==canonical(name):
                item = evaluate(row,weights,report["query"]["days"])
                if not item["missing"]:
                    history.append(dict(report=k,checked=report["created"],score=item["score"],
                                        youtube=item["public_score"],ai=item["ai_score"]))
                break
    return history
