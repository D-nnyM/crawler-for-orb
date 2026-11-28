"""THROWAWAY spike: does the way a site's preview image looks tell us its style, whatever the medium?

    python spike/image_styles.py --contact you@example.com [--limit N]

For each crawled site with an og:image: download it once (robots.txt honoured, one request, max 3 MB), turn it into a CLIP
image vector, cluster the vectors, and name each cluster (and each site) by comparing against the style vocabulary
(data/styles.csv) as text. Only vectors and names are kept, never the images. Output: data/spike/image_styles.json
and data/spike/image_vectors.npz.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import shop_finder as sf  # noqa: E402
from styles import load_styles  # noqa: E402

MODEL = "openai/clip-vit-base-patch32"
MAX_BYTES = 3_000_000
OUT = Path("data/spike")


def candidates(limit: int) -> list[dict]:
    with open("data/master/sites.csv", encoding="utf-8", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["kind"] == "seed-site" and r["fetched"] == "True" and not r["error"]]
    shared = Counter(r["og_image"] for r in rows if r["og_image"])
    out = []
    for r in rows:
        img = r["og_image"]
        status = "ok"
        if not img:
            status = "no-image"
        elif shared[img] >= 3:
            status = "shared-default-image"  # the same picture on several sites is a platform or theme default, not their work
        elif urlsplit(img).path.lower().endswith((".svg", ".ico", ".gif")):
            status = "unsupported-format"
        out.append({"url": r["url"], "name": r["title"] or r["host"], "host": r["host"], "img": img, "status": status})
    return out[:limit] if limit else out


def fetch_image(fetcher, url: str):
    from PIL import Image
    if not fetcher.allowed(url):
        return None, "robots"
    fetcher.wait(urlsplit(url).netloc)
    try:
        r = fetcher.session.get(url, timeout=15, stream=True)
        try:
            if r.status_code >= 400:
                return None, f"http-{r.status_code}"
            body = r.raw.read(MAX_BYTES, decode_content=True)
        finally:
            r.close()
        im = Image.open(io.BytesIO(body))
        im.load()
        if min(im.size) < 80:
            return None, "tiny"
        return im.convert("RGB"), "ok"
    except Exception as e:  # noqa: BLE001  (a spike: any bad image is just skipped)
        return None, type(e).__name__


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--contact", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--clusters", type=int, default=30)
    ap.add_argument("--sheet-dir", help="also write small review thumbnails (not committed) here, for the contact sheet")
    ap.add_argument("--fake", action="store_true", help="random vectors instead of the model (plumbing test)")
    a = ap.parse_args(argv)
    sf.UA = sf.UA_TEMPLATE.format(contact=a.contact)
    fetcher = sf.Fetcher(1.0, sf.UA)
    sites = candidates(a.limit)
    styles = [s for s in load_styles()]
    names = [s.name for s in styles]
    t0 = time.time()

    todo = [s for s in sites if s["status"] == "ok"]
    images: dict[str, object] = {}
    if not a.fake:
        def work(s):
            im, why = fetch_image(fetcher, s["img"])
            s["status"] = why if im is None else "ok"
            return s["url"], im
        with ThreadPoolExecutor(max_workers=32) as pool:
            images = {u: im for u, im in pool.map(work, todo) if im is not None}
    print(f"images fetched: {len(images)} of {len(todo)} in {time.time() - t0:.0f}s", flush=True)

    if a.fake:
        rng = np.random.default_rng(1)
        ok = [s for s in todo]
        V = rng.normal(size=(len(ok), 512)).astype("float32")
        T = rng.normal(size=(len(names), 512)).astype("float32")
        V /= np.linalg.norm(V, axis=1, keepdims=True)
        T /= np.linalg.norm(T, axis=1, keepdims=True)
    else:
        import torch
        from transformers import CLIPModel, CLIPProcessor
        model, proc = CLIPModel.from_pretrained(MODEL).eval(), CLIPProcessor.from_pretrained(MODEL)
        ok = [s for s in todo if s["url"] in images]
        vecs = []
        with torch.no_grad():
            for i in range(0, len(ok), 32):
                batch = [images[s["url"]] for s in ok[i:i + 32]]
                vecs.append(model.get_image_features(**proc(images=batch, return_tensors="pt")).numpy())
            prompts = [f"a {n.lower()} style design, artwork or photograph" for n in names]
            T = model.get_text_features(**proc(text=prompts, return_tensors="pt", padding=True)).numpy()
        V = np.concatenate(vecs) if vecs else np.zeros((0, 512), "float32")
        V /= np.linalg.norm(V, axis=1, keepdims=True)
        T /= np.linalg.norm(T, axis=1, keepdims=True)
    print(f"vectors: {V.shape}, {time.time() - t0:.0f}s", flush=True)

    from sklearn.cluster import KMeans
    k = min(a.clusters, max(2, len(ok) // 10))
    km = KMeans(k, n_init=10, random_state=1).fit(V)

    def top(vec, n=3):
        sc = T @ vec
        z = np.exp(100 * (sc - sc.max()))
        p = z / z.sum()
        idx = np.argsort(-p)[:n]
        return [[names[j], round(float(p[j]), 3)] for j in idx]

    for s, label, v in zip(ok, km.labels_, V):
        s["cluster"], s["top"] = int(label), top(v)
    clusters = []
    for c in range(k):
        members = [s for s in ok if s["cluster"] == c]
        cen = V[km.labels_ == c].mean(axis=0)
        cen /= np.linalg.norm(cen)
        # members closest to the centre show best what the cluster looks like
        order = np.argsort(-(V[km.labels_ == c] @ cen))
        clusters.append({"id": c, "n": len(members), "top": top(cen, 5), "samples": [members[i]["url"] for i in order[:14]]})
    if a.sheet_dir and images:
        import base64
        from PIL import ImageOps
        thumbs = {}
        for c in clusters:
            for u in c["samples"]:
                if u in images:
                    buf = io.BytesIO()
                    ImageOps.fit(images[u], (120, 120)).save(buf, "JPEG", quality=60)
                    thumbs[u] = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        Path(a.sheet_dir).mkdir(parents=True, exist_ok=True)
        (Path(a.sheet_dir) / "thumbs.json").write_text(json.dumps(thumbs), encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "image_styles.json").write_text(json.dumps({"model": MODEL if not a.fake else "fake", "sites": sites, "clusters": clusters},
                                                      ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    np.savez_compressed(OUT / "image_vectors.npz", urls=np.array([s["url"] for s in ok]), vectors=V.astype("float16"))
    print(Counter(s["status"] for s in sites))
    return 0


if __name__ == "__main__":
    sys.exit(main())
