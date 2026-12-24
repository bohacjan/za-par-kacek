#!/usr/bin/env python3
"""Projde Datart, uloží vše do 200 Kč do docs/data.js a nahraje stránku na GitHub.

  ./skenuj.py          sken + nahrání
  ./skenuj.py --lokal  sken bez nahrání
  ./skenuj.py --test   rychlá kontrola čtení produktů (bez internetu)
"""
import gzip, html, json, re, subprocess, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

WEB = "https://www.datart.cz"
MAX_CENA = 200
VLAKEN = 6  # ohleduplné k webu; víc vláken riskuje zablokování
SLOZKA = Path(__file__).resolve().parent
DATA = SLOZKA / "docs" / "data.js"


def stahni(cesta):
    """Vrátí HTML, nebo None když stránka neexistuje (404)."""
    req = urllib.request.Request(WEB + cesta, headers={"Accept-Encoding": "gzip", "User-Agent": "Mozilla/5.0"})
    for pokus in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                telo = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    telo = gzip.decompress(telo)
                return telo.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return None
            chyba = e
        except (OSError, EOFError) as e:
            chyba = e
        time.sleep(3 * (pokus + 1))
    raise RuntimeError(f"{cesta}: {chyba}")


def odkazy(text):
    return set(re.findall(r'href="(/[^"/?#]+)"', text))


def produkty(text):
    """Produkty z výpisu kategorie; None když stránka výpis nemá (jen rozcestník)."""
    zacatek = text.find('id="product-list"')
    if zacatek < 0:
        return None
    vysledek = []
    for blok in text[zacatek:].split("data-gtm-data-product='")[1:]:
        p = json.loads(html.unescape(blok[: blok.index("'")]))
        odkaz = re.search(r'<a href="([^"]+)"', blok)
        obrazek = re.search(r'<img src="(https://image\.datart\.cz/[^"]+)"', blok)
        puvodni = re.search(r'class="cut-price--strike">.*?([\d\s\xa0]+)\s*Kč', blok, re.S)
        kat = p.get("item_category", "").split("%s%")
        vysledek.append({
            "id": p["item_id"],
            "n": p["item_name"],
            "c": p["price"],
            "p": int(re.sub(r"\D", "", puvodni[1])) if puvodni else 0,
            "s": p["item_availability_state"],
            "v": p["item_availability_store"],
            "k": kat[:2],
            "u": html.unescape(odkaz[1]),
            "i": obrazek[1] if obrazek else "",
        })
    return vysledek


def projdi_kategorii(kat):
    """Čte kategorii od nejlevnějšího, dokud jsou ceny v limitu. Vrací (produkty, odkazy, chyba)."""
    nalezene, strana = [], 1
    try:
        while True:
            text = stahni(f"{kat}/filter/o:3" + (f"?page={strana}" if strana > 1 else ""))
            if text is None:
                return nalezene, set(), None
            vypis = produkty(text)
            if vypis is None:
                return nalezene, odkazy(text), None
            levne = [p for p in vypis if p["c"] <= MAX_CENA]
            nalezene += levne
            if not levne or f"page={strana + 1}" not in text.replace("&#x3D;", "="):
                return nalezene, set(), None
            strana += 1
    except Exception as e:  # jedna rozbitá kategorie nesmí shodit celý sken
        return nalezene, set(), f"{kat}: {e}"


def skenuj():
    mapa = stahni("/sitemap/sitemap-categories-1.xml")
    uvod = stahni("/")
    if not mapa or not uvod:
        sys.exit("Datart nevrátil úvodní stránku nebo mapu webu.")
    existujici = set(re.findall(r"datart\.cz(/[^<]+)</loc>", mapa))
    fronta = sorted(odkazy(uvod) & existujici)
    hotove, vse, chyby = set(fronta), {}, []
    with ThreadPoolExecutor(VLAKEN) as ex:
        while fronta:
            dalsi = set()
            for i, (nalezene, podkategorie, chyba) in enumerate(ex.map(projdi_kategorii, fronta), 1):
                for p in nalezene:
                    vse.setdefault(p["id"], p)
                dalsi |= podkategorie & existujici - hotove
                if chyba:
                    chyby.append(chyba)
                print(f"\r  kategorie {i}/{len(fronta)}, nalezeno {len(vse)} produktů ", end="", flush=True)
            print()
            hotove |= dalsi
            fronta = sorted(dalsi)
    for ch in chyby:
        print("  chyba", ch)
    # Neúplný sken nesmí přepsat dobrou stránku.
    if len(chyby) > len(hotove) * 0.02 or len(vse) < 1000:
        sys.exit(f"Sken je neúplný ({len(chyby)} chyb, {len(vse)} produktů), stránka zůstává beze změny.")
    return sorted(vse.values(), key=lambda p: (p["c"], p["n"]))


def git(*args):
    subprocess.run(["git", "-C", str(SLOZKA), *args], check=True)


def nahraj(kdy):
    git("add", "docs/data.js")
    git("commit", "-q", "-m", f"Sken {kdy:%d.%m.%Y %H:%M}", "--", "docs/data.js")
    # Úpravy udělané přímo na webu GitHubu by jinak nahrání zablokovaly.
    git("pull", "-q", "--rebase", "--autostash", "origin", "main")
    git("push", "-q", "origin", "HEAD")


def test():
    gtm = '{ "item_id": "A1", "item_name": "Kabel 1&#x27; &amp; spol", "item_category": "X%s%Y%s%Z", "price": 9, "item_availability_store": "1-30", "item_availability_state": "Ihned k odeslání" }'
    box = f"""<div id="product-list"><div data-gtm-data-product='{gtm}'><a href="/kabel.html"></a>
    <img src="https://image.datart.cz/a.jpg"><span class="cut-price--strike"><span>30 dní.</span>\n1 319 Kč</span></div>"""
    p, = produkty(box)
    assert (p["n"], p["c"], p["p"], p["k"], p["u"]) == ("Kabel 1' & spol", 9, 1319, ["X", "Y"], "/kabel.html"), p
    assert produkty("<html>rozcestník</html>") is None
    print("OK")


if __name__ == "__main__":
    if "--test" in sys.argv:
        sys.exit(test())
    print("Skenuji Datart, trvá to pár minut…")
    zbozi = skenuj()
    kdy = datetime.now().astimezone()
    DATA.write_text(
        f"const SKENOVANO = {json.dumps(kdy.isoformat(timespec='seconds'))};\nconst ZBOZI = [\n"
        + ",\n".join(json.dumps(p, ensure_ascii=False, separators=(",", ":")) for p in zbozi)
        + "\n];\n", encoding="utf-8")
    print(f"Hotovo: {len(zbozi)} produktů do {MAX_CENA} Kč.")
    if "--lokal" not in sys.argv:
        nahraj(kdy)
        print("Nahráno na GitHub. Stránka se obnoví během minuty či dvou.")
