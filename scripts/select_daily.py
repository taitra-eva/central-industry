"""Cap news at 8 articles per industry per ORIGINAL PUBLICATION day.

Rules:
* All six categories count; a cross-sector article consumes one slot in each.
* A 14-day backfill allocates each story to its original publication day, not the crawl day.
* News is ranked by supported, specific subject and freshness, not RSS order.
* This is an editorial selection limit, NOT proof that 8 stories exist.
* Duplicates are handled separately only when source content supports it.
"""
import json
import re
from urllib.parse import urlparse
from collections import defaultdict
from industry_entities import entity_event, has as precise_match
from relevance import ict_out_of_scope
from retention import retain_articles, DAYS, MIN_ARTICLES
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/"data/news.json"
INSIGHTS=ROOT/"data/insights.json"
PENDING=ROOT/"data/candidates.json"
PENDING_DAYS=30
PENDING_LIMIT=250
CAP=8
ROBOT_SECTOR="無人載具及機器人"
ROBOT_TAIWAN_TARGET=6
ROBOT_FOREIGN_NORMAL_CAP=2
SECTORS=("總體情勢","機械與金屬加工","自行車","汽配","手工具","無人載具及機器人")
SECTOR_TERMS={
 "總體情勢":("匯率","新台幣","關稅","反傾銷","出口管制","油價","石油","鋼價","運價","航運","原物料","貨櫃","war","tariff","exchange rate","oil price"),
 "機械與金屬加工":("工具機","精密機械","木工機","機床","金屬加工","精密零件","鈑金","沖壓","鑄造","鍛造","CNC","機械訂單","上銀","永進","東台","程泰","machine tool","metal fabrication","machining","woodworking machinery"),
 "自行車":("自行車","電動自行車","電動輔助自行車","電動二輪車","電動三輪車","三輪車","電動機車","美利達","巨大集團","捷安特","Giant Bicycles","e-bike","ebike","electric bicycle","electric bike","electric two-wheeler","electric motorcycle","electric tricycle","e-trike","tricycle","bicycle","bike","pedelec","cargo bike"),
 "汽配":("汽車零組件","汽配","汽車零配件","車用零件","車用零組件","AM零件","汽車售後","汽車零件","東陽","堤維西","昭輝","車載相機","汽車部品","automotive parts","aftermarket","auto parts"),
 "手工具":("手工具","五金工具","五金業","水五金","扳手","套筒","氣動工具","電動工具","園藝工具","園林工具","修枝剪","鏈鋸","電鑽","衝擊起子","釘槍","氣動扳手","汽修工具","汽車維修工具","特殊工具","專用工具","特工","automotive special tools","automotive specialty tools","special service tools","special tools","special tool","power tools","pneumatic tools","air tools","garden tools","gardening tools","outdoor power equipment","伯鑫工具","臺灣五金","Taiwan Tools Expo","TITE x IHT","hand tools","hardware tools"),
 "無人載具及機器人":("機器人","無人機","無人載具","人形機器人","無人船","robotics","humanoid","drone","unmanned"),
}
# Clearly non-industry pages should never fill the daily quota just because
# a broad Google News query returned them.
BAD_HEADLINE=(
 "的搜尋結果","搜尋結果 -","選舉","宮廟","力挺候選人",
 "胰臟癌","癌症治療","投資組合","股票推薦","stocks worth watching",
 "top 10 tool set brands","brand ranked","比較評測","開戶優惠",
 "cagr","股價預測","記者個人頁","作者專頁","員工介紹",
 "人才培育","招生","就業講座","copyright","版權所有",
)
def relevant_to_sector(article,sector,verified):
    title=((article.get("title") or "")+" "+(article.get("title_zh") or "")).casefold()
    if any(word.casefold() in title for word in BAD_HEADLINE):return False
    terms=SECTOR_TERMS.get(sector,())
    if any(precise_match(title,term) for term in terms):
        return True
    if entity_event(title,sector):
        return True
    # A verified source-backed editorial summary can independently establish
    # industry relevance, even if a headline only names the manufacturer.
    return article["id"] in verified

TRUSTED=("中央社","經濟日報","工商時報","MoneyDJ","輪彥","Bicycle Retailer","Bike Europe","MA 工具機","Modern Machine Shop","ITIS 每日新聞")
def date_key(article):
    stamp=article.get("published_at") or article.get("discovered_at") or ""
    return stamp[:10] if len(stamp)>=10 else "undated"

def timestamp(article):
    try:return datetime.fromisoformat(article.get("published_at") or article.get("discovered_at")).timestamp()
    except (TypeError,ValueError):return 0

def score(article,verified):
    title=((article.get("title") or "")+" "+(article.get("title_zh") or "")).casefold()
    industries=[x for x in article.get("industries",[]) if x in SECTORS]
    specific=max((sum(1 for term in SECTOR_TERMS[x] if precise_match(title,term)) for x in industries),default=0)
    publisher=article.get("source","")
    return (
      1 if article["id"] in verified else 0,
      1 if article.get("access_status")=="readable" and article.get("summary_zh") else 0,
      min(specific,4),
      1 if article.get("region")=="台灣" else 0,
      1 if any(name.casefold() in publisher.casefold() for name in TRUSTED) else 0,
      timestamp(article),
    )

def original_url(article):
    """Only direct publisher URLs count as publishable source links."""
    url=article.get("source_url") or article.get("url") or ""
    try:
        parsed=urlparse(url)
        host=(parsed.hostname or "").lower()
        return (parsed.scheme=="https" and bool(host)
                and host not in {"news.google.com","google.com","www.google.com",
                                 "bing.com","www.bing.com"}
                and not host.endswith(".news.google.com"))
    except (ValueError,TypeError):
        return False

def is_pending(article):
    # Keep link-only or unverified candidates out of the public archive.
    return not original_url(article) or article.get("source_content_policy")=="link_only"

def robotics_taiwan_news(article):
    """Taiwan publisher coverage or explicit Taiwanese maker involvement.

    Region is the primary metadata; foreign-published articles qualify only
    with explicit Taiwan evidence in their headline, not guessed ownership.
    """
    if article.get("region")=="台灣":
        return True
    headline=(article.get("title") or "")+" "+(article.get("title_zh") or "")
    return bool(re.search(
        r"台灣|臺灣|台廠|台製|Taiwan(?:ese)?|達明機器人|Techman Robot",
        headline,re.IGNORECASE))

def robotics_daily_choice(bucket,verified):
    """Prefer up to 6 Taiwan items, then at most 2 foreign items.

    When fewer than six eligible Taiwan stories exist, allow up to four
    foreign items, but do not fill all eight slots with unrelated foreign news.
    """
    relevant=[a for a in bucket if relevant_to_sector(a,ROBOT_SECTOR,verified)]
    local=sorted((a for a in relevant if robotics_taiwan_news(a)),
                 key=lambda a:score(a,verified),reverse=True)
    foreign=sorted((a for a in relevant if not robotics_taiwan_news(a)),
                   key=lambda a:score(a,verified),reverse=True)
    # Prioritize up to six Taiwanese stories first. Foreign news is limited
    # to two per day normally; at most four if fewer than six local stories
    # exist. Do not pad an overseas-heavy day to eight merely to fill slots.
    selected=local[:ROBOT_TAIWAN_TARGET]
    foreign_cap=ROBOT_FOREIGN_NORMAL_CAP if len(local)>=ROBOT_TAIWAN_TARGET else 4
    selected+=foreign[:min(foreign_cap,CAP-len(selected))]
    if len(selected)<CAP:
        used={a["id"] for a in selected}
        selected += [a for a in local if a["id"] not in used][:CAP-len(selected)]
    return {a["id"] for a in selected}

def main():
    data=json.loads(DB.read_text(encoding="utf-8"))
    articles=data.get("items",[])
    prior=json.loads(PENDING.read_text(encoding="utf-8")) if PENDING.exists() else {"items":[]}
    pending={x["id"]:x for x in prior.get("items",[]) if x.get("id")}
    cutoff=datetime.now(timezone.utc)-timedelta(days=PENDING_DAYS)
    withheld=0
    eligible=[]
    for article in articles:
        if is_pending(article):
            published=article.get("published_at") or article.get("discovered_at") or ""
            try: recent=datetime.fromisoformat(published)>=cutoff
            except (ValueError,TypeError): recent=False
            if recent and article.get("source_content_policy")!="link_only":
                pending[article["id"]]=article
            withheld+=1
        else:
            pending.pop(article["id"],None)
            eligible.append(article)
    # A former pending record is deleted when a verified publisher URL
    # enters the public records; other pending records remain available.
    articles=eligible
    verified=set()
    if INSIGHTS.exists():
        i=json.loads(INSIGHTS.read_text(encoding="utf-8"))
        verified={ident for entry in i.get("items",[]) if entry.get("summary") and entry.get("observation") for ident in entry.get("article_ids",[])}
    # Preserved historical reports remain in existing sectors, outside new daily collection slots.
    important=[article for article in articles if article.get("archive_preserve")]
    articles=[article for article in articles if not article.get("archive_preserve")]
    # Keep separate day buckets; never truncate history to 8 articles total.
    byday=defaultdict(list)
    for article in articles:
        if ict_out_of_scope(article.get("title") or ""):
            continue
        byday[date_key(article)].append(article)
    retained=[]
    rejected=defaultdict(int)
    for day,bucket in sorted(byday.items()):
        per_sector=defaultdict(int)
        robotics_allowed=robotics_daily_choice(
            [a for a in bucket if ROBOT_SECTOR in a.get("industries",[])],verified)
        for article in sorted(bucket,key=lambda x:score(x,verified),reverse=True):
            sectors=list(dict.fromkeys(
                x for x in article.get("industries",[])
                if x in SECTORS and relevant_to_sector(article,x,verified)
                and (x!=ROBOT_SECTOR or article["id"] in robotics_allowed)))
            if not sectors:
                rejected["no_confirmed_sector_subject"]+=1
                continue
            article["industries"]=sectors
            available=[x for x in sectors if per_sector[x]<CAP]
            for x in sectors:
                if x not in available:rejected[x]+=1
            if not available:
                continue
            # Preserve the article once, and count each eligible sector separately.
            article["industries"]=available
            retained.append(article)
            for sector in available:per_sector[sector]+=1
        print("Daily selection",day,json.dumps(dict(per_sector),ensure_ascii=False))
        robot_rows=[a for a in retained if date_key(a)==day and ROBOT_SECTOR in a.get("industries",[])]
        print("Robot domestic/foreign",day,sum(robotics_taiwan_news(a) for a in robot_rows),"/",sum(not robotics_taiwan_news(a) for a in robot_rows))
    data["items"]=retain_articles(retained+important)
    active_ids={x["id"] for x in data["items"]}
    pending_items=[]
    for article in pending.values():
        if article["id"] in active_ids or article.get("source_content_policy")=="link_only":
            continue
        published=article.get("published_at") or article.get("discovered_at") or ""
        try: recent=datetime.fromisoformat(published)>=cutoff
        except (ValueError,TypeError): recent=False
        if recent and is_pending(article):
            pending_items.append(article)
    # Prioritize strongly sector-relevant, newer candidates for later URL recovery.
    pending_items.sort(key=lambda x:score(x,verified),reverse=True)
    PENDING.write_text(json.dumps({"updated_at":datetime.now(timezone.utc).isoformat(),
       "retention_days":PENDING_DAYS,"items":pending_items[:PENDING_LIMIT]},
       ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("Original-link gate:",withheld,"withheld;",len(pending_items[:PENDING_LIMIT]),
          "pending verification; publishable:",len(articles))
    data["daily_category_cap"]=CAP
    data["daily_selection_limit_note"]="每個產業依原始發布日最多8則；歷史保留最近30天或最新150篇取較多者；特別還原的歷史報導保留在原有分類"
    DB.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("Daily cap selection:",len(articles),"->",len(retained),"; dropped:",dict(rejected))
if __name__=="__main__":main()
