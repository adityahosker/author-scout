"""Local only. Launch from the repository root using python -m streamlit run."""
import sys
import time
from pathlib import Path
from urllib.parse import quote_plus

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src import review_store as store
from src.labeling import LABELS, digest

st.set_page_config(page_title="Author Scout · Review", page_icon="📚", layout="wide")
st.markdown("""<style>
.block-container {max-width:1160px;padding-top:2.6rem}
h1,h2,h3 {letter-spacing:-.035em}
[data-testid="stSidebar"] {background: #123933;color:#f7f9f3}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p {color:#e1eee6}
[data-testid="stSidebar"] h2 {color:white}
[data-testid="stSidebar"] [data-baseweb="select"] {color:#162d29}
[data-testid="stBaseButton-primary"] {background:#146555;border-color:#146555}
</style>""", unsafe_allow_html=True)
try:
    folder, dev = store.workspace()
    rows = [store.current(folder, c) for c in dev]
except (OSError, ValueError, KeyError) as exc:
    st.error(f"Could not validate the local review files. {exc}")
    st.stop()

s = st.session_state
with st.sidebar:
    st.header("Author Scout")
    st.write("DEVELOPMENT  /  21 AUTHORS")
    done = sum(r is not None for r in rows)
    st.progress(done / len(dev))
    st.write(f"{done} saved · {len(dev)-done} remaining")
    st.write(f"Pilot revisions · {sum(bool(r and r.get('history')) for r in rows[:3])} / 3")
    st.divider()
    st.write("Choose a record")
    i = st.selectbox("Author", range(len(dev)), label_visibility="collapsed",
                     format_func=lambda j: f"{j+1:02}  {dev[j]['name'] or dev[j]['wikidata_id']}",
                     disabled=s.get("started") is not None)
    st.write("01–03 are the original pilot. Pause before switching. Save first to keep edits.")
    st.divider()
    st.write("Local review only · No messages sent")
    st.write("Test authors and model scores are hidden.")

card, original = dev[i], rows[i]
qid = card["wikidata_id"]
if s.get("qid") != qid:
    s.update(qid=qid, elapsed=0., started=None, expected=digest(original))
old = original or {}
prefix = qid + str(len(old.get("history", []))) + str(bool(original))
if s.pop("saved", False):
    st.success("Saved locally. Review history retained.")
st.caption(f"{'PILOT' if i < 3 else 'DEVELOPMENT'}   /   {card['market'].upper()}   /   {card['locale']}   /   {qid}")
st.title(card["name"] or "Name needs verification")


def elapsed():
    return s.elapsed + (time.monotonic()-s.started if s.started is not None else 0.)


def toggle():
    if s.started is None:
        s.started = time.monotonic()
    else:
        s.elapsed = elapsed()
        s.started = None


@st.fragment(run_every=1 if s.started is not None else None)
def clock():
    t = int(elapsed())
    st.markdown(f"**{t//60:02}:{t%60:02}**  /  03:00  ·  " +
                ("Time target reached. Record uncertainty if needed." if t >= 180 else
                 "Running" if s.started is not None else "Paused"))


a, b = st.columns([1, 3], vertical_alignment="center")
a.button("Pause" if s.started is not None else "Resume" if s.elapsed else "Start timer",
         on_click=toggle, width="stretch")
with b:
    clock()

left, right = st.columns([1, 1.35], gap="large")
with left:
    st.subheader("Research")
    st.caption("Open the publisher search first. Check the original language of a specific work.")
    name = card["name"] or qid
    query = quote_plus('"' + name + '"')
    terms = {"fr":"romans auteur éditeur", "de":"Romane Autor Verlag",
             "es":"novelas autor editorial México"}.get(card["locale"][:2], "author publisher novels")
    google = "https://www.google.com/search?q="
    links = [("Publisher & novels", google + query + "+" + quote_plus(terms)),
             ("Google author search", google + query),
             ("Google Books", "https://books.google.com/books?q=" + query),
             ("Open Library", "https://openlibrary.org/search/authors?q=" + query),
             ("Wikidata", card["url"])]
    for label, url in links:
        st.link_button(label, url, width="stretch")
    with st.expander("How to use Wikidata"):
        st.write("Check occupation and writing language. Follow library identifiers to a catalogue. A spoken language or translation alone cannot establish original writing language.")
    if original:
        with st.expander("Current decision & revisions", expanded=i < 3):
            for r in [old, *reversed(old.get("history", []))]:
                st.text(r["label"] + " · initial " + str(r["review_seconds"]) + " s")
                if r.get("revision_seconds"):
                    st.text(f"Revision {r['revision_seconds']} s")
                st.text(r["reason"])
                for url in r["sources"]:
                    st.text(url)
                st.divider()
    st.caption("Track record requires two fiction works or one with independent professional recognition.")
with right:
    st.subheader("Evidence checklist")
    st.caption("Use No only for a documented contradiction. Missing information stays Unknown.")
    checks = {}
    for field in store.FIELDS:
        value = old.get("checks", {}).get(field, "Unknown")
        checks[field] = st.radio(field, store.OPTIONS, index=store.OPTIONS.index(value),
                                 horizontal=True, key=prefix + field)
    names = {"q":"Q · Qualified", "n":"N · Contrary evidence", "u":"U · Insufficient evidence"}
    code = st.selectbox("Decision", list(names), index=None, format_func=names.get,
                        key=prefix+"decision", placeholder="Choose a decision")
    gap = None
    if code == "u":
        gap = st.selectbox("Main uncertainty", store.GAPS, index=None, key=prefix+"gap")
    sources = st.text_area("Public source URLs · one per line",
                           "\n".join(x for x in old.get("sources", []) if x != card["url"]),
                           help="Wikidata is included automatically. Cite the actual supporting pages.",
                           key=prefix+"urls")
    reason = st.text_area("What did each source establish?", old.get("reason", ""),
                          key=prefix+"note", help="Name the work and language or explain the gap. No private details.")

    def submit():
        try:
            updated = store.save(folder, card, s.expected, s[prefix+"decision"],
                                 {field: s[prefix+field] for field in store.FIELDS},
                                 s[prefix+"urls"].splitlines(), s[prefix+"note"],
                                 s.get(prefix+"gap"), elapsed())
        except (ValueError, OSError) as exc:
            s.problem = str(exc)
        else:
            s.update(expected=digest(updated), saved=True, elapsed=0., started=None)

    st.button("Save revision" if original else "Save decision", type="primary",
              width="stretch", on_click=submit)
    if "problem" in s:
        st.error(s.pop("problem"))
