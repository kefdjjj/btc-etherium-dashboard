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
.stApp{background:#f4f0e3;color:#29261f}
.block-container{padding-top:1.2rem;padding-bottom:2rem;max-width:1500px}
h1,h2,h3{color:#211f1a}
[data-testid="stMetric"]{background:#fffdf7;border:1px solid #ded6c2;padding:12px;border-radius:12px}
[data-testid="stMetricLabel"]{color:#716b5d}
[data-testid="stMetricValue"]{color:#25231e}
[data-testid="stExpander"]{background:#fffdf8;border:1px solid #ded6c2;border-radius:12px}
div[data-baseweb="select"]>div{background:#fffdf8;border-color:#d9d1bf}
div.stButton>button{border-radius:10px}
.small-muted{color:#8a806b;font-size:12px}
.stepbar{display:flex;gap:9px;flex-wrap:wrap;margin:12px 0 20px}
.step{border:1px solid #d6cdb8;border-radius:22px;padding:6px 13px;color:#817862;font-size:12px;font-weight:700;letter-spacing:.04em;background:#f8f5eb}
.step.active{background:#c39316;border-color:#c39316;color:#211b0c}
.step.done{border-color:#64a887;color:#32815f;background:#eff8f1}
.panel{background:#fffdf8;border:1px solid #ded6c2;border-radius:14px;padding:14px}
</style>
""", unsafe_allow_html=True)

st.title("📊 Delta Exchange · Order Flow Terminal")
st.caption("BTC & ETH Options  •  Candles  •  Footprint  •  Buying vs Selling  •  Liquidity")
st.markdown("**Analysis workspace**")
view = st.radio(
    "Choose analysis view",
    ["3 · ORDER FLOW", "2 · PRICE ACTION", "4 · KEY LEVELS"],
    index=0,
    horizontal=True,
    label_visibility="collapsed",
    key="analysis_view"
)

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
    st.markdown(f"### {underlying_choice} · {selected}")
    st.caption(f"{product.get('_option_type','OPTION')} OPTION  ·  STRIKE {product.get('_strike','—')}  ·  EXPIRY {str(product.get('_expiry','—'))[:10]}  ·  {product.get('state','—').upper()}")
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

if view == "3 · ORDER FLOW":
    st.divider()
    st.subheader("3 · Order Flow Footprint")
    st.caption("SELLING and BUYING volume grouped at each traded price — matching the side-by-side footprint layout in your reference video. Data is based on the recent public trade prints returned by Delta.")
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
        ladder = fp.sort_values("price", ascending=False).copy()
        ladder["Selling"] = ladder["sell_volume"]
        ladder["Buying"] = ladder["buy_volume"]
        ladder["Delta"] = ladder["delta"]
        ladder["Buy/Sell"] = ladder["imbalance"]
        ladder = ladder.rename(columns={"price":"Price"})
        ladder = ladder[["Price","Selling","Buying","Delta","Buy/Sell"]]
        max_sell = max(float(ladder["Selling"].max()), 1e-9)
        max_buy = max(float(ladder["Buying"].max()), 1e-9)
        def shade_sell(v):
            alpha = 0.10 + 0.42 * min(float(v)/max_sell, 1)
            return f"background-color: rgba(220, 72, 85, {alpha:.2f}); color:#5e252b; font-weight:600"
        def shade_buy(v):
            alpha = 0.10 + 0.42 * min(float(v)/max_buy, 1)
            return f"background-color: rgba(42, 160, 104, {alpha:.2f}); color:#174b32; font-weight:600"
        styled = (ladder.style
                  .format({"Price":"{:,.4f}","Selling":"{:,.4f}","Buying":"{:,.4f}","Delta":"{:+,.4f}","Buy/Sell":lambda v: f"{v:.2f}x" if pd.notna(v) else "—"})
                  .map(shade_sell, subset=["Selling"])
                  .map(shade_buy, subset=["Buying"])
                  .set_properties(**{"text-align":"center","border":"1px solid #eee7d8"})
                  .set_table_styles([{"selector":"th","props":[("background-color","#eee8d8"),("color","#4b4538"),("text-align","center")]}]))
        st.markdown("**SELLING**　　　　　　　　　**BUYING**")
        st.dataframe(styled, use_container_width=True, hide_index=True, height=min(560, 42*len(ladder)+45))
        st.caption("Darker red/green cells indicate larger traded volume at that price. This is a visual intensity scale, not an exchange-defined signal.")



elif view == "2 · PRICE ACTION":
    st.divider()
    st.subheader("2 · Price Action · Candlestick Chart")
    if candles.empty:
        st.warning("No candle history returned for this contract.")
    else:
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=.04,
                            row_heights=[.76,.24])
        fig.add_trace(go.Candlestick(x=candles["time"], open=candles["open"], high=candles["high"],
                                     low=candles["low"], close=candles["close"], name="Price"), row=1,col=1)
        fig.add_trace(go.Bar(x=candles["time"], y=candles["volume"], name="Volume", marker_color="#64748b"), row=2,col=1)
        fig.update_layout(height=560, template="plotly_white", paper_bgcolor="#fffdf8", plot_bgcolor="#fffdf8",
                          margin=dict(l=10,r=10,t=25,b=10), xaxis_rangeslider_visible=False,
                          legend_orientation="h", font=dict(color="#373329"))
        fig.update_yaxes(title_text="Price", row=1,col=1)
        fig.update_yaxes(title_text="Volume", row=2,col=1)
        st.plotly_chart(fig, use_container_width=True)



else:
    st.subheader("4 · Key Levels")
    st.caption("Key levels are calculated from the currently loaded candle history. They are reference levels, not guaranteed support or resistance.")
    if not candles.empty:
        recent = candles.tail(min(50, len(candles)))
        support = float(recent["low"].min())
        resistance = float(recent["high"].max())
        k1, k2, k3 = st.columns(3)
        k1.metric("Recent support", f"{support:,.4f}")
        k2.metric("Recent resistance", f"{resistance:,.4f}")
        k3.metric("Latest close", f"{float(recent['close'].iloc[-1]):,.4f}")
    else:
        st.info("No candle history available to calculate key levels.")

if view == "3 · ORDER FLOW":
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
