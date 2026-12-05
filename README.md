# Delta Exchange Order Flow Dashboard

A BTC/ETH options-focused Streamlit dashboard styled after the uploaded video, with a warm light theme, step navigation, candlestick chart and red/green side-by-side footprint ladder:
- OHLC candlestick chart with volume
- Recent-trade footprint aggregated by price
- Aggressive buy/sell volume and net delta
- L2 order-book depth and bid/ask imbalance
- Large-volume price buckets flagged as possible absorption candidates
- BTC and ETH listed options only, with expiry, CALL/PUT and strike selection
- Selectable Delta Exchange option contracts and chart timeframes
- Configurable polling refresh

## Important market coverage note
This app uses Delta Exchange's own product catalogue. This app filters the catalogue to BTC and ETH call/put options; it does **not** turn NIFTY, BANKNIFTY or SENSEX contracts into Delta-listed instruments. Select only symbols actually returned by the chosen Delta API region.

## Run locally (Windows)
```powershell
cd delta_orderflow_dashboard
py -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
streamlit run app.py
```

## Deploy on Streamlit Community Cloud
1. Create a GitHub repository.
2. Upload all files in this folder (including `.streamlit/config.toml`).
3. In Streamlit Community Cloud, choose the repository and set the main file to `app.py`.
4. Deploy. No API key is required for the public market-data endpoints used here.

## API
Uses Delta Exchange public REST endpoints:
- `GET /v2/products`
- `GET /v2/tickers/{symbol}`
- `GET /v2/history/candles`
- `GET /v2/trades/{symbol}`
- `GET /v2/l2orderbook/{symbol}`

India API base: `https://api.india.delta.exchange`
Global API base: `https://api.delta.exchange`

The application is read-only and does not require API credentials. Do not paste API secrets into source code or GitHub.

## Footprint and limitations
The footprint is constructed from the recent trades returned by the public trades endpoint. It is not a complete historical tick archive and does not reconstruct every exchange event inside each candle. The displayed bid/ask book is a snapshot, not executed volume. Large-volume levels are heuristic absorption candidates, not proof of institutional activity.

The current implementation polls REST endpoints on Streamlit reruns. For lower-latency continuous updates, a future version can use Delta's public WebSocket channels (`trades`, `ob_l2`, and `candlestick_<resolution>`).

## Risk
For education and market analysis only. No signal is a guarantee of profit. The app does not place orders.
