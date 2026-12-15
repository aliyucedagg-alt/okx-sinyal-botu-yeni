
import os
import json
import time
import requests
from datetime import datetime, timezone, timedelta

OKX = "https://www.okx.com"
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
STATE_FILE = "signal_state.json"

TIMEFRAMES = ["15m", "1H"]
MIN_VOLUME = 500000
MAX_PAIRS = 400

session = requests.Session()

def get(url, params=None):
    r = session.get(url, params=params, timeout=25)
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "0":
        raise RuntimeError(str(data))
    return data["data"]

def send_telegram(message):
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram token veya chat ID eksik")

    r = session.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": message},
        timeout=25
    )
    r.raise_for_status()
    result = r.json()
    if not result.get("ok"):
        raise RuntimeError(str(result))

def load_state():
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)

def candle_type(c):
    o, h, l, close = c["o"], c["h"], c["l"], c["c"]
    size = h - l

    if size <= 0:
        return None

    body = abs(close - o)
    upper = h - max(o, close)
    lower = min(o, close) - l

    if body / size > 0.10:
        return None

    if upper / size <= 0.10 and lower / size >= 0.60:
        return "Dragonfly"

    if lower / size <= 0.10 and upper / size >= 0.60:
        return "Gravestone"

    if upper / size >= 0.25 and lower / size >= 0.25:
        return "Long-Legged"

    return None

def get_closed_candles(symbol, timeframe):
    raw = get(
        f"{OKX}/api/v5/market/candles",
        {
            "instId": symbol,
            "bar": timeframe,
            "limit": "100"
        }
    )

    candles = []

    for x in reversed(raw):
        if len(x) < 9 or x[8] != "1":
            continue

        candles.append({
            "time": int(x[0]),
            "o": float(x[1]),
            "h": float(x[2]),
            "l": float(x[3]),
            "c": float(x[4])
        })

    return candles

def trend_before(candles):
    previous = candles[-5:-2]

    if len(previous) != 3:
        return None

    closes = [c["c"] for c in previous]

    falling = (
        closes[0] > closes[1] > closes[2]
        and sum(c["c"] < c["o"] for c in previous) >= 2
    )

    rising = (
        closes[0] < closes[1] < closes[2]
        and sum(c["c"] > c["o"] for c in previous) >= 2
    )

    if falling:
        return "DOWN"

    if rising:
        return "UP"

    return None

def scan_pair(symbol, timeframe):
    candles = get_closed_candles(symbol, timeframe)

    if len(candles) < 30:
        return []

    # Son kapanmış mum teyit, önceki mum doji adayı.
    pattern = candles[-2]
    confirm = candles[-1]

    kind = candle_type(pattern)

    if kind is None:
        return []

    trend = trend_before(candles)

    if trend is None:
        return []

    signals = []

    # Düşüş sonrası Dragonfly veya Long-Legged doji ve yukarı teyit.
    if (
        trend == "DOWN"
        and kind in ("Dragonfly", "Long-Legged")
        and confirm["c"] > confirm["o"]
        and confirm["c"] > pattern["h"]
    ):
        signals.append(("AL", kind, pattern["time"]))

    # Yükseliş sonrası Gravestone veya Long-Legged doji ve aşağı teyit.
    elif (
        trend == "UP"
        and kind in ("Gravestone", "Long-Legged")
        and confirm["c"] < confirm["o"]
        and confirm["c"] < pattern["l"]
    ):
        signals.append(("SAT", kind, pattern["time"]))

    return signals

def main():
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram bilgileri eksik")

    print("OKX Doji taraması başladı")

    instruments = get(
        f"{OKX}/api/v5/public/instruments",
        {"instType": "SWAP"}
    )

    tickers = get(
        f"{OKX}/api/v5/market/tickers",
        {"instType": "SWAP"}
    )

    allowed = {
        x["instId"] for x in instruments
        if x.get("settleCcy") == "USDT"
        and x.get("state") == "live"
    }

    volumes = []

    for t in tickers:
        symbol = t["instId"]

        if symbol not in allowed:
            continue

        try:
            volume = (
                float(t.get("volCcy24h", 0))
                * float(t.get("last", 0))
            )

            if volume >= MIN_VOLUME:
                volumes.append((symbol, volume))

        except (ValueError, TypeError):
            continue

    volumes.sort(key=lambda x: x[1], reverse=True)
    pairs = [x[0] for x in volumes[:MAX_PAIRS]]

    print(f"Hacim şartını geçen: {len(volumes)}")
    print(f"Taranacak parite: {len(pairs)}")

    state = load_state()
    sent = 0
    errors = 0

    for number, symbol in enumerate(pairs, 1):
        for timeframe in TIMEFRAMES:
            try:
                signals = scan_pair(symbol, timeframe)

                for direction, kind, candle_time in signals:
                    key = f"{symbol}|{timeframe}|{candle_time}|{direction}"

                    if key in state:
                        continue

                    candle_date = datetime.fromtimestamp(
                        candle_time / 1000,
                        timezone(timedelta(hours=3))
                    ).strftime("%Y-%m-%d %H:%M UTC")

                    message = (
                        "OKX DOJI SİNYAL\n"
                        f"Parite: {symbol}\n"
                        f"Doji: {kind}\n"
                        f"Yön: {direction}\n"
                        f"Grafik: {timeframe}\n"
                        f"Doji zamanı: {candle_date}\n"
                        "Teyit: Kapanmış mum"
                    )

                    send_telegram(message)
                    state[key] = int(time.time())
                    save_state(state)
                    sent += 1

                time.sleep(0.12)

            except Exception as e:
                errors += 1
                print(f"Hata {symbol} {timeframe}: {e}")

        if number % 25 == 0:
            print(f"{number}/{len(pairs)} parite tarandı")

    cutoff = int(time.time()) - 7 * 24 * 60 * 60
    state = {
        k: v for k, v in state.items()
        if v > cutoff
    }

    save_state(state)

    print(f"Tarama tamamlandı. Sinyal: {sent}. Hata: {errors}")

if __name__ == "__main__":
    main()
