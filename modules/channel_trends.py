"""Fresh, corroborated topic signals for scheduled episodes."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import html
import time
import unicodedata
import xml.etree.ElementTree as ET

import requests


class WaitingForTrends(ConnectionError):
    seconds = 1800


def words(text):
    text = unicodedata.normalize("NFKC", html.unescape(text)).casefold()
    return set("".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split())


IGNORE = words("new news video today latest update breaking how why what the for from and this with about shorts reels viral trending explained এখন আজ নতুন খবর আপডেট ভিডিও নিয়ে যেভাবে কেন কিভাবে")


def rank(niche, signals, now):
    # Comma-separated aliases refer to one niche. Require a full alias, not a substring.
    aliases = [words(t) for t in niche.split(",") if words(t)]
    common = set().union(*aliases, IGNORE)
    matches = []
    for signal in signals:
        tokens = words(signal["title"])
        if not any(alias <= tokens for alias in aliases):
            continue
        if not 0 <= now - signal["at"] <= 7*86400 or not signal["url"].startswith("https://"):
            continue
        detail = {w for w in tokens-common if len(w)>=3 and not w.isdigit()}
        if detail:
            matches.append((signal,detail))
    results = {}
    for signal,detail in matches:
        for term in sorted(detail):
            sources = {signal["source"]:signal}
            for other,keys in matches:
                if term in keys and other["url"] not in {s["url"] for s in sources.values()}:
                    sources.setdefault(other["source"],other)
            if len(sources)<2:
                continue
            age = (now-signal["at"])/86400
            score = round(15*len(sources)+40*(1-age/7),2)
            key = signal["title"]
            if key not in results or score>results[key]["opportunity_score"]:
                results[key] = dict(topic=key[:120], niche=niche, source=signal["source"],
                    source_url=signal["url"], signals=list(sources.values()), shared_term=term,
                    opportunity_score=score, criteria_scores={"sources":len(sources),"age_days":round(age,2)},
                    provenance="cross_source_trend")
    return sorted(results.values(),key=lambda r:-r["opportunity_score"])


def discover(cfg, niche, plan, kind, now=None):
    now = time.time() if now is None else now
    region = plan.countries.split(",")[0].strip().upper()
    lang = "bn" if plan.language=="Bangla" else "en"
    query = " OR ".join(s.strip() for s in niche.split(",") if s.strip())
    signals, health = [], {}
    def add(source,title,url,stamp):
        try:
            if isinstance(stamp,str):
                stamp = (datetime.fromisoformat(stamp.replace("Z","+00:00")) if stamp.endswith("Z")
                         else parsedate_to_datetime(stamp)).timestamp()
            title = " ".join(html.unescape(title).split())
            if title and url and stamp:
                signals.append(dict(source=source,title=title[:240],url=url,at=float(stamp)))
        except (TypeError,ValueError,AttributeError,OverflowError):
            pass

    feeds = {
        "Google Trends":("https://trends.google.com/trending/rss",dict(geo=region)),
        "Google News":("https://news.google.com/rss/search",dict(q=f"({query}) when:7d",hl=lang,gl=region,ceid=f"{region}:{lang}")),
        "Reddit":("https://www.reddit.com/search.json",dict(q=query,sort="top",t="week",limit=25))}
    if cfg.youtube_api_key:
        feeds["YouTube"] = ("https://www.googleapis.com/youtube/v3/search",dict(
            part="snippet",type="video",q=query.replace(" OR ","|"),order="viewCount",regionCode=region,
            relevanceLanguage=lang,videoDuration="short" if kind=="short" else ("long" if plan.minimum>=1200 else "medium"),
            publishedAfter=datetime.fromtimestamp(now-7*86400,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            maxResults=25,key=cfg.youtube_api_key))
    for source,(url,params) in feeds.items():
        start = len(signals)
        try:
            r = requests.get(url,params=params,timeout=10,headers={"User-Agent":"EdgeYouTubeStudio/1.0"})
            r.raise_for_status()
            if source=="YouTube":
                for item in r.json()["items"]:
                    sn = item["snippet"]
                    add(source,sn["title"],"https://youtu.be/"+item["id"]["videoId"],sn["publishedAt"])
            elif source=="Reddit":
                for item in r.json()["data"]["children"]:
                    d = item["data"]
                    add(source,d["title"],"https://www.reddit.com"+d["permalink"],d["created_utc"])
            else:
                for item in ET.fromstring(r.content).findall(".//item")[:50]:
                    add(source,item.findtext("title"),item.findtext("link"),item.findtext("pubDate"))
            health[source] = len(signals)-start
        except (requests.RequestException,ValueError,TypeError,KeyError,AttributeError,ET.ParseError) as exc:
            health[source] = type(exc).__name__
    return rank(niche,signals,now),health
