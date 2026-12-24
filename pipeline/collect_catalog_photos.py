"""Collect exact-code image links from public Shufersal catalog search results."""
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/data/photo-links.json"
TERMS = "חלב,גבינה,לחם,ביצים,יוגורט,קפה,תה,מים,מיץ,שמן,אורז,פסטה,קמח,סוכר,מלח,שוקולד,עוגיות,חטיפים,דגנים,טונה,עגבניות,מלפפון,תפוח,בננה,עוף,בשר,דגים,חמאה,שמנת,קוטג,גבינה צהובה,חומוס,טחינה,קטשופ,מיונז,גלידה,סבון,שמפו,נייר,מגבונים,אבקת כביסה,ניקוי,מזון לכלבים,שימורים,קטניות,תבלינים,ריבה,דבש,קרקרים,מיצים,משקאות,בירה,יין".split(",")

def main():
    codes = {p["code"] for p in json.loads((ROOT / "docs/data/products.json").read_text(encoding="utf-8"))}
    links = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    for term in TERMS:
        url = "https://www.shufersal.co.il/online/he/search/results?" + urllib.parse.urlencode({"q": term, "limit": 100})
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Kavkis/1.0"}), timeout=20) as r:
                results = json.load(r).get("results", [])
        except (OSError, ValueError) as exc:
            print("Service indisponible", type(exc).__name__, flush=True)
            break
        for item in results:
            code = str(item.get("code", "")).removeprefix("P_")
            if code not in codes:
                continue
            for image in sorted(item.get("images") or [], key=lambda i: i.get("format") != "small"):
                link = image.get("url") or ""
                parsed = urllib.parse.urlparse(link)
                if (image.get("imageType") == "PRIMARY" and parsed.scheme == "https"
                    and parsed.hostname == "res.cloudinary.com" and "/shufersal/" in parsed.path
                    and code in parsed.path):
                    links[code] = {"url": link, "source": "Shufersal", "name": item.get("name", "")}
                    break
        OUT.write_text(json.dumps(links, ensure_ascii=False), encoding="utf-8")
        print(term.encode("ascii", "replace").decode(), len(links), flush=True)
        time.sleep(2)

if __name__ == "__main__":
    main()
