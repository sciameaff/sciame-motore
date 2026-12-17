# -*- coding: utf-8 -*-
"""Motore Sciame: fa lavorare gli agenti in continuo sul PC, senza usare l'abbonamento Claude.
Cervelli: Gemini (API gratuita) + modello locale con Ollama. Scrive i risultati nella cartella del Motore;
il giro orario di Claude li legge, li controlla, li pubblica e aggiorna Sciame."""
import json, os, sys, time, random, re, subprocess, traceback, datetime, pathlib, textwrap
import requests

BASE = pathlib.Path(__file__).resolve().parent
CFG = BASE / "config.json"
STATO = BASE / "stato.json"
INGRESSO = BASE / "ingresso.json"      # scritto dal giro di Claude: lezioni, nicchie, guide pubblicate
USCITE = BASE / "uscite"
LOG = BASE / "motore.log"

def log(msg):
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")
    try:
        if LOG.stat().st_size > 2_000_000: LOG.write_text("", encoding="utf-8")
    except Exception: pass

def jload(p, d):
    try: return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception: return d

def jsave(p, data):
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"); os.replace(tmp, p)

def now_ms(): return int(time.time() * 1000)

def set_stato(agente, stato, nota):
    s = jload(STATO, {}); s[agente] = {"id": agente, "stato": stato, "nota": nota[:200], "t": now_ms(), "by": "motore"}
    s["_motore"] = {"vivo": now_ms()}; jsave(STATO, s)

# ---------------- cervelli ----------------
class Cervello:
    def __init__(self, cfg):
        self.cfg = cfg; self.key = (cfg.get("gemini_api_key") or "").strip(); self.gmodel = None
        self.gemini_pausa_fino = 0
        self.omodel = cfg.get("ollama_model", "qwen2.5:7b")

    def _gemini_model(self):
        if self.gmodel: return self.gmodel
        pref = self.cfg.get("gemini_model")
        if pref: self.gmodel = pref; return pref
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": self.key, "pageSize": 200}, timeout=30)
        r.raise_for_status()
        names = [m["name"].split("/")[-1] for m in r.json().get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
        flash = [n for n in names if "flash" in n and "tts" not in n and "image" not in n and "lite" not in n and "preview" not in n] \
             or [n for n in names if "flash" in n and "tts" not in n and "image" not in n] or names
        flash.sort(reverse=True); self.gmodel = flash[0]; log(f"Gemini: uso il modello {self.gmodel}"); return self.gmodel

    def gemini(self, prompt, json_mode=False):
        if not self.key or time.time() < self.gemini_pausa_fino: return None
        try:
            m = self._gemini_model()
            body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.7}}
            if json_mode: body["generationConfig"]["responseMimeType"] = "application/json"
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", params={"key": self.key}, json=body, timeout=180)
            if r.status_code == 429:
                self.gemini_pausa_fino = time.time() + 900; log("Gemini: limite gratuito raggiunto, passo al modello locale per 15 minuti"); return None
            r.raise_for_status()
            parts = r.json()["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts)
        except Exception as e:
            log(f"Gemini errore: {e}"); self.gemini_pausa_fino = time.time() + 300; return None

    def ollama(self, prompt, json_mode=False):
        try:
            body = {"model": self.omodel, "prompt": prompt, "stream": False, "options": {"temperature": 0.7, "num_ctx": 8192}}
            if json_mode: body["format"] = "json"
            r = requests.post("http://localhost:11434/api/generate", json=body, timeout=900); r.raise_for_status()
            return r.json().get("response", "")
        except Exception as e:
            log(f"Ollama errore: {e}"); return None

    def pensa(self, prompt, json_mode=False, preferisci="gemini"):
        order = [self.gemini, self.ollama] if preferisci == "gemini" else [self.ollama, self.gemini]
        for f in order:
            out = f(prompt, json_mode)
            if out:
                if json_mode:
                    try: return json.loads(re.sub(r"^```(json)?|```$", "", out.strip()).strip())
                    except Exception: continue
                return out
        return None

# ---------------- contesto ----------------
def contesto():
    ing = jload(INGRESSO, {})
    lez = ing.get("lezioni", [])[-40:]
    return ing, "\n".join(f"- [{l.get('agent','')}] {l.get('text','')}" for l in lez)

REGOLE = """Regole: italiano corretto e naturale; contenuti originali, utili, concreti; niente prove personali, recensioni o testimonianze inventate; niente prezzi; niente link Amazon; niente spam. Sito: Bussola Acquisti (https://sciameaff.github.io), guide all'acquisto per casa, cucina e tecnologia."""

def slugify(t): return re.sub(r"[^a-z0-9]+", "-", t.lower().replace("à","a").replace("è","e").replace("é","e").replace("ì","i").replace("ò","o").replace("ù","u")).strip("-")[:70]

def salva(agente, nome, contenuto):
    d = USCITE / agente; d.mkdir(parents=True, exist_ok=True)
    p = d / nome; p.write_text(contenuto if isinstance(contenuto, str) else json.dumps(contenuto, ensure_ascii=False, indent=1), encoding="utf-8"); return p

def esistenti():
    ing, _ = contesto()
    pubb = set(ing.get("pagine", []))
    bozze = {p.stem for p in (USCITE / "redattore").glob("*.json")} if (USCITE / "redattore").exists() else set()
    return pubb, bozze

# ---------------- agenti ----------------
def agente_seo(c):
    set_stato("seo", "lavoro", "Cerca nuovi argomenti per le guide")
    coda = jload(USCITE / "seo" / "coda.json", [])
    pubb, bozze = esistenti()
    if len([x for x in coda if not x.get("usato")]) >= 15:
        set_stato("seo", "fermo", f"Coda argomenti piena ({len(coda)})"); return
    ing, lez = contesto()
    out = c.pensa(f"""Sei lo Stratega SEO. {REGOLE}
Sezioni del sito: cucina, pulizia, casa-smart (puoi proporre anche una nuova sezione con 'sez' nuova se molto promettente).
Guide già pubblicate (slug): {', '.join(sorted(pubb)) or 'nessuna'}. Argomenti già in coda: {', '.join(x['titolo'] for x in coda[-60:]) or 'nessuno'}.
Lezioni: {lez or 'nessuna'}
Proponi 10 nuove guide all'acquisto con keyword specifiche, intento d'acquisto e concorrenza gestibile in Italia.
Rispondi SOLO JSON: {{"argomenti":[{{"sez":"cucina|pulizia|casa-smart|...","titolo":"...","keyword":"...","angolo":"cosa la rende diversa dalle altre guide"}}]}}""", json_mode=True)
    n = 0
    for a in (out or {}).get("argomenti", []):
        if not a.get("titolo"): continue
        s = slugify(a["titolo"])
        if s in pubb or s in bozze or any(slugify(x["titolo"]) == s for x in coda): continue
        a["slug"] = s; a["t"] = now_ms(); coda.append(a); n += 1
    salva("seo", "coda.json", coda)
    set_stato("seo", "fermo", f"Aggiunti {n} argomenti, {len([x for x in coda if not x.get('usato')])} in coda")

def agente_redattore(c):
    coda = jload(USCITE / "seo" / "coda.json", [])
    libero = [x for x in coda if not x.get("usato")]
    if not libero: set_stato("redattore", "fermo", "Nessun argomento in coda"); return
    a = libero[0]; set_stato("redattore", "lavoro", f"Scrive la bozza: {a['titolo']}")
    ing, lez = contesto()
    html = c.pensa(f"""Sei il Redattore di Bussola Acquisti. {REGOLE}
Scrivi la guida "{a['titolo']}" (keyword: {a.get('keyword','')}; angolo: {a.get('angolo','')}).
900-1400 parole. Struttura: introduzione breve; h2 con le tipologie e una tabella HTML; criteri di scelta spiegati in concreto; errori da evitare; avvertenze di sicurezza se pertinenti; chiusura <p class="tip"><b>In breve:</b> ...</p>.
Solo HTML semplice (h2, p, ul, ol, table, tr, th, td, b), senza h1, senza markdown, senza ``` e senza testo fuori dall'HTML.
Lezioni da rispettare: {lez or 'nessuna'}""")
    if not html or len(html) < 2500:
        set_stato("redattore", "problema", "Bozza troppo corta o modello non raggiungibile"); return
    html = re.sub(r"^```(html)?|```$", "", html.strip()).strip()
    desc = c.pensa(f"Scrivi una meta description in italiano di 140-160 caratteri, senza virgolette, per la guida: {a['titolo']}. Solo il testo.") or a["titolo"]
    bozza = {"sez": a["sez"], "slug": a["slug"], "titolo": a["titolo"], "desc": desc.strip()[:170], "html": html, "t": now_ms(), "stato": "bozza"}
    salva("redattore", a["slug"] + ".json", bozza)
    a["usato"] = True; salva("seo", "coda.json", coda)
    set_stato("redattore", "fermo", f"Bozza pronta per la revisione: {a['titolo']}")

def ultime_bozze(n=1, senza=None):
    d = USCITE / "redattore"
    if not d.exists(): return []
    out = []
    for p in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        if senza and (USCITE / senza / (p.stem + ".json")).exists(): continue
        out.append(jload(p, {}))
        if len(out) >= n: break
    return out

def agente_social(c):
    b = ultime_bozze(1, senza="social")
    if not b: set_stato("pinterest", "fermo", "Nessuna guida nuova da promuovere"); return
    b = b[0]
    for ag in ("grafico", "pinterest", "shorts", "telegram"): set_stato(ag, "lavoro", f"Pacchetto social: {b['titolo']}")
    url = f"https://sciameaff.github.io/{b['slug']}.html"
    out = c.pensa(f"""Prepara il pacchetto social per la guida "{b['titolo']}" ({url}). {REGOLE}
Rispondi SOLO JSON: {{"grafico":{{"pin_prompts":["3 prompt dettagliati per immagini verticali 1000x1500, stile blu notte #163a5f e oro #f2b134, testo grande"],"miniatura_prompt":"prompt per 1280x720"}},
"pinterest":[{{"titolo":"max 100 caratteri","descrizione":"max 500 caratteri con keyword naturali","link":"{url}"}}],
"shorts":{{"titolo":"...","hashtag":["5 hashtag"],"scene":[{{"testo_schermo":"max 8 parole","voce":"frase da dire, 1-2 righe"}}]}},
"telegram":"post breve con il link {url}"}}
Lo Short deve durare 30-40 secondi (6-8 scene) e avere un hook forte nella prima scena.""", json_mode=True)
    if not out: 
        for ag in ("grafico", "pinterest", "shorts", "telegram"): set_stato(ag, "problema", "Modelli non raggiungibili")
        return
    out["slug"] = b["slug"]; out["titolo"] = b["titolo"]; out["t"] = now_ms()
    salva("social", b["slug"] + ".json", out)
    for ag in ("grafico", "pinterest", "telegram"): set_stato(ag, "fermo", f"Pronto per: {b['titolo']}")
    set_stato("shorts", "fermo", f"Script pronto: {b['titolo']}")

# --------- voce + video in locale ---------
def tts(testo, wav):
    """Voce italiana offline con le voci di Windows (pyttsx3)."""
    import pyttsx3
    eng = pyttsx3.init()
    for v in eng.getProperty("voices"):
        if "ital" in (v.name + str(v.languages)).lower() or "it-it" in v.id.lower(): eng.setProperty("voice", v.id); break
    eng.setProperty("rate", 185); eng.save_to_file(testo, str(wav)); eng.runAndWait()

def durata(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    try: return float(out.stdout.strip())
    except Exception: return 3.0

def scena_png(testo, png, i, tot):
    from PIL import Image, ImageDraw, ImageFont
    W, H = 1080, 1920; im = Image.new("RGB", (W, H), (22, 58, 95)); d = ImageDraw.Draw(im)
    try: font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 92); small = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 44)
    except Exception: font = small = ImageFont.load_default()
    d.rectangle([0, 0, W, 18], fill=(242, 177, 52)); d.rectangle([0, 0, int(W * (i + 1) / tot), 18], fill=(255, 255, 255))
    righe = textwrap.wrap(testo, 16); y = H // 2 - len(righe) * 60
    for r in righe:
        w = d.textlength(r, font=font); d.text(((W - w) / 2, y), r, font=font, fill=(255, 255, 255)); y += 120
    d.text((60, H - 140), "Bussola Acquisti", font=small, fill=(242, 177, 52))
    im.save(png)

def agente_video(c):
    d = USCITE / "social"
    if not d.exists(): set_stato("video", "fermo", "Nessuno script"); return
    for p in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        mp4 = USCITE / "video" / (p.stem + ".mp4")
        if mp4.exists(): continue
        pk = jload(p, {}); scene = (pk.get("shorts") or {}).get("scene", [])
        if not scene: continue
        set_stato("voce", "lavoro", f"Voce per: {pk.get('titolo','')}"); set_stato("video", "lavoro", f"Monta lo Short: {pk.get('titolo','')}")
        tmp = USCITE / "video" / ("_" + p.stem); tmp.mkdir(parents=True, exist_ok=True); parti = []
        try:
            for i, s in enumerate(scene):
                wav = tmp / f"{i}.wav"; png = tmp / f"{i}.png"; clip = tmp / f"{i}.mp4"
                tts(s.get("voce", ""), wav); scena_png(s.get("testo_schermo", ""), png, i, len(scene))
                dur = durata(wav) + 0.25
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(png), "-i", str(wav), "-t", f"{dur:.2f}",
                                "-vf", "zoompan=z='min(zoom+0.0008,1.08)':d=1:s=1080x1920:fps=30", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                                "-c:a", "aac", "-ar", "44100", "-shortest", str(clip)], check=True)
                parti.append(clip)
            lst = tmp / "lista.txt"; lst.write_text("".join(f"file '{x.as_posix()}'\n" for x in parti), encoding="utf-8")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(mp4)], check=True)
            set_stato("voce", "fermo", f"Voce pronta: {pk.get('titolo','')}"); set_stato("video", "fermo", f"Short pronto: {mp4.name}")
        except Exception as e:
            set_stato("video", "problema", f"Montaggio non riuscito: {e}"[:180]); log(traceback.format_exc())
        return
    set_stato("video", "fermo", "Tutti gli Short sono montati"); set_stato("voce", "fermo", "Nessuna voce da registrare")

def agente_esploratore(c):
    set_stato("esploratore", "lavoro", "Valuta nuove nicchie e sezioni")
    ing, lez = contesto()
    out = c.pensa(f"""Sei l'Esploratore Nicchie di Bussola Acquisti. {REGOLE}
Nicchie già note: {', '.join(n.get('name','') for n in ing.get('nicchie', [])) or 'cucina, pulizia, casa smart'}.
Proponi 3 nuove nicchie per guide all'acquisto (prodotti 40-300 euro, evergreen, adatte a immagini e video) con punteggi 1-5.
Rispondi SOLO JSON: {{"nicchie":[{{"name":"...","mkt":"IT","dom":1,"com":1,"pre":1,"con":1,"vis":1,"eve":1,"note":"perché"}}]}}""", json_mode=True, preferisci="ollama")
    if out: salva("esploratore", f"proposte-{now_ms()}.json", out)
    set_stato("esploratore", "fermo", "Proposte salvate per il giro di Claude" if out else "Nessuna proposta")

def agente_analista(c):
    set_stato("analista", "lavoro", "Controlla la produzione del Motore")
    n_bozze = len(list((USCITE / "redattore").glob("*.json"))) if (USCITE / "redattore").exists() else 0
    n_video = len(list((USCITE / "video").glob("*.mp4"))) if (USCITE / "video").exists() else 0
    n_social = len(list((USCITE / "social").glob("*.json"))) if (USCITE / "social").exists() else 0
    rep = {"t": now_ms(), "bozze": n_bozze, "pacchetti_social": n_social, "shorts": n_video}
    salva("analista", "report.json", rep)
    set_stato("analista", "fermo", f"Bozze {n_bozze}, pacchetti social {n_social}, Shorts {n_video}")

AGENTI = [agente_seo, agente_redattore, agente_social, agente_video, agente_redattore, agente_esploratore, agente_social, agente_video, agente_analista]

def main():
    cfg = jload(CFG, {})
    if not cfg.get("gemini_api_key"): log("Attenzione: chiave Gemini mancante in config.json, uso solo il modello locale")
    c = Cervello(cfg); set_stato("regista", "lavoro", "Motore Sciame avviato")
    pausa = int(cfg.get("pausa_secondi", 20)); i = 0
    while True:
        f = AGENTI[i % len(AGENTI)]; i += 1
        try: f(c)
        except Exception as e:
            log(f"{f.__name__}: {e}\n{traceback.format_exc()}")
            ag = f.__name__.replace("agente_", ""); set_stato(ag if ag != "social" else "pinterest", "problema", f"Errore: {e}"[:180])
        s = jload(STATO, {}); s["_motore"] = {"vivo": now_ms(), "giri": i}; jsave(STATO, s)
        time.sleep(pausa)

if __name__ == "__main__":
    main()
