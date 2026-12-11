import json
import os
import time
from datetime import datetime, timezone
import requests

START_DATE = "2020-01-01"
OUTPUT_FILE = "etf_data.json"

# 若 etf_data.json 尚無代號清單時使用的備援清單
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
    except Exception as e:
        print(f"讀取 {filepath} 發生錯誤，改用空白結構：{e}")
        return {}


def extract_tickers(existing_data: dict) -> list[str]:
    tickers = []
    seen = set()

    # 優先從既有 etf_data.json 擷取代號
    candidate_dicts = []
    if isinstance(existing_data.get("etfs"), dict):
        candidate_dicts.append(existing_data["etfs"])
    if isinstance(existing_data.get("data"), dict):
        candidate_dicts.append(existing_data["data"])

    for key, val in existing_data.items():
        if key not in ("updated_at", "last_updated", "etfs", "data", "meta") and isinstance(val, dict):
            tickers.append(str(key).strip())
            seen.add(str(key).strip())

    for d in candidate_dicts:
        for k in d.keys():
            code = str(k).strip()
            if code and code not in seen:
                tickers.append(code)
                seen.add(code)

    for code in DEFAULT_TICKERS:
        if code not in seen:
            tickers.append(code)
            seen.add(code)

    return tickers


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


def fetch_etf_info(session: requests.Session, code: str, start_ts: int, end_ts: int) -> dict | None:
    # 台股多數為 .TW，少數上櫃為 .TWO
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

        # 依除息日期由舊到新排序
        divs_list.sort(key=lambda x: x["date"])

        return {
            "symbol": symbol,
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
    updated_map = {}
    success_count = 0

    for idx, code in enumerate(tickers, start=1):
        info = fetch_etf_info(session, code, start_ts, end_ts)
        prev_entry = existing_data.get(code) if isinstance(existing_data.get(code), dict) else {}

        if info and info.get("price") is not None:
            merged = dict(prev_entry)
            merged["price"] = info["price"]
            merged["divs"] = info["divs"]
            if info.get("name") and not merged.get("name"):
                merged["name"] = info["name"]
            updated_map[code] = merged
            success_count += 1
        elif prev_entry:
            # 若單檔暫時抓不到現價，保留既有資料避免誤清空
            updated_map[code] = prev_entry

        if idx % 20 == 0:
            time.sleep(0.5)

    now_iso = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    output_payload = dict(existing_data)
    output_payload["updated_at"] = now_iso
    for code, entry in updated_map.items():
        output_payload[code] = entry

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, ensure_ascii=False, indent=2)

    print(f"完成更新！共成功抓取 {success_count} / {len(tickers)} 檔 ETF 現價與 {START_DATE} 起除息資料。")


if __name__ == "__main__":
    main()
