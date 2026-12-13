"""Page styling. Same system as Second Story Finance (ui/theme.py there): colours and type come from
ui/web/tokens.css, shared with the components. Additions for this product are marked `homes:`."""
import base64
import html
import os

import streamlit as st

_ROOT = os.path.dirname(os.path.dirname(__file__))


def _svg(name):
    with open(os.path.join(_ROOT, "assets", name), "rb") as f:
        return "data:image/svg+xml;base64," + base64.b64encode(f.read()).decode()


def _tokens():
    with open(os.path.join(_ROOT, "ui", "web", "tokens.css"), encoding="utf-8") as f:
        return f.read()


CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Poppins:wght@400;600;800&family=Cormorant+Garamond:ital,wght@1,300&family=IBM+Plex+Mono:wght@400&display=swap');
""" + _tokens() + """
html,body,[class*="css"],.stApp{font-family:var(--pop)}
.stApp{background:var(--cream);color:var(--ink)}
h1,h2,h3{font-family:var(--pop)!important;letter-spacing:-.035em;color:var(--dark)}
em.ss{font:italic 300 1.06em var(--ser);color:var(--clay);letter-spacing:0}
:focus-visible{outline:2px solid var(--clay)!important;outline-offset:3px}
[data-testid="stSidebar"]{background:var(--dark)}[data-testid="stSidebar"] *{color:var(--cream)}
/* steps 1-4 as one sticky product navbar: segments, done ticks, a progress line along the bottom */
.stTabs [role="tablist"]{position:sticky;top:0;z-index:50;display:flex;gap:4px;flex-wrap:nowrap;padding:6px;margin:0 0 6px;background:rgba(255,255,255,.92);backdrop-filter:blur(12px);border:1px solid var(--line);border-radius:99px;overflow:hidden}
.stTabs [role="tablist"]::after{content:"";position:absolute;left:24px;bottom:0;height:3px;width:calc((100% - 48px) * var(--ss-progress,0));border-radius:3px;background:linear-gradient(90deg,var(--sage2),var(--clay));transition:width .8s var(--ease);display:block!important}
.stTabs [data-testid="stTab"]::after,.stTabs [data-testid="stTab"]::before{display:none!important}
.stTabs [data-testid="stTab"]{flex:1 1 0;justify-content:center;border-radius:99px;padding:0 14px;min-height:44px;display:flex;align-items:center;gap:8px;border:0;background:transparent;color:var(--muted);box-shadow:none!important;transition:background .25s,color .25s;cursor:pointer}
.stTabs [data-testid="stTab"] p{font:400 11px var(--mono)!important;letter-spacing:.12em;text-transform:uppercase;margin:0;color:inherit!important;white-space:nowrap}
.stTabs [data-testid="stTab"]:hover{background:var(--soft);color:var(--dark)}
.stTabs [data-testid="stTab"][aria-selected="true"]{background:var(--dark)!important;color:var(--cream)!important}
.stTabs .react-aria-SelectionIndicator{display:none!important}
/* buttons */
.stButton>button,.stDownloadButton>button,.stFormSubmitButton>button,.stLinkButton>a{border-radius:99px;font:400 11px var(--mono);letter-spacing:.1em;text-transform:uppercase;min-height:48px;padding:0 24px;transition:transform .2s,background .3s,border-color .2s}
.stButton>button:hover,.stFormSubmitButton>button:hover,.stDownloadButton>button:hover{transform:translateY(-2px)}
.stButton>button[kind="primary"],.stFormSubmitButton>button[kind="primaryFormSubmit"]{background:var(--clay);border:0;color:#fff}
.stButton>button[kind="primary"]:hover,.stFormSubmitButton>button[kind="primaryFormSubmit"]:hover{background:var(--dark);color:#fff}
.stButton>button[kind="secondary"],.stDownloadButton>button{background:#fff;border:1px solid rgba(51,59,48,.35);color:var(--dark)}
.stButton>button[kind="secondary"]:hover,.stDownloadButton>button:hover{background:var(--sage);border-color:var(--sage);color:var(--dark)}
.stButton>button p,.stFormSubmitButton>button p,.stDownloadButton>button p{font:inherit!important;letter-spacing:inherit}
[data-testid="stMetric"]{background:#fff;border:1px solid var(--line);border-radius:1.8rem;padding:18px 22px}
[data-testid="stAlert"]{border-radius:1.2rem}
[data-testid="stToast"]{border-radius:1.2rem;background:var(--dark);color:var(--cream)}
[data-testid="stExpander"] details{border-radius:1.2rem;border-color:var(--line);background:#fff}
/* headings */
.ss-head{display:flex;gap:18px;align-items:center;margin:4px 0 18px}.ss-head img{height:64px}
.ss-kick,.ss-lbl{font:400 11px var(--mono);letter-spacing:.18em;text-transform:uppercase;color:var(--clay)}
.ss-lbl{display:flex;gap:12px;align-items:center;margin:18px 0 8px}.ss-lbl:before{content:"";width:24px;height:1px;background:currentColor}
.ss-head h1{margin:2px 0 0;font-size:clamp(28px,4.6vw,48px);font-weight:800;line-height:1.05}.ss-head p{margin:6px 0 0;color:#3d423a}
.ss-sec h2{font-weight:800;font-size:clamp(24px,3.4vw,36px);line-height:1.08;margin:0}
.ss-sec p{margin:8px 0 14px;max-width:46em;color:#3d423a;font-size:clamp(15px,1.5vw,17px)}
.ss-note{font-size:13px;color:var(--muted);border-left:3px solid var(--clay);padding-left:12px;margin:8px 0}
.ss-empty{margin:14px 0;padding:22px;border:1px dashed rgba(51,59,48,.3);border-radius:1.6rem;color:var(--muted);font-size:14.5px}
/* homes: the 3D map sits in a dark "ink" frame; its height follows the screen */
[data-testid="stDeckGlJsonChart"]{border-radius:1.8rem;overflow:hidden;background:#f2efe9;border:1px solid var(--line)}
/* homes: data status strip and the journey rail (where you are, and the one next thing to do) */
.ss-status{display:flex;flex-wrap:wrap;gap:6px 18px;align-items:center;font:400 10.5px var(--mono);letter-spacing:.12em;text-transform:uppercase;color:var(--muted);margin:0 0 6px}
.ss-status b{color:var(--dark);font-weight:400}.ss-status .dot{width:8px;height:8px;border-radius:50%;background:var(--olive);display:inline-block;margin-right:6px}
.ss-status .dot.off{background:var(--neg)}
.ss-journey{display:flex;gap:12px;align-items:baseline;padding:4px 8px 10px;margin:0}
.ss-journey span{flex:none;font:400 10px var(--mono);letter-spacing:.12em;text-transform:uppercase;color:var(--clay)}
.ss-journey p{margin:0;font-size:15px;color:var(--ink)}.ss-journey p em{font:italic 300 1.1em var(--ser);color:var(--clay)}
.ss-tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin:12px 0 4px}
.ss-tiles div{background:#fff;border:1px solid var(--line);border-radius:1.4rem;padding:14px 16px;display:flex;flex-direction:column;gap:2px}
.ss-tiles b{font:800 26px/1 var(--pop);letter-spacing:-.03em;color:var(--dark)}.ss-tiles span{font-size:13px;color:var(--ink)}
.ss-tiles i{font:400 10px var(--mono);letter-spacing:.1em;text-transform:uppercase;color:var(--muted);font-style:normal}
.ss-band{margin:22px 0 6px}.ss-band .ss-lbl{margin:0 0 4px}.ss-band h3{margin:0;font-weight:800;font-size:clamp(22px,3vw,30px)}
.ss-legend{display:flex;flex-wrap:wrap;gap:8px 16px;font:400 10px var(--mono);letter-spacing:.12em;text-transform:uppercase;color:var(--muted);margin:10px 4px 0}
.ss-legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px;border:1px solid rgba(51,59,48,.35)}
.ss-legend i.arc{width:18px;height:3px;border:0;border-radius:2px;background:linear-gradient(90deg,var(--clay),var(--ink));vertical-align:2px}
@media (max-width:640px){.ss-head{flex-direction:column;align-items:flex-start;gap:8px}.ss-head img{height:40px}.ss-head p{font-size:15px}
.stTabs [role="tablist"]{gap:2px;padding:4px}.stTabs [data-testid="stTab"]{padding:0 6px}.stTabs [data-testid="stTab"] p{font-size:9.5px!important;letter-spacing:.04em}
[data-testid="stDeckGlJsonChart"],[data-testid="stDeckGlJsonChart"]>div{height:64vh!important;min-height:360px}
.ss-journey{flex-direction:column;gap:2px;padding:2px 4px 8px}.ss-journey p{font-size:14px}
.block-container{padding-left:1rem;padding-right:1rem}}
@media (prefers-reduced-motion: reduce){*{transition:none!important;animation:none!important}}
</style>"""


def apply_theme():
    st.markdown(CSS, unsafe_allow_html=True)


def sidebar_logo():
    st.sidebar.markdown(f'<img src="{_svg("logo-stacked-light.svg")}" alt="The Second Story" style="height:96px;margin:6px 0 14px">',
                        unsafe_allow_html=True)


def brand_header(title_html, sub):
    """title_html is trusted, static markup (it may contain <em class="ss">)."""
    st.markdown(f'<div class="ss-head"><img src="{_svg("logo-stacked.svg")}" alt="The Second Story"><div>'
                f'<span class="ss-kick">Second Story Homes · prototype</span><h1>{title_html}</h1><p>{sub}</p></div></div>',
                unsafe_allow_html=True)


def section(kicker, title_html, lead=""):
    """Step heading: kicker line, headline with an italic accent, short lead. Static, trusted text only."""
    st.markdown(f'<div class="ss-sec"><div class="ss-lbl">{kicker}</div><h2>{title_html}</h2>{f"<p>{lead}</p>" if lead else ""}</div>',
                unsafe_allow_html=True)


def note(text):
    st.markdown(f'<div class="ss-note">{text}</div>', unsafe_allow_html=True)


def empty(text):
    st.markdown(f'<div class="ss-empty">{text}</div>', unsafe_allow_html=True)


def status_strip(current, hidden, newest, hidden_last_seen, recent_days):
    """One line of data honesty above the funnel: what is current, what is hidden and why."""
    if current:
        first = (f'<span><i class="dot"></i><b>{current} listings</b> seen for sale in the last {recent_days} days · '
                 f'last checked {newest.day} {newest:%b %Y, %H:%M} UTC</span>')
    else:
        first = f'<span><i class="dot off"></i><b>No listings</b> seen for sale in the last {recent_days} days</span>'
    second = (f'<span>{hidden} older listings hidden · last seen {hidden_last_seen.day} {hidden_last_seen:%b %Y}</span>'
              if hidden and hidden_last_seen is not None else "")
    st.markdown(f'<div class="ss-status">{first}{second}</div>', unsafe_allow_html=True)


def journey(steps, stage, message):
    """Mark steps before `stage` done on the navbar (st.tabs), fill its progress line, and show the one next
    thing to do. `message` is plain text built in app.py."""
    done = "".join(f'.stTabs [data-testid="stTab"]:nth-child({i + 1}) p::before{{content:"\\2713  ";color:var(--sage2)}}'
                   f'.stTabs [data-testid="stTab"]:nth-child({i + 1}){{color:var(--dark)}}' for i in range(stage))
    progress = f'.stTabs [role="tablist"]{{--ss-progress:{(stage + 0.5) / len(steps):.3f}}}'
    msg = html.escape(message).replace("Next:", "<em>Next:</em>")
    st.markdown(f'<style>{progress}{done}</style><div class="ss-journey" role="status" aria-live="polite">'
                f'<span>Step {stage + 1} of {len(steps)}</span><p>{msg}</p></div>', unsafe_allow_html=True)
