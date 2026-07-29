"""
Orquestrador: gera o post + grava na base + envia para revisao no Telegram.
Ponto de entrada para o teste manual desta fase.
"""
import draft_store as store
import telegram_review as review
from generate_post import generate_instagram_post, EXEMPLO_SIMULADO


def generate_and_send_for_review(summary_text: str) -> int:
    store.init_db()
    generated = generate_instagram_post(summary_text)
    if "error" in generated:
        raise RuntimeError(f"Falha na geracao: {generated}")
    if generated.get("warnings"):
        raise RuntimeError(f"Termos proibidos detectados, nao envia para revisao: {generated['warnings']}")

    # Desde 2026-07-20 todos os posts levam musica -> Reel SEMPRE
    generated["post_format"] = "reel"

    draft_id = store.create_draft(summary_text, generated)
    review.send_draft_for_review(draft_id, store.get_draft(draft_id))
    return draft_id


if __name__ == "__main__":
    print("=== TESTE: gera rascunho + envia para o bot de revisao Telegram ===")
    draft_id = generate_and_send_for_review(EXEMPLO_SIMULADO)
    print(f"Rascunho #{draft_id} enviado para revisao.")
    print("Agora corre: python3 telegram_review.py poll")
    print("e toca num dos botoes no Telegram para testar o fluxo completo.")
