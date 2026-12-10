import json
import re
import urllib.request
from datetime import datetime

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

def fetch_json(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))

def is_etf_code(code):
    return bool(re.match(r"^00\d{3,4}[A-Z]?$", code))

def main():
    etf_map = {}

    # 1. 抓取上市 (TWSE) 最新收盤價
    try:
        twse_prices = fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")
        for row in twse_prices:
            code = row.get("Code", "").strip()
            if not is_etf_code(code):
                continue
            price_str = row.get("ClosingPrice", "").replace(",", "").strip()
            if price_str and price_str != "--":
                etf_map[code] = {
                    "name": row.get("Name", "").strip(),
                    "price": float(price_str),
                    "irr": 8.5,
                    "divs": []
                }
    except Exception as e:
        print("TWSE price error:", e)

    # 2. 抓取上櫃 (TPEx) 最新收盤價（涵蓋債券 ETF 與上櫃股票型 ETF）
    try:
        tpex_prices = fetch_json("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes")
        for row in tpex_prices:
            code = row.get("SecuritiesCompanyCode", "").strip()
            if not is_etf_code(code):
                continue
            price_str = row.get("Close", "").replace(",", "").strip()
            if price_str and price_str not in ("--", "----"):
                etf_map[code] = {
                    "name": row.get("CompanyName", "").strip(),
                    "price": float(price_str),
                    "irr": 6.0 if code.endswith("B") else 8.5,
                    "divs": []
                }
    except Exception as e:
        print("TPEx price error:", e)

    # 3. 抓取上市 (TWSE) 2020-01-01 至今歷史除權息公告
    try:
        today_str = datetime.now().strftime("%Y%m%d")
        twse_div_url = f"https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate=20200101&endDate={today_str}&response=json"
        twse_divs = fetch_json(twse_div_url)
        for row in twse_divs.get("data", []):
            # row 格式: [除權息日期(民國), 股票代號, 股票名稱, 除權息前收盤價, 除權息參考價, 權值+息值, 權/息, ...]
            roc_date = row[0].strip()  # 例如 "109/11/17"
            code = row[1].strip()
            if code not in etf_map:
                continue
            parts = roc_date.split("/")
            if len(parts) == 3:
                ad_year = int(parts[0]) + 1911
                iso_date = f"{ad_year}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"
                # 取得現金股利金額（欄位索引 5 為權值+息值，ETF 純配息即為現金股利）
                amt_raw = re.sub(r"<[^>]+>", "", str(row[5])).replace(",", "").strip()
                try:
                    amt = round(float(amt_raw), 4)
                    if amt > 0:
                        etf_map[code]["divs"].append({"date": iso_date, "amt": amt})
                except ValueError:
                    pass
    except Exception as e:
        print("TWSE div error:", e)

    # 4. 抓取上櫃 (TPEx) 2020-01-01 至今歷史除權息公告
    try:
        tpex_divs = fetch_json("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_exright_daily")
        for row in tpex_divs:
            code = row.get("SecuritiesCompanyCode", "").strip()
            if code not in etf_map:
                continue
            roc_date = row.get("ExDividendDate", "").strip()
            amt_str = str(row.get("CashDividend", "0")).replace(",", "").strip()
            if len(roc_date) == 7 and roc_date.isdigit():
                ad_year = int(roc_date[:3]) + 1911
                iso_date = f"{ad_year}-{roc_date[3:5]}-{roc_date[5:7]}"
                if iso_date >= "2020-01-01":
                    try:
                        amt = round(float(amt_str), 4)
                        if amt > 0:
                            etf_map[code]["divs"].append({"date": iso_date, "amt": amt})
                    except ValueError:
                        pass
    except Exception as e:
        print("TPEx div error:", e)

    # 5. 整理除息日期排序與去重，並推估近一年殖利率作為 IRR 參考
    current_year = datetime.now().year
    for code, info in etf_map.items():
        seen = {}
        for d in info["divs"]:
            seen[d["date"]] = d["amt"]
        sorted_divs = [{"date": k, "amt": seen[k]} for k in sorted(seen.keys())]
        info["divs"] = sorted_divs

        recent_div = sum(d["amt"] for d in sorted_divs if d["date"].startswith(str(current_year - 1)))
        if recent_div > 0 and info["price"] > 0:
            est_yield = round((recent_div / info["price"]) * 100 + 3.0, 1)
            info["irr"] = min(15.0, max(4.5, est_yield))

    # 依 ETF 代碼排序輸出
    ordered_map = {k: etf_map[k] for k in sorted(etf_map.keys())}
    with open("etf_data.json", "w", encoding="utf-8") as f:
        json.dump(ordered_map, f, ensure_ascii=False, indent=2)

    print(f"成功更新 {len(ordered_map)} 檔台股 ETF 資料！")

if __name__ == "__main__":
    main()
