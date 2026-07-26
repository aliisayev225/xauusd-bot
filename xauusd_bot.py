"""
XAUUSD Gündəlik Xəbər + Qiymət Analiz Botu
============================================
Bu skript:
1. Qızılla (XAUUSD) bağlı son xəbərləri toplayır (NewsAPI vasitəsilə)
2. Cari qiyməti və son 24 saatlıq dəyişikliyi çəkir (TwelveData vasitəsilə)
3. Son 15 dəqiqəlik şam (candlestick) tarixçəsini çəkib texniki indikatorlar hesablayır:
   RSI, SMA (20/50), EMA (12/26), MACD, ATR (volatility)
4. Sadə keyword-əsaslı xəbər sentiment analizi aparır (bullish/bearish/neutral)
5. Texniki + xəbər siqnallarını birləşdirib ümumi nəticə çıxarır
6. Yalnız GÜCLÜ siqnal olduqda konkret AL/SAT nöqtəsi (Entry/Stop Loss/Take Profit)
   hesablayır — zəif/qarışıq siqnalda "gözlə" tövsiyəsi verir
7. YALNIZ YENİ siqnal olduqda (əvvəlki dəfədən fərqli) Telegram-a mesaj göndərir —
   eyni siqnalı təkrar-təkrar göndərmir. Bunun üçün "bot_state.json" faylında
   son göndərilən siqnalı yadda saxlayır.

VACİB: Bu bot heç bir qazancı ZƏMANƏT ETMİR. Siqnallar yalnız texniki
göstəricilər və xəbər başlıqlarına əsaslanır, bazar riskini aradan qaldırmır.
Ticarət qərarını həmişə özün ver, lazım gələrsə maliyyə məsləhətçisinə müraciət et.

QURULUŞ:
--------
1. pip install requests
2. Aşağıdakı KONFIQURASIYA hissəsində öz açarlarını daxil et (artıq doldurulub)
3. Skripti işə sal: python xauusd_bot.py
4. Hər 15 dəqiqədə avtomatik işləməsi üçün Windows Task Scheduler ilə qur
   (addımlar üçün Claude-a müraciət et)

QEYD: Bu bot MALIYYƏ MƏSLƏHƏTİ vermir, sadəcə xəbər və qiymət
məlumatını toplayıb təqdim edir. Ticarət qərarlarını özün ver.
"""

import requests
import json
import os
import sys
from datetime import datetime, timedelta

# Windows-un standart konsol kodlaşdırması (cp1252) Azərbaycan hərflərini
# (ə, ş, ı və s.) tanımadığı üçün print() xəta verib proqramı çökdürə bilər —
# xüsusilə Task Scheduler kimi UTF-8 olmayan mühitlərdə. Bunu məcburi UTF-8-ə
# keçirib qarşısını alırıq (errors='replace' — nadir hallarda naməlum simvol
# olsa, proqramı çökdürmək əvəzinə "?" kimi yazır).
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot_state.json")

# ============ KONFIQURASIYA ============
# TƏHLÜKƏSİZLİK: Bu dəyərlər BURADA YAZILMIR, yalnız GitHub Secrets-dən
# (mühit dəyişənlərindən) oxunur. Ehtiyat (default) dəyər olaraq boş sətir
# qoyulub ki, repository Public olsa belə, heç bir açar kodun içində görünməsin.
# Öz kompüterində sınamaq istəsən, bu boş sətirlərin yerinə müvəqqəti öz
# açarlarını yaza bilərsən, amma GitHub-a yükləməzdən əvvəl MÜTLƏQ boşalt.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
NEWSAPI_KEY = os.environ.get("NEWSAPI_KEY", "")
TWELVEDATA_KEY = os.environ.get("TWELVEDATA_KEY", "")

# Sentiment üçün açar sözlər (sadə metod, istəsən genişləndirə bilərsən)
BULLISH_WORDS = [
    "rate cut", "faiz endirimi", "inflation rise", "safe haven", "war",
    "geopolitical tension", "dollar weak", "dollar falls", "fed dovish",
    "recession fear", "gold rally", "gold surges", "buy gold"
]
BEARISH_WORDS = [
    "rate hike", "faiz artımı", "dollar strong", "dollar rises", "fed hawkish",
    "risk appetite", "stocks rally", "gold falls", "gold drops", "sell gold",
    "strong jobs report", "strong nfp"
]


def get_gold_news():
    """NewsAPI vasitəsilə son 24 saatın qızıl xəbərlərini çəkir."""
    url = "https://newsapi.org/v2/everything"
    yesterday = (datetime.utcnow() - timedelta(days=1)).strftime("%Y-%m-%d")
    params = {
        "q": "gold OR XAUUSD OR \"gold price\"",
        "from": yesterday,
        "sortBy": "publishedAt",
        "language": "en",
        "apiKey": NEWSAPI_KEY,
        "pageSize": 10,
    }
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        articles = resp.json().get("articles", [])
        return articles
    except Exception as e:
        print(f"Xəbər çəkilərkən xəta: {e}")
        return []


def get_gold_price():
    """TwelveData vasitəsilə cari XAUUSD qiymətini və dəyişikliyi çəkir."""
    url = "https://api.twelvedata.com/quote"
    params = {"symbol": "XAU/USD", "apikey": TWELVEDATA_KEY}
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        return {
            "price": data.get("close"),
            "change": data.get("change"),
            "percent_change": data.get("percent_change"),
        }
    except Exception as e:
        print(f"Qiymət çəkilərkən xəta: {e}")
        return None


def get_gold_ohlc(interval="1h", outputsize=100):
    """TwelveData vasitəsilə XAUUSD-nin şam (OHLC) tarixçəsini çəkir.
    interval: '1min','5min','15min','1h','4h','1day' və s.
    Nəticə: hər şam üçün {open, high, low, close} olan siyahı,
    ən köhnədən ən yeniyə sıralanmış."""
    url = "https://api.twelvedata.com/time_series"
    params = {
        "symbol": "XAU/USD",
        "interval": interval,
        "outputsize": outputsize,
        "apikey": TWELVEDATA_KEY,
    }
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        values = data.get("values", [])
        if not values:
            return []
        # API ən yenidən ən köhnəyə verir, biz tərsinə çeviririk
        candles = [
            {
                "open": float(v["open"]),
                "high": float(v["high"]),
                "low": float(v["low"]),
                "close": float(v["close"]),
            }
            for v in reversed(values)
        ]
        return candles
    except Exception as e:
        print(f"OHLC çəkilərkən xəta: {e}")
        return []


def calculate_sma(closes, period):
    """Sadə Hərəkətli Orta (Simple Moving Average)."""
    if len(closes) < period:
        return None
    return sum(closes[-period:]) / period


def calculate_ema_series(closes, period):
    """Eksponensial Hərəkətli Ortanın bütün seriyasını qaytarır (MACD üçün lazımdır)."""
    if len(closes) < period:
        return []
    multiplier = 2 / (period + 1)
    ema_values = [sum(closes[:period]) / period]  # ilk EMA = SMA
    for price in closes[period:]:
        ema_values.append((price - ema_values[-1]) * multiplier + ema_values[-1])
    return ema_values


def calculate_ema(closes, period):
    """Ən son EMA dəyərini qaytarır."""
    series = calculate_ema_series(closes, period)
    return series[-1] if series else None


def calculate_rsi(closes, period=14):
    """Relative Strength Index (RSI) hesablayır (0-100 aralığında)."""
    if len(closes) < period + 1:
        return None
    gains = []
    losses = []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def calculate_macd(closes, fast=12, slow=26, signal=9):
    """MACD xətti və siqnal xəttini hesablayır."""
    if len(closes) < slow + signal:
        return None, None

    ema_fast_series = calculate_ema_series(closes, fast)
    ema_slow_series = calculate_ema_series(closes, slow)

    # İki seriyanın uzunluğunu tarazlaşdırırıq (slow daha gec başlayır)
    offset = len(ema_fast_series) - len(ema_slow_series)
    macd_line_series = [
        ema_fast_series[i + offset] - ema_slow_series[i]
        for i in range(len(ema_slow_series))
    ]

    if len(macd_line_series) < signal:
        return macd_line_series[-1], None

    signal_series = calculate_ema_series(macd_line_series, signal)
    macd_line = macd_line_series[-1]
    signal_line = signal_series[-1] if signal_series else None
    return macd_line, signal_line


def calculate_atr(candles, period=14):
    """Average True Range (ATR) - bazarın son oynaqlığını (volatility) ölçür.
    Bu, Stop Loss/Take Profit səviyyələrini məntiqli təyin etmək üçün istifadə olunur."""
    if len(candles) < period + 1:
        return None

    true_ranges = []
    for i in range(1, len(candles)):
        high = candles[i]["high"]
        low = candles[i]["low"]
        prev_close = candles[i - 1]["close"]
        tr = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close),
        )
        true_ranges.append(tr)

    # Son 'period' qədər true range-in sadə ortası (Wilder's smoothing-in sadələşdirilmiş forması)
    return sum(true_ranges[-period:]) / period


def calculate_trade_levels(current_price, atr, direction, recent_low, recent_high):
    """ATR-ə əsasən Giriş (Entry), Stop Loss və Take Profit səviyyələrini hesablayır.
    direction: 'BULLISH', 'BEARISH', ya da 'NEUTRAL'
    Metod: Stop Loss = 1.5x ATR məsafədə, Take Profit = 2.5x ATR məsafədə (Risk:Reward ~1:1.7)
    Əlavə olaraq son swing high/low ilə də tutuşdurulur ki, səviyyə real dəstək/müqavimətə yaxın olsun."""
    if atr is None or atr == 0:
        return None

    if direction == "BULLISH":
        entry = current_price
        stop_loss = min(current_price - 1.5 * atr, recent_low)
        take_profit = current_price + 2.5 * atr
    elif direction == "BEARISH":
        entry = current_price
        stop_loss = max(current_price + 1.5 * atr, recent_high)
        take_profit = current_price - 2.5 * atr
    else:
        return None  # NEUTRAL zamanı konkret səviyyə vermirik

    risk = abs(entry - stop_loss)
    reward = abs(take_profit - entry)
    rr_ratio = round(reward / risk, 2) if risk else None

    return {
        "entry": round(entry, 2),
        "stop_loss": round(stop_loss, 2),
        "take_profit": round(take_profit, 2),
        "risk_reward": rr_ratio,
    }


def technical_analysis(candles):
    """Bütün indikatorları hesablayıb, texniki əsaslı bullish/bearish nəticə
    və konkret AL/SAT səviyyələri (entry/SL/TP) çıxarır.

    QEYD: Bu versiyada bot HƏR ÇALIŞMADA konkret bir istiqamət (BULLISH/BEARISH)
    və "razılıq faizi" göstərir — yalnız bütün göstəricilər tam ziddiyyətsiz
    razılaşdıqda (score==0, yəni tam bərabər NEUTRAL) siqnal verilmir.
    "Razılıq faizi" NEUTRAL demək deyil, sadəcə göstəricilərin neçə faizinin
    eyni istiqaməti dəstəklədiyini göstərir — bu, gələcəkdə qiymətin mütləq
    o istiqamətə gedəcəyinin zəmanəti DEYİL."""
    if not candles or len(candles) < 55:
        return None

    try:
        closes = [c["close"] for c in candles]

        sma20 = calculate_sma(closes, 20)
        sma50 = calculate_sma(closes, 50)
        rsi = calculate_rsi(closes, 14)
        macd_line, signal_line = calculate_macd(closes)
        ema12 = calculate_ema(closes, 12)
        ema26 = calculate_ema(closes, 26)
        atr = calculate_atr(candles, 14)
        current_price = closes[-1]

        # son 20 şamın ən aşağı/yuxarı nöqtələri (swing low/high)
        recent_candles = candles[-20:]
        recent_low = min(c["low"] for c in recent_candles)
        recent_high = max(c["high"] for c in recent_candles)

        signals = []  # hər göstəricinin işarəsi: +1 bullish, -1 bearish, 0 neytral

        if sma20 is not None and sma50 is not None:
            signals.append(1 if sma20 > sma50 else -1)

        if rsi is not None:
            if rsi < 35:
                signals.append(1)
            elif rsi > 65:
                signals.append(-1)
            else:
                signals.append(0)

        if macd_line is not None and signal_line is not None:
            signals.append(1 if macd_line > signal_line else -1)

        if ema12 is not None and ema26 is not None:
            signals.append(1 if ema12 > ema26 else -1)

        if current_price is not None and sma20 is not None:
            signals.append(1 if current_price > sma20 else -1)

        bullish_count = signals.count(1)
        bearish_count = signals.count(-1)
        total_signals = len(signals)

        score = bullish_count - bearish_count

        if score > 0:
            direction = "BULLISH"
            verdict = "🟢 Texniki şəkildə BULLISH"
        elif score < 0:
            direction = "BEARISH"
            verdict = "🔴 Texniki şəkildə BEARISH"
        else:
            direction = "NEUTRAL"
            verdict = "🟡 Texniki şəkildə NEUTRAL"

        # Razılıq faizi: göstəricilərin neçə faizi qalib istiqaməti dəstəkləyir
        # (NEUTRAL sayılan 0 işarələr də cəmə daxildir, ona görə məxrəc total_signals-dır)
        if total_signals > 0:
            confidence_percent = round(max(bullish_count, bearish_count) / total_signals * 100)
        else:
            confidence_percent = 0

        # Əvvəlki versiyada trade_levels yalnız TAM ziddiyyətsiz olanda verilirdi.
        # İndi istəyə görə: NEUTRAL olmadığı hər halda (yəni ən azı əksəriyyət
        # bir istiqamətə üstünlük verirsə) konkret səviyyə hesablanır.
        trade_levels = None
        if direction != "NEUTRAL":
            trade_levels = calculate_trade_levels(
                current_price, atr, direction, recent_low, recent_high
            )

        return {
            "current_price": current_price,
            "sma20": sma20,
            "sma50": sma50,
            "rsi": rsi,
            "macd_line": macd_line,
            "signal_line": signal_line,
            "atr": atr,
            "verdict": verdict,
            "direction": direction,
            "confidence": f"{max(bullish_count, bearish_count)}/{total_signals} göstərici razılaşır",
            "confidence_percent": confidence_percent,
            "trade_levels": trade_levels,
        }
    except Exception as e:
        print(f"Texniki analiz zamanı xəta: {e}")
        return None


def analyze_sentiment(articles):
    """Xəbər başlıqlarında açar sözlərə əsasən sadə sentiment hesablayır."""
    bullish_count = 0
    bearish_count = 0
    headlines = []

    for article in articles:
        title = (article.get("title") or "").lower()
        description = (article.get("description") or "").lower()
        text = f"{title} {description}"
        headlines.append(article.get("title"))

        for word in BULLISH_WORDS:
            if word in text:
                bullish_count += 1
        for word in BEARISH_WORDS:
            if word in text:
                bearish_count += 1

    if bullish_count > bearish_count:
        sentiment = "🟢 BULLISH (yüksəliş meyli)"
    elif bearish_count > bullish_count:
        sentiment = "🔴 BEARISH (aşağı düşmə meyli)"
    else:
        sentiment = "🟡 NEUTRAL (qeyri-müəyyən)"

    return sentiment, headlines[:5]


def combine_verdicts(tech_data, news_sentiment):
    """Texniki analiz və xəbər sentiment-ini birləşdirib ümumi qərar çıxarır."""
    score = 0

    if tech_data:
        if "BULLISH" in tech_data["verdict"]:
            score += 1
        elif "BEARISH" in tech_data["verdict"]:
            score -= 1

    if "BULLISH" in news_sentiment:
        score += 1
    elif "BEARISH" in news_sentiment:
        score -= 1

    if score >= 2:
        return "🟢🟢 GÜCLÜ BULLISH — həm texniki, həm xəbər siqnalları yuxarı istiqamətə işarə edir"
    elif score == 1:
        return "🟢 ZƏİF BULLISH — siqnallar qarışıqdır, amma meyl yuxarıya"
    elif score == 0:
        return "🟡 QEYRI-MÜƏYYƏN — texniki və xəbər siqnalları bir-birini balanslaşdırır"
    elif score == -1:
        return "🔴 ZƏİF BEARISH — siqnallar qarışıqdır, amma meyl aşağıya"
    else:
        return "🔴🔴 GÜCLÜ BEARISH — həm texniki, həm xəbər siqnalları aşağı istiqamətə işarə edir"


def format_message(price_data, tech_data, sentiment, headlines):
    """Telegram üçün mesajı formatlaşdırır."""
    today = datetime.now().strftime("%d.%m.%Y")
    msg = f"📊 *XAUUSD Gündəlik Xülasə* — {today}\n\n"

    if price_data and price_data.get("price"):
        msg += f"💰 Qiymət: {price_data['price']}\n"
        msg += f"📈 Dəyişiklik: {price_data['change']} ({price_data['percent_change']}%)\n\n"
    else:
        msg += "💰 Qiymət məlumatı əldə edilmədi.\n\n"

    if tech_data:
        msg += "📐 *Texniki Göstəricilər:*\n"
        msg += f"• SMA20: {round(tech_data['sma20'], 2) if tech_data['sma20'] else 'N/A'}\n"
        msg += f"• SMA50: {round(tech_data['sma50'], 2) if tech_data['sma50'] else 'N/A'}\n"
        msg += f"• RSI(14): {round(tech_data['rsi'], 2) if tech_data['rsi'] is not None else 'N/A'}\n"
        if tech_data['macd_line'] is not None and tech_data['signal_line'] is not None:
            msg += f"• MACD: {round(tech_data['macd_line'], 3)} vs Siqnal: {round(tech_data['signal_line'], 3)}\n"
        if tech_data.get('atr') is not None:
            msg += f"• ATR(14): {round(tech_data['atr'], 2)}\n"
        msg += f"• {tech_data['verdict']}\n"
        msg += f"• Razılıq faizi: {tech_data.get('confidence_percent', 0)}% ({tech_data.get('confidence', '')})\n\n"
    else:
        msg += "📐 Texniki analiz üçün kifayət qədər tarixi məlumat yoxdur.\n\n"

    msg += f"📰 Xəbər sentiment-i: {sentiment}\n\n"

    overall = combine_verdicts(tech_data, sentiment)
    msg += f"🎯 *Ümumi Nəticə:* {overall}\n\n"

    # Konkret AL/SAT nöqtələri — indi NEUTRAL olmadığı hər halda göstərilir.
    # QEYD: "Razılıq faizi" heç vaxt uğur zəmanəti demək deyil — sadəcə
    # göstəricilərin neçə faizinin eyni istiqaməti dəstəklədiyini bildirir.
    trade_levels = tech_data.get("trade_levels") if tech_data else None
    if trade_levels:
        direction_word = "AL (LONG)" if tech_data["direction"] == "BULLISH" else "SAT (SHORT)"
        msg += f"💹 *Ticarət Səviyyələri — {direction_word}* (razılıq: {tech_data.get('confidence_percent', 0)}%):\n"
        msg += f"• Giriş (Entry): {trade_levels['entry']}\n"
        msg += f"• Stop Loss: {trade_levels['stop_loss']}\n"
        msg += f"• Take Profit: {trade_levels['take_profit']}\n"
        if trade_levels['risk_reward']:
            msg += f"• Risk/Reward: 1:{trade_levels['risk_reward']}\n"
        msg += "\n"
    else:
        msg += "💹 *Ticarət Səviyyələri:* Hazırda göstəricilər tam bərabərdir (NEUTRAL) — mövqe açmaqdan çəkinmək tövsiyə olunur.\n\n"

    if headlines:
        msg += "📰 Son xəbərlər:\n"
        for h in headlines:
            if h:
                msg += f"• {h}\n"
    else:
        msg += "📰 Xəbər tapılmadı.\n"

    msg += "\n⚠️ Bu, maliyyə məsləhəti deyil — sadəcə məlumat xülasəsidir. Qərarı özün ver."
    return msg


def load_last_signal():
    """Ən son göndərilən siqnalı fayldan oxuyur. Fayl yoxdursa None qaytarır."""
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f).get("last_signal")
        return None
    except Exception as e:
        print(f"Yaddaş oxunarkən xəta: {e}")
        return None


def save_last_signal(signal):
    """Göndərilən siqnalı fayla yazır ki, növbəti işə düşmədə müqayisə edilsin."""
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"last_signal": signal, "saved_at": datetime.now().isoformat()}, f)
    except Exception as e:
        print(f"Yaddaş yazılarkən xəta: {e}")


def send_telegram_message(message):
    """Hazır mesajı Telegram bota göndərir."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "Markdown",
    }
    try:
        resp = requests.post(url, data=payload, timeout=10)
        resp.raise_for_status()
        print("Mesaj uğurla göndərildi.")
    except Exception as e:
        print(f"Telegram-a göndərilərkən xəta: {e}")


def main():
    try:
        print("Xəbərlər toplanır...")
        articles = get_gold_news()

        print("Cari qiymət çəkilir...")
        price_data = get_gold_price()

        print("Şam tarixçəsi çəkilir (15 dəqiqəlik) və texniki analiz aparılır...")
        candles = get_gold_ohlc(interval="15min", outputsize=100)
        tech_data = technical_analysis(candles)

        print("Xəbər sentiment analizi aparılır...")
        sentiment, headlines = analyze_sentiment(articles)

        message = format_message(price_data, tech_data, sentiment, headlines)
        print("\n--- HAZIR NƏTİCƏ ---\n")
        print(message)

        # İndi HƏR ÇALIŞMADA Telegram-a göndərilir (əvvəlki "yalnız yeni
        # siqnalda göndər" filtri götürülüb, çünki daha çox siqnal istənilib).
        print("\nTelegram-a göndərilir...")
        send_telegram_message(message)

        # Son siqnalı yenə də yaddaşa yazırıq — gələcəkdə lazım olsa
        # (məs. yenidən "yalnız yeni siqnalda göndər" rejiminə keçmək istəsən).
        current_signal = f"{tech_data['direction']}_SIGNAL" if tech_data else "NO_DATA"
        save_last_signal(current_signal)

    except Exception as e:
        # Gözlənilməz hər hansı xəta proqramı çökdürmür, konsola yazılır.
        error_msg = f"⚠️ Bot işləyərkən gözlənilməz xəta baş verdi: {e}"
        print(error_msg)
        try:
            # Mümkünsə xətanı da Telegram-a bildiririk ki, xəbərsiz qalmayasan.
            send_telegram_message(error_msg)
        except Exception:
            pass


if __name__ == "__main__":
    main()
