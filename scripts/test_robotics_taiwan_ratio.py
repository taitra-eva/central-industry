"""Offline checks: Taiwan-first drone/robotics selection, 30% foreign target."""
from select_daily import robotics_daily_choice, robotics_taiwan_news, ROBOT_SECTOR, CAP

def make(i,region="台灣",title=None):
    return {"id":str(i),"title":title or ("無人機製造商取得出口訂單" if region=="台灣" else "Drone robotics manufacturer wins factory orders"),
            "industries":[ROBOT_SECTOR],"region":region,"source":"中央社 CNA" if region=="台灣" else "Robotics & Automation News",
            "published_at":f"2026-12-14T{i%24:02}:00:00+00:00","discovered_at":"2026-12-14T00:00:00+00:00"}

def selected(local,foreign):
    a=[make(i) for i in range(local)]
    b=[make(100+i,"歐洲") for i in range(foreign)]
    chosen=robotics_daily_choice(a+b,set())
    rows=[x for x in a+b if x["id"] in chosen]
    return len(rows),sum(robotics_taiwan_news(x) for x in rows),sum(not robotics_taiwan_news(x) for x in rows)

assert selected(10,10)==(8,6,2),selected(10,10)
assert selected(5,10)==(8,5,3),selected(5,10)
assert selected(2,10)==(8,2,6),selected(2,10)
assert selected(8,0)==(8,8,0),selected(8,0)
assert selected(4,1)==(5,4,1),selected(4,1)
assert selected(1,0)==(1,1,0),selected(1,0)
assert selected(0,8)==(8,0,8),selected(0,8)
assert robotics_taiwan_news(make(300,"北美","Taiwan robotics manufacturer expands drone orders"))
assert robotics_taiwan_news(make(301,"歐洲","達明機器人海外製造合作"))
assert not robotics_taiwan_news(make(302,"歐洲","European robot factory investment"))
assert CAP==8
print("PASS: Taiwan robotics target 6/8, normal foreign cap 2/8, eligible foreign fallback when Taiwan shortages")
