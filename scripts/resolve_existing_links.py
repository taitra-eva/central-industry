"""Resolve original publisher links for EXISTING news, without Groq or news discovery.

The Bing URL is used *only* inside an authenticated server-side collection
run. Published links are direct publisher URLs and must pass same-host and
article-title validation. No URL guessing, Google News redirect, or paywall bypass.
"""
import json
import sys
import os
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urljoin, parse_qs, unquote
import requests
from bs4 import BeautifulSoup
import feedparser

from read_articles import ROOT, DB, google_link, story_title, title_matches, publisher_url

MAX=int(os.environ.get("DIRECT_LINK_MAX","55"))
GOOGLE_BACKUP_MAX=int(os.environ.get("GOOGLE_BACKUP_MAX","5"))
CANDIDATES=ROOT/"data/candidates.json"
DELAY=float(os.environ.get("DIRECT_LINK_DELAY","1.2"))
AGENT={"User-Agent":"Mozilla/5.0 (compatible; CentralIndustryLinks/1.0)", "Accept-Language":"zh-TW,zh;q=0.9,en;q=0.8"}
HOSTS={
 "經濟日報":["money.udn.com"],
 "聯合新聞網":["udn.com"],
 "工商時報":["ctee.com.tw","chinatimes.com"],
 "中央社 CNA":["cna.com.tw"],
 "TechNews 科技新報":["technews.tw"],
 "MoneyDJ":["moneydj.com"],
 "CTIMES":["ctimes.com.tw"],
 "輪彥國際有限公司":["wheelgiant.com.tw"],
 "Robotics & Automation News":["roboticsandautomationnews.com"],
 "Unmanned Systems Technology":["unmannedsystemstechnology.com"],
 "The Robot Report":["therobotreport.com"],
 "Bike Europe":["bike-eu.com"],
 "Bicycle Retailer & Industry News":["bicycleretailer.com"],
 "ETMM":["etmm-online.com"],
 "taiwandrones.org":["taiwandrones.org"],

 # Additional free public publishers found in the current 30-day archive.
 "www.torque-expo.com":["torque-expo.com"],
 "Automotive Logistics":["automotivelogistics.media","automotivelogistics.com"],
 "Process and Control Today":["processandcontroltoday.com"],
 "Tax Foundation":["taxfoundation.org"],
 "DroneXL":["dronexl.co"],
 "PR Newswire":["prnewswire.com"],
 "PR Newswire UK":["prnewswire.co.uk","prnewswire.com"],
}

def article_hosts(item):
    """Only use a declared publisher mapping or an explicit source hostname."""
    hosts=HOSTS.get(item.get("source"),[])
    if hosts:
        return hosts
    source=(item.get("source") or "").strip().lower()
    # Google News often names the publisher using its public domain.
    # Never infer a host from an arbitrary company or news headline.
    if re.fullmatch(r"(?:www\.)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+",source) and "." in source:
        return [source.removeprefix("www.")]
    return []

def host_allowed(url,hosts):
    p=urlparse(url)
    h=(p.hostname or "").lower()
    return p.scheme=="https" and bool(h) and any(h==x or h.endswith("."+x) for x in hosts)
def clean_candidate(url):
    # Bing HTML may wrap the publisher URL in a click-tracking URL;
    # never publish intermediary links or manufacture a URL.
    if not url.startswith("http"):return ""
    p=urlparse(url)
    host=(p.hostname or "").lower()
    if host in ("bing.com","www.bing.com"):
        for key in ("url","u"):
            for candidate in parse_qs(p.query).get(key,[]):
                if candidate.startswith("https://"):return candidate
        return ""
    return url
def bing_results(title,hosts,client):
    headline=story_title(title)
    if len(headline)<10:return []
    # Domain + normalized headline. Avoid exact 50-character title queries
    # as publishers frequently revise punctuation and headline suffixes.
    core=re.sub(r"\s+"," ",headline).strip()
    fragments=[core[:48]]
    if len(core)>30:fragments.append(core[:26])
    seen=set()
    # At most two Bing searches per article, not a fragments×domains
    # Cartesian product that could trigger provider throttling.
    query_pairs=list(dict.fromkeys([(fragments[0],hosts[0]),(fragments[-1],hosts[-1])]))
    for fragment,domain in query_pairs:
            query="site:"+domain+" "+fragment
            try:
                r=client.get("https://www.bing.com/search",params={"q":query,"format":"rss"},headers=AGENT,timeout=15)
                r.raise_for_status()
                rss=feedparser.parse(r.content)
                entries=[(x.get("link",""),x.get("title","")) for x in rss.entries[:12]]
                if not entries:
                    r=client.get("https://www.bing.com/search",params={"q":query},headers=AGENT,timeout=15)
                    r.raise_for_status()
                    soup=BeautifulSoup(r.content,"html.parser")
                    entries=[(a.get("href",""),a.get_text(" ",strip=True)) for a in soup.select("li.b_algo h2 a[href]")[:12]]
                for url,name in entries:
                    url=clean_candidate(url)
                    if url in seen or not host_allowed(url,hosts):continue
                    if not title_matches(title,name,minimum=.58):continue
                    seen.add(url)
                    yield url
            except requests.RequestException as ex:
                print("LINK_BING_ERROR",domain,str(ex)[:110])
            time.sleep(DELAY)
def verify_article(url,title,hosts,client):
    if not host_allowed(url,hosts):return None
    try:
        r=client.get(url,headers=AGENT,timeout=14,allow_redirects=True)
        if r.status_code!=200 or not host_allowed(r.url,hosts):return None
        if "text/html" not in r.headers.get("Content-Type","").lower():return None
        soup=BeautifulSoup(r.content[:2_500_000],"html.parser")
        candidates=[]
        if soup.title:candidates.append(soup.title.get_text(" ",strip=True))
        for key,value in (("property","og:title"),("name","twitter:title")):
            tag=soup.find("meta",attrs={key:value})
            if tag and tag.get("content"):candidates.append(tag["content"])
        for el in soup.select("h1")[:2]:candidates.append(el.get_text(" ",strip=True))
        if not any(title_matches(title,x,minimum=.71) for x in candidates):return None
        return r.url
    except requests.RequestException:return None
def official_feed_urls(items,client):
    """Publisher RSS originals may be verified without touching Google redirects."""
    source_file=ROOT/"config/direct_sources.json"
    if not source_file.exists():
        return {}
    configs=json.loads(source_file.read_text(encoding="utf-8")).get("sources",[])
    needed={x.get("source") for x in items}
    matches={}
    for cfg in configs:
        if cfg.get("type")!="rss" or cfg.get("name") not in needed:
            continue
        try:
            r=client.get(cfg["url"],headers=AGENT,timeout=15)
            r.raise_for_status()
            feed=feedparser.parse(r.content)
            for entry in feed.entries[:60]:
                link=entry.get("link","")
                if not host_allowed(link,cfg.get("hosts",[])):
                    continue
                for item in items:
                    if item["id"] in matches or item.get("source")!=cfg["name"]:
                        continue
                    if title_matches(item.get("title",""),entry.get("title","")):
                        matches[item["id"]]=link
        except (requests.RequestException,ValueError,KeyError) as exc:
            print("OFFICIAL_RSS_LOOKUP_ERROR",cfg.get("name"),str(exc)[:140])
    print("OFFICIAL_RSS_CANDIDATE_MATCHES",len(matches))
    return matches

PATCH=ROOT/".resolved_links_patch.json"

def apply_patch():
    """Promote only title-and-host-verified links to the newest public snapshot."""
    changes=json.loads(PATCH.read_text(encoding="utf-8")) if PATCH.exists() else {}
    doc=json.loads(DB.read_text(encoding="utf-8"))
    pending=json.loads(CANDIDATES.read_text(encoding="utf-8")) if CANDIDATES.exists() else {"items":[]}
    public={x["id"]:x for x in doc.get("items",[])}
    waiting={x["id"]:x for x in pending.get("items",[])}
    added=0
    for identifier,patch in changes.items():
        row=public.get(identifier) or waiting.get(identifier)
        if not row:
            continue
        existing=row.get("source_url") or row.get("url") or ""
        if existing and not google_link(existing):
            continue
        hosts=article_hosts(row)
        link=patch["source_url"]
        if not hosts or not host_allowed(link,hosts):
            continue
        # If an independently collected publisher record already has this URL,
        # this candidate is the same article and must not appear twice.
        if any(other_id!=identifier and
               (other.get("source_url") or other.get("url"))==link
               for other_id,other in public.items()):
            waiting.pop(identifier,None)
            continue
        row["source_url"]=link
        row["original_url_status"]="publisher_title_verified"
        row["original_url_checked_at"]=patch["checked_at"]
        row["access_status"]="not_verified"
        row.pop("read_reason",None)
        waiting.pop(identifier,None)
        public[identifier]=row
        added+=1
    if added:
        doc["items"]=list(public.values())
        pending["items"]=list(waiting.values())
        DB.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        CANDIDATES.write_text(json.dumps(pending,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("DIRECT_LINK_APPLIED",added,"of",len(changes),"verified URLs to latest news")
    return added

def main():
    doc=json.loads(DB.read_text(encoding="utf-8"))
    queue=json.loads(CANDIDATES.read_text(encoding="utf-8")) if CANDIDATES.exists() else {"items":[]}
    items={x["id"]:x for x in doc.get("items",[])}
    for x in queue.get("items",[]):
        if x.get("id") not in items:
            items[x["id"]]=x
    selected=[]
    for x in items.values():
        src=x.get("source_url") or x.get("url") or ""
        if src and not google_link(src):
            continue
        if not article_hosts(x) or len(story_title(x.get("title","")))<10:
            continue
        selected.append(x)
    # Prioritize relevant source-specific events and recent reports.
    from select_daily import score, relevant_to_sector, SECTORS
    def priority(x):
        sector_evidence=sum(1 for sector in x.get("industries",[])
                            if sector in SECTORS and relevant_to_sector(x,sector,set()))
        return (bool(sector_evidence),min(sector_evidence,2),
                score(x,set())[2:5], x.get("published_at") or x.get("discovered_at") or "")
    selected.sort(key=priority,reverse=True)
    unresolved_total=len(selected)
    # Always prioritize high-value industry news, but rotate the remainder:
    # otherwise the same top 65 failures would starve all other candidates.
    top_count=min(20,MAX)
    head=selected[:top_count]
    tail=selected[top_count:]
    slots=max(0,MAX-len(head))
    if tail and slots:
        offset=(datetime.now(timezone.utc).date().toordinal()*slots)%len(tail)
        selected=head+(tail[offset:]+tail[:offset])[:slots]
    else:
        selected=head
    # The Google fallback is likewise rotated across eligible stories,
    # instead of repeatedly trying the same five failures every day.
    fallback_ids=set()
    if selected and GOOGLE_BACKUP_MAX>0:
        start=(datetime.now(timezone.utc).date().toordinal()*GOOGLE_BACKUP_MAX)%len(selected)
        fallback_ids={selected[(start+i)%len(selected)]["id"]
                      for i in range(min(GOOGLE_BACKUP_MAX,len(selected)))}
    stats=Counter()
    verified={}
    google_attempts=0
    google_blocked=False
    with requests.Session() as client:
        rss_matches=official_feed_urls(selected,client)
        for item in selected:
            hosts=article_hosts(item)
            matched=None
            rss_url=rss_matches.get(item["id"])
            if rss_url:
                matched=verify_article(rss_url,item.get("title",""),hosts,client)
            if not matched:
                for url in bing_results(item.get("title",""),hosts,client):
                    matched=verify_article(url,item.get("title",""),hosts,client)
                    if matched:break
            if (not matched and not google_blocked and google_attempts<GOOGLE_BACKUP_MAX
                    and item["id"] in fallback_ids):
                google_attempts+=1
                # Decoding is a last resort, never the main crawl method.
                try:
                    url=publisher_url(item.get("url",""))
                    if url and host_allowed(url,hosts):
                        matched=verify_article(url,item.get("title",""),hosts,client)
                except Exception as exc:
                    if "429" in str(exc) or "Too Many Requests" in str(exc):
                        google_blocked=True
                        print("GOOGLE_BACKUP_RATE_LIMIT: stop further decoding")
                    else:
                        print("GOOGLE_BACKUP_ERROR",str(exc)[:130])
            if matched:
                verified[item["id"]]={"source_url":matched,
                    "checked_at":datetime.now(timezone.utc).isoformat()}
                stats["resolved"]+=1
                print("DIRECT_LINK_RESOLVED",item["id"],item["source"],matched)
            else:
                stats["unresolved"]+=1
                print("DIRECT_LINK_NOT_FOUND",item["id"],item["source"])
    diagnostics={"checked":len(selected),"resolved":stats["resolved"],
                 "unresolved":stats["unresolved"],"google_backup_calls":google_attempts,
                 "remaining_candidates":max(0,unresolved_total-len(selected)),
                 "checked_at":datetime.now(timezone.utc).isoformat()}
    print("DIRECT_LINK_DIAGNOSTICS",json.dumps(diagnostics,ensure_ascii=False))
    if verified:
        PATCH.write_text(json.dumps(verified,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print("DIRECT_LINK_PATCH_READY",len(verified))
    elif PATCH.exists():
        PATCH.unlink()

if __name__=="__main__":
    if "--apply-patch" in sys.argv:
        apply_patch()
    else:
        main()

