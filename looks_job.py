#!/usr/bin/env python3
"""Look groups: sites whose images look alike.

    python looks_job.py --contact you@example.com [--limit N] [--fake] [--sheet-dir DIR]

Reads the ``images`` column of data/master/sites.csv (up to 4 pictures per site), downloads each once (robots.txt honoured,
max 3 MB, shrunk at once), embeds them with CLIP, drops logos and text graphics, averages one vector per site, clusters the
sites and names a group only where the model is confident. Keeps only vectors and names (data/looks/), never the images.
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
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

import shop_finder as sf
from look_math import cluster, members_agree, name_group, site_vector, softmax_scores
from styles import load_styles

MODEL = "openai/clip-vit-base-patch16"
MAX_BYTES = 3_000_000
MAX_PIXELS = 40_000_000
MAX_SIDE = 448
LOGO_AT = 0.85
LOGO_COLUMNS = (0, 2)  # 'a logo' and 'text on a plain background' count as logo-like; a screenshot may still be someone's work
MIN_P = 0.15  # with 192 styles to choose from, a probability near 0.3 is almost never reached
MIN_LEAD = 0.05
SHARED_AT = 3
OUT = Path("data/looks")
LOGO_PROMPTS = ["a logo", "a screenshot of a web page", "text on a plain background", "artwork", "a photograph"]


def fetch_image(fetcher, url: str):
    """(image or None, status). status: ok, robots, http-<code>, tiny, too-big, or the exception name."""
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None  # we check the size ourselves, before decoding
    if not fetcher.allowed(url):
        return None, "robots"
    fetcher.wait(urlsplit(url).netloc)
    try:
        r = fetcher.session.get(url, timeout=15, stream=True)
        try:
            if r.status_code >= 400:
                return None, f"http-{r.status_code}"
            body = r.raw.read(MAX_BYTES + 1, decode_content=True)
        finally:
            r.close()
        if len(body) > MAX_BYTES:
            return None, "too-big"
        im = Image.open(io.BytesIO(body))
        w, h = im.size
        if w * h > MAX_PIXELS:
            return None, "too-big"
        if min(w, h) < 80:
            return None, "tiny"
        im.draft("RGB", (MAX_SIDE * 2, MAX_SIDE * 2))
        im = im.convert("RGB")
        im.thumbnail((MAX_SIDE, MAX_SIDE))
        return im, "ok"
    except Exception as e:  # noqa: BLE001  (any bad image is just skipped)
        return None, type(e).__name__


def _unit(M: np.ndarray) -> np.ndarray:
    return M / np.maximum(np.linalg.norm(M, axis=1, keepdims=True), 1e-9)


def embed_all(sites: list[dict], fetch, model, keep_images: dict | None = None):
    """Download and embed every wanted image once. Returns (vec, probs): url -> unit vector, url -> prompt probabilities."""
    uses = Counter(u for s in sites for u in set(s["images"]))
    wanted = sorted(u for u, n in uses.items() if n < SHARED_AT)
    with ThreadPoolExecutor(max_workers=32) as pool:
        fetched = dict(zip(wanted, pool.map(fetch, wanted), strict=True))
    got = [u for u in wanted if fetched[u][0] is not None]
    vec, probs = {}, {}
    for i in range(0, len(got), 32):
        batch = got[i:i + 32]
        V, P = model.embed_images([fetched[u][0] for u in batch])
        for u, v, p in zip(batch, _unit(np.asarray(V, dtype="float32")), np.asarray(P, dtype="float32"), strict=True):
            vec[u], probs[u] = v, p
    if keep_images is not None:
        keep_images.update({u: fetched[u][0] for u in got})
    return vec, probs


def logo_score(p) -> float:
    """How logo- or text-graphic-like an image is: the LOGO_COLUMNS prompts of LOGO_PROMPTS (a 1-number score passes through)."""
    p = np.asarray(p)
    return float(p) if p.ndim == 0 else float(p[list(LOGO_COLUMNS)].sum())


def assemble(sites: list[dict], vec: dict, probs: dict, T_raw, names: list[str], today: date, k: int = 40,
             model_name: str = MODEL, vectors_out: dict | None = None, logo_at: float = LOGO_AT, min_p: float = MIN_P,
             min_lead: float = MIN_LEAD) -> dict:
    """One vector per site (logos dropped), clusters, and confident names. T_raw: style text vectors, one row per name."""
    logo = {u: logo_score(p) for u, p in probs.items()}
    urls, vectors, n_img = [], [], []
    dropped = used = 0
    for s in sites:
        mine = [u for u in dict.fromkeys(s["images"]) if u in vec]
        keep = [logo[u] < logo_at for u in mine]
        dropped += keep.count(False)
        sv = site_vector(np.array([vec[u] for u in mine]), keep) if mine else None
        if sv is None:
            continue
        used += keep.count(True)
        urls.append(s["url"])
        vectors.append(sv)
        n_img.append(keep.count(True))
    V = np.array(vectors, dtype="float32") if vectors else np.zeros((0, 2), "float32")
    labels = cluster(V, k) if len(V) else np.zeros(0, dtype=int)
    order = [c for c, _ in Counter(labels.tolist()).most_common()]  # group ids by size, largest first
    gid = {c: i for i, c in enumerate(order)}
    T = _unit(np.asarray(T_raw, dtype="float32")) if len(V) else None
    tops = [names[int(np.argmax(softmax_scores(v, T)))] if len(V) else "" for v in V]
    groups, group_name = [], {}
    for c in order:
        members = labels == c
        cen = V[members].mean(axis=0)
        cen /= max(float(np.linalg.norm(cen)), 1e-9)
        nm = name_group(softmax_scores(cen, T), names, min_p=min_p, min_lead=min_lead)
        if not members_agree(nm, [t for t, m in zip(tops, members, strict=True) if m]):
            nm = None
        group_name[gid[c]] = nm
        groups.append({"id": gid[c], "n": int(members.sum()), "name": nm})
    out_sites = {}
    for u, v, c, n in zip(urls, V, labels, n_img, strict=True):
        p = softmax_scores(v, T)
        top = np.argsort(-p)[:3]
        g = gid[int(c)]
        out_sites[u] = {"group": g, "name": group_name[g], "top": [[names[j], round(float(p[j]), 3)] for j in top], "n_images": n}
    if vectors_out is not None:
        vectors_out.update(urls=urls, vectors=V)
    return {
        "model": model_name,
        "built": today.isoformat(),
        "stats": {"sites": len(sites), "with_look": len(urls), "coverage": round(len(urls) / len(sites), 4) if sites else 0.0,
                  "images_used": used, "images_dropped_as_logo": dropped},
        "groups": groups,
        "sites": out_sites,
    }


def build_looks(sites: list[dict], fetch, model, names: list[str], today: date, k: int = 40, keep_images: dict | None = None,
                vectors_out: dict | None = None, embedded_out: dict | None = None) -> dict:
    """sites: [{url, name, host, images: [url,...]}]. model: embed_images(list)->(vectors, prompt probs), embed_text(prompts)->matrix."""
    vec, probs = embed_all(sites, fetch, model, keep_images)
    T = model.embed_text([f"a {n.lower()} style design, artwork or photograph" for n in names]) if vec else np.zeros((len(names), 2))
    if embedded_out is not None:
        embedded_out.update(vec=vec, probs=probs, T=np.asarray(T, dtype="float32"))
    return assemble(sites, vec, probs, T, names, today, k, getattr(model, "name", MODEL), vectors_out)


class ClipModel:
    name = MODEL

    def __init__(self):
        import torch
        from transformers import CLIPModel, CLIPProcessor

        self.torch = torch
        self.model, self.proc = CLIPModel.from_pretrained(MODEL).eval(), CLIPProcessor.from_pretrained(MODEL)
        with torch.no_grad():
            t = self.model.get_text_features(**self.proc(text=LOGO_PROMPTS, return_tensors="pt", padding=True)).numpy()
        self.logo_text = _unit(t)

    def embed_images(self, imgs):
        with self.torch.no_grad():
            v = self.model.get_image_features(**self.proc(images=imgs, return_tensors="pt")).numpy()
        v = _unit(v)
        z = np.exp(100 * (v @ self.logo_text.T - (v @ self.logo_text.T).max(axis=1, keepdims=True)))
        p = z / z.sum(axis=1, keepdims=True)
        return v, p

    def embed_text(self, prompts):
        with self.torch.no_grad():
            return self.model.get_text_features(**self.proc(text=prompts, return_tensors="pt", padding=True)).numpy()


class FakeModel:
    name = "fake"

    def embed_images(self, imgs):
        rng = np.random.default_rng(len(imgs))
        return rng.normal(size=(len(imgs), 16)).astype("float32"), np.zeros((len(imgs), len(LOGO_PROMPTS)), "float32")

    def embed_text(self, prompts):
        return np.random.default_rng(7).normal(size=(len(prompts), 16)).astype("float32")


def read_sites(limit: int = 0) -> list[dict]:
    with open("data/master/sites.csv", encoding="utf-8", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("kind") == "seed-site" and r.get("fetched") == "True" and not r.get("error")]
    sites = [{"url": r["url"], "name": r.get("title") or r.get("host", ""), "host": r.get("host", ""),
              "images": [u for u in (r.get("images") or "").split("|") if u]} for r in rows]
    return sites[:limit] if limit else sites


def write_sheet(result: dict, images: dict, sites: list[dict], out_dir: Path) -> None:
    """Review page: one block per group with thumbnails embedded as data URIs (kept as a build artifact, not committed)."""
    import base64
    import html

    from PIL import ImageOps

    e = html.escape
    by_url = {s["url"]: s for s in sites}
    first = {s["url"]: next((u for u in s["images"] if u in images), None) for s in sites}
    parts = ['<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Look groups</title>'
             '<style>body{margin:0;background:#0b0d10;color:#d8dde3;font:14px/1.45 system-ui,sans-serif;padding:20px 16px 60px}'
             'section{border-top:1px solid #222a33;padding:12px 0}h2{font-size:15px;margin:0}small{color:#8b96a3;font-weight:400}'
             '.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:6px;margin-top:8px}'
             'a{display:block;aspect-ratio:1;background:#151a20 center/cover;border-radius:4px;overflow:hidden;position:relative}'
             'a span{position:absolute;left:0;right:0;bottom:0;background:#000a;color:#fff;font-size:10px;padding:2px 4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}</style>',
             f'<h1>Look groups</h1><p>{result["stats"]["with_look"]} of {result["stats"]["sites"]} sites have a look '
             f'({result["stats"]["coverage"]:.0%}). Click a picture to visit the site.</p>']
    members: dict[int, list[str]] = {}
    for u, s in result["sites"].items():
        members.setdefault(s["group"], []).append(u)
    for g in result["groups"]:
        top = result["sites"][members[g["id"]][0]]["top"]
        title = g["name"] or f'Look group {g["id"] + 1}'
        parts.append(f'<section><h2>{e(title)} <small>{g["n"]} sites{"" if g["name"] else " · unnamed; closest: " + ", ".join(e(t[0]) for t in top[:2])}</small></h2><div class="g">')
        for u in members[g["id"]][:18]:
            img = images.get(first.get(u))
            if img is None:
                continue
            buf = io.BytesIO()
            ImageOps.fit(img, (120, 120)).save(buf, "JPEG", quality=60)
            uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
            parts.append(f'<a href="{e(u)}" target="_blank" rel="noopener noreferrer" style="background-image:url(\'{uri}\')"><span>{e(by_url[u]["name"][:30])}</span></a>')
        parts.append("</div></section>")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "look_sheet.html").write_text("\n".join(parts), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--contact", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--clusters", type=int, default=40)
    ap.add_argument("--sheet-dir", help="also write a review page with embedded thumbnails here (not committed)")
    ap.add_argument("--rebuild", action="store_true", help="regroup from data/looks/images.npz (no downloads, no model)")
    ap.add_argument("--min-p", type=float, default=MIN_P)
    ap.add_argument("--min-lead", type=float, default=MIN_LEAD)
    ap.add_argument("--logo-at", type=float, default=LOGO_AT)
    ap.add_argument("--fake", action="store_true", help="random vectors, no network, no model (plumbing test)")
    a = ap.parse_args(argv)
    sf.UA = sf.UA_TEMPLATE.format(contact=a.contact)
    names = [s.name for s in load_styles()]
    sites = read_sites(a.limit)
    t0 = time.time()
    if a.fake:
        from PIL import Image

        fetch, model = (lambda u: (Image.new("RGB", (8, 8)), "ok")), FakeModel()
    elif a.rebuild:
        fetch = model = None
    else:
        fetcher = sf.Fetcher(1.0, sf.UA)
        fetch, model = (lambda u: fetch_image(fetcher, u)), ClipModel()
    kept: dict = {}
    vecs: dict = {}
    OUT.mkdir(parents=True, exist_ok=True)
    if a.rebuild:  # no network, no model: regroup from the saved image vectors
        z = np.load(OUT / "images.npz")
        vec = dict(zip(z["urls"].tolist(), z["vectors"].astype("float32"), strict=True))
        probs = dict(zip(z["urls"].tolist(), z["probs"].astype("float32"), strict=True))
        result = assemble(sites, vec, probs, z["text"], names, date.today(), a.clusters, str(z["model"]), vecs, logo_at=a.logo_at,
                          min_p=a.min_p, min_lead=a.min_lead)
    else:
        emb: dict = {}
        result = build_looks(sites, fetch, model, names, date.today(), k=a.clusters, keep_images=kept if a.sheet_dir else None,
                             vectors_out=vecs, embedded_out=emb)
        if emb["vec"]:
            us = sorted(emb["vec"])
            np.savez_compressed(OUT / "images.npz", urls=np.array(us), vectors=np.array([emb["vec"][u] for u in us]).astype("float16"),
                                probs=np.array([emb["probs"][u] for u in us]).astype("float16"), text=emb["T"], model=result["model"])
    urls, V = vecs["urls"], vecs["vectors"]
    (OUT / "looks.json").write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    np.savez_compressed(OUT / "vectors.npz", urls=np.array(urls), vectors=V.astype("float16"))
    if a.sheet_dir and kept:
        write_sheet(result, kept, sites, Path(a.sheet_dir))
    print(result["stats"], f"{time.time() - t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
