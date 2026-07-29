"""
Envio de rascunhos para revisao (botoes inline) + poller de callback_query
+ publicacao real no Telegram + publicacao real no Instagram (carrossel
via Graph API — so depois de decisao humana nos botoes).

CREDENCIAIS: vem todas do ambiente/.env (TELEGRAM_BOT_TOKEN e chat_ids do
TEU bot de revisao). NAO leias outros ficheiros de configuracao por
iniciativa propria -- se as variaveis abaixo nao estiverem no ambiente
quando este script correr, PARA e reporta em vez de ires busca-las
sozinho.
"""
import os
import sys
import time
import json
import shutil
import subprocess
import tempfile
import uuid

try:
    import requests
except ImportError:
    print("ERRO: biblioteca 'requests' nao instalada. Corre: pip3 install requests")
    sys.exit(1)

import draft_store as store
from generate_post import template_for_post_type

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
REVIEW_CHAT_ID = os.environ.get("TELEGRAM_REVIEW_CHAT_ID")  # chat com o teu bot de revisao
ALGOEDGE_CHANNEL = os.environ.get("TELEGRAM_ALGOEDGE_CHANNEL", "@AlgoEdge_HQ")

API_BASE = "https://api.telegram.org/bot{token}/{method}"
OFFSET_FILE = os.path.join(os.path.dirname(__file__), ".telegram_update_offset")


def _api(method: str, **params):
    if not BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN nao definido no ambiente.")
    url = API_BASE.format(token=BOT_TOKEN, method=method)
    resp = requests.post(url, json=params, timeout=15)
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API erro em {method}: {data}")
    return data["result"]


def _send_video(chat_id, path: str, caption: str):
    """sendVideo com upload multipart (files=) — o _api() so faz json= e
    nao serve para ficheiros. Caption do Telegram limitada a 1024 chars."""
    if not BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN nao definido no ambiente.")
    url = API_BASE.format(token=BOT_TOKEN, method="sendVideo")
    with open(path, "rb") as f:
        resp = requests.post(
            url,
            data={"chat_id": chat_id, "caption": caption[:1024],
                  "supports_streaming": "true"},
            files={"video": (os.path.basename(path), f, "video/mp4")},
            timeout=120,
        )
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API erro em sendVideo: {data}")
    return data["result"]


def _send_tiktok_package(draft: dict, reel_path: str):
    """Fluxo manual-assistido TikTok (aprovado 2026-07-23): apos publicacao
    IG confirmada, envia ao chat de revisao o MP4 final + legenda TikTok
    para o Mariano publicar na app em ~30s. NUNCA falha a publicacao IG —
    qualquer erro aqui e' engolido e registado. Idempotente via
    tiktok_sent_at (claim-before-send)."""
    try:
        caption_tiktok = (draft.get("caption_tiktok") or "").strip()
        if not caption_tiktok:
            print(f"[TIKTOK] draft #{draft['id']} sem caption_tiktok "
                  f"(anterior a 2026-07-23) — pacote nao enviado")
            return
        if not reel_path or not os.path.exists(reel_path):
            print(f"[TIKTOK] draft #{draft['id']}: MP4 ja nao existe — pacote nao enviado")
            return
        if not store.mark_tiktok_sent(draft["id"]):
            print(f"[TIKTOK] draft #{draft['id']} ja tinha pacote enviado — skip")
            return
        header = "📱 PRONTO PARA TIKTOK — publica em 30s"
        if draft.get("post_type") == "signal":
            header += "\n⚠️ Draft de SINAL — decide caso a caso se vai para o TikTok."
        header += "\n(a legenda segue na mensagem seguinte — copiar e colar ⤵)"
        try:
            _send_video(REVIEW_CHAT_ID, reel_path, header)
            _api("sendMessage", chat_id=REVIEW_CHAT_ID, text=caption_tiktok)
            print(f"[TIKTOK] pacote do draft #{draft['id']} enviado ao chat de revisao")
        except Exception as e:
            store.clear_tiktok_sent(draft["id"])  # liberta p/ reenvio futuro
            raise
    except Exception as e:
        print(f"[TIKTOK] falha no pacote do draft #{draft['id']} (nao bloqueante): {e}")


def assert_no_webhook():
    """Pre-requisito tecnico: getUpdates nao recebe nada (ou entra em
    conflito) se houver um webhook activo. Verifica antes de arrancar."""
    info = _api("getWebhookInfo")
    if info.get("url"):
        raise RuntimeError(
            f"Webhook activo em {info['url']!r} -- getUpdates nao vai "
            "receber nada enquanto isso. Reporta e nao continues sem "
            "decisao explicita sobre o que fazer com o webhook."
        )


def send_draft_for_review(draft_id: int, draft: dict):
    if not REVIEW_CHAT_ID:
        raise RuntimeError("TELEGRAM_REVIEW_CHAT_ID nao definido no ambiente.")

    hashtags = " ".join(json.loads(draft["hashtags"] or "[]"))
    text = (
        f"[IG DRAFT] #{draft_id}\n"
        f"Tipo: {draft['post_type']}\n\n"
        f"{draft['caption']}\n\n"
        f"{hashtags}\n\n"
        f"— {draft['reasoning']}"
    )

    keyboard = {
        "inline_keyboard": [[
            {"text": "📸 Instagram", "callback_data": f"draft:{draft_id}:instagram"},
            {"text": "📢 Telegram", "callback_data": f"draft:{draft_id}:telegram"},
        ], [
            {"text": "🔀 Ambos", "callback_data": f"draft:{draft_id}:ambos"},
            {"text": "🗑 Descartar", "callback_data": f"draft:{draft_id}:descartar"},
        ]]
    }

    result = _api("sendMessage", chat_id=REVIEW_CHAT_ID, text=text, reply_markup=keyboard)
    store.set_telegram_message(draft_id, REVIEW_CHAT_ID, result["message_id"])
    return result["message_id"]


def _edit_final_state(chat_id, message_id, extra_line: str):
    try:
        _api("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
             reply_markup={"inline_keyboard": []})
        _api("sendMessage", chat_id=chat_id, text=extra_line, reply_to_message_id=message_id)
    except RuntimeError as e:
        print(f"AVISO: falha ao actualizar mensagem final: {e}")


def publish_to_telegram(draft: dict) -> tuple:
    """Publica no canal AlgoEdge Trading. Devolve (sucesso, erro_ou_None)."""
    hashtags = " ".join(json.loads(draft["hashtags"] or "[]"))
    text = f"{draft['caption']}\n\n{hashtags}"
    try:
        _api("sendMessage", chat_id=ALGOEDGE_CHANNEL, text=text)
        return True, None
    except RuntimeError as e:
        return False, str(e)


IG_API_BASE = "https://graph.instagram.com/v23.0"
IG_IMG_BASE_URL = os.environ.get("IG_IMG_BASE_URL", "")  # host publico do imgserver, ex.: http://o-teu-dominio:8787
CAROUSEL_DIR = os.path.join(os.path.dirname(__file__), "carousel")
PUBLIC_DIR = os.path.join(CAROUSEL_DIR, "public")
RENDERER = os.path.join(CAROUSEL_DIR, "render_carousel.py")


class _IGApiError(Exception):
    """Erro devolvido pela Graph API da Meta — guarda o JSON completo."""
    def __init__(self, body):
        super().__init__(str(body))
        self.body = body


_IG_RETRY_DELAYS = [10, 30, 60]  # backoff para erros transitorios (B1)
_IG_TRANSIENT_CODES = {1, 2, 4, 17, 32, 613}  # Meta: erro temporario/rate limit


def _ig_is_transient(status_code, body) -> bool:
    if status_code >= 500:
        return True
    if isinstance(body, dict):
        err = body.get("error") or {}
        if err.get("transient"):
            return True
        return err.get("code") in _IG_TRANSIENT_CODES
    return False


def _ig_request(method: str, path: str, token: str, data=None, params=None) -> dict:
    """Chamada a Graph API com ate 3 re-tentativas (10s/30s/60s) em erros
    transitorios (timeout/rede, 5xx, rate limit). Erros permanentes
    (validacao, token, etc.) falham imediatamente."""
    last_err = None
    for delay in [0] + _IG_RETRY_DELAYS:
        if delay:
            print(f"[IG PUBLISH] erro transitorio — nova tentativa em {delay}s")
            time.sleep(delay)
        try:
            if method == "post":
                resp = requests.post(f"{IG_API_BASE}/{path}",
                                     data=dict(data, access_token=token), timeout=30)
            else:
                resp = requests.get(f"{IG_API_BASE}/{path}",
                                    params=dict(params, access_token=token), timeout=30)
        except requests.RequestException as e:
            last_err = _IGApiError({"error": {"message": f"rede: {type(e).__name__}: {e}",
                                              "transient": True}})
            continue
        try:
            body = resp.json()
        except ValueError:
            body = {"error": {"message": f"HTTP {resp.status_code} sem corpo JSON"}}
        if resp.status_code == 200 and "error" not in body:
            return body
        last_err = _IGApiError(body)
        if not _ig_is_transient(resp.status_code, body):
            raise last_err
    raise last_err


def _ig_post(path: str, data: dict, token: str) -> dict:
    return _ig_request("post", path, token, data=data)


def _ig_get(path: str, fields: str, token: str) -> dict:
    return _ig_request("get", path, token, params={"fields": fields})


# Sem link clicavel na bio ate' 10/08 (decisao Mariano 2026-07-22): o CTA
# vai como comentario do proprio @algoedge_hq em cada publicacao.
IG_CTA_COMMENT = "📊 Análises diárias no nosso Telegram → t.me/AlgoEdge_HQ"


def _post_cta_comment(media_id, token):
    """Comenta o proprio post com o link do canal. Falha aqui NUNCA falha a
    publicacao — o post ja' esta' no ar, o comentario e' bonus. Devolve o
    comment_id (ou None) e regista sempre no log."""
    try:
        body = _ig_post(f"{media_id}/comments", {"message": IG_CTA_COMMENT}, token)
        comment_id = body.get("id")
        print(f"[IG CTA] comentario publicado no media {media_id}: comment_id={comment_id}")
        return comment_id
    except Exception as e:
        print(f"[IG CTA] falha ao comentar media {media_id} (nao bloqueante): {e}")
        return None


def publish_to_instagram(draft: dict) -> dict:
    """
    Publicacao REAL no Instagram: render dos slides -> servir em
    carousel/public/ -> containers na Graph API -> /media_publish.

    So e chamada depois de decisao humana nos botoes do Telegram — nada
    neste modulo publica automaticamente. Nunca deixa excepcao rebentar o
    poller: devolve sempre {"ok": bool, ...}.
    """
    token = os.environ.get("INSTAGRAM_ACCESS_TOKEN")
    ig_user = os.environ.get("INSTAGRAM_USER_ID")
    if not token or not ig_user:
        return {"ok": False,
                "error": "INSTAGRAM_ACCESS_TOKEN/INSTAGRAM_USER_ID nao definidos no ambiente"}

    if not draft.get("slides_json"):
        # drafts antigos, pre-carrossel: nao ha slides para renderizar
        return {"ok": False, "error": "draft_sem_slides"}

    tmpdir = None
    public_names = []
    try:
        slides = json.loads(draft["slides_json"])

        # 1. render dos slides para um tmpdir
        tmpdir = tempfile.mkdtemp(prefix="ig_carousel_")
        input_path = os.path.join(tmpdir, "slides.json")
        outdir = os.path.join(tmpdir, "out")
        with open(input_path, "w", encoding="utf-8") as f:
            json.dump({"slides": slides}, f, ensure_ascii=False)
        subprocess.run(
            [sys.executable, RENDERER, input_path, outdir],
            check=True, capture_output=True, text=True, timeout=300,
            cwd=CAROUSEL_DIR,
        )

        # 2. copiar para a pasta publica com nomes aleatorios
        for jpg in sorted(os.listdir(outdir)):
            name = uuid.uuid4().hex + ".jpg"
            shutil.copy(os.path.join(outdir, jpg), os.path.join(PUBLIC_DIR, name))
            public_names.append(name)

        # 3. um container por imagem
        children = []
        for name in public_names:
            body = _ig_post(f"{ig_user}/media", {
                "is_carousel_item": "true",
                "image_url": f"{IG_IMG_BASE_URL}/{name}",
            }, token)
            children.append(body["id"])

        # 4. container do carrossel com caption + hashtags do draft
        hashtags = " ".join(json.loads(draft["hashtags"] or "[]"))
        caption = f"{draft['caption']}\n\n{hashtags}".strip()
        creation_id = _ig_post(f"{ig_user}/media", {
            "media_type": "CAROUSEL",
            "children": ",".join(children),
            "caption": caption,
        }, token)["id"]

        # 5. esperar que a Meta processe o container (poll 2s, max 60s)
        deadline = time.time() + 60
        status = None
        while time.time() < deadline:
            status = _ig_get(creation_id, "status_code", token).get("status_code")
            if status == "FINISHED":
                break
            if status == "ERROR":
                return {"ok": False,
                        "error": f"container {creation_id} devolveu status ERROR"}
            time.sleep(2)
        if status != "FINISHED":
            return {"ok": False,
                    "error": f"container {creation_id} nao ficou FINISHED em 60s "
                             f"(ultimo status: {status})"}

        # 6. PUBLICACAO REAL — unico ponto do modulo que chama /media_publish,
        #    e so se executa na sequencia de um toque humano nos botoes
        media_id = _ig_post(f"{ig_user}/media_publish",
                            {"creation_id": creation_id}, token)["id"]

        _post_cta_comment(media_id, token)

        permalink = None
        try:
            permalink = _ig_get(media_id, "permalink", token).get("permalink")
        except Exception:
            pass  # ja esta publicado; o permalink e so cosmetico

        return {"ok": True, "media_id": media_id, "permalink": permalink}

    except _IGApiError as e:
        return {"ok": False, "error": e.body}
    except subprocess.CalledProcessError as e:
        return {"ok": False, "error": f"render falhou: {(e.stderr or '')[-400:]}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        # housekeeping SEMPRE (sucesso ou erro): nada fica em public/ nem no tmpdir
        for name in public_names:
            try:
                os.remove(os.path.join(PUBLIC_DIR, name))
            except OSError:
                pass
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


def send_ig_retry_offer(draft_id: int, err_str: str):
    """B2: mensagem de erro com botao inline para re-tentar a publicacao
    Instagram a partir do telemovel — sem limite de tentativas manuais."""
    keyboard = {"inline_keyboard": [[
        {"text": "🔁 Tentar Instagram novamente", "callback_data": f"retry_ig_{draft_id}"},
    ]]}
    try:
        _api("sendMessage", chat_id=REVIEW_CHAT_ID,
             text=f"❌ Instagram falhou no draft #{draft_id}: {err_str[:300]}",
             reply_markup=keyboard)
    except RuntimeError as e:
        print(f"AVISO: falha ao enviar oferta de retry: {e}")


def _handle_ig_retry(callback_query: dict, draft_id: int):
    try:
        _api("answerCallbackQuery", callback_query_id=callback_query["id"])
    except RuntimeError:
        pass

    chat_id = callback_query["message"]["chat"]["id"]
    message_id = callback_query["message"]["message_id"]

    draft = store.get_draft(draft_id)
    if not draft:
        return
    if draft.get("published_instagram_at"):
        # ja publicado entretanto (toque duplicado) — nao duplicar o post
        try:
            _api("editMessageText", chat_id=chat_id, message_id=message_id,
                 text=f"✅ Draft #{draft_id} já estava publicado no Instagram.")
        except RuntimeError:
            pass
        return

    res = _publish_fn_for(draft)(draft)
    if res.get("ok"):
        store.mark_published_instagram(draft_id, True)
        try:
            _api("editMessageText", chat_id=chat_id, message_id=message_id,
                 text=f"✅ Publicado no Instagram (retry): "
                      f"{res.get('permalink') or res.get('media_id')}")
        except RuntimeError as e:
            print(f"AVISO: falha ao editar mensagem de retry: {e}")
    else:
        err = res.get("error")
        err_str = err if isinstance(err, str) else json.dumps(err, ensure_ascii=False)
        store.mark_published_instagram(draft_id, False, err_str)
        try:
            _api("editMessageText", chat_id=chat_id, message_id=message_id,
                 text=f"❌ Retry do draft #{draft_id} falhou novamente.")
        except RuntimeError:
            pass
        send_ig_retry_offer(draft_id, err_str)  # cada falha re-envia o botao


REEL_SCRIPT = os.path.join(CAROUSEL_DIR, "reel_from_slides.py")
REEL_MOOD = "analysis"  # mood por omissao dos Reels educativos/analiticos

_REEL_PERMANENT_ERROR_MARKERS = (
    "aspect ratio", "duration", "codec", "resolution", "format",
    "unsupported", "too long", "too short", "too large", "invalid",
)


def _reel_error_is_permanent(detail) -> bool:
    """Sub-erro (campo 'status' do container) que nenhuma re-tentativa
    resolve — specs do video invalidas. Tudo o resto e' tratado como
    transitorio e o poll continua ate ao deadline."""
    d = str(detail or "").lower()
    return any(m in d for m in _REEL_PERMANENT_ERROR_MARKERS)


def publish_reel_to_instagram(draft: dict) -> dict:
    """
    Publicacao REAL de um Reel: gera o MP4 (reel_from_slides.py, faixa
    real do mood) -> serve em carousel/public/ -> container REELS na
    Graph API -> /media_publish.

    So e chamada depois de decisao humana nos botoes do Telegram. Nunca
    publica com o audio placeholder sintetico: sem faixas reais no mood,
    devolve erro (e o botao de retry resolve depois de as adicionar).
    Nunca deixa excepcao rebentar o poller: devolve sempre {"ok": bool, ...}.
    """
    token = os.environ.get("INSTAGRAM_ACCESS_TOKEN")
    ig_user = os.environ.get("INSTAGRAM_USER_ID")
    if not token or not ig_user:
        return {"ok": False,
                "error": "INSTAGRAM_ACCESS_TOKEN/INSTAGRAM_USER_ID nao definidos no ambiente"}

    tmpdir = None
    public_name = None
    published = False
    preview_path = draft.get("preview_video_path")
    use_preview = bool(preview_path) and os.path.exists(preview_path)
    try:
        if use_preview:
            # garantia preview==publicado: o MP4 aprovado nos botoes e
            # EXACTAMENTE o publicado — sem regenerar, sem re-sortear faixa
            reel_path = preview_path
        else:
            if not draft.get("slides_json"):
                return {"ok": False, "error": "draft_sem_slides"}
            mood_dir = os.path.join(CAROUSEL_DIR, "audio", REEL_MOOD)
            if not os.path.isdir(mood_dir) or not any(f.endswith(".mp3") for f in os.listdir(mood_dir)):
                return {"ok": False,
                        "error": f"sem_faixas_em_audio/{REEL_MOOD} — adiciona MP3s royalty-free "
                                 f"e toca no botao de retry"}

            # 1. gerar o reel (render + slideshow + faixa do mood) num tmpdir
            #    o template v2 (signal/analysis/edu) deriva do post_type do
            #    draft — render 1080x1920 nativo (sem pad no ffmpeg)
            slides = json.loads(draft["slides_json"])
            tmpdir = tempfile.mkdtemp(prefix="ig_reel_")
            input_path = os.path.join(tmpdir, "slides.json")
            reel_path = os.path.join(tmpdir, "reel.mp4")
            with open(input_path, "w", encoding="utf-8") as f:
                json.dump({"slides": slides,
                           "template": template_for_post_type(draft.get("post_type"))},
                          f, ensure_ascii=False)
            subprocess.run(
                [sys.executable, REEL_SCRIPT, input_path, reel_path, REEL_MOOD],
                check=True, capture_output=True, text=True, timeout=600,
                cwd=CAROUSEL_DIR,
            )

        # 2. servir o MP4 com nome aleatorio
        public_name = uuid.uuid4().hex + ".mp4"
        shutil.copy(reel_path, os.path.join(PUBLIC_DIR, public_name))

        # 3. container REELS
        hashtags = " ".join(json.loads(draft["hashtags"] or "[]"))
        caption = f"{draft['caption']}\n\n{hashtags}".strip()
        creation_id = _ig_post(f"{ig_user}/media", {
            "media_type": "REELS",
            "video_url": f"{IG_IMG_BASE_URL}/{public_name}",
            "caption": caption,
        }, token)["id"]

        # 4. video demora mais que imagem: poll 10s, maximo 5 minutos.
        #    ERROR em containers REELS e' muitas vezes transitorio (no draft
        #    #55 ambos os containers "ERROR" acabaram FINISHED sozinhos), por
        #    isso so' e' terminal apos 3 leituras ERROR consecutivas ou
        #    sub-erro permanente (specs do video invalidas).
        public_url = f"{IG_IMG_BASE_URL}/{public_name}"
        deadline = time.time() + 300
        status = None
        detail = None
        consecutive_errors = 0
        while time.time() < deadline:
            info = _ig_get(creation_id, "status_code,status", token)
            status = info.get("status_code")
            detail = info.get("status")
            print(f"[IG REEL] draft #{draft['id']} container {creation_id} "
                  f"video {public_url}: status_code={status} status={detail!r}")
            if status == "FINISHED":
                break
            if status == "ERROR":
                consecutive_errors += 1
                if _reel_error_is_permanent(detail):
                    return {"ok": False,
                            "error": f"container REELS {creation_id} devolveu ERROR "
                                     f"permanente (sub-erro: {detail}; video: {public_url})"}
                if consecutive_errors >= 3:
                    return {"ok": False,
                            "error": f"container REELS {creation_id} devolveu ERROR em "
                                     f"3 leituras consecutivas (sub-erro: {detail}; "
                                     f"video: {public_url})"}
            else:
                consecutive_errors = 0
            time.sleep(10)
        if status != "FINISHED":
            return {"ok": False,
                    "error": f"container REELS {creation_id} nao ficou FINISHED em 5min "
                             f"(ultimo status: {status}; sub-erro: {detail}; "
                             f"video: {public_url})"}

        # 5. PUBLICACAO REAL — so na sequencia de um toque humano nos botoes
        media_id = _ig_post(f"{ig_user}/media_publish",
                            {"creation_id": creation_id}, token)["id"]
        published = True

        _post_cta_comment(media_id, token)

        # pacote TikTok manual-assistido: ANTES do housekeeping, enquanto o
        # MP4 (reel_path) ainda existe; nunca falha a publicacao IG
        _send_tiktok_package(draft, reel_path)

        # housekeeping do preview: so' depois de publicacao confirmada
        if use_preview:
            try:
                os.remove(preview_path)
            except OSError:
                pass
            store.set_preview_video(draft["id"], None)

        permalink = None
        try:
            permalink = _ig_get(media_id, "permalink", token).get("permalink")
        except Exception:
            pass

        return {"ok": True, "media_id": media_id, "permalink": permalink}

    except _IGApiError as e:
        return {"ok": False, "error": e.body}
    except subprocess.CalledProcessError as e:
        return {"ok": False, "error": f"geracao do reel falhou: {(e.stderr or '')[-400:]}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        # NOTA: o preview NUNCA e' apagado aqui — em falha fica para o retry
        if public_name:
            if published:
                try:
                    os.remove(os.path.join(PUBLIC_DIR, public_name))
                except OSError:
                    pass
            else:
                # em FALHA o MP4 fica servido: containers em ERROR transitorio
                # recuperam e a Meta re-descarrega (no draft #55 apagar aqui
                # causou 404 num re-download). Limpeza diferida: poll_once
                # remove ficheiros de public/ com mais de 60 min.
                print(f"[IG REEL] falha — MP4 mantido para re-download da Meta: "
                      f"{os.path.join(PUBLIC_DIR, public_name)}")
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


def _publish_fn_for(draft: dict):
    """Selector: drafts post_format='reel' publicam via Reel, o resto carrossel."""
    return publish_reel_to_instagram if draft.get("post_format") == "reel" else publish_to_instagram


def handle_callback(callback_query: dict):
    data = callback_query.get("data", "")

    if data.startswith("retry_ig_"):
        try:
            retry_draft_id = int(data.rsplit("_", 1)[1])
        except ValueError:
            return
        _handle_ig_retry(callback_query, retry_draft_id)
        return

    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "draft":
        return
    _, draft_id_str, choice = parts
    draft_id = int(draft_id_str)

    try:
        _api("answerCallbackQuery", callback_query_id=callback_query["id"])
    except RuntimeError:
        pass

    draft = store.get_draft(draft_id)
    if not draft or draft["status"] in ("decidido", "descartado"):
        return  # ja decidido antes -- ignora toques duplicados

    chat_id = callback_query["message"]["chat"]["id"]
    message_id = callback_query["message"]["message_id"]

    if choice == "descartar":
        store.mark_discarded(draft_id)
        _edit_final_state(chat_id, message_id, "🗑 Descartado.")
        return

    store.record_decision(draft_id, choice)
    status_lines = []

    if choice in ("telegram", "ambos"):
        ok, err = publish_to_telegram(draft)
        store.mark_published_telegram(draft_id, ok, err)
        status_lines.append("✅ Publicado no Telegram (AlgoEdge Trading)" if ok
                             else f"❌ Falha ao publicar no Telegram: {err}")

    if choice in ("instagram", "ambos"):
        res = _publish_fn_for(draft)(draft)
        if res.get("ok"):
            store.mark_published_instagram(draft_id, True)
            status_lines.append(
                f"✅ Publicado no Instagram: {res.get('permalink') or res.get('media_id')}")
        else:
            err = res.get("error")
            err_str = err if isinstance(err, str) else json.dumps(err, ensure_ascii=False)
            store.mark_published_instagram(draft_id, False, err_str)
            status_lines.append(f"❌ Falha ao publicar no Instagram: {err_str[:300]}")
            send_ig_retry_offer(draft_id, err_str)

    _edit_final_state(chat_id, message_id, "\n".join(status_lines))


def _load_offset() -> int:
    if os.path.exists(OFFSET_FILE):
        with open(OFFSET_FILE) as f:
            return int(f.read().strip() or 0)
    return 0


def _save_offset(offset: int):
    with open(OFFSET_FILE, "w") as f:
        f.write(str(offset))


PUBLIC_MAX_AGE_SECONDS = 3600  # MP4s de falhas ficam 60min para re-downloads da Meta


def _cleanup_stale_public():
    """Limpeza diferida de carousel/public/: remove ficheiros com mais de
    60 min (MP4s mantidos apos falha + orfaos de crashes). Nunca toca numa
    tentativa em curso — essas nunca passam dos 5 min de deadline."""
    try:
        names = os.listdir(PUBLIC_DIR)
    except OSError:
        return
    cutoff = time.time() - PUBLIC_MAX_AGE_SECONDS
    for name in names:
        path = os.path.join(PUBLIC_DIR, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                os.remove(path)
                print(f"[IG PUBLIC] limpeza diferida: removido {name}")
        except OSError:
            pass


def poll_once():
    _cleanup_stale_public()
    offset = _load_offset()
    updates = _api("getUpdates", offset=offset, timeout=0, allowed_updates=["callback_query"])
    max_id = offset - 1
    for update in updates:
        max_id = max(max_id, update["update_id"])
        if "callback_query" in update:
            handle_callback(update["callback_query"])
    if updates:
        _save_offset(max_id + 1)
    return len(updates)


def run_poll_loop(interval_seconds=120, max_iterations=5):
    """Staging: corre em primeiro plano, no maximo max_iterations vezes
    (~10min a 2min/iteracao) e para sozinho. Em producao isto vira
    systemd timer -- passo separado, so depois de validado aqui."""
    assert_no_webhook()
    print(f"A fazer polling a cada {interval_seconds}s, max {max_iterations} iteracoes.")
    for i in range(max_iterations):
        n = poll_once()
        if n:
            print(f"[{i}] {n} update(s) processado(s)")
        time.sleep(interval_seconds)
    print("Fim do teste de polling (limite de iteracoes atingido).")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "poll":
        run_poll_loop()
    elif len(sys.argv) > 1 and sys.argv[1] == "poll-once":
        assert_no_webhook()
        n = poll_once()
        print(f"poll-once: {n} update(s) processado(s)")
    else:
        print("Uso: python3 telegram_review.py [poll|poll-once]")
