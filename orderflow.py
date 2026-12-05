import math
import pandas as pd

def build_footprint(trades, bucket_size):
    if not trades:
        return pd.DataFrame(columns=["price","buy_volume","sell_volume","total_volume"])
    try: step = float(bucket_size)
    except (TypeError,ValueError): step = 1.0
    if not math.isfinite(step) or step <= 0: step = 1.0
    rows=[]
    for t in trades:
        try:
            price=float(t.get("price", t.get("p")))
            size=float(t.get("size", t.get("s",0)))
            side=str(t.get("side","")).lower()
            # buyer_role (maker/taker) is not the same as buy/sell direction.
            # Do not invent aggressor direction when the API payload omits side.
            if side not in ("buy","sell"): continue
            bucket=round(round(price/step)*step, 10)
            rows.append((bucket, size if side=="buy" else 0.0, size if side=="sell" else 0.0))
        except (TypeError,ValueError):
            continue
    if not rows:
        return pd.DataFrame(columns=["price","buy_volume","sell_volume","total_volume"])
    df=pd.DataFrame(rows,columns=["price","buy_volume","sell_volume"])
    out=df.groupby("price",as_index=False)[["buy_volume","sell_volume"]].sum()
    out["total_volume"]=out["buy_volume"]+out["sell_volume"]
    return out.sort_values("price")

def summarize_orderbook(payload):
    data=payload.get("result",payload) if isinstance(payload,dict) else {}
    bids=data.get("buy",[]) if isinstance(data,dict) else []
    asks=data.get("sell",[]) if isinstance(data,dict) else []
    def total(rows):
        s=0.0
        for r in rows:
            try: s += float(r.get("size",r.get("depth",0)))
            except (TypeError,ValueError): pass
        return s
    b,a=total(bids),total(asks)
    return b,a,((b-a)/(b+a) if b+a else None)

def absorption_flags(fp):
    if fp is None or fp.empty or len(fp)<4: return []
    avg=fp["total_volume"].mean()
    if not avg: return []
    flags=[]
    for _,r in fp.iterrows():
        # Candidate only: outsized one-sided volume at a single price bucket.
        if r["total_volume"] >= avg*2.5:
            side="buy-side activity" if r["buy_volume"]>r["sell_volume"] else "sell-side activity"
            flags.append(f"{r['price']:,.8g}: unusually high {side} ({r['total_volume']:,.4g} total size)")
    return flags[:8]
