import time
import requests
import pandas as pd

class DeltaAPIError(RuntimeError):
    pass

class DeltaClient:
    def __init__(self, base_url="https://api.india.delta.exchange"):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Accept":"application/json", "User-Agent":"DeltaOrderFlowDashboard/1.0"})

    def _get(self, path, params=None):
        try:
            r = self.session.get(self.base_url + path, params=params, timeout=15)
            r.raise_for_status()
            data = r.json()
        except requests.RequestException as e:
            raise DeltaAPIError(str(e)) from e
        except ValueError as e:
            raise DeltaAPIError("API returned invalid JSON") from e
        if isinstance(data, dict) and data.get("success") is False:
            raise DeltaAPIError(str(data.get("error") or data))
        return data

    def products(self):
        # Ask the exchange for the option product types explicitly. The unfiltered
        # catalogue can be paginated and its first page may not contain options.
        all_rows = []
        after = None
        for _ in range(20):  # defensive pagination ceiling
            params = {
                "contract_types": "call_options,put_options",
                "states": "live",
                "page_size": 500,
            }
            if after:
                params["after"] = after
            data = self._get("/v2/products", params)
            rows = data.get("result", []) if isinstance(data, dict) else []
            if isinstance(rows, list):
                all_rows.extend(rows)
            meta = data.get("meta", {}) if isinstance(data, dict) else {}
            next_after = meta.get("after") if isinstance(meta, dict) else None
            if not next_after or next_after == after or not rows:
                break
            after = next_after
        return all_rows

    def ticker(self, symbol):
        data = self._get(f"/v2/tickers/{symbol}")
        result = data.get("result", {}) if isinstance(data,dict) else {}
        if isinstance(result,list):
            return result[0] if result else {}
        return result if isinstance(result,dict) else {}

    def candles(self, symbol, resolution="5m", limit=180):
        end = int(time.time())
        seconds = {"1m":60,"3m":180,"5m":300,"15m":900,"30m":1800,"1h":3600,"2h":7200,"4h":14400,"6h":21600,"12h":43200,"1d":86400,"1w":604800}.get(resolution,300)
        start = end - seconds * min(int(limit), 1900)
        data = self._get("/v2/history/candles", {
            "resolution":resolution, "symbol":symbol, "start":start, "end":end
        })
        rows = data.get("result", []) if isinstance(data,dict) else []
        if not rows:
            return pd.DataFrame(columns=["time","open","high","low","close","volume"])
        df = pd.DataFrame(rows)
        # Delta candle payloads typically use time/open/high/low/close/volume.
        if "time" not in df.columns and "t" in df.columns: df["time"] = df["t"]
        for col in ["open","high","low","close","volume"]:
            if col not in df.columns:
                short = {"open":"o","high":"h","low":"l","close":"c","volume":"v"}[col]
                df[col] = df[short] if short in df.columns else 0
        df["time"] = pd.to_datetime(pd.to_numeric(df["time"],errors="coerce"), unit="s", utc=True)
        for col in ["open","high","low","close","volume"]:
            df[col] = pd.to_numeric(df[col],errors="coerce")
        return df.dropna(subset=["time","open","high","low","close"]).sort_values("time").tail(limit)

    def trades(self, symbol):
        data = self._get(f"/v2/trades/{symbol}")
        result = data.get("result", {}) if isinstance(data,dict) else {}
        rows = result.get("trades", []) if isinstance(result,dict) else result
        return rows if isinstance(rows,list) else []

    def orderbook(self, symbol, depth=20):
        return self._get(f"/v2/l2orderbook/{symbol}", {"depth":int(depth)})
