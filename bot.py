
import os
import json
import time
import requests
from datetime import datetime, timezone

OKX = "https://www.okx.com"
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
STATE_FILE = "signal_state.json"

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
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    r = requests.post(
        url,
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

def rsi(values, period=14):
    if len(values) < period + 1:
        return []
    gains = []
    losses = []
    result = [None] * period

    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    def calc(g, l):
        if l == 0:
            return 100.0
        return 100 - (100 / (1 + g / l))

    result.append(calc(avg_gain, avg_loss))

    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        gain = max(change, 0)
        loss = max(-change, 0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        result.append(calc(avg_gain, avg_loss))

    return result

def candle_type(c):
    o, h, l, close = c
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

def scan_pair(symbol):
    raw = get(
        f"{OKX}/api/v5/market/candles",
        {"instId": symbol, "bar": "15m", "limit": "100"}
    )

    candles = []
    for x in reversed(raw):
        candles.append([
            float(x[1]), float(x[2]),
            float(x[3]), float(x[4])
        ])

    if len(candles) < 30:
        return []

    # Son mum henüz kapanmamış olabilir; onu kullanma.
    closed = candles[:-1]
    closes = [c[3] for c in closed]
    signals = []

    values = rsi(closes)
    if len(values) >= 2 and values[-1] is not None and values[-2] is not None:
        if values[-2] < 30 and values[-1] >= 30:
            signals.append(("RSI AL", "AL"))
        if values[-2] > 70 and values[-1] <= 70:
            signals.append(("RSI SAT", "SAT"))

    # Doji mumundan sonraki kapanmış mum kırılımı teyit eder.
    pattern = closed[-2]
    confirm = closed[-1]
    kind = candle_type(pattern)

    if kind:
        previous = closed[-5:-2]
        up_trend = all(previous[i][3] > previous[i][0] for i in range(3))
        down_trend = all(previous[i][3] < previous[i][0] for i in range(3))

        if kind == "Dragonfly" and down_trend and confirm[3] > pattern[1]:
            signals.append((f"{kind} AL", "AL"))

        elif kind == "Gravestone" and up_trend and confirm[3] < pattern[2]:
            signals.append((f"{kind} SAT", "SAT"))

        elif kind == "Long-Legged":
            if down_trend and confirm[3] > pattern[1]:
                signals.append((f"{kind} AL", "AL"))
            elif up_trend and confirm[3] < pattern[2]:
                signals.append((f"{kind} SAT", "SAT"))

    return signals

def main():
    print("OKX sinyal taraması başladı")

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
            volume = float(t.get("volCcy24h", 0)) * float(t.get("last", 0))
            if volume > 0:
                volumes.append((symbol, volume))
        except Exception:
            pass

    volumes.sort(key=lambda x: x[1], reverse=True)
    pairs = [x[0] for x in volumes[:400]]

    print(f"Taranacak parite: {len(pairs)}")

    state = load_state()
    sent = 0

    for number, symbol in enumerate(pairs, 1):
        try:
            signals = scan_pair(symbol)

            for label, direction in signals:
                key = f"{symbol}|{label}|15m"
                if key in state:
                    continue

                message = (
                    f"OKX SİNYAL\n"
                    f"Parite: {symbol}\n"
                    f"Sinyal: {label}\n"
                    f"Yön: {direction}\n"
                    f"Grafik: 15 dakika\n"
                    f"Zaman: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
                )
                telegram(message)
                state[key] = int(time.time())
                sent += 1

            if number % 50 == 0:
                print(f"{number}/{len(pairs)} parite tarandı")

            time.sleep(0.12)

        except Exception as e:
            print(f"Hata {symbol}: {e}")

    # Eski kayıtları 7 gün sonra temizle.
    cutoff = int(time.time()) - 7 * 24 * 60 * 60
    state = {k: v for k, v in state.items() if v > cutoff}
    save_state(state)

    print(f"Tarama tamamlandı. Yeni sinyal: {sent}")

if __name__ == "__main__":
    main()
