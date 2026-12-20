"""Live prices for the get_live_price tool.

Tries Deriv's public WebSocket API (no login needed for market data). If the
connection fails or times out, it falls back to a simulated price so the agent
never hangs on a slow network. The response always says which source was used,
so the agent can never pass off a simulated price as a real one.
"""
import asyncio
import json
import random
import time

from app import config

DERIV_WS_URL = "wss://ws.derivws.com/websockets/v3?app_id=1089"  # 1089 = Deriv's public test app id
TIMEOUT_SECONDS = 4

SYMBOLS = {
    "R_10": "Volatility 10 Index",
    "R_25": "Volatility 25 Index",
    "R_50": "Volatility 50 Index",
    "R_75": "Volatility 75 Index",
    "R_100": "Volatility 100 Index",
    "frxEURUSD": "EUR/USD",
    "frxGBPUSD": "GBP/USD",
    "cryBTCUSD": "BTC/USD",
}

# Rough reference levels for the simulated fallback
_SIM_BASE = {"R_10": 6200.0, "R_25": 2900.0, "R_50": 180.0, "R_75": 41000.0, "R_100": 1300.0,
             "frxEURUSD": 1.08, "frxGBPUSD": 1.27, "cryBTCUSD": 95000.0}


def normalise_symbol(text: str) -> str | None:
    """Map things like 'volatility 100', 'V100', 'eurusd', 'bitcoin' to an API symbol."""
    t = text.lower().replace(" ", "").replace("/", "").replace("_", "")
    aliases = {
        "eurusd": "frxEURUSD", "gbpusd": "frxGBPUSD", "btc": "cryBTCUSD", "btcusd": "cryBTCUSD",
        "bitcoin": "cryBTCUSD",
    }
    for key, sym in aliases.items():
        if key in t:
            return sym
    for n in ("100", "75", "50", "25", "10"):
        if f"volatility{n}" in t or f"v{n}" in t or t in (f"r{n}",):
            return f"R_{n}"
    for sym in SYMBOLS:
        if sym.lower().replace("_", "") == t:
            return sym
    return None


async def _fetch_tick(symbol: str) -> float:
    import websockets  # imported lazily so tests don't need a network library at import time

    async with websockets.connect(DERIV_WS_URL, open_timeout=TIMEOUT_SECONDS) as ws:
        await ws.send(json.dumps({"ticks_history": symbol, "count": 1, "end": "latest", "style": "ticks"}))
        raw = await asyncio.wait_for(ws.recv(), timeout=TIMEOUT_SECONDS)
        data = json.loads(raw)
        if "error" in data:
            raise RuntimeError(data["error"].get("message", "API error"))
        return float(data["history"]["prices"][-1])


def get_price(symbol: str) -> dict:
    if symbol not in SYMBOLS:
        return {"error": f"Unknown symbol {symbol}. Known: {', '.join(SYMBOLS)}"}
    if config.LIVE_MARKET_FEED:
        try:
            price = asyncio.run(_fetch_tick(symbol))
            return {"symbol": symbol, "name": SYMBOLS[symbol], "price": price,
                    "source": "live (Deriv public API)", "timestamp": int(time.time())}
        except Exception as exc:  # network down, blocked, timeout...
            fallback_reason = f"{type(exc).__name__}"
        else:
            fallback_reason = ""
    else:
        fallback_reason = "live feed disabled"
    base = _SIM_BASE[symbol]
    price = round(base * (1 + random.uniform(-0.002, 0.002)), 5 if base < 10 else 2)
    return {"symbol": symbol, "name": SYMBOLS[symbol], "price": price,
            "source": f"simulated ({fallback_reason})", "timestamp": int(time.time())}
