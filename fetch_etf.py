import json
import os
import time
from datetime import datetime, timezone
import requests

START_DATE = "2020-01-01"
OUTPUT_FILE = "etf_data.json"

DEFAULT_TICKERS = [
    "0050", "0052", "0056", "006208", "00713", "00757",
    "00878", "00892", "00904", "00915", "00919", "00927",
    "00929", "00935", "00981A", "00982A", "00991A", "00992A",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}


def load_existing_data(filepath: str) -> dict:
    if not os.path.exists(filepath):
        return {}
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def extract_tickers(existing_data: dict) -> list[str]:
    tickers = []
    seen = set()

    for key, val in existing_data.items():
        if key not in ("updated_at", "last_updated", "etfs", "data", "meta") and isinstance(val, dict):
            code = str(key).strip()
            if code and code not in seen:
                tickers.append(code)
                seen.add(code)

    for sub_key in ("etfs", "data"):
        sub = existing_data.get(sub_key)
        if isinstance(sub, dict):
            for k in sub.keys():
                code = str(k).strip()
                if code and code not in seen:
                    tickers.append(code)
                    seen.add(code)

    for code in DEFAULT_TICKERS:
        if code not in seen:
            tickers.append(code)
            seen.add(code)

    return tickers


def fetch_finmind_dividends(session: requests.Session, code: str) -> list[dict]:
    """從 FinMind 抓取 2020-01-01 至今的完整台股現金股利與除息日"""
    url = "https://api.finmindtrade.com/api/v4/data"
    params = {
        "dataset": "TaiwanStockDividend",
        "data_id": code,
        "start_date": START_DATE,
    }
    try:
        resp = session.get(url, params=params, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return []
        payload = resp.json()
        rows = payload.get("data", [])
        if not isinstance(rows, list):
            return []

        divs_map = {}
        for row in rows:
            ex_date = str(row.get("CashExDividendTradingDate") or "").strip()
            cash_div = row.get("CashEarningsDistribution")
            if not ex_date or len(ex_date) < 10 or cash_div is None:
                continue
            try:
                amt = round(float(cash_div), 4)
            except (ValueError, TypeError):
                continue
            if amt > 0 and ex_date >= START_DATE:
                divs_map[ex_date[:10]] = amt

        return [{"date": d, "amount": a} for d, a in sorted(divs_map.items())]
    except Exception:
        return []


def fetch_yahoo_chart(session: requests.Session, symbol: str, start_ts: int, end_ts: int) -> dict | None:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    params = {
        "period1": start_ts,
        "period2": end_ts,
        "interval": "1d",
        "events": "div",
        "includePrePost": "false",
    }
    try:
        resp = session.get(url, params=params, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        chart = payload.get("chart", {})
        if chart.get("error") or not chart.get("result"):
            return None
        return chart["result"][0]
    except Exception:
        return None


def fetch_yahoo_info(session: requests.Session, code: str, start_ts: int, end_ts: int) -> dict | None:
    for suffix in (".TW", ".TWO"):
        symbol = f"{code}{suffix}"
        result = fetch_yahoo_chart(session, symbol, start_ts, end_ts)
        if not result:
            continue

        meta = result.get("meta", {})
        price = meta.get("regularMarketPrice")
        if price is None:
            closes = (
                result.get("indicators", {})
                .get("quote", [{}])[0]
                .get("close", [])
            )
            valid_closes = [c for c in closes if c is not None]
            price = valid_closes[-1] if valid_closes else None

        divs_list = []
        raw_divs = result.get("events", {}).get("dividends", {})
        if isinstance(raw_divs, dict):
            for _, item in raw_divs.items():
                ts = item.get("date")
                amount = item.get("amount")
                if ts is not None and amount is not None and ts >= start_ts:
                    dt_str = datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone().strftime("%Y-%m-%d")
                    divs_list.append({
                        "date": dt_str,
                        "amount": round(float(amount), 4),
                    })

        divs_list.sort(key=lambda x: x["date"])
        return {
            "name": meta.get("shortName") or meta.get("longName") or "",
            "price": round(float(price), 2) if price is not None else None,
            "divs": divs_list,
        }
    return None


def main() -> None:
    start_dt = datetime.strptime(START_DATE, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    start_ts = int(start_dt.timestamp())
    end_ts = int(datetime.now(timezone.utc).timestamp()) + 86400

    existing_data = load_existing_data(OUTPUT_FILE)
    tickers = extract_tickers(existing_data)

    session = requests.Session()
    output_payload = dict(existing_data)
    success_count = 0

    for idx, code in enumerate(tickers, start=1):
        prev_entry = existing_data.get(code) if isinstance(existing_data.get(code), dict) else {}
        yahoo_info = fetch_yahoo_info(session, code, start_ts, end_ts)
        finmind_divs = fetch_finmind_dividends(session, code)

        # 合併 FinMind 與 Yahoo 的除息紀錄（以日期為鍵去重，確保 2020 至今不漏）
        merged_divs = {}
        if yahoo_info:
            for item in yahoo_info.get("divs", []):
                merged_divs[item["date"]] = item["amount"]
        for item in finmind_divs:
            merged_divs[item["date"]] = item["amount"]

        final_divs = [{"date": d, "amount": a} for d, a in sorted(merged_divs.items())]

        price = yahoo_info.get("price") if yahoo_info else prev_entry.get("price")
        if price is not None or final_divs:
            entry = dict(prev_entry)
            if price is not None:
                entry["price"] = price
            if final_divs:
                entry["divs"] = final_divs
            if yahoo_info and yahoo_info.get("name") and not entry.get("name"):
                entry["name"] = yahoo_info["name"]
            output_payload[code] = entry
            success_count += 1

        if idx % 10 == 0:
            time.sleep(0.6)

    output_payload["updated_at"] = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, ensure_ascii=False, indent=2)

    print(f"完成更新！成功處理 {success_count} / {len(tickers)} 檔 ETF（含 {START_DATE} 起雙來源除息）。")


if __name__ == "__main__":
    main()
