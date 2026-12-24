"""Add available new chains to the current local catalog, without publishing.

The daily update subsequently refreshes all configured chains.
"""
import collections
import datetime as dt
import json
import shutil
import tempfile
from pathlib import Path

import update_prices as u

EXTRA = list(u.CHAINS)[6:]

def main():
    today = dt.date.today()
    products = json.loads((u.OUT / "products.json").read_text(encoding="utf-8"))
    by_code = {p["code"]: p for p in products}
    branches = json.loads((u.OUT / "branches.json").read_text(encoding="utf-8"))
    meta = json.loads((u.OUT / "meta.json").read_text(encoding="utf-8"))
    sources = meta.setdefault("sources", {})
    for p in products:
        p["p"] = (p["p"] + [None] * len(u.CHAINS))[:len(u.CHAINS)]
    with tempfile.TemporaryDirectory(prefix="kavkis-extra-", dir=u.ROOT.parent) as tmp:
        stage = Path(tmp)
        for key in EXTRA:
            chain = u.CHAINS[key]
            print("Lecture", chain, flush=True)
            try:
                refs = u.latest_files(chain, u.ilp.FileType.PRICE_FULL, today)
                if not refs:
                    raise ValueError("Aucun catalogue récent")
            except Exception as exc:
                print("Indisponible", chain, type(exc).__name__, flush=True)
                continue
            known = {b["id"]: b for b in branches.get(key, [])}
            try:
                for store in u.ilp.get_stores(chain).stores:
                    sid = store.store_id.lstrip("0") or "0"
                    known[sid] = {"id": sid, "n": store.name or sid, "c": store.city or ""}
            except Exception as exc:
                print("Noms des magasins indisponibles", chain, type(exc).__name__, flush=True)
            prices = collections.defaultdict(list)
            names = {}
            used = []
            stores = []
            def read(entry):
                sid, ref = entry
                try:
                    return sid, ref, u.read_ref(key, ref)
                except Exception as exc:
                    print("Catalogue indisponible", chain, sid, type(exc).__name__, flush=True)
                    return sid, ref, None
            for sid, ref, root in u.bounded_map(read, sorted(refs.items())):
                if root is None:
                    continue
                actual = (u.fields(root).get("storeid") or sid).lstrip("0") or "0"
                if actual != sid:
                    continue
                rows = {}
                for node in root.iter():
                    if node.tag.rsplit("}", 1)[-1].lower() != "item":
                        continue
                    f = u.fields(node)
                    code, name = f.get("itemcode", ""), f.get("itemname", "")
                    if (not u.is_valid_gtin(code) or f.get("itemtype") == "0"
                        or f.get("bisweighted", "0").lower() in ("1", "true")):
                        continue
                    try:
                        price = float(f.get("itemprice", ""))
                    except ValueError:
                        continue
                    if not name or not 0 < price < 100000:
                        continue
                    rows[code] = round(price, 2)
                    names.setdefault(code, name)
                if not rows:
                    continue
                for code, price in rows.items():
                    prices[code].append(price)
                stamp = ref.published_at.isoformat(timespec="minutes")
                u.write_json(stage / "prices" / key / (sid + ".json"), {"updated": stamp, "prices": rows})
                used.append(stamp)
                stores.append(known.get(sid, {"id": sid, "n": sid, "c": ""}))
                if len(used) % 50 == 0:
                    print(chain, len(used), "/", len(refs), flush=True)
            if not used:
                print("Aucun catalogue lisible", chain, flush=True)
                continue
            index = list(u.CHAINS).index(key)
            for code, values in prices.items():
                values.sort()
                p = by_code.setdefault(code, {"code": code, "he": names[code], "p": [None] * len(u.CHAINS)})
                p["p"][index] = values[(len(values) - 1) // 2]
            branches[key] = sorted(stores, key=lambda b: (b["c"], b["n"]))
            sources[key] = {"oldest": min(used), "newest": max(used), "stores": len(used)}
            u.write_json(stage / "promos" / (key + ".json"), {})
            print(chain, len(used), "magasins", flush=True)
        products = sorted(by_code.values(), key=lambda p: p["he"])
        meta["products"] = len(products)
        u.write_json(stage / "products.json", products)
        u.write_json(stage / "branches.json", branches)
        u.write_json(stage / "meta.json", meta)
        shutil.copytree(stage, u.OUT, dirs_exist_ok=True)
    print("Produits", len(products), flush=True)

if __name__ == "__main__":
    main()
