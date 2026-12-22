"""Offline choice ranking. Python 3.11+, no third-party packages."""
import json, math, argparse, urllib.request
from pathlib import Path
DATA={"opendota":{"url":"https://api.opendota.com/api/matches/"}}
SHOPS={1,2,3,5,6,7,8,10,11,12,13}
KEYS=("patch","hero","difficulty","depth","route","room","scene","state_key")

def fetch(match_id):
    if not str(match_id).isascii() or not str(match_id).isdigit():
        raise ValueError("numeric match id required")
    with urllib.request.urlopen(DATA["opendota"]["url"]+str(match_id),timeout=12) as r:
        raw=json.load(r)
    if str(raw["match_id"])!=str(match_id):
        raise ValueError("match id mismatch")
    return raw

def join(raw, event):
    # Heuristic shortlist only. Require independent manual verification as well.
    if (raw.get("game_mode"),raw.get("lobby_type"),raw.get("human_players"))!=(19,12,4):
        return None
    if event.get("verified_mode") is not True or event.get("verified_before") is not True:
        return None
    if str(raw.get("match_id"))!=str(event.get("match_id")) or not raw.get("match_id"):
        return None
    if type(raw.get("radiant_win")) is not bool or any(event.get(k) is None for k in KEYS):
        return None
    if not any(p.get("player_slot")==event.get("slot") and p.get("hero_id")==event.get("hero_id")
               and p.get("player_slot") in range(4) and p.get("hero_id") for p in raw.get("players",[])):
        return None
    if not event.get("offered") or event.get("chosen") not in event["offered"]:
        return None
    return dict(event,match_id=str(raw["match_id"]),won=raw["radiant_win"])

def wilson(w,n):
    z=1.96
    p=w/n
    r=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))
    return tuple((p+z*z/(2*n)+sign*r)/(1+z*z/n) for sign in (-1,1))

def compare(s,ids,rows):
    if len(ids)<2 or not s.get("state_key") or any(s.get(k) is None for k in KEYS):
        return {},{}
    bins={i:[] for i in ids}
    seen={}
    for e in rows:
        if any(e.get(k)!=s[k] for k in KEYS) or sorted(e["offered"])!=sorted(s["offered"]):
            continue
        mid=e["match_id"]
        result=(e["chosen"],e["won"])
        if mid in seen and seen[mid]!=result:
            seen[mid]=None
        else:
            seen[mid]=result
    for pair in seen.values():
        if pair and pair[0] in bins:
            bins[pair[0]].append(pair[1])
    ns={i:len(v) for i,v in bins.items()}
    if min(ns.values())<40:
        return {},ns
    bounds={i:wilson(sum(v),len(v)) for i,v in bins.items()}
    return {i:int(all(bounds[i][0]>bounds[j][1] for j in ids if j!=i)) for i in ids},ns


def refresh_records(source=fetch):
    """Fetch only match IDs explicitly supplied in the local queue."""
    import time,os,tempfile
    root=Path(__file__).resolve().parent
    queue=root/'events.json'
    if not queue.exists():return []
    events=json.loads(queue.read_text('utf8'))
    result=[]
    cache=root/'matched.json'
    fetched={}
    for e in events:
        mid=str(e['match_id'])
        if mid not in fetched:
            if len(fetched)>=30:raise ValueError("每批最多 30 场")
            if fetched:time.sleep(2)
            fetched[mid]=source(mid)
        row=join(fetched[mid],e)
        if row:result.append(row)
    tmp_name=None
    replaced=False
    try:
        with tempfile.NamedTemporaryFile(dir=root,delete=False,mode='w',encoding='utf8') as f:
            tmp_name=f.name
            json.dump(result,f,ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name,cache)
        replaced=True
    finally:
        if not replaced and tmp_name is not None:
            try:os.unlink(tmp_name)
            except OSError:pass
    return result
