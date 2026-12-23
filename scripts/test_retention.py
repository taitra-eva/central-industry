"""Offline tests for 30-day or 150-story minimum retention and independent cases."""
from datetime import datetime,timedelta,timezone
from retention import DAYS,MIN_ARTICLES,retain_articles
now=datetime(2026,12,23,8,0,tzinfo=timezone.utc)
def news(i,ago,important=False):
    return {"id":str(i),"title":f"News {i}",
            "published_at":(now-timedelta(days=ago)).isoformat(),
            "discovered_at":now.isoformat(),
            **({"archive_preserve":True} if important else {})}
# A large recent archive must retain everything, not truncate to 150.
large=[news(i,i/6) for i in range(180)]+[news(200+i,45+i) for i in range(20)]
kept=retain_articles(large,now)
assert len(kept)==180,(len(kept),"recent count")
# Sparse recent periods extend beyond 30 days until 150 items are retained.
sparse=[news(1,1),news(2,5)]+[news(10+i,31+i) for i in range(170)]
kept=retain_articles(sparse,now)
assert len(kept)==150,len(kept)
assert {"1","2"} <= {x["id"] for x in kept}
# Explicit industry cases survive even when older and beyond latest 150.
pin=news(999,120,important=True)
kept=retain_articles(sparse+[pin],now)
assert len(kept)==151,len(kept)
assert any(x["id"]=="999" for x in kept)
# Repeated IDs must not count twice.
kept=retain_articles([news(1,4),news(1,4),news(2,7)],now)
assert len(kept)==2
assert DAYS==30 and MIN_ARTICLES==150
print("PASS: 30-day or 150-story retention chooses larger; important cases protected; IDs deduped")
