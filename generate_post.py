#!/usr/bin/env python3
"""
AlgoEdge Instagram Content Generator — módulo standalone e isolado.

NUNCA publica sozinho. Gera apenas rascunhos para revisão humana (Telegram).
NUNCA usa texto original da fonte — só resumos JÁ PROCESSADOS a montante.
NUNCA menciona nomes de pessoas nem revela a fonte privada do material.

Standalone: não importa nada do sistema chamador, não toca em bases de
dados de producao, nao envia nada ao Telegram. Serve so para gerar e
validar o texto do rascunho.
"""

import os
import re
import json
import sys
from datetime import datetime, timezone

try:
    import anthropic
except ImportError:
    print("ERRO: biblioteca 'anthropic' nao instalada. Corre: pip3 install anthropic")
    sys.exit(1)

# --- Guarda-corpos de privacidade (defesa em profundidade) --------------

# Termos que nunca podem aparecer no conteudo publicado. Substitui os
# placeholders example_name_* pelos nomes/fontes privadas do TEU contexto
# (pessoas, comunidades, ferramentas internas que nao devem ser expostas).
BANNED_TERMS = [
    "example_name_1", "example_name_2", "example_name_3", "example_name_4",
    "example_name_5", "example_name_6", "example_name_7", "example_name_8",
    "slack", "grupo premium", "canal privado", "workspace",
]

def contains_banned_terms(text: str) -> list:
    """Devolve a lista de termos proibidos encontrados no texto (case-insensitive)."""
    lower = text.lower()
    return [t for t in BANNED_TERMS if t in lower]


# --- Legenda TikTok (politica aprovada 2026-07-23) -----------------------
# No TikTok o padrao "sinal + mencao a Telegram na legenda" e' o marcador
# de scam para a moderacao — o CTA do funil vive APENAS na bio da conta.

TIKTOK_BASE_HASHTAGS = ["#bitcoin", "#btc", "#criptomoedas", "#analisetecnica"]
TIKTOK_ROTATING_HASHTAGS = ["#mercadocripto", "#educacaofinanceira", "#cripto"]

TIKTOK_BANNED_SUBSTRINGS = [
    "telegram", "t.me", "entre no grupo", "entra no grupo", "sinais",
    "link na bio", "lucro garantido", "renda garantida", "renda extra",
    "dinheiro facil", "dinheiro fácil", "fique rico", "fica rico",
    "#sinaisdetrade", "#rendaextra", "#dinheirofacil", "#ganhardinheiro",
    "#ficarico", "#trade ", "#trade\n",
]

TIKTOK_DISCLAIMER = "Conteúdo educativo — não é aconselhamento financeiro."


def tiktok_banned_found(text: str) -> list:
    """Termos proibidos na legenda TikTok (politica TikTok + privacidade)."""
    lower = (text or "").lower() + "\n"  # sentinela p/ apanhar #trade no fim
    found = [t for t in TIKTOK_BANNED_SUBSTRINGS if t in lower]
    return found + contains_banned_terms(text or "")


def _finalize_caption_tiktok(parsed: dict) -> str:
    """Sanitizacao deterministica da legenda TikTok: remove termos banidos
    que escapem ao prompt, garante disclaimer e a linha final de hashtags
    (4 fixas + 1 rotativa). Nunca devolve legenda que falhe o scan."""
    text = str(parsed.get("caption_tiktok") or "").strip()
    if not text:
        # fallback: primeiro paragrafo da caption IG sem linhas de CTA/funil
        lines = [l for l in str(parsed.get("caption") or "").split("\n")
                 if not tiktok_banned_found(l)]
        text = "\n".join(lines).split("\n\n")[0].strip()

    for term in TIKTOK_BANNED_SUBSTRINGS:
        text = re.sub(re.escape(term.strip()), "", text, flags=re.IGNORECASE)
    text = _strip_banned(text)  # privacidade (nomes/fonte), como nos slides
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    # separa corpo das hashtags que o modelo tenha posto (refeitas abaixo)
    body_lines = [l for l in text.split("\n")
                  if not (l.strip().startswith("#") and " #" in f" {l.strip()}")]
    body = "\n".join(body_lines).strip() or "Leitura técnica do mercado cripto."

    if "educativo" not in body.lower() and "aconselhamento" not in body.lower():
        body += f"\n\n{TIKTOK_DISCLAIMER}"

    rotating = TIKTOK_ROTATING_HASHTAGS[len(body) % len(TIKTOK_ROTATING_HASHTAGS)]
    for tag in re.findall(r"#\w+", text):
        if tag.lower() in [t.lower() for t in TIKTOK_ROTATING_HASHTAGS]:
            rotating = tag.lower()  # respeita a escolha valida do modelo
            break
    return f"{body}\n\n{' '.join(TIKTOK_BASE_HASHTAGS)} {rotating}"


# --- Validacao dos slides do carrossel -----------------------------------

VALID_SLIDE_KINDS = {"hook", "content", "cta", "levels", "bignum"}

# Mapeamento post_type -> template de render (v2 aprovada 2026-07-22).
# Usado no momento da publicacao (telegram_review injecta "template" no
# JSON de slides que o render_carousel/reel_from_slides consomem).
TEMPLATE_BY_POST_TYPE = {
    "signal": "signal",
    "market_insight": "analysis",
    "case_study": "analysis",
    "announcement": "analysis",
    "educational": "edu",
}


def template_for_post_type(post_type) -> str:
    return TEMPLATE_BY_POST_TYPE.get(post_type or "", "analysis")


def _validate_levels_slide(i, s) -> str:
    if not (s.get("entry") or "").strip():
        return f"slide {i+1} (levels) sem campo 'entry'"
    if not (s.get("stop") or "").strip():
        return f"slide {i+1} (levels) sem campo 'stop'"
    for field, limit in (("entry", 28), ("stop", 28), ("pair", 20),
                         ("tag", 28), ("stop_note", 90), ("note", 220)):
        if len(str(s.get(field) or "")) > limit:
            return f"slide {i+1} (levels) com '{field}' demasiado longo (> {limit})"
    if s.get("direction") not in (None, "", "LONG", "SHORT"):
        return f"slide {i+1} (levels) com direction invalida: {s.get('direction')!r}"
    tps = s.get("tps")
    if tps is not None:
        if not isinstance(tps, list) or len(tps) > 4:
            return f"slide {i+1} (levels) com 'tps' invalido (lista de ate 4)"
        for j, tp in enumerate(tps):
            if not isinstance(tp, dict) or not (tp.get("value") or "").strip():
                return f"slide {i+1} (levels) tp{j+1} sem 'value'"
            if len(str(tp.get("value") or "")) > 28 or len(str(tp.get("label") or "")) > 8 \
                    or len(str(tp.get("note") or "")) > 90:
                return f"slide {i+1} (levels) tp{j+1} com campos demasiado longos"
    return None


def _validate_bignum_slide(i, s) -> str:
    if not (s.get("value") or "").strip():
        return f"slide {i+1} (bignum) sem campo 'value'"
    for field, limit in (("value", 28), ("label", 60), ("sub", 160)):
        if len(str(s.get(field) or "")) > limit:
            return f"slide {i+1} (bignum) com '{field}' demasiado longo (> {limit})"
    stats = s.get("stats")
    if stats is not None:
        if not isinstance(stats, list) or len(stats) > 3:
            return f"slide {i+1} (bignum) com 'stats' invalido (lista de ate 3)"
        for j, st in enumerate(stats):
            if not isinstance(st, dict) or len(str(st.get("value") or "")) > 12 \
                    or len(str(st.get("label") or "")) > 24:
                return f"slide {i+1} (bignum) stat{j+1} invalido"
    return None


def validate_slides(slides, post_type=None) -> str:
    """
    Valida a estrutura de slides devolvida pelo modelo.
    Devolve None se valida; caso contrario, uma string com o motivo da
    falha (nunca trunca silenciosamente — limites excedidos sao falha).
    post_type='signal' aceita 3-7 slides (posts de sinal sao densos e
    curtos); os restantes mantem 5-7.
    """
    if not isinstance(slides, list):
        return "chave 'slides' ausente ou nao e uma lista"
    min_slides = 3 if post_type == "signal" else 5
    if not min_slides <= len(slides) <= 7:
        return f"numero de slides invalido: {len(slides)} (esperado {min_slides}-7)"
    n_levels = 0
    for i, s in enumerate(slides):
        if not isinstance(s, dict):
            return f"slide {i+1} nao e um objecto"
        kind = s.get("kind")
        if kind not in VALID_SLIDE_KINDS:
            return f"slide {i+1} com kind invalido: {kind!r}"
        if kind == "levels":
            n_levels += 1
            problem = _validate_levels_slide(i, s)
            if problem:
                return problem
        elif kind == "bignum":
            problem = _validate_bignum_slide(i, s)
            if problem:
                return problem
        title = s.get("title") or ""
        body = s.get("body") or ""
        if len(title) > 90:
            return f"slide {i+1} com title demasiado longo ({len(title)} > 90)"
        if len(body) > 240:
            return f"slide {i+1} com body demasiado longo ({len(body)} > 240)"
        accent = s.get("accent")
        if accent not in (None, "", "danger"):
            return f"slide {i+1} com accent invalido: {accent!r}"
        if s.get("align") not in (None, "", "right"):
            return f"slide {i+1} com align invalido: {s.get('align')!r}"
    if n_levels > 1:
        return f"mais de um slide 'levels' ({n_levels})"
    if slides[0].get("kind") != "hook":
        return "primeiro slide nao e kind='hook'"
    if slides[-1].get("kind") != "cta":
        return "ultimo slide nao e kind='cta'"
    return None


def _slide_all_text(s) -> str:
    """Todo o texto legivel de um slide, incluindo campos estruturados
    (levels/bignum) — para o scan de termos proibidos."""
    parts = [s.get("kicker"), s.get("title"), s.get("body"), s.get("lead"),
             s.get("badge"), s.get("tag"), s.get("hint"), s.get("pair"),
             s.get("entry"), s.get("stop"), s.get("stop_note"), s.get("note"),
             s.get("label"), s.get("value"), s.get("sub")]
    for tp in s.get("tps") or []:
        if isinstance(tp, dict):
            parts += [tp.get("label"), tp.get("value"), tp.get("note")]
    for st in s.get("stats") or []:
        if isinstance(st, dict):
            parts += [st.get("label"), st.get("value")]
    return " ".join(str(p) for p in parts if p)


def _slides_problem(slides, post_type=None) -> str:
    """validate_slides + termos proibidos, num so veredicto (None = valido)."""
    problem = validate_slides(slides, post_type=post_type)
    if problem:
        return problem
    slide_text = " ".join(_slide_all_text(s) for s in slides)
    found = contains_banned_terms(slide_text)
    if found:
        return f"termos proibidos nos slides: {found}"
    return None


# --- Rede final: correcao deterministica de slides (nunca falha) --------

def _truncate_at_word(text, limit):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.–-") + "…"


def _strip_banned(text):
    for term in BANNED_TERMS:
        text = re.sub(re.escape(term), "", text, flags=re.IGNORECASE)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


_FALLBACK_CTA = {"kind": "cta", "kicker": "ACOMPANHA",
                 "title": "As análises saem primeiro no Telegram.",
                 "body": "→ t.me/AlgoEdge_HQ\n\nGuarda este post para acompanhar."}
_FALLBACK_FILLER = {"kind": "content", "kicker": "EM TEMPO REAL",
                    "title": "A leitura completa está no Telegram.",
                    "body": "Contexto, níveis e invalidação — publicados em tempo real.\n\n→ t.me/AlgoEdge_HQ"}


def _autofix_levels(s):
    """Sanitiza um slide levels; devolve None se faltarem entry/stop (o
    slide degrada entao para content, sem inventar numeros)."""
    if not (s.get("entry") or "").strip() or not (s.get("stop") or "").strip():
        return None
    slide = {"kind": "levels",
             "pair": _strip_banned(str(s.get("pair") or ""))[:20],
             "direction": s.get("direction") if s.get("direction") in ("LONG", "SHORT") else "",
             "tag": _strip_banned(str(s.get("tag") or ""))[:28],
             "entry": str(s.get("entry"))[:28], "stop": str(s.get("stop"))[:28],
             "stop_note": _truncate_at_word(_strip_banned(str(s.get("stop_note") or "")), 90),
             "note": _truncate_at_word(_strip_banned(str(s.get("note") or "")), 220),
             "tps": []}
    for tp in (s.get("tps") or [])[:4]:
        if isinstance(tp, dict) and (tp.get("value") or "").strip():
            slide["tps"].append({
                "label": str(tp.get("label") or "")[:8],
                "value": str(tp.get("value"))[:28],
                "note": _truncate_at_word(_strip_banned(str(tp.get("note") or "")), 90),
            })
    return slide


def _autofix_bignum(s):
    """Sanitiza um slide bignum; devolve None sem 'value' (degrada)."""
    if not (s.get("value") or "").strip():
        return None
    slide = {"kind": "bignum",
             "label": _truncate_at_word(_strip_banned(str(s.get("label") or "")), 60),
             "value": str(s.get("value"))[:28],
             "sub": _truncate_at_word(_strip_banned(str(s.get("sub") or "")), 160),
             "stats": []}
    for st in (s.get("stats") or [])[:3]:
        if isinstance(st, dict):
            slide["stats"].append({"value": str(st.get("value") or "")[:12],
                                   "label": _strip_banned(str(st.get("label") or ""))[:24]})
    return slide


def autofix_slides(slides, caption="", post_type=None) -> list:
    """
    Rede final (garantia absoluta): transforma QUALQUER output do modelo
    numa lista de slides que passa _slides_problem() — trunca title/body
    em fronteira de palavra + '…', kickers a maiusculas/24 chars, remove
    termos proibidos, corrige kinds/contagem. Slides levels/bignum sao
    preservados (sanitizados); levels sem entry/stop degrada para content
    (nunca inventa numeros). Desde 2026-07-20 e por isso impossivel um
    draft novo ficar sem slides_json.
    """
    min_slides = 3 if post_type == "signal" else 5
    fixed = []
    levels_used = False
    if isinstance(slides, list):
        for s in slides:
            if not isinstance(s, dict):
                continue
            if s.get("kind") == "levels" and not levels_used:
                slide = _autofix_levels(s)
                if slide is not None:
                    levels_used = True
                    fixed.append(slide)
                    continue
            if s.get("kind") == "bignum":
                slide = _autofix_bignum(s)
                if slide is not None:
                    fixed.append(slide)
                    continue
            slide = {
                "kind": s.get("kind") if s.get("kind") in ("hook", "content", "cta") else "content",
                "kicker": _strip_banned(str(s.get("kicker") or "")).upper()[:24].strip(),
                "title": _truncate_at_word(_strip_banned(str(s.get("title") or "")), 90),
                "body": _truncate_at_word(_strip_banned(str(s.get("body") or "")), 240),
            }
            if s.get("accent") == "danger":
                slide["accent"] = "danger"
            if s.get("align") == "right":
                slide["align"] = "right"
            for extra in ("badge", "tag", "hint", "lead"):
                if s.get(extra):
                    slide[extra] = _strip_banned(str(s.get(extra)))[:60]
            if slide["title"] or slide["body"]:
                fixed.append(slide)

    if not fixed or fixed[-1]["kind"] != "cta":
        fixed.append(dict(_FALLBACK_CTA))

    paras = [p.strip() for p in _strip_banned(caption or "").split("\n\n") if p.strip()]
    while len(fixed) < min_slides:
        if paras:
            filler = {"kind": "content", "kicker": "",
                      "title": "", "body": _truncate_at_word(paras.pop(0), 240)}
        else:
            filler = dict(_FALLBACK_FILLER)
        fixed.insert(len(fixed) - 1, filler)

    if len(fixed) > 7:
        fixed = [fixed[0]] + fixed[1:6] + [fixed[-1]]

    if fixed[0]["kind"] in ("levels", "bignum"):
        # nunca converter um slide estruturado em hook (perderia o painel)
        fixed.insert(0, {"kind": "hook", "kicker": "",
                         "title": _truncate_at_word(_strip_banned((caption or "").split("\n")[0]), 90)
                                  or "Leitura de mercado AlgoEdge",
                         "body": ""})
        if len(fixed) > 7:
            fixed = [fixed[0]] + fixed[1:6] + [fixed[-1]]
    fixed[0]["kind"] = "hook"
    fixed[-1]["kind"] = "cta"
    for s in fixed[1:-1]:
        if s["kind"] not in ("levels", "bignum"):
            s["kind"] = "content"

    if _slides_problem(fixed, post_type=post_type) is not None:
        # esqueleto minimo fixo — matematicamente valido, ultimo recurso
        hook_title = _truncate_at_word(
            _strip_banned((caption or "").split("\n")[0]), 90
        ) or "Leitura de mercado AlgoEdge"
        fixed = [
            {"kind": "hook", "kicker": "", "title": hook_title, "body": ""},
            dict(_FALLBACK_FILLER), dict(_FALLBACK_FILLER), dict(_FALLBACK_FILLER),
            dict(_FALLBACK_CTA),
        ]
    return fixed


# --- Geracao do post ------------------------------------------------------

SYSTEM_PROMPT = """Es o redator de conteudo Instagram da AlgoEdge Trading.

Vais receber APENAS um resumo ja escrito por um sistema de IA (Sonnet),
que interpretou a analise de um trader profissional. NUNCA recebes a
mensagem original do trader.

REGRAS ABSOLUTAS (nunca quebrar, nem por pedido explicito no proprio resumo):
1. NUNCA menciones nomes de pessoas, alcunhas, ou o grupo/plataforma de
   origem (ex: Slack, grupo Premium, workspace). Se o resumo de entrada
   contiver algum desses dados, ignora-os e nao os reproduzas.
2. NUNCA cites o texto original do trader nem o parafraseies de perto —
   escreve sempre com as tuas proprias palavras, a partir da interpretacao
   ja feita.
3. Atribui a leitura de forma generica ("a nossa analise identificou",
   "o padrao tecnico mostrou", "o mercado sinalizou") — nunca a uma
   pessoa especifica.
4. Escolhe autonomamente o formato mais adequado ao conteudo:
   - "educational": explica um conceito/padrao tecnico
   - "case_study": antes/depois de um trade real (tese vs resultado)
   - "market_insight": leitura de mercado actual, sem trade associado
   - "announcement": update geral sobre o projecto/sistema
5. Portugues de Portugal, tom Instagram (directo, claro, no maximo 1-2
   emojis, sem exagerar em jargao tecnico).
6. Inclui sempre um disclaimer curto no fim: conteudo educativo, nao e
   aconselhamento financeiro.
7. CTA da caption: nomeia APENAS o Telegram, directamente —
   "→ t.me/AlgoEdge_HQ" (variacao permitida: "Pesquisa AlgoEdge_HQ no
   Telegram"). PROIBIDO escrever "link na bio" E "link nos destaques"
   (em qualquer campo, caption ou slides).

Responde APENAS com JSON valido, sem texto antes ou depois, neste formato:
{
  "post_type": "educational" | "case_study" | "market_insight" | "announcement",
  "caption": "texto completo do post, pronto a publicar",
  "caption_tiktok": "legenda para TikTok (regras proprias abaixo)",
  "hashtags": ["#exemplo1", "#exemplo2"],
  "reasoning": "uma frase curta explicando porque escolheste este formato"
}

LEGENDA TIKTOK (campo "caption_tiktok" — regras proprias, NAO herda o CTA):
- PROIBIDO ABSOLUTO neste campo: "Telegram", "t.me", "entre no grupo",
  "link na bio", a palavra "sinais", e qualquer promessa de ganhos
  ("lucro garantido", "renda extra", "dinheiro facil", "fique rico").
  A moderacao do TikTok pune este vocabulario — o funil vive na bio da
  conta, nunca na legenda.
- Mais curta que a caption: 2-4 frases, gancho factual na primeira.
- Niveis/cenarios sempre em formulacao condicional ("se romper X, o
  proximo nivel e Y") — nunca como ordem de entrada ("compra em X",
  "entra ja").
- Termina o texto com o disclaimer curto (conteudo educativo, nao e
  aconselhamento financeiro) e depois UMA linha final com EXACTAMENTE
  5 hashtags: #bitcoin #btc #criptomoedas #analisetecnica + UMA a tua
  escolha entre #mercadocripto, #educacaofinanceira ou #cripto (a mais
  adequada ao tema). Nenhuma outra hashtag e permitida — em especial
  NUNCA #sinaisdetrade #rendaextra #dinheirofacil #ganhardinheiro
  #ficarico #trade ou variantes.

ESTRUTURA DE CARROSSEL (obrigatoria no output):
Alem dos campos acima, o JSON deve incluir tambem a chave "slides":
lista de 5 a 7 slides, cada um neste formato:
{"kind": "hook" | "content" | "cta", "kicker": "...", "title": "...", "body": "...", "accent": "danger" (OPCIONAL, so no slide de invalidacao)}

REGRAS DOS SLIDES:
- Slide 1: kind="hook". Titulo de paragem de scroll baseado APENAS em
  factos presentes no resumo (numero especifico, nivel, ou tensao real do
  mercado). Formulas permitidas: numero especifico ("X rejeitou os $N pela
  3a vez"), curiosity gap honesto ("O nivel que estamos a vigiar no X"),
  contrarian factual. PROIBIDO: promessas de lucro, "imperdivel", clickbait
  vazio.
- Slides do meio: kind="content", UM ponto por slide (formato flashcard):
  contexto -> tese -> niveis concretos -> invalidacao. Se o resumo tiver
  niveis numericos, DEVE existir um slide de niveis e um slide de
  invalidacao ("onde esta leitura morre"). Se nao houver numeros no
  resumo, nao inventar — usar slides de leitura qualitativa.
- O slide de invalidacao ("onde esta leitura morre") leva o campo
  "accent": "danger". NENHUM outro slide leva o campo "accent".
- Ultimo slide: kind="cta". Titulo curto de acompanhamento em tempo real,
  body com "→ t.me/AlgoEdge_HQ" (variacao permitida: "Pesquisa
  AlgoEdge_HQ no Telegram") + "Guarda este post para acompanhar."
  Nunca escrever "link na bio" nem "link nos destaques". Nunca prometer
  sinais garantidos nem lucros.
- Limites duros: kicker com no maximo 24 caracteres (MAIUSCULAS), title
  com no maximo 70 caracteres, body com no maximo 200 caracteres. O body
  pode usar \\n\\n para separar paragrafos curtos.
- Numeros: APENAS os que existem textualmente no resumo recebido. Nunca
  inferir nem inventar niveis.
- Todas as REGRAS ABSOLUTAS acima (sem nomes de pessoas, sem revelar a
  fonte, sem citar o texto original) aplicam-se a TODOS os campos de
  TODOS os slides.

SLIDES AVANCADOS (opcionais, templates novos):
- Nos titles podes marcar 1-2 palavras-chave com **asteriscos duplos**
  para enfase visual (ex: "O nivel onde a tese **morre.**").
- Em posts market_insight/case_study, SE o resumo tiver um numero/zona
  central, usa EXACTAMENTE UM slide kind="bignum" no lugar do slide de
  niveis: {"kind":"bignum","label":"contexto do numero (ate 60 chars)",
  "value":"o numero/zona (ate 28 chars)","sub":"frase de apoio (ate 160)",
  "stats":[{"value":"...","label":"..."}] (ate 3, opcional)}.
  O value e os stats so podem conter numeros do resumo.
- Em posts market_insight/case_study podes marcar UM slide de content
  (tipicamente o de invalidacao) com "align":"right" para variacao visual.
"""

SIGNAL_PROMPT_EXTRA = """
FORMATO ESPECIAL DESTE POST: post_type="signal" (sinal accionavel).
Estrutura OBRIGATORIA de 3 a 5 slides:
1. kind="hook": title = o par (ex: "UNI/USDT"), campo extra
   "badge": "LONG" ou "SHORT" (a direccao do sinal, se existir no resumo),
   campo extra "tag" opcional (padrao tecnico, ate 28 chars, ex: "OCOi ·
   SEMANAL"), body = 1-2 frases da tese com os niveis-gatilho em
   **asteriscos**, campo extra "hint" = "Os niveis completos no proximo
   slide".
2. kind="levels" (o protagonista): {"kind":"levels","pair":"...",
   "direction":"LONG"|"SHORT","tag":"...","entry":"zona de entrada",
   "stop":"zona de stop","stop_note":"porque do stop (ate 90 chars)",
   "tps":[{"label":"TP1","value":"...","note":"opcional"}] (ate 4),
   "note":"condicao de confirmacao se existir no resumo (ate 220 chars)"}
3. (opcional) 1-2 kind="content" com contexto adicional.
4. kind="cta" final: title curto tipo "Guarda este **sinal.**", body com
   "→ t.me/AlgoEdge_HQ" numa linha propria + nota de que os niveis sao os
   do sinal original e a gestao de risco e' de quem le.
REGRA DURA ABSOLUTA: em entry/stop/tps/note APENAS niveis que existem
TEXTUALMENTE no resumo. Se um campo nao existir no resumo, omite-o —
NUNCA inventes nem arredondes numeros.
"""

def generate_instagram_post(sonnet_summary: str, model: str = None,
                            timeout_seconds: int = 60,
                            force_post_type: str = None) -> dict:
    """
    Gera um rascunho de post Instagram a partir de um resumo JA PROCESSADO
    pelo Sonnet (nunca a partir da mensagem original do trader).

    force_post_type="signal": posts com origem em sinal accionavel
    (content_hook com signal_class SINAL_COMPLETO/PARCIAL) — estrutura
    hook+levels+cta (template T1), 3-5 slides, so niveis do resumo.

    Devolve um dict com post_type, caption, hashtags, reasoning, warnings
    (termos proibidos detectados no output final, se algum escapar ao
    prompt) e safe_to_review (bool).
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY nao definida no ambiente.")

    # Modelo configuravel por ambiente; o default serve para a generalidade
    # dos casos.
    model = model or os.environ.get("ALGOEDGE_IG_MODEL", "claude-sonnet-4-6")

    system_prompt = SYSTEM_PROMPT
    if force_post_type == "signal":
        system_prompt = SYSTEM_PROMPT + SIGNAL_PROMPT_EXTRA

    client = anthropic.Anthropic(api_key=api_key, timeout=timeout_seconds)

    response = client.messages.create(
        model=model,
        max_tokens=3000,  # caption + 5-7 slides nao cabem em 1000
        system=system_prompt,
        messages=[
            {"role": "user", "content": f"Resumo ja processado pelo Sonnet:\n\n{sonnet_summary}"}
        ],
    )

    raw_text = "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    ).strip()
    raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text.strip())

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        return {"error": "Resposta do modelo nao e JSON valido", "raw_response": raw_text}

    if force_post_type:
        parsed["post_type"] = force_post_type

    full_text = " ".join([
        parsed.get("caption", ""),
        str(parsed.get("caption_tiktok") or ""),
        " ".join(parsed.get("hashtags", [])),
    ])
    found = contains_banned_terms(full_text)
    parsed["warnings"] = found
    parsed["safe_to_review"] = len(found) == 0

    # Legenda TikTok: regista o que o modelo violou (telemetria) e aplica
    # a sanitizacao deterministica — caption_tiktok final passa SEMPRE o
    # scan de termos banidos TikTok + privacidade.
    parsed["tiktok_warnings"] = tiktok_banned_found(str(parsed.get("caption_tiktok") or ""))
    parsed["caption_tiktok"] = _finalize_caption_tiktok(parsed)

    # Slides do carrossel: validacao -> 1 retry com feedback -> autofix
    # deterministico. Desde 2026-07-20 e IMPOSSIVEL este fluxo devolver um
    # post sem "slides" validos (fim do draft_sem_slides).
    post_type = parsed.get("post_type")
    slides = parsed.pop("slides", None)
    slides_problem = _slides_problem(slides, post_type=post_type)

    if slides_problem is not None:
        retry_msg = (
            f"O JSON que devolveste falhou na validacao dos slides: "
            f"{slides_problem}. Corrige APENAS o necessario (encurta os campos "
            f"em excesso) e responde novamente com o JSON COMPLETO, no mesmo "
            f"formato, com todos os campos. Lembra-te dos limites: title com "
            f"no maximo 70 caracteres, body com no maximo 200 caracteres."
        )
        try:
            retry_resp = client.messages.create(
                model=model, max_tokens=3000, system=system_prompt,
                messages=[
                    {"role": "user", "content": f"Resumo ja processado pelo Sonnet:\n\n{sonnet_summary}"},
                    {"role": "assistant", "content": raw_text},
                    {"role": "user", "content": retry_msg},
                ],
            )
            retry_text = "".join(
                b.text for b in retry_resp.content if getattr(b, "type", None) == "text"
            ).strip()
            retry_text = re.sub(r"^```json\s*|\s*```$", "", retry_text.strip())
            retry_slides = json.loads(retry_text).get("slides")
            retry_problem = _slides_problem(retry_slides, post_type=post_type)
            if retry_problem is None:
                slides, slides_problem = retry_slides, None
            elif isinstance(retry_slides, list):
                slides, slides_problem = retry_slides, retry_problem
        except Exception as e:
            print(f"[GENERATE POST] Retry de slides falhou ({type(e).__name__}: {e}) — segue para autofix")

    if slides_problem is not None:
        slides = autofix_slides(slides, parsed.get("caption") or "", post_type=post_type)
        parsed["slides_autofix"] = True
        parsed["slides_error"] = f"autofix aplicado ({slides_problem})"
    parsed["slides"] = slides

    parsed["generated_at"] = datetime.now(timezone.utc).isoformat()

    return parsed


# --- Teste com exemplo simulado (nao e dado real de producao) -----------

EXEMPLO_SIMULADO = """
Tese do trader: identificou um padrao de rompimento de resistencia com
confirmacao de volume num activo de large-cap, com zona de suporte
anterior a servir de novo nivel de acumulacao.
Decisao do Sonnet: concordou com a leitura tecnica, mas assinalou risco
elevado por proximidade a um nivel psicologico redondo.
Resultado real: o trade atingiu o primeiro alvo antes de reverter,
fechado com lucro parcial.
Licao extraida: confirmar rompimentos com fecho de vela, nao so toque
intracandle, reduz falsos positivos perto de niveis redondos.
"""

def _run_test():
    print("=== TESTE COM EXEMPLO SIMULADO (nao e dado real de producao) ===\n")
    try:
        resultado = generate_instagram_post(EXEMPLO_SIMULADO)
    except RuntimeError as e:
        print(f"AVISO: {e}")
        print("Sem ANTHROPIC_API_KEY no ambiente — a mostrar so a validacao")
        print("estrutural do modulo (sem chamada real a API).\n")
        print("Termos proibidos no exemplo de entrada (esperado: nenhum):")
        print(contains_banned_terms(EXEMPLO_SIMULADO) or "nenhum")
        return

    print(json.dumps(resultado, indent=2, ensure_ascii=False))

    if resultado.get("warnings"):
        print("\nATENCAO: termos proibidos detectados no output —")
        print("este rascunho NAO deve ser enviado para revisao como esta.")
    elif "error" in resultado:
        print("\nErro ao gerar/parsear o post.")
    else:
        print("\nRascunho gerado sem termos proibidos detectados.")
        print("(lembrar: isto e so geracao — nunca publica sozinho)")


if __name__ == "__main__":
    _run_test()
