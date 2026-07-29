"""
Ponto de entrada generico do motor de conteudo: recebe um resumo de
analise (texto), gera um rascunho de post e envia-o para revisao no bot
Telegram configurado.

Pode ser chamado de duas formas:
1. Como biblioteca, por qualquer sistema externo:
       from content_hook import generate_draft_from_analysis
       generate_draft_from_analysis(trader_thesis="...", sonnet_thesis="...")
2. Como CLI:
       python content_hook.py --type educational --summary "texto da analise"
       python content_hook.py --type signal --summary-file analise.txt
       python content_hook.py --demo

Desenhado para NUNCA afectar o sistema chamador:
- try/except total aqui dentro (nunca lanca excepcao para o chamador)
- timeout curto na chamada ao modelo
- consome APENAS texto ja resumido/anonimizado pelo chamador
- carrega o proprio .env (o processo chamador nao precisa destas variaveis)
"""
import os
import sys

_MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
if _MODULE_DIR not in sys.path:
    sys.path.insert(0, _MODULE_DIR)

_ENV_PATH = os.path.join(_MODULE_DIR, ".env")


def _load_env():
    """Carrega o .env do modulo para os.environ (sem sobrepor o que ja existe)."""
    if not os.path.exists(_ENV_PATH):
        return
    with open(_ENV_PATH) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


# Classes de sinal que forcam post_type='signal' (template T1, painel de
# niveis). Opcional — um chamador generico pode ignorar signal_class e
# passar post_type directamente.
SIGNAL_CLASSES = ("SINAL_COMPLETO", "SINAL_PARCIAL")

# Tipos aceites pelo CLI (--type); correspondem aos post_type do gerador.
POST_TYPES = ("signal", "market_insight", "case_study", "announcement",
              "educational")


def generate_draft_from_analysis(trader_thesis: str = None,
                                 sonnet_thesis: str = None,
                                 action: str = None, status: str = None,
                                 symbol: str = None,
                                 signal_class: str = None,
                                 post_type: str = None) -> bool:
    """
    Ponto de entrada do hook. Devolve True se um rascunho foi gerado e
    enviado para revisao; False em qualquer outro caso (incluindo falhas
    — nunca lanca excepcao para o chamador).

    post_type (opcional): forca directamente o tipo de post
    ('signal', 'market_insight', 'case_study', 'announcement',
    'educational'). E' a forma generica de controlar o template.

    signal_class (opcional, legado): se for SINAL_COMPLETO/SINAL_PARCIAL
    equivale a post_type='signal'. Default None = nenhum tipo forcado,
    o gerador escolhe sozinho.
    """
    try:
        _load_env()

        if not trader_thesis and not sonnet_thesis:
            return False  # sem material, sem post

        import draft_store as store
        import telegram_review as review
        from generate_post import generate_instagram_post

        partes = []
        if symbol:
            partes.append(f"Activo analisado: {symbol}")
        if trader_thesis:
            partes.append(f"Tese identificada pela analise: {trader_thesis}")
        if sonnet_thesis:
            partes.append(f"Leitura do nosso sistema: {sonnet_thesis}")
        if action:
            partes.append(f"Decisao tomada: {action}")
        if status:
            partes.append(f"Estado temporal do setup: {status}")
        summary_text = "\n".join(partes)

        force = post_type
        if not force and (signal_class or "").upper() in SIGNAL_CLASSES:
            force = "signal"
        generated = generate_instagram_post(summary_text, timeout_seconds=30,
                                            force_post_type=force)
        if "error" in generated:
            print(f"[CONTENT HOOK] Geracao falhou (nao bloqueante): {generated.get('error')}")
            return False
        if generated.get("warnings"):
            print(f"[CONTENT HOOK] Termos proibidos no output, rascunho descartado: {generated['warnings']}")
            return False
        if "slides" not in generated:
            # a chave "slides" (quando valida) segue dentro de `generated`
            # para o draft_store; sem ela o draft fica sem carrossel
            print(f"[CONTENT HOOK] Draft sem carrossel valido: {generated.get('slides_error')}")

        # Todos os posts levam musica -> Reel SEMPRE (a Graph API nao
        # suporta audio em carrosseis; carrossel fica como opcao manual,
        # fora deste fluxo automatico)
        generated["post_format"] = "reel"

        store.init_db()
        draft_id = store.create_draft(summary_text, generated)
        review.send_draft_for_review(draft_id, store.get_draft(draft_id))
        print(f"[CONTENT HOOK] Rascunho #{draft_id} enviado para revisao.")
        return True

    except Exception as e:
        print(f"[CONTENT HOOK] Falha total do hook (nao bloqueante): {e}")
        return False


def _main():
    import argparse
    parser = argparse.ArgumentParser(
        description="Gera um rascunho de post a partir de um resumo de analise "
                    "e envia-o para revisao no Telegram.")
    parser.add_argument("--type", choices=POST_TYPES, default=None,
                        help="forca o tipo de post (default: o gerador escolhe)")
    parser.add_argument("--summary", default=None,
                        help="texto do resumo de analise")
    parser.add_argument("--summary-file", default=None,
                        help="ficheiro com o resumo de analise")
    parser.add_argument("--symbol", default=None,
                        help="activo analisado (ex.: BTCUSDT)")
    parser.add_argument("--demo", action="store_true",
                        help="corre com dados simulados (teste ponta-a-ponta)")
    args = parser.parse_args()

    if args.demo:
        print("=== TESTE STANDALONE do content_hook (dados simulados) ===")
        ok = generate_draft_from_analysis(
            trader_thesis="Rompimento de resistencia com volume crescente num activo large-cap, alvo no proximo nivel psicologico.",
            sonnet_thesis="Leitura tecnica valida, mas RSI sobrecomprado no 1h e contexto macro adverso pedem cautela na entrada.",
            action="OBSERVAR",
            status="AINDA_VALIDO",
            symbol="TESTUSDT",
            post_type=args.type,
        )
    else:
        summary = args.summary
        if args.summary_file:
            with open(args.summary_file) as f:
                summary = f.read().strip()
        if not summary:
            parser.error("indica --summary, --summary-file ou --demo")
        ok = generate_draft_from_analysis(
            trader_thesis=summary,
            symbol=args.symbol,
            post_type=args.type,
        )
    print(f"Resultado: {'rascunho enviado para revisao' if ok else 'nenhum rascunho gerado (ver logs acima)'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    _main()
