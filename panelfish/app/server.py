#!/usr/bin/env python3
"""PanelFish: sirve el acuario y cobra sus compras en PanelCoins.

El navegador solo puede leer el estado y pedir la compra de un artículo del
catálogo. El precio y la semana de desbloqueo se comprueban aquí; no hay
ninguna operación que sume monedas. El token de Home Assistant no sale de
este proceso.
"""
import datetime as dt
import gzip
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA = Path(os.environ.get("PANELFISH_DATA", "/data"))
GAME = DATA / "game"
SAVES = DATA / "saves"
LEDGER = DATA / "compras.jsonl"
STATE = DATA / "estado.json"
PORT = int(os.environ.get("PANELFISH_PORT", "8765"))
HA_URL = os.environ.get("PANELFISH_HA_URL", "http://supervisor/core/api")
HA_TOKEN = os.environ.get("PANELFISH_HA_TOKEN") or os.environ.get("SUPERVISOR_TOKEN", "")
GH_API = os.environ.get("PANELFISH_GH_API", "https://api.github.com")
GAME_DIR_IN_REPO = "dist/web"
SYNC_EVERY = 30 * 60
MAX_SAVE = 2 * 1024 * 1024
KEEP_SAVES = 30
COMPRESS = {".wasm", ".js", ".pck", ".html", ".json"}
ID_RE = re.compile(r"^[a-z0-9_:.-]{1,64}$")
# Partida de otro juego servido desde aquí: /api/save/<nombre>. "actual" y "partida" son del primero.
SAVE_RE = re.compile(r"^/api/save/(?!actual$|partida$)[a-z]{2,16}$")

lock = threading.Lock()
sync_lock = threading.Lock()


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def options():
    try:
        return json.loads((DATA / "options.json").read_text())
    except (OSError, ValueError):
        return {}


def opt(name, default=""):
    v = options().get(name)
    return default if v in (None, "") else v


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def write_atomic(path, data: bytes):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# ---------- Home Assistant ----------

def ha(method, path, body=None):
    req = urllib.request.Request(
        HA_URL + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + HA_TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def wallet():
    return opt("wallet_entity", "counter.panelcoins_acuario")


def balance():
    return int(float(ha("GET", "/states/" + wallet())["state"]))


# ---------- catálogo, semanas y registro ----------

def catalog():
    items = read_json(GAME / "catalog.json", {}).get("items", [])
    return {it["id"]: it for it in items if isinstance(it, dict) and ID_RE.match(str(it.get("id", "")))}


def monday(d):
    return d - dt.timedelta(days=d.weekday())


def current_week():
    """La semana 1 es la de la fecha de inicio; cambia cada lunes."""
    today = dt.date.today()
    start = opt("start_date")
    if not start:
        st = read_json(STATE, {})
        start = st.get("start")
        if not start:
            start = today.isoformat()
            st["start"] = start
            write_atomic(STATE, json.dumps(st).encode())
    try:
        s = dt.date.fromisoformat(start)
    except ValueError:
        s = today
    return max(1, (monday(today) - monday(s)).days // 7 + 1)


def purchases():
    out = []
    try:
        for line in LEDGER.read_text().splitlines():
            if line.strip():
                out.append(json.loads(line))
    except OSError:
        pass
    return out


def price_of(item, owned):
    """Precio de la siguiente unidad, o None si ya no se puede comprar más."""
    if "prices" in item:
        return int(item["prices"][owned]) if owned < len(item["prices"]) else None
    if item.get("max") is not None and owned >= int(item["max"]):
        return None
    return int(item["price"])


def state():
    week = current_week()
    bought = purchases()
    counts = {}
    for p in bought:
        counts[p["item"]] = counts.get(p["item"], 0) + 1
    items = []
    for it in catalog().values():
        owned = counts.get(it["id"], 0)
        price = price_of(it, owned)
        row = dict(it)
        row.update(owned=owned, price=price, maxed=price is None, unlocked=int(it.get("week", 1)) <= week)
        items.append(row)
    try:
        coins = balance()
    except Exception as e:  # HA caído: el acuario sigue, la tienda no
        log("no puedo leer el saldo:", e)
        coins = None
    return {"ok": True, "coins": coins, "week": week, "items": items, "purchases": bought}


def buy(item_id, req_id):
    with lock:
        bought = purchases()
        for p in bought:
            if req_id and p.get("req") == req_id:
                return 200, {"ok": True, "repeat": True, "purchase": p}
        item = catalog().get(item_id)
        if item is None or item.get("kind") == "fee":
            return 404, {"ok": False, "error": "unknown"}
        if int(item.get("week", 1)) > current_week():
            return 403, {"ok": False, "error": "locked"}
        price = price_of(item, sum(1 for p in bought if p["item"] == item_id))
        if price is None:
            return 409, {"ok": False, "error": "maxed"}
        if price < 0:
            return 500, {"ok": False, "error": "catalog"}
        try:
            coins = balance()
        except Exception as e:
            log("compra sin saldo legible:", e)
            return 503, {"ok": False, "error": "offline"}
        if coins < price:
            return 402, {"ok": False, "error": "coins", "coins": coins, "price": price}
        try:
            ha("POST", "/services/counter/set_value", {"entity_id": wallet(), "value": coins - price})
        except Exception as e:
            log("no pude descontar:", e)
            return 503, {"ok": False, "error": "offline"}
        p = {"n": len(bought) + 1, "item": item_id, "name": item.get("name", item_id), "price": price,
             "ts": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "req": req_id}
        with open(LEDGER, "a") as f:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        log("compra", p)
        try:
            ha("POST", "/services/logbook/log", {
                "name": "Acuario", "entity_id": wallet(),
                "message": "compra %s por %d PanelCoins (quedan %d)" % (p["name"], price, coins - price)})
        except Exception as e:
            log("no pude anotar en el registro de HA:", e)
        return 200, {"ok": True, "purchase": p, "coins": coins - price}


def fee(item_id, times):
    """Cobra un gasto pequeño del catálogo (kind "fee", p. ej. la comida), `times` veces.

    Solo resta monedas, nunca baja de cero y no va al libro de compras: no entrega nada.
    """
    with lock:
        item = catalog().get(item_id)
        if item is None or item.get("kind") != "fee":
            return 404, {"ok": False, "error": "unknown"}
        cost = max(0, int(item.get("price", 0))) * max(1, min(int(times), 20))
        try:
            coins = balance()
            paid = min(coins, cost)
            if paid > 0:
                ha("POST", "/services/counter/set_value", {"entity_id": wallet(), "value": coins - paid})
        except Exception as e:
            log("no pude cobrar el gasto:", e)
            return 503, {"ok": False, "error": "offline"}
        if paid > 0:
            log("gasto", item_id, paid)
            try:
                ha("POST", "/services/logbook/log", {
                    "name": "Acuario", "entity_id": wallet(),
                    "message": "%s: -%d PanelCoins (quedan %d)" % (item.get("name", item_id), paid, coins - paid)})
            except Exception as e:
                log("no pude anotar en el registro de HA:", e)
        return 200, {"ok": True, "paid": paid, "coins": coins - paid}


# ---------- copia de la partida ----------

def put_save(raw: bytes, name=""):
    """Guarda la partida. Sin nombre es la del primer juego (actual.json).

    Con nombre (otro juego servido desde aquí) va a <nombre>.json y se rechaza, con
    Stale, la que sea más vieja que la guardada: así una pantalla que se quedó
    atrás no pisa lo que se hizo en otra.
    """
    data = json.loads(raw)  # debe ser JSON
    SAVES.mkdir(parents=True, exist_ok=True)
    with lock:
        if name:
            if not isinstance(data, dict):
                raise ValueError("not a save")
            old = read_json(SAVES / (name + ".json"), {})
            try:
                if float(old.get("rev", 0)) > float(data.get("rev", 0)):
                    raise Stale()
            except (TypeError, ValueError, AttributeError):
                pass
        write_atomic(SAVES / ((name or "actual") + ".json"), raw)
        prefix = (name + "-") if name else "partida-"
        write_atomic(SAVES / ("%s%s.json" % (prefix, dt.date.today().isoformat())), raw)
        old = sorted(SAVES.glob(prefix + "20*.json"))[:-KEEP_SAVES]
        for f in old:
            f.unlink(missing_ok=True)


class Stale(Exception):
    pass


# ---------- descarga del juego desde el repositorio privado ----------

def gh(path, raw=False):
    req = urllib.request.Request(GH_API + path, headers={
        "Authorization": "Bearer " + opt("github_token"),
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "panelfish-app"})
    return urllib.request.urlopen(req, timeout=120)


def sync_game():
    if not opt("github_token"):
        log("sin token de GitHub: no descargo el juego")
        return "no_token"
    if not sync_lock.acquire(blocking=False):
        return "busy"
    try:
        repo = opt("github_repo", "MrGuas/PanelFish")
        ref = urllib.parse.quote(opt("github_ref", "main"), safe="")
        with gh("/repos/%s/contents/%s?ref=%s" % (repo, GAME_DIR_IN_REPO, ref)) as r:
            listing = [e for e in json.loads(r.read()) if e.get("type") == "file"]
        GAME.mkdir(parents=True, exist_ok=True)
        manifest = read_json(GAME / ".manifest.json", {})
        changed = 0
        for e in listing:
            name = e["name"]
            if "/" in name or name.startswith("."):
                continue
            if manifest.get(name) == e["sha"] and (GAME / name).exists():
                continue
            tmp = GAME / (name + ".part")
            with gh("/repos/%s/contents/%s/%s?ref=%s" % (repo, GAME_DIR_IN_REPO, urllib.parse.quote(name), ref), raw=True) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f)
            if tmp.stat().st_size != e["size"]:
                tmp.unlink()
                raise RuntimeError("descarga incompleta de " + name)
            gz = GAME / (name + ".gz")
            if Path(name).suffix in COMPRESS:
                with open(tmp, "rb") as src, gzip.open(str(gz) + ".part", "wb", compresslevel=6) as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(str(gz) + ".part", gz)
            os.replace(tmp, GAME / name)
            manifest[name] = e["sha"]
            changed += 1
        write_atomic(GAME / ".manifest.json", json.dumps(manifest).encode())
        log("juego sincronizado: %d archivos nuevos de %d" % (changed, len(listing)))
        return "ok"
    except Exception as e:
        log("no pude descargar el juego:", e)
        return "error"
    finally:
        sync_lock.release()


def sync_loop():
    while True:
        sync_game()
        time.sleep(SYNC_EVERY)


# ---------- HTTP ----------

MISSING = """<!doctype html><meta charset=utf-8><title>PanelFish</title>
<body style="background:#0b1120;color:#cde;font:20px sans-serif;padding:2em">
<h1>PanelFish</h1><p>El juego todavía no está descargado. Pon el token de GitHub en la
configuración de la App y reiníciala.</p>"""


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PanelFish"

    def log_message(self, *a):
        pass

    def send(self, code, body: bytes, ctype="application/json", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def js(self, code, obj):
        self.send(code, json.dumps(obj, ensure_ascii=False).encode())

    def same_origin(self):
        """Rechaza escrituras lanzadas desde otra web abierta en un navegador de casa."""
        if self.headers.get("X-PanelFish") != "1":
            return False
        origin = self.headers.get("Origin")
        return origin is None or urllib.parse.urlsplit(origin).netloc == self.headers.get("Host")

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/state":
            return self.js(200, state())
        if path == "/api/save" or SAVE_RE.match(path):
            f = SAVES / ((path[10:] or "actual") + ".json")
            if not f.exists():
                return self.js(404, {"ok": False, "error": "none"})
            return self.send(200, f.read_bytes())
        if path.startswith("/api/"):
            return self.js(404, {"ok": False})
        self.static(path)

    do_HEAD = do_GET

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_SAVE:
            self.close_connection = True
            return self.js(413, {"ok": False, "error": "big"})
        raw = self.rfile.read(n) if n > 0 else b""
        if not self.same_origin():
            return self.js(403, {"ok": False, "error": "origin"})
        if path == "/api/buy":
            try:
                d = json.loads(raw[:4096])
                item, req = str(d["item"]), str(d.get("req", ""))[:64]
            except (ValueError, KeyError, TypeError):
                return self.js(400, {"ok": False, "error": "bad"})
            code, out = buy(item, req)
            return self.js(code, out)
        if path == "/api/fee":
            try:
                d = json.loads(raw[:4096])
                item, times = str(d["item"]), int(d.get("n", 1))
            except (ValueError, KeyError, TypeError):
                return self.js(400, {"ok": False, "error": "bad"})
            code, out = fee(item, times)
            return self.js(code, out)
        if path == "/api/save" or SAVE_RE.match(path):
            try:
                put_save(raw, path[10:])
            except Stale:
                return self.js(409, {"ok": False, "error": "stale"})
            except ValueError:
                return self.js(400, {"ok": False, "error": "bad"})
            return self.js(200, {"ok": True})
        if path == "/api/sync":
            return self.js(200, {"ok": True, "result": sync_game()})
        self.js(404, {"ok": False})

    def static(self, path):
        name = path.lstrip("/") or "index.html"
        f = GAME / name
        if "/" in name or name.startswith(".") or name.endswith((".gz", ".part")) or not f.is_file():
            if name == "index.html":
                return self.send(503, MISSING.encode(), "text/html; charset=utf-8")
            return self.send(404, b"not found", "text/plain")
        st = f.stat()
        etag = '"%x-%x"' % (int(st.st_mtime), st.st_size)
        extra = {"ETag": etag, "Cache-Control": "no-cache"}
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ctype = {".wasm": "application/wasm", ".pck": "application/octet-stream",
                 ".webmanifest": "application/manifest+json"}.get(f.suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        gz = GAME / (name + ".gz")
        if gz.is_file() and "gzip" in self.headers.get("Accept-Encoding", ""):
            f = gz
            extra["Content-Encoding"] = "gzip"
            extra["Vary"] = "Accept-Encoding"
        size = f.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            with open(f, "rb") as src:
                shutil.copyfileobj(src, self.wfile)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # conexiones cortadas por el navegador: no ensucian el registro


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=sync_loop, daemon=True).start()
    log("PanelFish escuchando en el puerto", PORT, "· cartera:", wallet())
    Server(("0.0.0.0", PORT), H).serve_forever()


if __name__ == "__main__":
    main()
