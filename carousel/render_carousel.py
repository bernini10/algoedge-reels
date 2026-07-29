#!/usr/bin/env python3
"""Renderiza slides a partir de JSON (carrossel 4:5 legado OU templates v2).
Uso: python3 render_carousel.py input.json output_dir/

JSON legado (sem "template"): {"slides":[{"kind":"hook|content|cta",...}]}
  -> slide.html, 1080x1350, comportamento historico intacto.

JSON com template (Reels, v2 aprovada 2026-07-22):
  {"template":"signal|analysis|edu","slides":[...]} -> 1080x1920 nativo.
  Kinds novos: "levels" (painel de niveis T1) e "bignum" (dado gigante T2).
  Campos opcionais: align:"right" (T2 content), badge/tag/hint (T1 hook),
  lead (T2 cta). Marcacao **bold** nos titles (todas as pele).

Isolado: so le o JSON, so escreve no output_dir.
"""
import json, sys, html, pathlib, re
from playwright.sync_api import sync_playwright

TPL_DIR = pathlib.Path(__file__).parent / "templates"
TPL = (TPL_DIR / "slide.html").read_text(encoding="utf-8")
DISCLAIMER = "Conteúdo educativo. Não é aconselhamento financeiro."
DEFAULT_ACCENT = "#00E5A0"
ACCENTS = {"danger": "#FF5C5C"}  # slide de invalidacao ("onde a tese morre")

# --- Templates v2 (Reels 1080x1920) --------------------------------------
TEMPLATES_V2 = {"signal": "slide_signal.html", "analysis": "slide_analysis.html",
                "edu": "slide_edu.html"}
_IDENTITY_CSS = (TPL_DIR / "identity.css").read_text(encoding="utf-8") \
    if (TPL_DIR / "identity.css").exists() else ""

def esc(s):
    return html.escape(str(s or ""))

def _bold(s):
    """Escapa e converte **palavra** em <b>palavra</b> (enfase nos titles)."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc(s))

def _split_cta_body(body):
    """Separa as linhas '→ ...' (link) do resto do body de um CTA."""
    links, rest = [], []
    for line in str(body or "").splitlines():
        (links if line.strip().startswith(("→", "->")) else rest).append(line)
    return "\n".join(links).strip(), "\n".join(rest).strip()


def _content_signal(slide):
    kind = slide.get("kind", "content")
    if kind == "levels":
        rows = [f'<div class="row entry"><div class="lab">ENTRADA</div>'
                f'<div class="val mono">{esc(slide.get("entry"))}</div></div>']
        stop_note = (f'<span class="why">{esc(slide.get("stop_note"))}</span>'
                     if slide.get("stop_note") else "")
        rows.append(f'<div class="row stop"><div class="lab">STOP{stop_note}</div>'
                    f'<div class="val mono">{esc(slide.get("stop"))}</div></div>')
        for tp in slide.get("tps") or []:
            note = (f'<span class="why">{esc(tp.get("note"))}</span>'
                    if tp.get("note") else "")
            rows.append(f'<div class="row"><div class="lab">{esc(tp.get("label"))}{note}</div>'
                        f'<div class="val mono">{esc(tp.get("value"))}</div></div>')
        note = (f'<div class="trigger">{_bold(slide.get("note"))}</div>'
                if slide.get("note") else "")
        direction = esc(slide.get("direction") or "")
        head_title = esc(slide.get("pair") or "")
        if direction:
            head_title += f" &middot; {direction}"
        return (f'<div class="panel"><div class="panel-head">'
                f'<div class="panel-title">{head_title}</div>'
                f'<div class="panel-tag">{esc(slide.get("tag"))}</div></div>'
                + "".join(rows) + "</div>" + note)
    if kind == "hook":
        pair = esc(slide.get("title"))
        if "/" in (slide.get("title") or ""):
            base, _, quote = slide["title"].partition("/")
            pair = f'{esc(base)}<span class="quote">/{esc(quote)}</span>'
        badges = ""
        badge = (slide.get("badge") or "").upper()
        if badge or slide.get("tag"):
            cls = "badge-short" if badge == "SHORT" else "badge-long"
            b1 = f'<div class="{cls}">{esc(badge)}</div>' if badge else ""
            b2 = f'<div class="badge-out">{esc(slide.get("tag"))}</div>' if slide.get("tag") else ""
            badges = f'<div class="badges">{b1}{b2}</div>'
        hint = (f'<div class="save-hint"><span class="arr">&#8595;</span>'
                f'{esc(slide.get("hint"))}</div>' if slide.get("hint") else "")
        return (f'<div class="sig-kicker">{esc(slide.get("kicker"))}</div>'
                f'<div class="sig-pair">{pair}</div>{badges}'
                f'<div class="sig-sub">{_bold(slide.get("body"))}</div>{hint}')
    # cta (e qualquer content generico no template signal)
    link, rest = _split_cta_body(slide.get("body"))
    link_html = f'<div class="t1cta-link">{esc(link)}</div>' if link else ""
    rest_html = f'<div class="t1cta-note">{esc(rest)}</div>' if rest else ""
    return (f'<div class="t1cta-title">{_bold(slide.get("title"))}</div>'
            f'{link_html}{rest_html}')


def _content_analysis(slide):
    kind = slide.get("kind", "content")
    if kind == "hook":
        return (f'<div class="band"><div class="b-kicker">{esc(slide.get("kicker"))}</div>'
                f'<div class="b-title">{_bold(slide.get("title"))}</div></div>'
                f'<div class="body" style="margin-top:72px;">{esc(slide.get("body"))}</div>')
    if kind == "bignum":
        stats = "".join(
            f'<div class="stat"><div class="n mono">{esc(st.get("value"))}</div>'
            f'<div class="l">{esc(st.get("label"))}</div></div>'
            for st in (slide.get("stats") or []))
        statrow = f'<div class="statrow">{stats}</div>' if stats else ""
        return (f'<div class="center-wrap"><div class="band center" style="margin-top:0;">'
                f'<div class="b-kicker">{esc(slide.get("label"))}</div>'
                f'<div class="b-big mono">{esc(slide.get("value"))}</div>'
                f'<div class="b-sub">{esc(slide.get("sub"))}</div></div>{statrow}</div>')
    if kind == "cta":
        lead = (f'<div class="lead">{esc(slide.get("lead"))}</div>'
                if slide.get("lead") else "")
        link, rest = _split_cta_body(slide.get("body"))
        sub = "\n".join(x for x in (rest, link) if x)
        return (f'{lead}<div class="band"><div class="b-kicker">{esc(slide.get("kicker"))}</div>'
                f'<div class="b-title" style="font-size:92px;">{_bold(slide.get("title"))}</div>'
                f'<div class="b-sub">{esc(sub)}</div></div>')
    # content: seccao escura; align:"right" inverte; accent danger
    danger = slide.get("accent") == "danger"
    right = slide.get("align") == "right"
    k_cls = "kicker dg" if danger else "kicker"
    bar_cls = "accent-bar dg" if danger else "accent-bar"
    r = " right" if right else ""
    bar_style = ' style="align-self:flex-end;"' if right else ""
    extra_k = ' style="margin-top:150px;"' if right else ""
    return (f'<div class="{k_cls}{r}"{extra_k}>{esc(slide.get("kicker"))}</div>'
            f'<div class="title{r}">{_bold(slide.get("title"))}</div>'
            f'<div class="{bar_cls}"{bar_style}></div>'
            f'<div class="body{r}">{esc(slide.get("body"))}</div>')


def _content_edu(slide):
    kind = slide.get("kind", "content")
    danger = slide.get("accent") == "danger"
    rule_cls = "ed-rule dg" if danger else "ed-rule"
    kicker = (f'<div class="ed-kicker">{esc(slide.get("kicker"))}</div>'
              if slide.get("kicker") else "")
    note = (f'<div class="ed-note">{esc(slide.get("body"))}</div>'
            if slide.get("body") else "")
    cta = ""
    if kind == "cta":
        link, rest = _split_cta_body(slide.get("body"))
        note = f'<div class="ed-note">{esc(rest)}</div>' if rest else ""
        cta = f'<div class="ed-cta">{esc(link)}</div>' if link else ""
        rule_cls = "ed-rule mono"  # no CTA o unico verde e' o link
    return (f'<div class="ed-wrap">{kicker}'
            f'<div class="ed-title">{_bold(slide.get("title"))}</div>'
            f'<div class="{rule_cls}"></div>{note}{cta}</div>')


def build_html_v2(template, slide, idx, total):
    tpl_text = (TPL_DIR / TEMPLATES_V2[template]).read_text(encoding="utf-8")
    if template == "signal":
        content = _content_signal(slide)
    elif template == "analysis":
        content = _content_analysis(slide)
    else:
        content = _content_edu(slide)
    dots = "".join(
        f'<div class="dot{" on" if i == idx else ""}"></div>' for i in range(total)
    )
    out = tpl_text
    for k, v in {
        "__IDENTITY_CSS__": _IDENTITY_CSS,
        "__SLIDENO__": f"{idx+1:02d} / {total:02d}",
        "__CONTENT__": content,
        "__DOTS__": dots,
        "__DISCLAIMER__": DISCLAIMER if idx == total - 1 else "",
    }.items():
        out = out.replace(k, v)
    return out


def build_html(slide, idx, total):
    kind = slide.get("kind", "content")
    title_size = "big" if kind in ("hook", "cta") else "mid"
    dots = "".join(
        f'<div class="dot{" on" if i == idx else ""}"></div>' for i in range(total)
    )
    disclaimer = DISCLAIMER if idx == total - 1 else ""
    out = TPL
    for k, v in {
        "__SLIDENO__": f"{idx+1:02d} / {total:02d}",
        "__KICKER__": esc(slide.get("kicker")),
        "__TITLE__": esc(slide.get("title")),
        "__TITLESIZE__": title_size,
        "__BODY__": esc(slide.get("body")),
        "__DOTS__": dots,
        "__DISCLAIMER__": disclaimer,
        "__ACCENT__": ACCENTS.get(slide.get("accent"), DEFAULT_ACCENT),
    }.items():
        out = out.replace(k, v)
    return out

def main():
    if len(sys.argv) != 3:
        sys.exit("uso: render_carousel.py input.json output_dir/")
    data = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
    slides = data["slides"]
    template = data.get("template")
    if template is not None and template not in TEMPLATES_V2:
        sys.exit(f"template invalido: {template!r} (validos: {sorted(TEMPLATES_V2)})")
    if not 2 <= len(slides) <= 10:
        sys.exit(f"carrossel precisa de 2-10 slides, recebeu {len(slides)}")
    outdir = pathlib.Path(sys.argv[2]); outdir.mkdir(parents=True, exist_ok=True)
    # template v2 -> Reels 1080x1920 nativo; legado -> 4:5 1080x1350
    height = 1920 if template else 1350
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": height})
        for i, slide in enumerate(slides):
            if template:
                doc = build_html_v2(template, slide, i, len(slides))
            else:
                doc = build_html(slide, i, len(slides))
            page.set_content(doc, wait_until="networkidle")
            path = outdir / f"slide_{i+1:02d}.jpg"
            page.screenshot(path=str(path), type="jpeg", quality=90)
            print(f"OK {path} ({path.stat().st_size} bytes)")
        browser.close()

if __name__ == "__main__":
    main()
