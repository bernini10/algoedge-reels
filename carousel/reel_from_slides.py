#!/usr/bin/env python3
"""Gera um Reel 1080x1920 (slideshow com áudio) a partir dos MESMOS slides
do carrossel.

Uso: python3 reel_from_slides.py input.json output.mp4 [audio.mp3 | analysis | results]

- Renderiza os slides via render_carousel.py (reutilizado, sem duplicar)
- Templates v2 ("template" no JSON): slides ja saem 1080x1920 nativos (sem pad)
- Legado 4:5 (1080x1350): centrados sobre fundo #0A0E17 em 1080x1920
- Duracao POR SLIDE proporcional ao texto (tempo de leitura):
  clamp(3.5, 1.8 + len(kicker+title+body)/28, 8.0) segundos
- Crossfade de 0.3s entre slides (ffmpeg xfade)
- 3o argumento: caminho de um MP3, OU um mood ("analysis"/"results") —
  nesse caso escolhe aleatoriamente uma faixa da pasta audio/<mood>/,
  excluindo as usadas nos ultimos 3 Reels (estado em audio/.last_used.json)
- Áudio: cortado à duração do vídeo com fade-out de 1s; sem áudio
  disponível, gera uma faixa placeholder sintética (sine/bass, volume
  baixo) SÓ para validar o pipeline — as faixas reais royalty-free vão
  para audio/analysis/ (atmosférico/lo-fi) e audio/results/ (phonk/energia)
- Output: H.264 + AAC. NUNCA publica nada — só escreve o .mp4.
"""
import array
import json
import math
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile

FADE_SECS = 0.3
MIN_SLIDE_SECS = 3.5
MAX_SLIDE_SECS = 8.0
BASE_SLIDE_SECS = 1.8
CHARS_PER_SEC = 28


STRUCT_ROW_CHARS = 15  # peso extra por linha estruturada (leitura de numeros)


def slide_readable_chars(slide: dict) -> int:
    """Texto legivel do slide, incluindo os campos estruturados dos kinds
    novos (levels/bignum, templates v2) — nao so kicker/title/body."""
    parts = [slide.get("kicker"), slide.get("title"), slide.get("body")]
    kind = slide.get("kind")
    if kind == "levels":
        parts += [slide.get("pair"), slide.get("direction"), slide.get("tag"),
                  slide.get("entry"), slide.get("stop"), slide.get("stop_note"),
                  slide.get("note")]
        rows = 2 + len(slide.get("tps") or [])
        parts += [tp.get("label") for tp in slide.get("tps") or []]
        parts += [tp.get("value") for tp in slide.get("tps") or []]
        parts += [tp.get("note") for tp in slide.get("tps") or []]
        return sum(len(p) for p in parts if p) + rows * STRUCT_ROW_CHARS
    if kind == "bignum":
        parts += [slide.get("label"), slide.get("value"), slide.get("sub")]
        stats = slide.get("stats") or []
        parts += [st.get("value") for st in stats] + [st.get("label") for st in stats]
        return sum(len(p) for p in parts if p) + len(stats) * STRUCT_ROW_CHARS
    parts += [slide.get("lead"), slide.get("badge"), slide.get("tag"), slide.get("hint")]
    return sum(len(p) for p in parts if p)


def slide_duration(slide: dict) -> float:
    """Duracao de leitura do slide: base + texto/ritmo, com limites duros.
    Conta tambem os campos estruturados (levels/bignum) — ver
    slide_readable_chars()."""
    chars = slide_readable_chars(slide)
    return max(MIN_SLIDE_SECS, min(BASE_SLIDE_SECS + chars / CHARS_PER_SEC, MAX_SLIDE_SECS))
BG_COLOR = "#0A0E17"
CAROUSEL_DIR = pathlib.Path(__file__).resolve().parent
RENDERER = CAROUSEL_DIR / "render_carousel.py"
AUDIO_DIR = CAROUSEL_DIR / "audio"
MOODS = ("analysis", "results")
LAST_USED_PATH = AUDIO_DIR / ".last_used.json"


def pick_track(mood: str) -> pathlib.Path:
    """Escolhe aleatoriamente uma faixa de audio/<mood>/, excluindo as
    usadas nos ultimos 3 Reels (rotacao). Devolve None se a pasta estiver
    vazia. Actualiza audio/.last_used.json."""
    tracks = sorted(p for p in (AUDIO_DIR / mood).glob("*.mp3"))
    if not tracks:
        return None
    state = {}
    if LAST_USED_PATH.exists():
        try:
            state = json.loads(LAST_USED_PATH.read_text())
        except Exception:
            state = {}
    recent = state.get(mood, [])[-3:]
    candidates = [t for t in tracks if t.name not in recent] or tracks
    choice = random.choice(candidates)
    state[mood] = (recent + [choice.name])[-3:]
    LAST_USED_PATH.write_text(json.dumps(state, indent=2))
    return choice


def analyze_cut_point(audio_path: pathlib.Path, need_secs: float):
    """
    Corte inteligente: em vez de usar os primeiros segundos da faixa
    (intro repetitivo), encontra o "drop" — a janela de energia maxima
    sustentada — e alinha o inicio para tras ate uma queda de energia
    (fronteira de frase musical) se detectavel em ±2s.

    Analisa RMS em janelas de 5s ao longo da faixa inteira, ignorando os
    primeiros 10% e os ultimos 15%. Fallback (energia uniforme): inicio
    a 30% da duracao. Devolve (start_secs, info_dict).
    """
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(audio_path)],
        capture_output=True, text=True, check=True)
    dur = float(probe.stdout.strip())

    sr = 8000  # PCM mono 8kHz chega de sobra para medir energia
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(audio_path),
         "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        capture_output=True, check=True).stdout
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])

    def rms(seg):
        return math.sqrt(sum(x * x for x in seg) / len(seg)) if len(seg) else 0.0

    win = 5 * sr
    windows = [rms(samples[off:off + win])
               for off in range(0, max(len(samples) - win + 1, 1), win)]

    lo, hi = 0.10 * dur, 0.85 * dur
    idxs = [i for i in range(len(windows)) if i * 5 >= lo and (i * 5 + 5) <= hi]

    info = {"duracao": round(dur, 1)}
    if not idxs:
        start = min(0.30 * dur, max(dur - need_secs - 0.5, 0))
        info.update({"metodo": "fallback_curta", "start": round(start, 1)})
        return start, info

    vals = [windows[i] for i in idxs]
    mean_e = sum(vals) / len(vals)
    if mean_e <= 0 or (max(vals) - min(vals)) < 0.15 * mean_e:
        # energia uniforme (loop/ambiente continuo) -> inicio a 30%
        start = 0.30 * dur
        info.update({"metodo": "fallback_uniforme", "start": round(start, 1),
                     "energia_media": round(mean_e)})
    else:
        # energia maxima SUSTENTADA: melhor bloco de 3 janelas (15s)
        best_i, best_score = idxs[0], -1.0
        for i in idxs:
            block = windows[i:min(i + 3, len(windows))]
            score = sum(block) / len(block)
            if score > best_score:
                best_i, best_score = i, score
        start = best_i * 5.0

        # refinar ±2s: fronteira de frase = minimo local de energia fina (0.5s)
        fine_win = sr // 2
        lo_f = max(start - 2.0, 0.0)
        best_t, best_e = start, None
        t = lo_f
        while t <= start + 2.0 and (t + 0.5) * sr <= len(samples) / 1:
            seg = samples[int(t * sr): int(t * sr) + fine_win]
            e = rms(seg)
            if best_e is None or e < best_e:
                best_t, best_e = t, e
            t += 0.5
        start = best_t
        info.update({"metodo": "drop_sustentado", "start": round(start, 1),
                     "energia_drop": round(best_score),
                     "energia_media": round(mean_e)})

    start = max(0.0, min(start, dur - need_secs - 0.5))
    info["start"] = round(start, 1)
    return start, info


def main():
    if len(sys.argv) not in (3, 4):
        sys.exit("uso: reel_from_slides.py input.json output.mp4 [audio.mp3]")
    input_json = pathlib.Path(sys.argv[1]).resolve()
    output_mp4 = pathlib.Path(sys.argv[2]).resolve()
    audio_file = None
    if len(sys.argv) == 4:
        if sys.argv[3] in MOODS:
            audio_file = pick_track(sys.argv[3])
            if audio_file is None:
                print(f"AVISO: audio/{sys.argv[3]}/ sem faixas — a usar placeholder sintetico")
            else:
                print(f"TRACK {audio_file.name}")
        else:
            audio_file = pathlib.Path(sys.argv[3]).resolve()
            if not audio_file.exists():
                sys.exit(f"ficheiro de audio nao existe: {audio_file}")

    slides_data = json.loads(input_json.read_text(encoding="utf-8"))["slides"]

    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="reel_"))
    try:
        # 1. render dos slides (reutiliza o renderizador do carrossel)
        slides_dir = tmpdir / "slides"
        subprocess.run(
            [sys.executable, str(RENDERER), str(input_json), str(slides_dir)],
            check=True, cwd=CAROUSEL_DIR,
        )
        jpgs = sorted(slides_dir.glob("slide_*.jpg"))
        n = len(jpgs)
        if n < 2:
            sys.exit(f"reel precisa de >=2 slides, encontrei {n}")
        if n != len(slides_data):
            sys.exit(f"render devolveu {n} jpgs para {len(slides_data)} slides no JSON")

        durs = [slide_duration(s) for s in slides_data]
        total = sum(durs) - (n - 1) * FADE_SECS
        for i, (s, d) in enumerate(zip(slides_data, durs), 1):
            print(f"SLIDE {i:02d} {d:.1f}s ({slide_readable_chars(s)} chars)")
        print(f"TOTAL {total:.1f}s ({n} slides, crossfade {FADE_SECS}s)")

        # templates v2 rendem 1080x1920 nativo (sem pad); o legado 4:5
        # continua a ser acolchoado — decide-se pela altura real do render
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=height", "-of", "csv=p=0", str(jpgs[0])],
            capture_output=True, text=True, check=True)
        native_916 = probe.stdout.strip() == "1920"
        print(f"RENDER {'1080x1920 nativo (sem pad)' if native_916 else '1080x1350 (pad 285px)'}")

        # 2. montar o comando ffmpeg
        cmd = ["ffmpeg", "-y", "-loglevel", "error"]
        for jpg, dur in zip(jpgs, durs):
            cmd += ["-loop", "1", "-t", f"{dur:.2f}", "-i", str(jpg)]
        if audio_file:
            # corte inteligente: comeca no drop, nao no intro repetitivo
            cut_start, cut_info = analyze_cut_point(audio_file, total)
            print(f"CUT {audio_file.name} start={cut_info['start']}s "
                  f"metodo={cut_info['metodo']} "
                  f"energia={cut_info.get('energia_drop') or cut_info.get('energia_media', '?')} "
                  f"(faixa de {cut_info['duracao']}s)")
            cmd += ["-i", str(audio_file)]
            audio_chain = (f"[{n}:a]atrim={cut_start:.2f}:{cut_start + total:.2f},"
                           f"asetpts=PTS-STARTPTS,"
                           f"afade=t=in:st=0:d=0.5,"
                           f"afade=t=out:st={total-1}:d=1[aout]")
        else:
            # placeholder sintetico (bass 55Hz + 5a) so para validar o pipeline
            cmd += ["-f", "lavfi", "-t", f"{total}",
                    "-i", "sine=frequency=55:sample_rate=44100",
                    "-f", "lavfi", "-t", f"{total}",
                    "-i", "sine=frequency=82.41:sample_rate=44100"]
            audio_chain = (f"[{n}:a][{n+1}:a]amix=inputs=2,volume=0.15,"
                           f"atrim=0:{total},afade=t=out:st={total-1}:d=1[aout]")

        # 4:5 centrado no canvas 9:16: (1920-1350)/2 = 285px de fundo em cima/baixo
        pad = "" if native_916 else f"pad=1080:1920:0:285:color={BG_COLOR},"
        parts = [
            f"[{i}:v]{pad}setsar=1,fps=30,format=yuv420p[v{i}]"
            for i in range(n)
        ]
        prev = "v0"
        for k in range(1, n):
            out = f"x{k}"
            # transicao k comeca quando o stream acumulado entra no fade:
            # soma das duracoes dos slides ja montados menos os fades gastos
            offset = sum(durs[:k]) - k * FADE_SECS
            parts.append(
                f"[{prev}][v{k}]xfade=transition=fade:duration={FADE_SECS}:offset={offset:.2f}[{out}]"
            )
            prev = out
        parts.append(audio_chain)

        cmd += ["-filter_complex", ";".join(parts),
                "-map", f"[{prev}]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                "-pix_fmt", "yuv420p", "-r", "30",
                "-c:a", "aac", "-b:a", "128k",
                "-shortest", str(output_mp4)]
        subprocess.run(cmd, check=True)
        print(f"OK {output_mp4} ({output_mp4.stat().st_size} bytes, "
              f"{n} slides, ~{total:.1f}s, audio={'ficheiro' if audio_file else 'placeholder'})")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    main()
