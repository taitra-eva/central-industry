"""Keep whichever is larger: all articles published within 30 days or the newest 150.
Manually recovered, source-verified historical reports may be explicitly preserved in the existing archive.
"""
from datetime import datetime, timedelta, timezone

DAYS=30
MIN_ARTICLES=150

def publication_time(item):
    value=item.get("published_at") or item.get("discovered_at") or ""
    try:
        stamp=datetime.fromisoformat(value.replace("Z","+00:00"))
        if stamp.tzinfo is None:
            stamp=stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc)
    except (ValueError,TypeError,AttributeError):
        return datetime.min.replace(tzinfo=timezone.utc)

def retain_articles(items, now=None):
    now=now or datetime.now(timezone.utc)
    cutoff=now-timedelta(days=DAYS)
    unique={item["id"]:item for item in items if item.get("id")}
    sorted_items=sorted(unique.values(),key=publication_time,reverse=True)
    regular=[item for item in sorted_items if not item.get("archive_preserve")]
    recent_ids={item["id"] for item in regular if publication_time(item)>=cutoff}
    newest_ids={item["id"] for item in regular[:MIN_ARTICLES]}
    keep=recent_ids|newest_ids
    result=[item for item in sorted_items
            if item.get("archive_preserve") or item["id"] in keep]
    print("Retention: 30-day",len(recent_ids),"/ newest 150",min(len(regular),MIN_ARTICLES),
          "/ preserved history",len(result)-len(keep),"/ retained",len(result))
    return result
