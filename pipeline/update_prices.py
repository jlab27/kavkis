"""Build Kavkis data from retailers' published PriceFull files.

Only publish complete, recent results. Raw files stay outside the repository.
"""
import collections
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import gzip
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
import io
import tempfile
import time
import threading
from pathlib import Path

import israeli_prices as ilp
from israeli_prices.gtin import is_valid_gtin
from israeli_prices.core.http import HttpClient

CHAINS = {
    "shufersal": "shufersal", "rami": "rami-levy", "victory": "victory",
    "yohananof": "yochananof", "osher": "osher-ad", "tivtaam": "tiv-taam",
    "carrefour": "carrefour", "hatzi": "hatzi-hinam",
    "keshet": "keshet-teamim", "fresh": "fresh-market",
    "mahsanei": "mahsanei-hashuk", "superpharm": "super-pharm",
}
REQUIRED = {"shufersal", "rami", "victory", "yohananof", "osher", "tivtaam"}
ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT.parent / "kavkis-price-cache"
OUT = ROOT / "docs" / "data"
ADAPTERS = {}
ADAPTER_LOCK = threading.Lock()


def adapter_for(chain):
    with ADAPTER_LOCK:
        if chain not in ADAPTERS:
            ADAPTERS[chain] = ilp.get_adapter(chain, client=HttpClient(timeout=12, retries=1))
        return ADAPTERS[chain]


def download_ref(ref):
    adapter = adapter_for(ref.chain)
    if getattr(adapter, "_csrf", True) is None:
        with ADAPTER_LOCK:
            return adapter.download(ref)
    return adapter.download(ref)


def bounded_map(function, entries):
    """Keep only a few decompressed catalogs in memory at once."""
    from itertools import islice
    iterator = iter(entries)
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = collections.deque(pool.submit(function, e) for e in islice(iterator, 4))
        while pending:
            yield pending.popleft().result()
            entry = next(iterator, None)
            if entry is not None:
                pending.append(pool.submit(function, entry))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(path)


def xml_root(data):
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    elif data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            data = archive.read(next(n for n in archive.namelist() if n.lower().endswith(".xml")))
    return ET.fromstring(data)


def fields(node):
    return {child.tag.rsplit("}", 1)[-1].lower(): (child.text or "").strip() for child in node}


def latest_files(chain, kind, today):
    latest = {}
    for ref in ilp.list_files(chain, file_type=kind):
        if not ref.store_id or not ref.published_at or not (today - dt.timedelta(days=2) <= ref.published_at.date() <= today):
            continue
        sid = ref.store_id.lstrip("0") or "0"
        if sid not in latest or ref.published_at > latest[sid].published_at:
            latest[sid] = ref
    return latest


def read_ref(key, ref, attempts=3):
    path = CACHE / key / ref.name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(attempts):
            try:
                data = download_ref(ref)
                root = xml_root(data)  # Reject incomplete downloads before caching.
                break
            except Exception:
                if attempt == attempts - 1:
                    raise
                time.sleep(2 ** attempt)
        path.write_bytes(data)
        return root
    return xml_root(path.read_bytes())


def collect_promos(key, chain, today, staging):
    try:
        refs = latest_files(chain, ilp.FileType.PROMO_FULL, today)
    except Exception as exc:
        print("Promotions indisponibles", chain, type(exc).__name__, flush=True)
        refs = {}
    result = {}
    def read_promo(entry):
        sid, ref = entry
        try:
            return sid, ilp.parse(ET.tostring(read_ref(key, ref, attempts=1), encoding="utf-8"))
        except Exception:
            return sid, None
    for sid, data in bounded_map(read_promo, sorted(refs.items())):
            if data is None or not hasattr(data, "promotions"):
                continue
            price_file = staging / "prices" / key / (sid + ".json")
            if not price_file.exists():
                continue
            base = json.loads(price_file.read_text(encoding="utf-8"))["prices"]
            selected = []
            for promo in data.promotions:
                if (promo.is_coupon or promo.additional_restrictions or promo.remarks
                    or (promo.club_id and not promo.club_id.startswith("0"))
                    or (promo.min_items_offered or 1) > 1 or (promo.min_purchase_amount or 0) > 0
                    or (promo.start_time and promo.start_time.date() > today)
                    or (promo.end_time and promo.end_time.date() < today)):
                    continue
                for item in promo.items:
                    price = item.discounted_price or promo.discounted_price
                    qty = item.min_qty or promo.min_qty or 1
                    reward = item.reward_type if item.reward_type is not None else promo.reward_type
                    if (reward != 3 or item.is_gift_item or qty > 1 or (item.min_purchase_amount or 0) > 0
                        or not price or price <= 0 or item.item_code not in base or float(price) >= base[item.item_code]):
                        continue
                    selected.append((base[item.item_code] - float(price), [item.item_code, float(price), promo.description or item.item_code,
                                      promo.end_time.date().isoformat() if promo.end_time else ""]))
            if selected:
                result[sid] = [entry for _, entry in sorted(selected, key=lambda x: -x[0])[:60]]
    write_json(staging / "promos" / (key + ".json"), result)


def main():
    today = dt.date.today()
    previous_branches = json.loads((OUT / "branches.json").read_text(encoding="utf-8")) if (OUT / "branches.json").exists() else {}
    prices = collections.defaultdict(dict)
    names = collections.defaultdict(collections.Counter)
    branches, sources = {}, {}
    stage_dir = tempfile.TemporaryDirectory(prefix="kavkis-stage-", dir=ROOT.parent)
    staging = Path(stage_dir.name)
    for key, chain in CHAINS.items():
        print("Lecture", chain, flush=True)
        try:
            refs = latest_files(chain, ilp.FileType.PRICE_FULL, today)
        except Exception as exc:
            if key in REQUIRED:
                raise
            print("Enseigne indisponible", chain, type(exc).__name__, flush=True)
            branches[key] = []
            continue
        if not refs:
            if key in REQUIRED:
                raise RuntimeError(f"Aucun catalogue récent pour {chain}. Publication annulée.")
            print("Aucun catalogue récent", chain, flush=True)
            branches[key] = []
            continue
        known = {b["id"]: b for b in previous_branches.get(key, [])}
        try:
            store_list = ilp.get_stores(chain)
            for store in store_list.stores:
                sid = store.store_id.lstrip("0") or "0"
                known[sid] = {"id": sid, "n": store.name or sid, "c": store.city or ""}
        except Exception as exc:
            print("Liste des magasins indisponible, utilisation des noms précédents.",
                  chain, type(exc).__name__, flush=True)
        used = []
        available = set()
        def read_entry(entry):
            sid, ref = entry
            try:
                return sid, ref, read_ref(key, ref)
            except Exception as exc:
                print("Catalogue indisponible", chain, sid, type(exc).__name__, flush=True)
                return sid, ref, None
        for sid, ref, root in bounded_map(read_entry, sorted(refs.items())):
            if root is None:
                continue
            header = fields(root)
            actual_sid = (header.get("storeid") or sid).lstrip("0") or "0"
            if actual_sid != sid:
                print("Identifiant de magasin incohérent", chain, sid, actual_sid, flush=True)
                continue
            rows = {}
            for node in root.iter():
                if node.tag.rsplit("}", 1)[-1].lower() != "item":
                    continue
                f = fields(node)
                code = f.get("itemcode", "")
                if (not is_valid_gtin(code) or f.get("itemtype") == "0"
                    or f.get("bisweighted", "0").lower() in ("1", "true")):
                    continue
                name = f.get("itemname", "")
                try:
                    price = float(f.get("itemprice", ""))
                except ValueError:
                    continue
                if not name or not 0 < price < 100000:
                    continue
                rows[code] = round(price, 2)
                names[code][name] += 1
            if not rows:
                print("Catalogue vide", chain, sid, flush=True)
                continue
            for code, price in rows.items():
                prices[code].setdefault(key, []).append(price)
            write_json(staging / "prices" / key / (sid + ".json"),
                       {"updated": ref.published_at.isoformat(timespec="minutes"), "prices": rows})
            known.setdefault(sid, {"id": sid, "n": sid, "c": ""})
            used.append(ref.published_at.isoformat(timespec="minutes"))
            available.add(sid)
        if not used:
            if key in REQUIRED:
                raise RuntimeError(f"Aucun catalogue lisible pour {chain}. Publication annulée.")
            branches[key] = []
            continue
        branches[key] = sorted((b for sid, b in known.items() if sid in available), key=lambda b: (b["c"], b["n"]))
        sources[key] = {"oldest": min(used), "newest": max(used), "stores": len(used)}
        print(chain, len(used), "magasins", flush=True)
        collect_promos(key, chain, today, staging)
    products = []
    for code, by_chain in prices.items():
        values = []
        for key in CHAINS:
            v = sorted(by_chain.get(key, []))
            values.append(v[(len(v) - 1) // 2] if v else None)
        products.append({"code": code, "he": names[code].most_common(1)[0][0], "p": values})
    products.sort(key=lambda p: p["he"])
    write_json(staging / "products.json", products)
    write_json(staging / "branches.json", branches)
    write_json(staging / "meta.json", {"updated": today.isoformat(), "products": len(products), "sources": sources})
    # Copy only after every chain has produced valid data.
    import shutil
    for path in staging.rglob("*.json"):
        dest = OUT / path.relative_to(staging)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
    for path in (OUT / "prices").glob("*/*.json"):
        if not (staging / path.relative_to(OUT)).exists():
            path.unlink()
    cutoff = time.time() - 3 * 86400
    for path in CACHE.glob("*/*"):
        if path.is_file() and path.stat().st_mtime < cutoff and path.name.lower().startswith(("pricefull", "promofull")):
            path.unlink()
    print("Produits publiables", len(products), flush=True)
    stage_dir.cleanup()


if __name__ == "__main__":
    main()
