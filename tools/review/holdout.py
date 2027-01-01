"""Local, single-reviewer interface. Run from the project root."""
import sys
import time
from pathlib import Path
from urllib.parse import quote_plus

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src import holdout as h

st.set_page_config(page_title="Author Scout · Independent review", layout="wide")
st.markdown("""<style>.block-container{max-width:1140px;padding-top:3.5rem}
[data-testid="stBaseButton-primary"]{background:#126358;border-color:#126358}</style>""",
            unsafe_allow_html=True)
try:
    folder, cards = h.setup()
    rows = h.load(folder, cards)
except (ValueError, KeyError, OSError) as exc:
    st.error(str(exc))
    st.stop()
if (folder / "seal.json").exists():
    st.success("All 30 decisions are sealed. Review is read-only.")
    st.stop()
s = st.session_state
pending = [i for i, c in enumerate(cards) if c["wikidata_id"] not in rows]
if "position" not in s:
    s.position = pending[0] if pending else 0
with st.sidebar:
    st.header("Author Scout")
    st.caption("INDEPENDENT REVIEW   /   TEST")
    st.progress(len(rows) / 30)
    st.write(f"{len(rows)} saved · {len(pending)} remaining")
    index = st.selectbox("Record", range(30), key="position",
                         format_func=lambda i: f"{i+1:02} · {cards[i]['market']} · " +
                         ("Pending" if i in pending else "Saved"),
                         disabled=s.get("started") is not None)
    st.info("Save before switching. Closing this page discards unsaved edits and timer time.")
    st.caption("One reviewer, one browser tab. No rankings or model suggestions.")
card = cards[index]
qid = card["wikidata_id"]
old = rows.get(qid)
if s.get("active") != qid:
    s.update(active=qid, started=None, total=0.0, expected=h.digest(old))
if s.pop("success", False):
    st.success("Decision saved locally. Active time recorded.")
st.caption(f"RECORD {index+1:02}   /   {card['market'].upper()}   /   {card['locale']}")
st.title(card["name"] or "Identity needs verification")
if not pending:
    st.info("All 30 saved. Check your notes before sealing in PowerShell.")


def elapsed():
    return s.total + (time.monotonic() - s.started if s.started is not None else 0)


def toggle():
    if s.started is None:
        s.started = time.monotonic()
    else:
        s.total = elapsed()
        s.started = None


@st.fragment(run_every=1 if s.started is not None else None)
def clock():
    seconds = int(elapsed())
    st.write(f"**{seconds//60:02}:{seconds%60:02}** · " +
             ("Running" if s.started is not None else "Paused"))


a, b = st.columns([1, 3])
a.button("Pause" if s.started is not None else "Resume" if s.total else "Start review",
         on_click=toggle, width="stretch")
with b:
    clock()
if old:
    with st.expander("Your saved review"):
        st.write(old["label"])
        st.text(old["reason"])
        st.text("\n".join(old["sources"]))
        st.caption(f"Total active time {old['review_seconds']} s")
with st.expander("Review criteria and evaluation plan"):
    st.markdown((h.ROOT / "docs/evaluation_v1.md").read_text(encoding="utf-8-sig"))
if not elapsed():
    st.info("Start the timer before looking up sources. Pause during breaks.")
    st.stop()

left, right = st.columns([1, 1.45], gap="large")
with left:
    st.subheader("Research")
    terms = {"fr-FR": "romans auteur éditeur", "de-DE": "Romane Autor Verlag",
             "es-MX": "novelas autor editorial México"}
    name = card["name"] or qid
    st.link_button("Wikidata record", card["url"], width="stretch")
    st.link_button("Publisher search", "https://www.google.com/search?q=" +
                   quote_plus(f'"{name}" ' + terms[card["locale"]]), width="stretch")
    st.link_button("Library catalogue search", "https://search.worldcat.org/search?q=" +
                   quote_plus(name), width="stretch")
    st.caption("Read the underlying pages. Skip AI summaries. Cite direct records.")
    st.write("**Track record** requires two fiction works or one with independent recognition.")
    st.write("**Original language** needs work-specific evidence. An edition alone is insufficient.")
    st.write("**No** requires a documented contradiction. Use Unknown when evidence is missing.")
with right:
    st.subheader("Evidence checklist")
    prefix = qid + h.digest(old)
    checks = {}
    for field in h.FIELDS:
        initial = old["checks"][field] if old else "Unknown"
        checks[field] = st.radio(field, h.OPTIONS, index=h.OPTIONS.index(initial),
                                 horizontal=True, key=prefix + field)
    st.write("Decision from checklist", h.LABELS[h.verdict(checks)].replace("_", " ").title())
    urls = st.text_area("Supporting page URLs · one per line",
                        "\n".join(u for u in (old or {}).get("sources", []) if u != card["url"]),
                        help="Wikidata is added automatically.", key=prefix+"urls")
    note = st.text_area("Evidence by source number and any gaps", (old or {}).get("reason", ""),
                        height=145, key=prefix+"note", placeholder="[1] confirms …  [2] establishes …")
    manual = st.checkbox("I checked the pages myself and decided without AI advice or rankings.",
                         key=prefix+"manual")
    if st.button("Save revision" if old else "Save decision", type="primary", width="stretch", disabled=s.started is None):
        try:
            h.save(folder, card, s.expected, checks, urls.splitlines(), note, elapsed(), manual)
        except (ValueError, OSError) as exc:
            st.error(str(exc))
        else:
            s.update(active=None, started=None, total=0.0, success=True)
            st.rerun()
