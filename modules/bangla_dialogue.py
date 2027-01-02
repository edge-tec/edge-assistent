"""Small local conversational intents. Never execute actions from history."""
import re
import unicodedata

from modules.daily_assistant import match_request

FIELDS = {
    "নাম": "নাম",
    "ডাকনাম": "ডাকনাম",
    "চ্যানেলের নাম": "চ্যানেলের নাম",
    "ইউটিউব চ্যানেলের নাম": "চ্যানেলের নাম",
    "স্টুডিওর নাম": "স্টুডিওর নাম",
    "ব্যবসার নাম": "ব্যবসার নাম",
    "শহর": "শহর",
    "পছন্দের ভাষা": "পছন্দের ভাষা",
}
FIELD = "|".join(map(re.escape, sorted(FIELDS,key=len,reverse=True)))


def clean(text):
    return " ".join(unicodedata.normalize("NFC",text or "").strip(" ।!?.,\n").split())


def requested_field(text):
    m=re.fullmatch(rf"(?:আমার )?({FIELD}) (?:কি|কী|কী ছিল|কি ছিল|মনে আছে|বলো|বলুন)",text)
    return FIELDS[m[1]] if m else None


REPEAT = ("আবার বলো","আরেকবার বলুন","আরেকবার বলো","আবার বলুন","আবার বলুন তো")


def followup(text,history):
    phrase=clean(text)
    if phrase not in REPEAT and not phrase.startswith("আর "):
        return phrase
    prior=""
    for turn in (history or [])[-10:]:
        last=clean(turn.get("user",""))
        if last in REPEAT:
            continue
        if last.startswith("আর ") and (requested_field(prior) or match_request(prior)):
            last=last[3:]
        prior=last
    if phrase in REPEAT:
        return prior if requested_field(prior) or match_request(prior) else phrase
    current=phrase[3:]
    if (requested_field(prior) and requested_field(current)) or (match_request(prior) and match_request(current)):
        return current
    return phrase


def local_reply(tools,text,history):
    phrase=clean(text)
    if phrase in COMPARE and not report_sections(text,history):
        return ["আজ ও গতকালের হিসাবের তুলনা চান? বলুন, ‘আজ আর গতকালের হিসাব তুলনা করো’।"]
    ambiguous=re.fullmatch(r"(?:আর )?কাল(?:কের|কে)?(?:টা)?(?: (.*))?",phrase)
    if ambiguous and (match_request(ambiguous[1]) or (not ambiguous[1] and report_sections("আবার বলো",history))):
        return ["গতকালের কথা বলছেন, নাকি আগামীকালের?"]
    if phrase in ("এই এজ","শোনো এজ","এজ শুনতে পাচ্ছ","আমার কথা শুনতে পাচ্ছ","আমার কথা শুনতে পাচ্ছো"):
        return ["জি, শুনছি। বলুন।"]
    if phrase in ("সুপ্রভাত","শুভ সকাল","শুভ সকাল এজ"):
        return ["শুভ সকাল। আজ কোন কাজটা আগে করতে চান?"]
    if phrase in ("আমি ভালো আছি","ভালো আছি") and history and "কেমন" in str(history[-1].get("assistant","")):
        return ["শুনে ভালো লাগল। কী নিয়ে কথা বলব?"]
    if phrase in ("আসসালামু আলাইকুম","আসসালামু আলাইকুম এজ"):
        return ["ওয়ালাইকুম আসসালাম। বলুন, কী নিয়ে কথা বলব?"]
    if phrase in ("কেমন আছো","কেমন আছেন","কেমন আছ","কেমন আছেন আপনি"):
        return ["ভালো আছি। আপনার দিনটা কেমন যাচ্ছে?"]
    if phrase in ("ধন্যবাদ","অনেক ধন্যবাদ","ধন্যবাদ এজ"):
        return ["স্বাগতম।"]
    if phrase in ("আচ্ছা","ঠিক আছে"):
        return ["আচ্ছা।"]

    # A fact is only proposed when the user explicitly asks to remember it.
    save=re.fullmatch(r"(?:মনে রাখো|মনে রাখুন)[, ]+(.+)",phrase)
    if not save:
        save=re.fullmatch(r"(.+?)[, ]+(?:মনে রাখো|মনে রাখুন)",phrase)
    if save:
        pair=re.fullmatch(rf"আমার ({FIELD})[ ।:=]+(.+)",save[1])
        if pair:
            key,value=FIELDS[pair[1]],pair[2].strip()
            if len(value)>120 or re.search(r"(?:পাসওয়ার্ড|ওটিপি|পিন কোড|password|api key|token|\d{6})",value,re.I):
                tools.triggered_actions.append("memory_rejected")
                return ["সংক্ষিপ্ত তথ্য দিন। পাসওয়ার্ড বা গোপন কোড দেবেন না।"]
            result = tools.remember_fact("personal",key,value)
            if result.get("status") == "saved":
                return [f"আপনার {key} সেভ করেছি।"]
            return [f"আপনার {key} সেভ করতে নিচের কার্ডে তথ্যটি দেখে অনুমোদন দিন।"]

    resolved=followup(phrase,history)
    if resolved in REPEAT and not report_sections(text,history):
        return ["কোন তথ্যটা আবার বলব?"]
    field=requested_field(resolved)
    if field:
        tools.triggered_actions.append("personal_recall")
        fact=tools.memory.get_personal(field)
        if fact:
            return [f"আপনার {field} {fact}।"]
        return [f"আপনার {field} এখনও সেভ করা নেই। চাইলে বলুন, ‘মনে রাখো, আমার {field} …’।"]
    return []


DAYS={"গতকাল":-1,"গতকালের":-1,"আজ":0,"আজকের":0,"আগামীকাল":1,"আগামীকালের":1}
COMPARE=("গতকালের সাথে তুলনা করো","গতকালের সঙ্গে তুলনা করো","তুলনা করে দেখাও","দুই দিনের পার্থক্য কত")
PRIORITIES=("এখন কী করব","এখন কি করব","কোন কাজটা আগে করব","আজ কী কী বাকি","কী কী কাজ বাকি","জরুরি কাজগুলো বলো")


def report_request(text,history=None):
    """Resolve only complete read-only report requests within the current session."""
    day,sections=0,()
    for phrase in [clean(t.get("user","")) for t in (history or [])[-10:]]+[clean(text)]:
        if phrase in REPEAT:
            continue
        if phrase in ("আজ আর গতকালের হিসাব তুলনা করো","আজ ও গতকালের হিসাব তুলনা করো"):
            day,sections=0,("comparison",)
            continue
        if phrase in COMPARE:
            sections=("comparison",) if "finance" in sections or "comparison" in sections else ()
            day=0
            continue
        if phrase in PRIORITIES:
            day,sections=0,("priorities",)
            continue
        link=phrase.startswith("আর ")
        if link:
            phrase=phrase[3:]
        phrase=phrase.removeprefix("আমার ")
        ambiguous=re.fullmatch(r"কাল(?:কের|কে)?(?:টা)?(?: (.*))?",phrase)
        if ambiguous:
            sections=match_request(ambiguous[1]) if ambiguous[1] else sections
            day=None
            continue
        date=re.fullmatch(r"(গতকালের|গতকাল|আজকের|আজ|আগামীকালের|আগামীকাল)(?:টা)?(?: (.*))?",phrase)
        if date:
            day=DAYS[date[1]]
            rest=date[2] or ""
            if rest in ("","বলো","দেখাও","বলুন","দেখান"):
                if sections==("priorities",):
                    sections=()
                if sections==("comparison",):
                    sections=("finance",)
                continue
            sections=match_request("আজকের "+rest)
        elif link and sections:
            sections=match_request(phrase)
        elif link:
            day,sections=0,()
        else:
            day,sections=0,match_request(phrase)
    return day,sections


def report_sections(text,history):
    return report_request(text,history)[1]


def memory_turn(actions):
    return any(a.startswith("remember_fact(") or a in ("memory_rejected","personal_recall")
               for a in actions)


def history_item(question,reply,actions):
    """Keep the question for follow-ups without repeating values or proposals."""
    if "personal_recall" in actions:
        return {"user":question,"assistant":"(ব্যক্তিগত তথ্যের জন্য বর্তমান মেমোরি দেখুন)"}
    if memory_turn(actions):
        return {"user":"(মেমোরির অনুরোধ)","assistant":"(অনুমোদিত তথ্যের জন্য বর্তমান মেমোরি দেখুন)"}
    return {"user":question,"assistant":reply}
