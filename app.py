import time
from datetime import datetime, timedelta, timezone
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from delta_client import DeltaClient, DeltaAPIError
from orderflow import build_footprint, summarize_orderbook, absorption_flags

st.set_page_config(page_title="Delta Order Flow Terminal", page_icon="📊", layout="wide")
st.markdown("""
<style>
.block-container{padding-top:1rem;padding-bottom:2rem}
[data-testid="stMetric"]{background:#111827;border:1px solid #263244;padding:12px;border-radius:10px}
.small-muted{color:#9ca3af;font-size:12px}
</style>
""", unsafe_allow_html=True)

st.title("📊 Delta Exchange · Order Flow Terminal")
st.caption("Candles • Footprint • Aggressor delta • Liquidity • Absorption | Public market data")

with st.sidebar:
    st.header("Market settings")
    base_url = st.selectbox("Exchange API", ["India", "Global"], index=0)
    api_base = "https://api.india.delta.exchange" if base_url == "India" else "https://api.delta.exchange"
    client = DeltaClient(api_base)
    refresh = st.selectbox("Auto refresh", [0, 5, 10, 15, 30], index=2,
                           format_func=lambda x: "Off" if x == 0 else f"{x} seconds")
    timeframe = st.selectbox("Chart timeframe", ["1m","3m","5m","15m","30m","1h","4h","1d"], index=2)
    bars = st.slider("Candles to load", 50, 500, 180, 10)
    depth = st.slider("Order book depth", 5, 50, 20, 5)
    st.divider()
    st.caption("This dashboard is read-only. It does not place orders.")

if refresh:
    st_autorefresh(interval=refresh * 1000, key="delta_refresh")

@st.cache_data(ttl=30, show_spinner=False)
def load_products(base):
    return DeltaClient(base).products()

try:
    products = load_products(api_base)
except Exception as e:
    st.error(f"Could not load Delta Exchange products: {e}")
    st.info("Check the selected API region and your network connection.")
    st.stop()


def get_field(p, *keys):
    for k in keys:
        v = p.get(k)
        if v not in (None, ""):
            return v
    return None

def product_label(p):
    sym = p.get("symbol", "unknown")
    strike = get_field(p, "strike_price", "strike")
    expiry = get_field(p, "settlement_time", "expiry_date", "expiration_date")
    kind = str(get_field(p, "product_type", "contract_type") or "").replace("_options","").upper()
    bits = [sym, kind]
    if strike is not None: bits.append(f"K {strike}")
    if expiry: bits.append(str(expiry)[:10])
    return " · ".join(bits)

# Restrict the instrument universe to BTC and ETH vanilla options.
options = []
for p in products:
    product_type = str(get_field(p, "product_type", "contract_type") or "").lower()
    symbol = str(p.get("symbol", "")).upper()
    # Delta option symbols are C-BTC-<strike>-DDMMYY / P-ETH-<strike>-DDMMYY.
    parts = symbol.split("-")
    symbol_underlying = parts[1] if len(parts) >= 4 and parts[0] in ("C", "P") else ""
    raw_underlying = get_field(p, "underlying_asset_symbol", "underlying_asset", "underlying")
    if isinstance(raw_underlying, dict):
        raw_underlying = raw_underlying.get("symbol") or raw_underlying.get("asset_symbol")
    underlying = str(raw_underlying or symbol_underlying).upper()
    is_option = product_type in ("call_options", "put_options") or "option" in product_type or (len(parts) >= 4 and parts[0] in ("C", "P"))
    is_btc_eth = underlying in ("BTC", "ETH")
    state = str(p.get("state", "live")).lower()
    if is_option and is_btc_eth and state not in ("expired", "settled", "inactive"):
        p["_underlying"] = underlying
        p["_option_type"] = "CALL" if product_type == "call_options" or symbol.startswith("C-") else "PUT"
        p["_strike"] = get_field(p, "strike_price", "strike") or (parts[2] if len(parts) >= 4 else None)
        expiry = get_field(p, "expiry_date", "expiration_date", "settlement_time")
        if not expiry and len(parts) >= 4:
            try:
                from datetime import datetime
                expiry = datetime.strptime(parts[3], "%d%m%y").strftime("%Y-%m-%d")
            except ValueError:
                expiry = parts[3]
        p["_expiry"] = expiry
        options.append(p)

if not options:
    st.error("Delta returned no live BTC/ETH option contracts for the selected API region.")
    st.caption(f"Products returned by the filtered options request: {len(products)}. Check the API region, live listings, and Delta product catalogue.")
    with st.expander("API diagnostic"):
        st.write("Expected Delta option symbols look like `C-BTC-STRIKE-DDMMYY` or `P-ETH-STRIKE-DDMMYY`.")
        st.write("The app now requests `call_options,put_options` with `states=live` and follows pagination.")
        st.write("If the API returns zero products, this is an exchange/API-region listing issue rather than a strike-selector issue.")
    st.stop()

with st.sidebar:
    st.divider()
    st.header("Option selector")
    underlying_choice = st.selectbox("Underlying", ["BTC", "ETH"])
    available = [p for p in options if p["_underlying"] == underlying_choice]
    from datetime import date
    today = date.today()
    all_expiries = sorted({str(p["_expiry"])[:10] for p in available if p["_expiry"]})
    # Prefer the nearest expiry that has not expired. If every listed expiry is
    # already past (or the API uses an unparseable format), fall back to the
    # earliest expiry returned by the exchange.
    future_expiries = []
    for expiry_text in all_expiries:
        try:
            if date.fromisoformat(expiry_text) >= today:
                future_expiries.append(expiry_text)
        except ValueError:
            continue
    expiry_values = future_expiries or all_expiries
    expiry_options = ["All available"] + expiry_values
    expiry_default = 1 if expiry_values else 0
    expiry_choice = st.selectbox("Expiry (nearest first)", expiry_options, index=expiry_default)
    type_choice = st.selectbox("Option type", ["CALL + PUT", "CALL only", "PUT only"])
    if expiry_choice != "All available":
        available = [p for p in available if str(p["_expiry"])[:10] == expiry_choice]
    if type_choice == "CALL only":
        available = [p for p in available if p["_option_type"] == "CALL"]
    elif type_choice == "PUT only":
        available = [p for p in available if p["_option_type"] == "PUT"]

available = sorted(available, key=lambda p: (float(p["_strike"]) if p["_strike"] is not None else 0, p["_option_type"], p.get("symbol","")))
if not available:
    st.warning("No contracts match the selected underlying, expiry and option type.")
    st.stop()

symbols = [p["symbol"] for p in available]
selected = st.selectbox("Option contract", symbols,
                        format_func=lambda s: product_label(next(p for p in available if p["symbol"] == s)))
product = next(p for p in available if p["symbol"] == selected)

with st.expander(f"{underlying_choice} option chain · {expiry_choice}", expanded=False):
    chain_df = pd.DataFrame([{
        "Type": p["_option_type"],
        "Strike": p["_strike"],
        "Expiry": str(p["_expiry"])[:10] if p["_expiry"] else "—",
        "Symbol": p["symbol"],
        "Tick size": p.get("tick_size", "—"),
        "Contract size": p.get("contract_value", p.get("contract_size", "—")),
        "State": p.get("state", "—")
    } for p in available])
    st.dataframe(chain_df, use_container_width=True, hide_index=True)

left, right = st.columns([3,1])
with left:
    st.markdown(f"### {selected}")
    underlying_meta = product.get("underlying_asset_symbol") or product.get("underlying_asset") or product.get("_underlying") or "—"
    if isinstance(underlying_meta, dict):
        underlying_meta = underlying_meta.get("symbol") or underlying_meta.get("name") or "—"
    st.caption(f"Type: {product.get('product_type', product.get('contract_type','—'))} · Underlying: {underlying_meta} · State: {product.get('state','—')}")
with right:
    st.caption(f"Last refresh: {datetime.now().strftime('%H:%M:%S')}")

try:
    ticker = client.ticker(selected)
    candles = client.candles(selected, timeframe, bars)
    trades = client.trades(selected)
    book = client.orderbook(selected, depth)
except DeltaAPIError as e:
    st.error(f"Delta API request failed: {e}")
    st.stop()
except Exception as e:
    st.error(f"Unexpected data error: {e}")
    st.stop()

def num(v):
    try: return float(v)
    except (TypeError, ValueError): return None

last = num(ticker.get("close") or ticker.get("last_price") or ticker.get("mark_price") or ticker.get("spot_price"))
change = num(ticker.get("price_change_percent") or ticker.get("change_percentage"))
day_vol = ticker.get("volume") or ticker.get("turnover")
mark = num(ticker.get("mark_price"))
index = num(ticker.get("spot_price") or ticker.get("index_price"))
m1,m2,m3,m4,m5 = st.columns(5)
m1.metric("Last price", f"{last:,.4f}" if last is not None else "—", f"{change:+.2f}%" if change is not None else None)
m2.metric("Mark price", f"{mark:,.4f}" if mark is not None else "—")
m3.metric("Index / spot", f"{index:,.4f}" if index is not None else "—")
m4.metric("24h volume", f"{float(day_vol):,.2f}" if num(day_vol) is not None else "—")
m5.metric("Recent trades", len(trades))

if candles.empty:
    st.warning("No candle history returned for this contract.")
else:
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=.04,
                        row_heights=[.76,.24])
    fig.add_trace(go.Candlestick(x=candles["time"], open=candles["open"], high=candles["high"],
                                 low=candles["low"], close=candles["close"], name="Price"), row=1,col=1)
    fig.add_trace(go.Bar(x=candles["time"], y=candles["volume"], name="Volume", marker_color="#64748b"), row=2,col=1)
    fig.update_layout(height=610, template="plotly_dark", margin=dict(l=10,r=10,t=25,b=10),
                      xaxis_rangeslider_visible=False, legend_orientation="h")
    fig.update_yaxes(title_text="Price", row=1,col=1)
    fig.update_yaxes(title_text="Volume", row=2,col=1)
    st.plotly_chart(fig, use_container_width=True)

st.divider()
st.subheader("Order Flow Footprint")
st.caption("Recent public trades grouped into price buckets. Buy/sell refers to the aggressor side reported by Delta; this is trade flow, not the full historical exchange tape.")
step = st.number_input("Price bucket size", min_value=0.000001, value=float(product.get("tick_size") or 10.0), format="%.8f")
fp = build_footprint(trades, step)
if fp.empty:
    st.info("No recent trade prints available to build a footprint.")
else:
    total_buy = fp["buy_volume"].sum()
    total_sell = fp["sell_volume"].sum()
    delta = total_buy-total_sell
    a,b,c = st.columns(3)
    a.metric("Aggressive buy volume", f"{total_buy:,.4f}")
    b.metric("Aggressive sell volume", f"{total_sell:,.4f}")
    c.metric("Net trade delta", f"{delta:+,.4f}")
    fp["delta"] = fp["buy_volume"] - fp["sell_volume"]
    fp["imbalance"] = fp.apply(lambda r: (r.buy_volume / r.sell_volume) if r.sell_volume else None, axis=1)
    show = fp.sort_values("price", ascending=False).copy()
    show["buy_volume"] = show["buy_volume"].map(lambda x:f"{x:,.4f}")
    show["sell_volume"] = show["sell_volume"].map(lambda x:f"{x:,.4f}")
    show["delta"] = show["delta"].map(lambda x:f"{x:+,.4f}")
    show["imbalance"] = show["imbalance"].map(lambda x:f"{x:.2f}x" if pd.notna(x) else "—")
    show = show.rename(columns={"price":"Price","buy_volume":"Buying","sell_volume":"Selling","delta":"Delta","imbalance":"Buy/Sell"})
    st.dataframe(show[["Price","Buying","Selling","Delta","Buy/Sell"]], use_container_width=True, hide_index=True)
    bar = go.Figure()
    bar.add_trace(go.Bar(y=fp["price"], x=fp["sell_volume"], orientation="h", name="Aggressive sells", marker_color="#ef4444"))
    bar.add_trace(go.Bar(y=fp["price"], x=fp["buy_volume"], orientation="h", name="Aggressive buys", marker_color="#22c55e"))
    bar.update_layout(barmode="overlay", template="plotly_dark", height=420,
                      title="Volume at price · recent trades", xaxis_title="Contracts / size",
                      yaxis_title="Price", margin=dict(l=10,r=10,t=40,b=10))
    st.plotly_chart(bar, use_container_width=True)

st.divider()
st.subheader("Live Liquidity · L2 Order Book")
bids, asks, imbalance = summarize_orderbook(book)
x,y,z = st.columns(3)
x.metric("Bid depth", f"{bids:,.2f}")
y.metric("Ask depth", f"{asks:,.2f}")
z.metric("Bid/ask depth imbalance", f"{imbalance:+.1%}" if imbalance is not None else "—")
ob = book.get("result", book)
buy = ob.get("buy", []) if isinstance(ob,dict) else []
sell = ob.get("sell", []) if isinstance(ob,dict) else []
bid_df = pd.DataFrame([{"Bid price": num(r.get("price")), "Bid size": num(r.get("size") or r.get("depth"))} for r in buy])
ask_df = pd.DataFrame([{"Ask price": num(r.get("price")), "Ask size": num(r.get("size") or r.get("depth"))} for r in sell])
c1,c2 = st.columns(2)
with c1:
    st.markdown("**Bids**")
    st.dataframe(bid_df, use_container_width=True, hide_index=True)
with c2:
    st.markdown("**Asks**")
    st.dataframe(ask_df, use_container_width=True, hide_index=True)

st.divider()
st.subheader("Absorption watchlist")
flags = absorption_flags(fp)
if flags:
    for f in flags:
        st.write(f"• {f}")
else:
    st.info("No standout absorption candidate in the currently available recent prints. Absorption is a heuristic and needs price-reaction confirmation.")

with st.expander("Data & methodology"):
    st.markdown("""
    - **Candles:** Delta Exchange OHLC history endpoint.
    - **Footprint:** recent public trades binned by price; the aggressor side is taken from the API's `side` field where available.
    - **Liquidity:** current L2 order-book snapshot. Resting orders can be cancelled and are not proof of executed demand/supply.
    - **Absorption:** a simple heuristic based on unusually large one-sided traded volume at a price bucket. It is not a confirmed institutional-flow signal.
    - **Refresh:** Streamlit reruns the data requests at the selected interval; this is polling, not a persistent WebSocket stream.
    """)
st.caption("Educational market-analysis tool only. No trade execution, no guaranteed signals. Verify contract specifications, liquidity, fees and risk before trading.")
