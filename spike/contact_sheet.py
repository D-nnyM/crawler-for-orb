"""THROWAWAY: a page of the image-style clusters with thumbnails (hotlinked from each creator's own site, for review only).
python spike/contact_sheet.py data/spike/image_styles.json out.html [thumbs.json]"""
import html
import json
import sys

d = json.load(open(sys.argv[1], encoding="utf-8"))
by = {s["url"]: s for s in d["sites"]}
thumbs = json.load(open(sys.argv[3], encoding="utf-8")) if len(sys.argv) > 3 else {}
e = html.escape
out = ["""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Image styles: contact sheet</title>
<style>:root{color-scheme:dark}body{margin:0;background:#0b0d10;color:#d8dde3;font:14px/1.45 Inter,system-ui,sans-serif;padding:20px 16px 60px}
h1{font-size:18px;font-weight:600;margin:0 0 4px}p.n{color:#8b96a3;margin:0 0 22px;max-width:70ch}
section{border-top:1px solid #222a33;padding:14px 0}h2{font-size:15px;margin:0 0 2px;font-weight:600}h2 small{color:#8b96a3;font-weight:400}
.names{color:#9fb4c8;margin:0 0 8px;font-size:13px}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:6px}
a.t{display:block;aspect-ratio:1;background:#151a20 center/cover no-repeat;border-radius:4px;position:relative;overflow:hidden}
a.t span{position:absolute;left:0;right:0;bottom:0;background:#000a;color:#fff;font-size:10px;padding:2px 4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}</style>
<h1>Image styles: contact sheet</h1>"""]
ok = [s for s in d["sites"] if s["status"] == "ok"]
out.append(f'<p class="n">{len(ok)} of {len(d["sites"])} sites had a usable preview image. Each block is a group of sites whose images look alike. '
           'The line under the title is what the model thinks the group looks like, from the 192-style list (score = how confident, out of 1). '
           'Thumbnails load from the creators\' own sites; click one to visit it.</p>')
for c in sorted(d["clusters"], key=lambda c: -c["n"]):
    names = " · ".join(f"{e(n)} {p:.2f}" for n, p in c["top"])
    out.append(f'<section><h2>Group {c["id"]} <small>{c["n"]} sites</small></h2><p class="names">{names}</p><div class="grid">')
    for u in c["samples"]:
        s = by[u]
        tip = e(s["name"]) + " — " + ", ".join(f"{e(n)} {p:.2f}" for n, p in s.get("top", [])[:2])
        out.append(f'<a class="t" href="{e(u)}" target="_blank" rel="noopener noreferrer" title="{tip}" style="background-image:url(\'{e(thumbs.get(u) or s["img"])}\')"><span>{e(s["name"][:30])}</span></a>')
    out.append("</div></section>")
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(out))
print(len(out))
