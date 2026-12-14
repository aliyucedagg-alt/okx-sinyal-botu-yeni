
import os
import json
import time
import requests
from datetime import datetime, timezone

OKX = "https://www.okx.com"
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
STATE_FILE = "signal_state.json"

TIMEFRAMES = ["15m", "1H"]
MIN_VOLUME = 500000
MAX_PAIRS = 400

def get(url, params=None):
    r = requests.get(url, params=params, timeout=20)
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "0":
        raise RuntimeError(str(data))
    return data["data"]

def telegram(message):
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram bilgileri eksik")
    r = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": message},
        timeout=20
    )
    r.raise_for_status()

def load_state():
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)

def candle_type(c):
    o, h, l, close = c[:4]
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

def trend_before(candles, direction):
    previous = candles[-5:-2]

    if len(previous) != 3:
        return False

    closes = [c[3] for c in previous]

    if direction == "DOWN":
        return (
            closes[0] > closes[1] > closes[2]
            and sum(c[3] < c[0] for c in previous) >= 2
        )

    if direction == "UP":
        return (
            closes[0] < closes[1] < closes[2]
            and sum(c[3] > c[0] for c in previous) >= 2
        )

    return False

def scan_pair(symbol, timeframe):
    raw = get(
        f"{OKX}/api/v5/market/candles",
        {
            "instId": symbol,
            "bar": timeframe,
            "limit": "100"
        }
    )

    # Yalnızca OKX tarafından kapanmış olarak işaretlenen mumlar.
    closed = []

    for x in reversed(raw):
        if len(x) < 9 or x[8] != "1":
            continue

        closed.append([
            float(x[1]),
            float(x[2]),
            float(x[3]),
            float(x[4]),
            int(x[0])
        ])

    if len(closed) < 30:
        return []

    # Son kapanmış mum teyit, bir önceki mum doji adayı.
    pattern = closed[-2]
    confirm = closed[-1]

    kind = candle_type(pattern)

    if not kind:
        return []

    signals = []

    # AL: Önce düşüş, sonra doji, ardından yukarı teyit.
    if (
        kind in ("Dragonfly", "Long-Legged")
        and trend_before(closed, "DOWN")
        and confirm[3] > confirm[0]
        and confirm[3] > pattern[1]
    ):
        signals.append((
            f"{kind} AL",
            "AL",
            pattern[4]
        ))

    # SAT: Önce yükseliş, sonra doji, ardından aşağı teyit.
    if (
        kind in ("Gravestone", "Long-Legged")
        and trend_before(closed, "UP")
        and confirm[3] < confirm[0]
        and confirm[3] < pattern[2]
    ):
        signals.append((
            f"{kind} SAT",
            "SAT",
            pattern[4]
        ))

    return signals

def main():
    print("OKX Doji Botu başladı")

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

        except Exception:
            pass

    volumes.sort(key=lambda x: x[1], reverse=True)
    pairs = [x[0] for x in volumes[:MAX_PAIRS]]

    print(f"Hacim şartını geçen: {len(volumes)}")
    print(f"Taranacak parite: {len(pairs)}")

    state = load_state()
    sent = 0

    for number, symbol in enumerate(pairs, 1):

        for timeframe in TIMEFRAMES:
            try:
                signals = scan_pair(symbol, timeframe)

                for label, direction, candle_time in signals:

                    key = f"{symbol}|{timeframe}|{candle_time}|{direction}"

                    if key in state:
                        continue

                    message = (
                        f"OKX DOJI SİNYAL\n"
                        f"Parite: {symbol}\n"
                        f"Sinyal: {label}\n"
                        f"Yön: {direction}\n"
                        f"Grafik: {timeframe}\n"
                        f"Doji zamanı: "
                        f"{datetime.fromtimestamp(candle_time / 1000, timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n"
                        f"Teyit: Kapanmış mum"
                    )

                    telegram(message)
                    state[key] = int(time.time())
                    sent += 1

                time.sleep(0.12)

            except Exception as e:
                print(f"Hata {symbol} {timeframe}: {e}")

        if number % 25 == 0:
            print(f"{number}/{len(pairs)} parite tarandı")

    cutoff = int(time.time()) - 7 * 24 * 60 * 60
    state = {
        k: v for k, v in state.items()
        if v > cutoff
    }

    save_state(state)

    print(f"Tarama tamamlandı. Yeni sinyal: {sent}")

if __name__ == "__main__":
    main()
