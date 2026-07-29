# AlgoEdge Reels Engine

Motor de conteúdo para Instagram/TikTok: gera posts com a API Anthropic
(Claude), renderiza slides 1080×1920 e Reels MP4 com música, envia
rascunhos para revisão num bot Telegram (com botões aprovar/descartar),
publica no Instagram via Graph API e prepara o pacote manual-assistido
para TikTok (MP4 + legenda própria).

## Fluxo

```
resumo de análise (texto)
        │  content_hook.py  (CLI ou chamada de função)
        ▼
generate_post.py ──► Claude gera slides JSON ──► draft_store.py (SQLite)
        │
        ▼
telegram_review.py ──► rascunho + Reel de pré-visualização no teu Telegram
        │  (botões: aprovar / editar / descartar)
        ▼
   publicação IG (Graph API)  +  pacote TikTok (MP4 + caption) no chat
```

- `carousel/render_carousel.py` — HTML/CSS → JPG 1080×1920 (Playwright/Chromium)
- `carousel/reel_from_slides.py` — JPGs + MP3 → Reel MP4 (ffmpeg)
- `carousel/templates/` — templates de slide (signal / analysis / edu)

## Pré-requisitos

1. **Python 3.11+** — <https://python.org> (no Windows, marca "Add to PATH")
2. **ffmpeg** — <https://ffmpeg.org/download.html> (no Windows: descarrega,
   extrai e adiciona a pasta `bin` ao PATH; confirma com `ffmpeg -version`)
3. Dependências Python:
   ```
   pip install -r requirements.txt
   playwright install chromium
   ```

> **Dica:** se usares o [Claude Code](https://claude.com/claude-code), abre
> esta pasta e pede-lhe para te guiar na instalação e configuração — ele
> consegue correr e depurar cada passo contigo.

## Configuração (contas TUAS)

Copia `.env.example` para `.env` e preenche **com as tuas próprias contas**
— nenhuma credencial é fornecida com este repositório:

| Variável | Onde obter |
|---|---|
| `TELEGRAM_BOT_TOKEN` | cria um bot com o [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_REVIEW_CHAT_ID` | o chat_id onde queres receber os rascunhos (fala com o teu bot e vê o id em `getUpdates`) |
| `TELEGRAM_ALGOEDGE_CHANNEL` | canal onde anunciar publicações (opcional) |
| `ANTHROPIC_API_KEY` | <https://console.anthropic.com> |
| `INSTAGRAM_USER_ID`, `INSTAGRAM_APP_ID`, `INSTAGRAM_ACCESS_TOKEN` | cria uma app Meta em <https://developers.facebook.com> ligada à tua conta Instagram profissional |
| `IG_IMG_BASE_URL` | ver aviso abaixo |

### ⚠️ AVISO: a publicação no Instagram exige um host PÚBLICO

A Graph API da Meta **vai buscar as imagens por URL** — não aceita upload
directo. Precisas de um servidor com IP/domínio público onde o `imgserver`
(um simples `python -m http.server` sobre `carousel/public/`) fique
acessível da internet. Num PC doméstico atrás de NAT isto NÃO funciona sem
um túnel (ex.: Cloudflare Tunnel, ngrok) ou um VPS. Define esse endereço em
`IG_IMG_BASE_URL`. Ver exemplos de serviço em `systemd_examples/`.

## Música (audio/)

As pastas `carousel/audio/analysis/` e `carousel/audio/results/` vêm
**vazias**: coloca lá os TEUS ficheiros `.mp3` (com licença que te permita
usá-los em redes sociais). O motor escolhe uma faixa por post — `analysis/`
para posts de análise/educação, `results/` para posts de sinal/resultados.

## Uso

```bash
# teste ponta-a-ponta com dados simulados (gera rascunho e envia ao Telegram)
python content_hook.py --demo

# gerar um post a partir de um resumo teu
python content_hook.py --type educational --summary "texto do resumo de análise"
python content_hook.py --type signal --summary-file analise.txt --symbol BTCUSDT
```

A revisão acontece no Telegram: o bot envia o rascunho com o Reel e botões.
O poller (`python telegram_review.py poll-once`, ou o timer de
`systemd_examples/`) processa as tuas decisões. Ao aprovar, o post é
publicado no Instagram e o pacote TikTok (MP4 + legenda) é enviado para o
teu chat para publicares manualmente na app.

### Nota sobre a legenda TikTok

A `caption_tiktok` gerada tem regras de moderação e hashtags **pensadas
para o nicho cripto** (evita termos que a moderação do TikTok associa a
scam financeiro, hashtags de análise técnica, etc.). Se o teu nicho for
outro, ajusta `TIKTOK_BASE_HASHTAGS`, `TIKTOK_ROTATING_HASHTAGS` e
`TIKTOK_BANNED_SUBSTRINGS` em `generate_post.py`, e revê o texto do prompt.

Ajusta também `BANNED_TERMS` em `generate_post.py` — é uma blacklist de
privacidade (nomes/fontes privadas que nunca podem aparecer no conteúdo);
vem com placeholders para preencheres com o teu contexto.

## Notas para quem adapta este motor

- Este código é uma versão genérica de um motor interno maior. Alguns nomes
  de variáveis e comentários foram neutralizados para publicação.
- **IMPORTANTE (variável de ambiente):** o modelo de geração é lido da
  variável `ALGOEDGE_IG_MODEL` (definida no teu `.env`). Se vieres de uma
  versão antiga que usava outro nome, actualiza para `ALGOEDGE_IG_MODEL`.
- A blacklist de conteúdo em `generate_post.py` usa placeholders
  (`example_name_1` … `example_name_8`). Preenche-os com termos/nomes do teu
  próprio contexto, ou deixa-os como estão se não precisares.
- A `caption_tiktok` tem moderação e hashtags pensadas para o nicho de
  cripto. Ajusta ao teu nicho antes de usar.
- A publicação no Instagram exige um host público (IP/domínio) para o
  imgserver expor as imagens à Graph API do Meta. Configura
  `IG_IMG_BASE_URL` no teu `.env` para apontar ao teu host.

## systemd (opcional, Linux)

`systemd_examples/` traz exemplos de unidades para correr o imgserver e o
poller de revisão como serviços. **São exemplos, não instaláveis tal como
estão** — substitui `<CAMINHO_DO_TEU_PROJETO>` e `<O_TEU_HOST>` antes de
usar. No Windows podes simplesmente correr os dois processos à mão ou com
o Task Scheduler.
