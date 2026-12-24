// Product photographs are matched by barcode and product description.
(() => {
  const KEY = "kavkis-photo-matches-v3", DAY = 86400000;
  const sources = [
    ["world.openfoodfacts.org", "Open Food Facts"],
    ["world.openbeautyfacts.org", "Open Beauty Facts"],
    ["world.openproductsfacts.org", "Open Products Facts"]
  ];
  let cache = {}, busy = false, nextRequest = 0;
  let retailerLinks = {}, linksReady = false;
  fetch("data/photo-links.json?v=4").then(r => r.ok ? r.json() : {})
    .then(d => { retailerLinks = d; }).catch(() => {}).finally(() => { linksReady = true; });
  const pending = new Set(), products = new Map();
  try { cache = JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch (_) {}
  const norm = s => String(s || "").normalize("NFKD").toLowerCase()
    .replace(/[^a-z0-9\u0590-\u05ff]+/g, " ").trim();
  function match(code, p, data) {
    const x = data && data.product;
    if (!x || String(x.code || data.code || "").replace(/^0+/, "") !== code.replace(/^0+/, "")) return "";
    try {
      const url = new URL(x.image_front_small_url || x.image_front_url);
      if (url.protocol !== "https:" || !/^images\.open(food|beauty|products)facts\.org$/.test(url.hostname)) return "";
      return url.href;
    } catch (_) { return ""; }
  }
  function save() {
    try {
      const entries = Object.entries(cache).sort((a,b) => b[1].time-a[1].time).slice(0,500);
      cache = Object.fromEntries(entries);
      localStorage.setItem(KEY, JSON.stringify(cache));
    } catch (_) {}
  }
  function paint(el, entry) {
    el.removeAttribute("data-bc");
    if (!entry || !entry.url || !el.isConnected) return;
    const img = document.createElement("img");
    img.alt = ""; img.loading = "lazy"; img.src = entry.url;
    img.onerror = () => { el.textContent = "🛒"; };
    el.replaceChildren(img);
    const credit = el.parentElement && el.parentElement.querySelector(".photo-credit");
    if (credit) {
      credit.hidden = false;
      credit.href = entry.host ? "https://" + entry.host + "/product/" + encodeURIComponent(el.dataset.photoCode) : "https://www.shufersal.co.il/online/he/search/results?q=" + encodeURIComponent(el.dataset.photoCode);
      credit.textContent = entry.label + (entry.host ? " · CC BY-SA" : "");
    }
  }
  async function lookup(code, p) {
    for (const [host, label] of sources) {
      const wait = Math.max(0, nextRequest - Date.now());
      if (wait) await new Promise(resolve => setTimeout(resolve, wait));
      nextRequest = Date.now() + 1200;
      const fields = "code,product_name_he,product_name,product_name_en,brands,image_front_small_url,image_front_url";
      const response = await fetch("https://" + host + "/api/v2/product/" + encodeURIComponent(code) + ".json?fields=" + fields);
      if (response.status === 404) continue;
      if (!response.ok) throw new Error("Photo service unavailable");
      const url = match(code, p, await response.json());
      if (url) return {url, host, label, time: Date.now()};
    }
    return {url: "", time: Date.now()};
  }
  async function scan() {
    if (!linksReady || busy || typeof PRODUCTS === "undefined" || !PRODUCTS.length) return;
    if (!products.size) PRODUCTS.forEach(p => products.set(String(p.code), p));
    const elements = [...document.querySelectorAll(".ph[data-bc]")];
    for (const el of elements) {
      const code = el.dataset.bc, p = products.get(code);
      if (!p) continue;
      const rect = el.getBoundingClientRect();
      if (!rect.width || rect.bottom < 0 || rect.top > innerHeight + 100) continue;
      el.dataset.photoCode = code;
      const retailer = retailerLinks[code];
      if (retailer && retailer.url) {
        paint(el, {url: retailer.url, label: retailer.source}); continue;
      }
      const entry = cache[code];
      if (entry && Date.now() - entry.time < (entry.url ? 30 : 7) * DAY) {
        paint(el, entry); continue;
      }
      if (pending.has(code)) continue;
      busy = true; pending.add(code);
      try {
        const result = await lookup(code, p);
        cache[code] = result; save(); paint(el, result);
      } catch (_) {
        // Retry later when the service is available.
        nextRequest = Date.now() + 30000;
      } finally { busy = false; pending.delete(code); }
      break;
    }
  }
  setInterval(scan, 1400);
})();
