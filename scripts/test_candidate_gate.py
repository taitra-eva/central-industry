"""Offline regression: unresolved Google News titles stay in candidates without using quota."""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
import select_daily

NOW=datetime.now(timezone.utc).isoformat()
def article(ident,title,url):
    return {"id":ident,"title":title,"source":"Example Publisher",
            "url":url,"published_at":NOW,"discovered_at":NOW,
            "industries":["機械與金屬加工"],"region":"台灣",
            "access_status":"not_verified","topic":"產業動態"}

with tempfile.TemporaryDirectory() as directory:
    root=Path(directory)
    news=root/"news.json"
    pending=root/"candidates.json"
    insights=root/"insights.json"
    original_db,original_pending,original_insights=select_daily.DB,select_daily.PENDING,select_daily.INSIGHTS
    select_daily.DB,select_daily.PENDING,select_daily.INSIGHTS=news,pending,insights
    try:
        direct=article("direct","台灣工具機出口訂單增加","https://example.org/articles/machine-tool-orders")
        google=article("pending","台灣工具機精密加工設備推出新技術",
                       "https://news.google.com/rss/articles/example")
        news.write_text(json.dumps({"items":[direct,google]},ensure_ascii=False),encoding="utf-8")
        select_daily.main()
        published=json.loads(news.read_text(encoding="utf-8"))["items"]
        waiting=json.loads(pending.read_text(encoding="utf-8"))["items"]
        assert [x["id"] for x in published]==["direct"],published
        assert [x["id"] for x in waiting]==["pending"],waiting
        assert all(select_daily.original_url(x) for x in published)
        # Simulate a separately verified article promoted from the pending queue.
        google["source_url"]="https://example.org/articles/precision-machining"
        google["original_url_status"]="publisher_title_verified"
        news.write_text(json.dumps({"items":[direct,google]},ensure_ascii=False),encoding="utf-8")
        select_daily.main()
        published=json.loads(news.read_text(encoding="utf-8"))["items"]
        waiting=json.loads(pending.read_text(encoding="utf-8"))["items"]
        assert {x["id"] for x in published}=={"direct","pending"},published
        assert not waiting,waiting
        assert select_daily.CAP==8
    finally:
        select_daily.DB,select_daily.PENDING,select_daily.INSIGHTS=original_db,original_pending,original_insights
print("PASS: unresolved articles remain recoverable; verified articles publish without changing daily caps")
