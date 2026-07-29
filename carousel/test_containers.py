#!/usr/bin/env python3
"""
Teste de criacao de CONTAINERS na Instagram Graph API — SEM PUBLICAR.

Cria 6 containers is_carousel_item + 1 container CAROUSEL e imprime os
creation_ids. Containers nao publicados expiram sozinhos ao fim de 24h.

NUNCA chamar /media_publish neste script — a publicacao real e uma decisao
separada e este teste termina, deliberadamente, no container.
"""
import json
import os
import pathlib
import shutil
import sys
import urllib.parse
import urllib.request
import uuid

MODULE_DIR = pathlib.Path(__file__).resolve().parent.parent
CAROUSEL_DIR = MODULE_DIR / "carousel"
PUBLIC_DIR = CAROUSEL_DIR / "public"
SRC_DIR = CAROUSEL_DIR / "test_output2"
BASE_URL = os.environ.get("IG_IMG_BASE_URL", "")  # host publico do imgserver, ex.: http://o-teu-dominio:8787
API = "https://graph.instagram.com/v23.0"


def load_env():
    env = {}
    for line in (MODULE_DIR / ".env").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def post(url, data):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode()), None
    except urllib.error.HTTPError as e:
        try:
            return None, json.loads(e.read().decode())
        except Exception:
            return None, {"error": {"message": f"HTTP {e.code} sem corpo JSON"}}


def main():
    env = load_env()
    token = env.get("INSTAGRAM_ACCESS_TOKEN")
    ig_user = env.get("INSTAGRAM_USER_ID")
    if not token or not ig_user:
        sys.exit("INSTAGRAM_ACCESS_TOKEN/INSTAGRAM_USER_ID em falta no .env")
    base_url = BASE_URL or env.get("IG_IMG_BASE_URL", "")
    if not base_url:
        sys.exit("IG_IMG_BASE_URL em falta (define no ambiente ou no .env)")

    src = sorted(SRC_DIR.glob("slide_*.jpg"))
    if len(src) != 6:
        sys.exit(f"esperava 6 slides em {SRC_DIR}, encontrei {len(src)}")

    copied = []
    try:
        for s in src:
            name = uuid.uuid4().hex + ".jpg"
            shutil.copy(s, PUBLIC_DIR / name)
            copied.append(name)

        children = []
        for i, name in enumerate(copied, 1):
            resp, err = post(f"{API}/{ig_user}/media", {
                "is_carousel_item": "true",
                "image_url": f"{base_url}/{name}",
                "access_token": token,
            })
            if err:
                print(f"ERRO no child {i} ({name}):")
                print(json.dumps(err, indent=2, ensure_ascii=False))
                sys.exit(1)
            cid = resp.get("id")
            children.append(cid)
            print(f"child {i}/6 OK — creation_id={cid}")

        resp, err = post(f"{API}/{ig_user}/media", {
            "media_type": "CAROUSEL",
            "children": ",".join(children),
            "caption": "[TESTE INTERNO - NAO PUBLICAR]",
            "access_token": token,
        })
        if err:
            print("ERRO no container CAROUSEL:")
            print(json.dumps(err, indent=2, ensure_ascii=False))
            sys.exit(1)
        carousel_id = resp.get("id")
        print(f"carousel container OK — creation_id={carousel_id}")

        # NAO chamar /media_publish. Nunca. Este teste termina aqui:
        # o container fica por publicar e expira sozinho em 24h.

        print(f"\nRESUMO: 6 children OK + carousel container OK ({carousel_id})")
    finally:
        for name in copied:
            (PUBLIC_DIR / name).unlink(missing_ok=True)
        print(f"housekeeping: {len(copied)} JPEGs removidos de public/")


if __name__ == "__main__":
    main()
