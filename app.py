# -*- coding: utf-8 -*-
"""
Bot de Telegram — avisos del Extractor de Documentos Digitales
============================================================
Servicio PEQUEÑO Y SEPARADO del Extractor -- vive en su propio Railway,
corriendo todo el tiempo (a diferencia del Extractor, este NO debe
dormirse nunca, para poder recibir avisos y responder preguntas a
cualquier hora).

Qué hace:
  1. Recibe avisos del Extractor (Local, .exe o Railway) en /aviso,
     cuando un lote arranca o termina -- los guarda en memoria.
  2. Recibe mensajes de Telegram en /webhook (cuando le escribes
     /estado, o le das clic a un botón).
  3. Responde:
     - Si hay 0 lotes activos: "no hay ningún proceso corriendo".
     - Si hay 1 solo: responde directo con el estado.
     - Si hay 2+ : muestra botones para elegir cuál, y responde
       el que elijas.
  4. Cuando le llega un aviso de "terminado", manda un mensaje
     AUTOMÁTICO sin que preguntes -- incluye un resumen y avisa fuerte
     si hubo muchos errores.

Variables de entorno necesarias (se configuran en Railway):
  TELEGRAM_BOT_TOKEN   -- el token que te dio BotFather
  TELEGRAM_CHAT_ID     -- tu chat_id personal (a quién avisarle)
  TELEGRAM_AVISO_TOKEN -- una clave inventada por ti, compartida con el
                          Extractor -- para que nadie más pueda mandarle
                          avisos falsos a este bot.
  UMBRAL_ERRORES_ALERTA (opcional, default 20) -- si el % de error de
                          un lote terminado supera esto, el aviso
                          automático se marca como alerta.

Arranque: gunicorn --workers 1 --threads 4 --bind 0.0.0.0:$PORT app:app
"""
import os
import io
import json
import re
import time
import base64
import uuid
import atexit
import threading
from pathlib import Path
from datetime import datetime, timezone, timedelta

import requests as req_lib
from flask import Flask, request, jsonify
from PIL import Image, ImageDraw, ImageFont

app = Flask(__name__)

# ─────────────────────────────────────────────────────────────
# Configuración (variables de entorno)
# ─────────────────────────────────────────────────────────────
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
TELEGRAM_AVISO_TOKEN = os.environ.get("TELEGRAM_AVISO_TOKEN", "")
UMBRAL_ERRORES_ALERTA = float(os.environ.get("UMBRAL_ERRORES_ALERTA", "20"))
# Minutos sin recibir NINGÚN aviso de progreso de un lote "en proceso"
# para considerarlo posiblemente atascado. El Extractor manda un aviso
# de "progreso" cada 10 casos o cada 2 minutos (lo que pase primero,
# ver _avisar_telegram en el Extractor) -- si pasa MUCHO más que eso sin
# noticias, algo probablemente se congeló (red caída, Tesseract
# colgado, etc.) en vez de seguir avanzando en silencio.
UMBRAL_ATASCADO_MINUTOS = float(os.environ.get("UMBRAL_ATASCADO_MINUTOS", "20"))
# Aviso de «salió una versión nueva del Extractor» (se mira el último release publicado en GitHub).
REPO_EXTRACTOR = os.environ.get("REPO_EXTRACTOR", "Cartera-SNet/ExtractorDDigitales").strip()
REVISION_VERSION_CADA_MIN = float(os.environ.get("REVISION_VERSION_CADA_MIN", "60"))   # cada cuánto se consulta GitHub
RECORDATORIO_VERSION_HORAS = float(os.environ.get("RECORDATORIO_VERSION_HORAS", "24"))  # entre recordatorios
MAX_AVISOS_VERSION = int(os.environ.get("MAX_AVISOS_VERSION", "3"))                     # 1 aviso + recordatorios, máximo
GRACIA_NUEVO_PC_MIN = 15   # tras (re)iniciar el bot no se avisa de «PC nuevo»: al volver todos los PC no son nuevos de verdad
_ARRANQUE_BOT = time.time()
DIAS_PC_ACTIVO = 14   # un PC que no reporta hace más de esto deja de contarse como «desactualizado»

# ── Órdenes remotas (detener / reanudar / reiniciar un lote desde Telegram) ──
# Solo las personas listadas aquí pueden dar órdenes (el resto sigue pudiendo CONSULTAR).
# Si TELEGRAM_ADMIN_IDS no se define, solo vale el dueño: TELEGRAM_CHAT_ID.
TELEGRAM_ADMIN_IDS = {x.strip() for x in os.environ.get("TELEGRAM_ADMIN_IDS", "").split(",") if x.strip()}
if not TELEGRAM_ADMIN_IDS and TELEGRAM_CHAT_ID:
    TELEGRAM_ADMIN_IDS = {str(TELEGRAM_CHAT_ID).strip()}
# Contraseña general para las órdenes: cualquier persona que escriba al bot puede pedir una orden
# si sabe esta clave (no hace falta estar en TELEGRAM_ADMIN_IDS). Se define SOLO en Railway
# (nunca va en el código). Quienes estén en TELEGRAM_ADMIN_IDS NO necesitan escribirla.
TELEGRAM_CLAVE_ORDENES = os.environ.get("TELEGRAM_CLAVE_ORDENES", "")
MAX_INTENTOS_CLAVE = int(os.environ.get("MAX_INTENTOS_CLAVE", "3"))     # fallos seguidos antes de bloquear
BLOQUEO_CLAVE_SEG = int(os.environ.get("BLOQUEO_CLAVE_SEG", "900"))     # 15 min de bloqueo
VIGENCIA_CLAVE_SEG = int(os.environ.get("VIGENCIA_CLAVE_SEG", "180"))   # tiempo para escribir la clave
# Recomendado: una clave inventada; Telegram la manda en cada mensaje y así nadie puede
# "falsificar" mensajes al webhook (importante ahora que hay órdenes). Si no se define, no se exige.
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
# Una orden que el Extractor no recoge en este tiempo se descarta (no se ejecuta algo viejo).
VIGENCIA_ORDEN_SEG = int(os.environ.get("VIGENCIA_ORDEN_SEG", "600"))

API_TELEGRAM = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"

# Railway corre los contenedores en hora UTC, sin importar dónde esté el
# usuario -- sin esto, "Última actualización" salía ~5 horas ADELANTADA
# respecto a la hora real de Colombia (ej. decía 15:50 cuando en
# Colombia eran las 10:52). Se fuerza a mano a UTC-5 (hora de Colombia,
# que no tiene horario de verano, así que este offset fijo es correcto
# todo el año) en vez de usar datetime.now() sin más, que toma la hora
# del sistema del contenedor -- esa es UTC en Railway, no la del
# usuario.
ZONA_HORARIA_COLOMBIA = timezone(timedelta(hours=-5))


def _ahora_colombia() -> datetime:
    return datetime.now(ZONA_HORARIA_COLOMBIA)

if not TELEGRAM_BOT_TOKEN:
    print("[arranque] AVISO: TELEGRAM_BOT_TOKEN no está configurado -- "
          "el bot no podrá mandar ni recibir mensajes de Telegram.", flush=True)


# ─────────────────────────────────────────────────────────────
# Estado en memoria -- "lotes activos" (uno por cada clave_lote distinta)
# y "usuarios registrados" (todo chat_id que haya escrito /start)
# ─────────────────────────────────────────────────────────────
# Se guarda también en disco (estado_lotes.json / usuarios_registrados.json)
# para no perder nada si Railway reinicia el servicio -- pero la fuente
# de verdad al responder preguntas es siempre lo último que haya en
# memoria.
LOCK = threading.Lock()
LOTES = {}  # clave_lote -> dict con toda la info del último aviso recibido

# ANTES: el bot solo mandaba mensajes a un TELEGRAM_CHAT_ID fijo (una
# sola persona, puesto a mano como variable de entorno) -- esto causaba
# 2 problemas reales: (1) aunque otra persona le escribiera /estado al
# bot, la respuesta igual le llegaba SOLO al dueño del chat_id fijo,
# nunca a quien preguntó; (2) no había forma de que varias personas
# recibieran los avisos automáticos de "lote terminado".
#
# AHORA: cualquiera que le escriba /start al bot queda REGISTRADO (su
# chat_id se guarda aquí) -- las respuestas a preguntas van siempre al
# chat de quien preguntó (eso ya lo hace Telegram por sí solo, con el
# chat_id que viene en cada mensaje), y los avisos AUTOMÁTICOS (lote
# terminado) se mandan a TODOS los chat_id registrados, no a uno fijo.
USUARIOS_REGISTRADOS = set()  # conjunto de chat_id (como string)

# HISTORIAL_TERMINADOS: a diferencia de LOTES (que SOBREESCRIBE el
# último estado de cada clave_lote -- si el mismo lote corre 2 veces en
# el día, la primera corrida se pierde), esto es un registro que
# SOLO CRECE, uno por cada vez que un lote termina de verdad. Es lo que
# permite un resumen diario real ("/resumen") que no dependa de qué
# siga "vivo" en LOTES en este momento. Se recorta a los últimos 500
# para no crecer sin límite -- de sobra para cualquier resumen diario
# o semanal razonable.
HISTORIAL_TERMINADOS = []  # [{fecha, hora, fuente, usuario, servidor, empresa, stats, clave_lote, detenido, error_general}, ...]
MAX_HISTORIAL = 500

# Dónde se guardan los archivos de estado. Sin configurar, junto al código (Railway los borra al subir un zip). Con un
# Volume de Railway conectado (variable RAILWAY_VOLUME_MOUNT_PATH, que Railway pone sola) o con BOT_DATOS_DIR, sobreviven.
def _carpeta_de_datos():
    base = Path(__file__).resolve().parent
    elegida = (os.environ.get("BOT_DATOS_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or "").strip()
    if not elegida:
        return base, False
    try:
        carpeta = Path(elegida)
        carpeta.mkdir(parents=True, exist_ok=True)
        prueba = carpeta / ".escritura_ok"
        prueba.write_text("ok", encoding="utf-8")
        prueba.unlink()
        return carpeta, True
    except Exception as e:
        print(f"[arranque] AVISO: no se puede escribir en la carpeta de datos «{elegida}» ({e}); "
              f"se usa la carpeta del programa y los datos se perderán al subir un zip.", flush=True)
        return base, False


DIR_DATOS, DATOS_PERSISTENTES = _carpeta_de_datos()
ARCHIVO_ESTADO = DIR_DATOS / "estado_lotes.json"
ARCHIVO_USUARIOS = DIR_DATOS / "usuarios_registrados.json"
ARCHIVO_HISTORIAL = DIR_DATOS / "historial_terminados.json"
ARCHIVO_ORDENES = DIR_DATOS / "ordenes_remotas.json"
ARCHIVO_VERSIONES = DIR_DATOS / "versiones_extractor.json"
print(f"[arranque] archivos de estado en: {DIR_DATOS} ({'disco que se conserva' if DATOS_PERSISTENTES else 'se pierden al subir un zip'})", flush=True)
# (más abajo: con DATABASE_URL también se guarda en la base de datos y se lee de ahí; ver «Base de datos»)


# ─────────────────────────────────────────────────────────────
# Base de datos (Neon / PostgreSQL) -- opcional, reemplaza al Volume
# ─────────────────────────────────────────────────────────────
# Si existe la variable DATABASE_URL, el estado se guarda TAMBIÉN en la base (esquema propio «extractor», separado de las
# tablas de otros bots que usen la misma base). Sin la variable, todo sigue como antes (archivos / Volume).
# Reglas para que el modo ahorro (Serverless) de Railway funcione:
#   - Nunca queda una conexión abierta: cada operación abre y cierra la suya (una conexión abierta mantiene despierto al bot).
#   - Las escrituras van a un hilo que nace al guardar y termina solo al vaciar la cola (nada corre en segundo plano).
DATABASE_URL = (os.environ.get("DATABASE_URL") or "").strip()
ESQUEMA_DB = "extractor"
_DB = {"ok": False, "error": ""}
_DB_SIN_CARGAR = set()     # claves cuya lectura inicial falló: NO se escriben en la base (no pisar lo que no se pudo leer)
_DB_COLA = {}              # clave -> último texto JSON por guardar (si llegan varios, solo importa el último)
_DB_COLA_LOCK = threading.Lock()
_DB_HILO = None


def _db_conectar():
    import psycopg2
    return psycopg2.connect(DATABASE_URL, connect_timeout=8)


def _db_preparar():
    """Crea el esquema y la tabla si no existen. Nunca lanza: si falla, el bot sigue con archivos."""
    if not DATABASE_URL:
        return False
    try:
        con = _db_conectar()
        try:
            with con, con.cursor() as cur:
                cur.execute(f"CREATE SCHEMA IF NOT EXISTS {ESQUEMA_DB}")
                cur.execute(f"CREATE TABLE IF NOT EXISTS {ESQUEMA_DB}.estado ("
                            "clave text PRIMARY KEY, valor jsonb NOT NULL, actualizado timestamptz NOT NULL DEFAULT now())")
        finally:
            con.close()
        _DB.update(ok=True, error="")
        return True
    except Exception as e:
        _DB.update(ok=False, error=str(e)[:200])
        print(f"[base de datos] no se pudo preparar la base: {str(e)[:200]}", flush=True)
        return False


def _db_cargar(clave):
    """('ok', valor) si hay algo guardado, ('vacio', None) si la clave no existe, ('error', None) si no se pudo leer."""
    try:
        con = _db_conectar()
        try:
            with con, con.cursor() as cur:
                cur.execute(f"SELECT valor FROM {ESQUEMA_DB}.estado WHERE clave = %s", (clave,))
                fila = cur.fetchone()
        finally:
            con.close()
        return ("ok", fila[0]) if fila else ("vacio", None)
    except Exception as e:
        _DB.update(ok=False, error=str(e)[:200])
        print(f"[base de datos] no se pudo leer «{clave}»: {str(e)[:200]}", flush=True)
        return ("error", None)


def _db_guardar_texto(clave, texto):
    if clave in _DB_SIN_CARGAR:
        estado, _ = _db_cargar(clave)
        if estado == "vacio":
            _DB_SIN_CARGAR.discard(clave)          # la base sigue sin nada de esto: ya se puede escribir sin pisar nada
        else:
            print(f"[base de datos] «{clave}» no se guarda en la base: al arrancar no se pudo leer; "
                  f"reinicia el servicio para recuperarlo.", flush=True)
            return
    try:
        con = _db_conectar()
        try:
            with con, con.cursor() as cur:
                cur.execute(f"INSERT INTO {ESQUEMA_DB}.estado (clave, valor, actualizado) VALUES (%s, %s::jsonb, now()) "
                            "ON CONFLICT (clave) DO UPDATE SET valor = EXCLUDED.valor, actualizado = now()", (clave, texto))
        finally:
            con.close()
        _DB.update(ok=True, error="")
    except Exception as e:
        _DB.update(ok=False, error=str(e)[:200])
        print(f"[base de datos] no se pudo guardar «{clave}»: {str(e)[:200]}", flush=True)


def _db_vaciar_cola():
    global _DB_HILO
    while True:
        with _DB_COLA_LOCK:
            if not _DB_COLA:
                _DB_HILO = None
                return
            clave, texto = _DB_COLA.popitem()
        _db_guardar_texto(clave, texto)


def _db_encolar(clave, texto):
    """Anota el último valor de `clave` y, si no hay ya un hilo guardando, lanza uno. Es rápido: no espera a la base."""
    global _DB_HILO
    with _DB_COLA_LOCK:
        _DB_COLA[clave] = texto
        if _DB_HILO is not None:
            return
        _DB_HILO = threading.Thread(target=_db_vaciar_cola, name="guardado-db", daemon=True)
        _DB_HILO.start()


def _db_esperar(segundos=15):
    """Espera a que termine lo pendiente (al cerrar el servicio y en las pruebas)."""
    hilo = _DB_HILO
    if hilo is not None:
        hilo.join(segundos)
    if _DB_COLA:
        _db_vaciar_cola()


atexit.register(_db_esperar)


def _estado_base_de_datos():
    if not DATABASE_URL:
        return "no configurada"
    return "conectada" if _DB["ok"] else "con error"


def _escribir_json(ruta, objeto, **kw):
    """Guarda en un archivo temporal y lo cambia de golpe: un corte a mitad no deja el archivo dañado.
    Con DATABASE_URL, además deja el mismo contenido en la base (esquema «extractor»), sin hacer esperar a quien guarda."""
    if DATABASE_URL:
        _db_encolar(Path(ruta).stem, json.dumps(objeto, ensure_ascii=False))
    tmp = Path(str(ruta) + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(objeto, f, ensure_ascii=False, **kw)
        os.replace(tmp, ruta)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _leer_guardado(ruta):
    """Lee un estado guardado: de la base si está configurada y tiene algo; si no, del archivo. None si no hay nada.
    Si la base está configurada pero no se pudo leer, usa el archivo y NO escribirá esa clave en la base."""
    if DATABASE_URL:
        clave = Path(ruta).stem
        # Si la base ya falló en este arranque, no se insiste con cada archivo (cada intento espera varios segundos).
        estado, valor = _db_cargar(clave) if _DB["ok"] else ("error", None)
        if estado == "ok":
            return valor
        if estado == "error":
            _DB_SIN_CARGAR.add(clave)
    ruta = Path(ruta)
    if ruta.exists():
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


_db_preparar()
print(f"[arranque] base de datos: {_estado_base_de_datos()}", flush=True)


def _cargar_estado_disco():
    global LOTES
    try:
        datos = _leer_guardado(ARCHIVO_ESTADO)
        if datos is not None:
            LOTES.update(datos)
            print(f"[arranque] {len(LOTES)} lote(s) recuperados de estado_lotes.json", flush=True)
    except Exception as e:
        print(f"[arranque] no se pudo leer estado_lotes.json: {e}", flush=True)


def _guardar_estado_disco():
    try:
        _escribir_json(ARCHIVO_ESTADO, LOTES, indent=2)
    except Exception as e:
        print(f"[estado] no se pudo guardar estado_lotes.json: {e}", flush=True)


def _cargar_usuarios_disco():
    global USUARIOS_REGISTRADOS
    try:
        datos = _leer_guardado(ARCHIVO_USUARIOS)
        if datos is not None:
            USUARIOS_REGISTRADOS.update(datos)
            print(f"[arranque] {len(USUARIOS_REGISTRADOS)} usuario(s) registrados recuperados", flush=True)
    except Exception as e:
        print(f"[arranque] no se pudo leer usuarios_registrados.json: {e}", flush=True)


def _guardar_usuarios_disco():
    try:
        _escribir_json(ARCHIVO_USUARIOS, sorted(USUARIOS_REGISTRADOS), indent=2)
    except Exception as e:
        print(f"[estado] no se pudo guardar usuarios_registrados.json: {e}", flush=True)


def _cargar_historial_disco():
    global HISTORIAL_TERMINADOS
    try:
        datos = _leer_guardado(ARCHIVO_HISTORIAL)
        if datos is not None:
            HISTORIAL_TERMINADOS.extend(datos)
            print(f"[arranque] {len(HISTORIAL_TERMINADOS)} entrada(s) de historial recuperadas", flush=True)
    except Exception as e:
        print(f"[arranque] no se pudo leer historial_terminados.json: {e}", flush=True)


def _guardar_historial_disco():
    try:
        _escribir_json(ARCHIVO_HISTORIAL, HISTORIAL_TERMINADOS[-MAX_HISTORIAL:], indent=2)
    except Exception as e:
        print(f"[estado] no se pudo guardar historial_terminados.json: {e}", flush=True)


def _registrar_en_historial(clave_lote, datos):
    """Se llama cada vez que llega un aviso 'terminado' -- agrega una
    entrada NUEVA al historial (nunca sobreescribe una anterior), para
    que /resumen pueda contar correctamente aunque el mismo lote se
    haya corrido más de una vez en el día."""
    ahora = _ahora_colombia()
    entrada = {
        "clave_lote": clave_lote,
        "fecha": ahora.strftime("%Y-%m-%d"),
        "hora": ahora.strftime("%H:%M:%S"),
        "fuente": datos.get("fuente", "?"),
        "usuario": datos.get("usuario", "?"),
        "servidor": datos.get("servidor", "?"),
        "empresa": datos.get("empresa", "?"),
        "stats": datos.get("stats", {}),
        "detenido": bool(datos.get("detenido")),
        "error_general": datos.get("error_general"),
    }
    with LOCK:
        HISTORIAL_TERMINADOS.append(entrada)
        del HISTORIAL_TERMINADOS[:-MAX_HISTORIAL]  # recorta por si acaso, aunque _guardar_historial_disco ya lo hace al guardar
        _guardar_historial_disco()


def _registrar_usuario(chat_id):
    """Agrega un chat_id a la lista de registrados (si no estaba ya) y
    lo persiste a disco. Devuelve True si era NUEVO (para poder avisarle
    distinto la primera vez, si se quisiera)."""
    chat_id = str(chat_id)
    with LOCK:
        es_nuevo = chat_id not in USUARIOS_REGISTRADOS
        USUARIOS_REGISTRADOS.add(chat_id)
        if es_nuevo:
            _guardar_usuarios_disco()
    return es_nuevo


_cargar_estado_disco()
_cargar_usuarios_disco()
_cargar_historial_disco()
# Compatibilidad hacia atrás: si TELEGRAM_CHAT_ID sigue configurado (el
# valor fijo de antes), se registra también como un usuario más -- así
# quien ya lo tenía puesto no deja de recibir avisos de un día para otro
# solo por este cambio, mientras las demás personas usan /start.
if TELEGRAM_CHAT_ID:
    _registrar_usuario(TELEGRAM_CHAT_ID)


# ─────────────────────────────────────────────────────────────
# Utilidades para hablar con la API de Telegram
# ─────────────────────────────────────────────────────────────
def _enviar_mensaje(chat_id, texto: str, botones=None):
    """Manda un mensaje a UN chat específico -- se usa para responder
    preguntas (siempre al chat_id de quien preguntó, nunca a uno fijo).
    `botones` es una lista de (texto_boton, callback_data) para armar un
    teclado inline -- se usa para el "¿cuál lote?" cuando hay varios
    activos."""
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        print("[telegram] no configurado o sin chat_id, no se puede enviar:", texto[:80], flush=True)
        return
    payload = {
        "chat_id": chat_id,
        "text": texto,
        "parse_mode": "HTML",
    }
    if botones:
        payload["reply_markup"] = json.dumps({
            "inline_keyboard": [[{"text": t, "callback_data": d}] for t, d in botones]
        })
    try:
        req_lib.post(f"{API_TELEGRAM}/sendMessage", json=payload, timeout=10)
    except Exception as e:
        print(f"[telegram] error enviando mensaje a {chat_id}: {e}", flush=True)


def _enviar_a_todos(texto: str):
    """Manda un mensaje AUTOMÁTICO a TODOS los chat_id registrados
    (cualquier persona que haya escrito al bot al menos una vez:
    /start, /estado, etc.). Si no hay nadie registrado, no hace nada."""
    if not TELEGRAM_BOT_TOKEN:
        print("[telegram] no configurado, no se puede enviar a nadie:", texto[:80], flush=True)
        return
    with LOCK:
        destinatarios = list(USUARIOS_REGISTRADOS)
    if not destinatarios:
        print("[telegram] nadie registrado todavía -- aviso no enviado a nadie. "
              "Que cada persona escriba /start o cualquier mensaje al bot.", flush=True)
        return
    print(f"[telegram] enviando aviso automático a {len(destinatarios)} usuario(s)", flush=True)
    for chat_id in destinatarios:
        _enviar_mensaje(chat_id, texto)


def _enviar_foto(chat_id, contenido_bytes: bytes, texto_pie: str = ""):
    """Manda la tarjeta de estado como foto PNG (sendPhoto)."""
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        return
    try:
        req_lib.post(
            f"{API_TELEGRAM}/sendPhoto",
            data={"chat_id": chat_id, "caption": texto_pie, "parse_mode": "HTML"},
            files={"photo": ("estado.png", contenido_bytes, "image/png")},
            timeout=20,
        )
    except Exception as e:
        print(f"[telegram] error enviando foto a {chat_id}: {e}", flush=True)


def _enviar_documento(chat_id, nombre_archivo: str, contenido_bytes: bytes, texto_pie: str = ""):
    """Manda un archivo (ej. el Excel de errores) a UN chat, vía
    sendDocument de Telegram -- a diferencia de sendMessage, este
    endpoint necesita multipart/form-data (el archivo va como
    'files', no como json)."""
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        return
    try:
        req_lib.post(
            f"{API_TELEGRAM}/sendDocument",
            data={"chat_id": chat_id, "caption": texto_pie, "parse_mode": "HTML"},
            files={"document": (nombre_archivo, contenido_bytes)},
            timeout=20,
        )
    except Exception as e:
        print(f"[telegram] error enviando documento a {chat_id}: {e}", flush=True)


def _enviar_documento_a_todos(nombre_archivo: str, contenido_bytes: bytes, texto_pie: str = ""):
    """Igual que _enviar_a_todos, pero mandando un ARCHIVO (ej. el Excel
    de errores) en vez de solo texto -- a todos los chat_id registrados."""
    if not TELEGRAM_BOT_TOKEN:
        return
    with LOCK:
        destinatarios = list(USUARIOS_REGISTRADOS)
    if not destinatarios:
        return
    for chat_id in destinatarios:
        _enviar_documento(chat_id, nombre_archivo, contenido_bytes, texto_pie)


def _responder_callback(callback_query_id: str):
    """Le dice a Telegram 'ya procesé el clic del botón' -- sin esto,
    el botón se queda con el relojito de 'cargando' en el celular."""
    try:
        req_lib.post(f"{API_TELEGRAM}/answerCallbackQuery",
                      json={"callback_query_id": callback_query_id}, timeout=5)
    except Exception:
        pass


def _configurar_comandos():
    """Le dice a Telegram qué comandos mostrar como sugerencia cuando el
    usuario escribe "/" en el chat -- puramente cosmético/de usabilidad,
    no cambia qué es capaz de responder el bot (eso lo decide
    `_es_pregunta_de_estado` más abajo)."""
    if not TELEGRAM_BOT_TOKEN:
        return
    comandos = [
        {"command": "estado", "description": "Ver cómo va el proceso ahora mismo"},
        {"command": "imagen", "description": "Una imagen con la barra de progreso del lote"},
        {"command": "resumen", "description": "Balance de todos los lotes terminados hoy"},
        {"command": "quien", "description": "Qué PCs tienen un proceso activo ahora"},
        {"command": "eliminar", "description": "Borrar de la lista un lote ya terminado"},
        {"command": "detener", "description": "Detener un lote en proceso (pide contraseña)"},
        {"command": "reanudar", "description": "Reanudar un lote detenido (pide contraseña)"},
        {"command": "reiniciar", "description": "Detener y reanudar un lote (pide contraseña)"},
        {"command": "help", "description": "Ver qué le puedes preguntar a este bot"},
    ]
    try:
        req_lib.post(f"{API_TELEGRAM}/setMyCommands", json={"commands": comandos}, timeout=10)
    except Exception as e:
        print(f"[telegram] no se pudo configurar el menú de comandos: {e}", flush=True)


# Palabras sueltas que, en cualquier combinación dentro del mensaje,
# hacen que se interprete como "pregunta por el estado" -- SIN llegar a
# ser interpretación de lenguaje natural real: es una lista fija de
# palabras clave, revisada con un chequeo simple de texto. Si el
# mensaje no contiene ninguna de estas, cae al mensaje de "no entendí".
_PALABRAS_CLAVE_ESTADO = (
    "estado", "avance", "proceso", "procesos", "progreso",
    "como vas", "cómo vas", "como va", "cómo va", "que tal", "qué tal",
    "listo", "termino", "terminó", "llevas", "cuanto va", "cuánto va",
)

# ─────────────────────────────────────────────────────────────
# Router de intenciones -- reconoce preguntas NATURALES, no solo
# comandos exactos tipo /estado. Cada intención tiene su propia lista
# de palabras/frases -- si el mensaje contiene cualquiera de ellas
# (o es el comando exacto), se dispara esa intención. Intencionalmente
# simple (no es IA/NLP real, solo coincidencia de texto) -- pero cubre
# bastante bien cómo la gente realmente pregunta en el día a día, sin
# tener que acordarse de comandos exactos.
# ─────────────────────────────────────────────────────────────
_PALABRAS_CLAVE_RESUMEN = (
    "resumen", "resumen del dia", "resumen del día", "como fue el dia",
    "cómo fue el día", "como nos fue", "cómo nos fue", "balance del dia",
    "balance del día", "total de hoy", "cuantos lotes", "cuántos lotes",
)
_PALABRAS_CLAVE_QUIEN = (
    "/quien", "/quién", "/fuentes",
    "quien esta", "quién está", "quien está", "quién esta",
    "quien trabaja", "quién trabaja", "quienes estan", "quiénes están",
    "que pc", "qué pc", "cuales pc", "cuáles pc", "fuentes activas",
)
_PALABRAS_CLAVE_ELIMINAR = ("/eliminar", "/borrar", "/limpiar", "borra el lote", "elimina el lote", "quita el lote")
_PALABRAS_CLAVE_IMAGEN = (
    "/imagen", "/foto", "manda una imagen", "mandame una imagen", "mándame una imagen",
    "manda una foto", "mandame una foto", "mándame una foto", "como se ve", "cómo se ve",
    "muestrame", "muéstrame", "mandame el avance en imagen", "una imagen de como va",
)
_PALABRAS_CLAVE_AYUDA = ("/start", "/help", "/ayuda", "ayuda", "que puedes hacer", "qué puedes hacer", "que me puedes decir")


def _coincide_alguna(texto, lista):
    return any(palabra in texto for palabra in lista)


def _es_pregunta_de_estado(texto: str) -> bool:
    """True si el texto (ya en minúsculas) parece estar preguntando por
    el avance -- ya sea el comando exacto /estado, o cualquier mensaje
    que contenga alguna de las palabras clave de arriba."""
    if texto in ("/estado",):
        return True
    return _coincide_alguna(texto, _PALABRAS_CLAVE_ESTADO)


# ─────────────────────────────────────────────────────────────
# Imagen tipo dashboard del estado de un lote (no es una captura de
# pantalla del Extractor -- eso no es posible desde aquí, este bot no
# tiene ningún acceso a la pantalla de la PC donde corre el Extractor.
# Es un GRÁFICO generado con los mismos datos que ya se muestran en
# texto: barra de progreso, OK/Error, tiempo estimado.
# ─────────────────────────────────────────────────────────────
_CARPETA_FUENTES = Path(__file__).resolve().parent / "fuentes"
_CARPETA_STATIC = Path(__file__).resolve().parent / "static"
_LOGO_CACHE = None


def _logo_sin_fondo(logo):
    """El PNG del logo trae un fondo casi blanco propio: se vuelve transparente (solo el que toca el borde, no el
    blanco de adentro del dibujo) para que sobre la tarjeta no se note un cuadrito."""
    try:
        marca = (255, 0, 255)
        rgb = logo.convert("RGB")
        w, h = rgb.size
        for punto in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
            ImageDraw.floodfill(rgb, punto, marca, thresh=14)
        alfa = Image.new("L", (w, h), 255)
        px_rgb, px_a = rgb.load(), alfa.load()
        for y in range(h):
            for x in range(w):
                if px_rgb[x, y] == marca:
                    px_a[x, y] = 0
        logo.putalpha(alfa)
    except Exception as e:
        print(f"[telegram] no se pudo quitar el fondo del logo: {e}", flush=True)
    return logo


def _cargar_logo(alto_px=150):
    """Logo oficial del Extractor (PNG). Se redimensiona manteniendo proporción."""
    global _LOGO_CACHE
    ruta = _CARPETA_STATIC / "logo_extractor.png"
    if not ruta.exists():
        return None
    try:
        if _LOGO_CACHE is None:
            _LOGO_CACHE = _logo_sin_fondo(Image.open(ruta).convert("RGBA"))
        logo = _LOGO_CACHE.copy()
        w, h = logo.size
        if h <= 0:
            return None
        nuevo_h = alto_px
        nuevo_w = max(1, int(w * (nuevo_h / h)))
        # LANCZOS = buena calidad al reducir
        return logo.resize((nuevo_w, nuevo_h), Image.Resampling.LANCZOS)
    except Exception as e:
        print(f"[telegram] no se pudo cargar logo: {e}", flush=True)
        return None


def _cargar_fuente(tamano, negrita=False):
    """Usa las fuentes Liberation Sans empaquetadas DENTRO del proyecto
    (no depende de qué fuentes tenga instaladas el contenedor de
    Railway, que pueden ser distintas a las de un entorno de pruebas) --
    y soportan tildes/ñ correctamente, a diferencia de la fuente interna
    por defecto de Pillow."""
    nombre = "LiberationSans-Bold.ttf" if negrita else "LiberationSans-Regular.ttf"
    ruta = _CARPETA_FUENTES / nombre
    try:
        return ImageFont.truetype(str(ruta), tamano)
    except Exception:
        return ImageFont.load_default()  # respaldo, por si el archivo no está disponible por algún motivo


def _dibujar_robot(draw, ox, oy, escala=1.0, modo="loading", fase=0.0):
    """Dibuja el robotsito del Extractor (formas simples, mismos colores).
    modo: idle | loading | done | error → color de ojos/antena.
    fase: 0..1 para animación (flotación y brillo de ojos)."""
    import math
    # Flotación vertical suave
    oy = oy + int(3 * math.sin(fase * 2 * math.pi))
    colores = {
        "idle":    ((99, 102, 241), (29, 78, 216)),
        "loading": ((16, 185, 129), (5, 150, 105)),
        "done":    ((16, 185, 129), (5, 150, 105)),
        "error":   ((239, 68, 68), (220, 38, 38)),
    }
    ojo, pupila = colores.get(modo, colores["loading"])
    # En loading: ojitos fijos en verde (solo flota el cuerpo)
    if modo == "loading":
        ojo = (16, 185, 129)
        pupila = (5, 150, 105)
    cuerpo = (55, 48, 163)      # #3730a3
    cuerpo_borde = (67, 56, 202)
    oscuro = (30, 27, 75)       # #1e1b4b
    oreja = (49, 46, 129)

    def s(v):
        return int(v * escala)

    def rr(x, y, w, h, rad, fill, outline=None):
        draw.rounded_rectangle(
            [ox + s(x), oy + s(y), ox + s(x + w), oy + s(y + h)],
            radius=max(1, s(rad)), fill=fill, outline=outline,
        )

    def cir(cx, cy, r, fill):
        draw.ellipse(
            [ox + s(cx - r), oy + s(cy - r), ox + s(cx + r), oy + s(cy + r)],
            fill=fill,
        )

    # Antena
    draw.line([ox + s(60), oy + s(22), ox + s(60), oy + s(11)], fill=ojo, width=max(2, s(3)))
    cir(60, 7, 5, ojo)
    # Cabeza
    rr(29, 22, 62, 44, 11, cuerpo, cuerpo_borde)
    rr(20, 30, 10, 20, 5, oreja, cuerpo_borde)
    rr(90, 30, 10, 20, 5, oreja, cuerpo_borde)
    # Visor + ojos
    rr(37, 31, 46, 22, 7, oscuro)
    cir(49, 42, 5.5, ojo)
    cir(71, 42, 5.5, ojo)
    cir(49, 42, 2.8, pupila)
    cir(71, 42, 2.8, pupila)
    cir(51, 40, 1.2, (255, 255, 255))
    cir(73, 40, 1.2, (255, 255, 255))
    # Boca / rejilla
    rr(44, 55, 32, 7, 3, oscuro)
    # Cuello
    rr(50, 66, 20, 12, 5, oreja)
    # Cuerpo
    rr(17, 78, 86, 56, 11, cuerpo, cuerpo_borde)
    rr(27, 86, 66, 40, 7, oscuro)
    # Luces del pecho
    for lx in (42, 60, 78):
        cir(lx, 106, 3.5, ojo)
    # Brazos
    rr(5, 90, 12, 28, 5, oreja)
    rr(103, 90, 12, 28, 5, oreja)
    # Piernas
    rr(35, 134, 18, 17, 5, oreja)
    rr(67, 134, 18, 17, 5, oreja)
    rr(32, 147, 23, 9, 4, cuerpo_borde)
    rr(65, 147, 23, 9, 4, cuerpo_borde)


def _formatear_duracion(segundos):
    segundos = max(0, int(segundos))
    h, resto = divmod(segundos, 3600)
    m, s = divmod(resto, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _formatear_hms(segundos):
    """Siempre HH:MM:SS (así se ve en la pantalla del Extractor)."""
    segundos = max(0, int(segundos))
    h, resto = divmod(segundos, 3600)
    m, s = divmod(resto, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _curva(p0, p1, p2, p3, pasos=36):
    """Puntos de una curva suave (Bézier) para dibujar las ondas decorativas."""
    pts = []
    for i in range(pasos + 1):
        t = i / pasos
        u = 1 - t
        pts.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return pts


def _onda(tam, puntos, color, alfa_max, hacia="der", x_ini=0.0, x_fin=1.0):
    """Capa RGBA con una onda de color que se va aclarando hacia un lado (degradado), como las de la pantalla."""
    from PIL import ImageChops
    w, h = tam
    forma = Image.new("L", tam, 0)
    ImageDraw.Draw(forma).polygon(puntos, fill=255)
    grad = Image.linear_gradient("L").rotate(90, expand=True).resize(tam)    # 0..255 de izquierda a derecha
    if hacia == "izq":
        grad = grad.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    grad = grad.point(lambda v: int(alfa_max * min(1.0, max(0.0, (v / 255 - x_ini) / max(0.01, x_fin - x_ini)))))
    capa = Image.new("RGBA", tam, color + (0,))
    capa.putalpha(ImageChops.multiply(forma, grad))
    return capa


def _generar_imagen_estado(clave_lote: str):
    """Tarjeta de /imagen (PNG), igual a la pantalla del Extractor: logo grande, título en verde, «EMPRESA · Servidor · N Casos»,
    tres tarjetas TOTAL/OK/ERROR, progreso con el porcentaje grande, y abajo la franja «Transcurrido | Tiempo restante». Lleva las
    ondas verdes de las esquinas. Se dibuja al doble de tamaño y se reduce, para que los bordes salgan finos en Telegram."""
    import math
    info = LOTES.get(clave_lote)
    if not info:
        return None

    stats = info.get("stats", {})
    total = stats.get("total", 0)
    ok = stats.get("ok", 0)
    err = stats.get("err", 0)
    procesados = ok + err
    pct = (procesados / total * 100) if total else 0
    evento = info.get("evento")
    terminado = evento == "terminado"

    inicio = info.get("_inicio_timestamp")
    if inicio and terminado and info.get("_timestamp"):
        transcurrido = max(0, info["_timestamp"] - inicio)     # ya terminó: el tiempo queda fijo, no sigue contando
    else:
        transcurrido = (time.time() - inicio) if inicio else 0

    restante_txt = "calculando…"
    if inicio and total and procesados >= 1 and transcurrido >= 5:
        restantes = max(total - procesados, 0)
        restante_txt = "~" + _formatear_hms(restantes / (procesados / transcurrido)) if restantes else "00:00:00"

    c_verde_titulo = (22, 148, 52)
    if terminado:
        if info.get("detenido"):
            titulo, c_titulo = "Detenido por el usuario", (217, 119, 6)
        elif info.get("error_general"):
            titulo, c_titulo = "Terminó con error", (185, 28, 28)
        else:
            titulo, c_titulo = "Proceso finalizado", c_verde_titulo
    else:
        titulo, c_titulo = "Buscando documentos…", c_verde_titulo

    S = 2  # factor de dibujo (se reduce al final)
    ancho, alto = 1100, 495
    fondo = (240, 246, 253)
    img = Image.new("RGB", (ancho * S, alto * S), fondo)
    d = ImageDraw.Draw(img)

    def fuente(tam, negrita=False):
        return _cargar_fuente(int(tam * S), negrita=negrita)

    def texto(x, y, t, f, color, alin="i"):
        w = d.textlength(t, font=f)
        d.text((x * S - (w if alin == "d" else w / 2 if alin == "c" else 0), y * S), t, font=f, fill=color)

    def caja(x0, y0, x1, y1, radio, **kw):
        d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], radius=radio * S, **kw)

    c_navy, c_tenue, c_muy_tenue = (21, 36, 84), (100, 116, 139), (148, 163, 184)

    # Tarjeta blanca con sombra suave
    from PIL import ImageFilter
    sombra = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sombra).rounded_rectangle([20 * S, 24 * S, (ancho - 20) * S, (alto - 12) * S], radius=30 * S, fill=(40, 70, 120, 55))
    img.paste(sombra.filter(ImageFilter.GaussianBlur(10 * S)), (0, 0), sombra.filter(ImageFilter.GaussianBlur(10 * S)))
    cx0, cy0, cx1, cy1 = 18, 16, ancho - 18, alto - 22
    caja(cx0, cy0, cx1, cy1, 30, fill=(255, 255, 255), outline=(222, 231, 243), width=S)

    # Ondas verdes (arriba a la derecha, abajo a la derecha), recortadas a la tarjeta
    W, H = (cx1 - cx0) * S, (cy1 - cy0) * S
    ondas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    def P(fx, fy):
        return (fx * W, fy * H)
    arriba1 = [P(0.60, 0)] + _curva(P(0.60, 0), P(0.72, 0.02), P(0.90, 0.08), P(1.0, 0.20)) + [P(1.0, 0)]
    arriba2 = [P(0.80, 0)] + _curva(P(0.80, 0), P(0.88, 0.03), P(0.95, 0.07), P(1.0, 0.13)) + [P(1.0, 0)]
    abajo_azul = [P(0.40, 1.0)] + _curva(P(0.40, 1.0), P(0.62, 0.99), P(0.85, 0.93), P(1.0, 0.80)) + [P(1.0, 1.0)]
    abajo_verde = [P(0.72, 1.0)] + _curva(P(0.72, 1.0), P(0.84, 0.97), P(0.93, 0.88), P(1.0, 0.74)) + [P(1.0, 1.0)]
    for capa in (_onda((W, H), arriba1, (74, 222, 128), 120, "der", 0.58, 1.0),
                 _onda((W, H), arriba2, (22, 163, 74), 215, "der", 0.78, 1.0),
                 _onda((W, H), abajo_azul, (147, 197, 253), 135, "der", 0.40, 1.0),
                 _onda((W, H), abajo_verde, (34, 197, 94), 190, "der", 0.72, 1.0)):
        ondas = Image.alpha_composite(ondas, capa)
    mascara = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mascara).rounded_rectangle([0, 0, W - 1, H - 1], radius=30 * S, fill=255)
    from PIL import ImageChops
    ondas.putalpha(ImageChops.multiply(ondas.getchannel("A"), mascara))
    img.paste(ondas, (cx0 * S, cy0 * S), ondas)
    caja(cx0, cy0, cx1, cy1, 30, outline=(222, 231, 243), width=S)

    # Izquierda: logo grande, título y datos del lote
    logo = _cargar_logo(alto_px=168 * S)
    if logo is not None:
        img.paste(logo, (46 * S, 54 * S), logo)
    x_txt = 232
    texto(x_txt, 76, titulo, fuente(25, True), c_titulo)
    etiqueta = f"{info.get('empresa') or '?'} · {info.get('servidor') or '?'} · {info.get('total_casos') or total or '?'} Casos"
    texto(x_txt, 114, etiqueta, fuente(23, True), c_navy)
    sub = f"Fuente: {info.get('fuente') or '?'}" + (f"  ·  {info['empresa']}" if info.get("empresa") else "")
    texto(x_txt, 154, sub, fuente(19), c_tenue)
    if info.get("version"):
        texto(x_txt, 187, f"Extractor v{info['version']}", fuente(19), c_tenue)

    # Derecha: TOTAL / OK / ERROR, con degradado suave y la línea de color arriba
    ancho_t, hueco, alto_t, y_t = 164, 12, 130, 60
    x_t = (ancho - 29) - (3 * ancho_t + 2 * hueco)
    for i, (rotulo, valor, c_arr, c_aba, c_linea, c_num, c_rot) in enumerate([
        ("TOTAL", str(total), (226, 238, 255), (206, 225, 252), (59, 130, 246), (28, 62, 148), (21, 36, 84)),
        ("OK", str(ok), (226, 250, 233), (204, 244, 217), (34, 197, 94), (21, 128, 61), (21, 128, 61)),
        ("ERROR", str(err), (255, 232, 232), (253, 212, 212), (239, 68, 68), (185, 28, 28), (92, 64, 82)),
    ]):
        x = x_t + i * (ancho_t + hueco)
        caja(x, y_t, x + ancho_t, y_t + alto_t, 20, fill=c_linea)
        # degradado vertical dentro de la tarjeta (debajo de la línea de color)
        tarj = Image.new("RGB", (ancho_t * S, (alto_t - 5) * S))
        td = ImageDraw.Draw(tarj)
        for yy in range(tarj.size[1]):
            f = yy / max(1, tarj.size[1] - 1)
            td.line([(0, yy), (tarj.size[0], yy)], fill=tuple(int(a + (b - a) * f) for a, b in zip(c_arr, c_aba)))
        m = Image.new("L", tarj.size, 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, tarj.size[0] - 1, tarj.size[1] - 1], radius=20 * S, fill=255)
        img.paste(tarj, (x * S, (y_t + 5) * S), m)
        texto(x + ancho_t / 2, y_t + 22, valor, fuente(49, True), c_num, "c")
        texto(x + ancho_t / 2, y_t + 92, rotulo, fuente(18, True), c_rot, "c")

    # Progreso
    y = 246
    texto(60, y + 2, "PROGRESO", fuente(18, True), (82, 96, 125))
    texto(ancho - 60, y - 20, f"{pct:.0f}%", fuente(37, True), (21, 140, 61), "d")
    bx0, bx1, by0, by1 = 60, ancho - 60, y + 32, y + 58
    caja(bx0, by0, bx1, by1, 13, fill=(214, 228, 250))
    if total and procesados > 0:
        span = bx1 - bx0
        w_ok = max(26, int(span * ok / total)) if ok else 0
        w_err = max(14, int(span * err / total)) if err else 0

        def relleno(x0, x1, c_izq, c_der, esq):
            """Barra con degradado de izquierda a derecha y puntas redondeadas."""
            ancho_px, alto_px = int((x1 - x0) * S), int((by1 - by0) * S)
            grad = Image.new("RGB", (ancho_px, alto_px))
            gd = ImageDraw.Draw(grad)
            for xx in range(ancho_px):
                f = xx / max(1, ancho_px - 1)
                gd.line([(xx, 0), (xx, alto_px)], fill=tuple(int(a + (b - a) * f) for a, b in zip(c_izq, c_der)))
            msk = Image.new("L", (ancho_px, alto_px), 0)
            ImageDraw.Draw(msk).rounded_rectangle([0, 0, ancho_px - 1, alto_px - 1], radius=alto_px // 2 - 2, fill=255, corners=esq)
            img.paste(grad, (int(x0 * S), int(by0 * S)), msk)

        if w_ok and w_err:
            xe = bx0 + w_ok
            relleno(bx0, xe, (22, 190, 70), (52, 211, 100), (True, False, False, True))
            relleno(xe, xe + w_err, (239, 68, 68), (248, 113, 113), (False, True, True, False))
        elif w_ok:
            relleno(bx0, bx0 + w_ok, (22, 190, 70), (52, 211, 100), (True, True, True, True))
        elif w_err:
            relleno(bx0, bx0 + w_err, (239, 68, 68), (248, 113, 113), (True, True, True, True))
    texto(60, by1 + 8, f"{procesados} / {total}", fuente(25, True), c_navy)

    # Franja de abajo: reloj «Transcurrido» | reloj de arena «Tiempo restante»
    fy0, fy1 = 356, 420
    caja(40, fy0, ancho - 40, fy1, 18, fill=(246, 249, 253), outline=(234, 240, 248), width=S)
    # reloj (círculo azul con manecillas)
    cx, cy, r = 76, (fy0 + fy1) / 2, 16
    d.ellipse([(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S], outline=(37, 99, 235), width=4 * S)
    d.line([cx * S, cy * S, cx * S, (cy - 10) * S], fill=(37, 99, 235), width=3 * S)
    d.line([cx * S, cy * S, (cx + 8) * S, (cy + 4) * S], fill=(37, 99, 235), width=3 * S)
    t1 = f"Transcurrido: {_formatear_duracion(transcurrido) if inicio else '00:00'}"
    texto(104, cy - 14, t1, fuente(21), c_navy)
    if not terminado:
        x_sep = 104 + d.textlength(t1, font=fuente(21)) / S + 22
        d.line([x_sep * S, (fy0 + 16) * S, x_sep * S, (fy1 - 16) * S], fill=(190, 200, 215), width=2 * S)
        # reloj de arena (verde)
        hx = x_sep + 38
        verde = (22, 163, 74)
        d.rectangle([(hx - 14) * S, (cy - 18) * S, (hx + 14) * S, (cy - 14) * S], fill=verde)
        d.rectangle([(hx - 14) * S, (cy + 14) * S, (hx + 14) * S, (cy + 18) * S], fill=verde)
        d.polygon([((hx - 11) * S, (cy - 14) * S), ((hx + 11) * S, (cy - 14) * S), (hx * S, cy * S)], outline=verde, fill=(220, 252, 231))
        d.polygon([(hx * S, cy * S), ((hx + 11) * S, (cy + 14) * S), ((hx - 11) * S, (cy + 14) * S)], fill=verde)
        texto(hx + 24, cy - 14, f"Tiempo restante: {restante_txt}", fuente(21), c_navy)
    if info.get("_ultima_actualizacion"):
        texto(60, alto - 66, f"Última actualización: {info['_ultima_actualizacion']}", fuente(12), c_muy_tenue)

    img = img.resize((ancho, alto), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    img.save(buffer, format="PNG", compress_level=3)
    return buffer.getvalue()


def _texto_tiempo_estimado(info: dict) -> str:
    """Calcula hace cuánto empezó el lote y, con la velocidad real
    observada hasta ahora (procesados / tiempo transcurrido), estima
    cuánto falta para terminar -- NUNCA inventa un número si no hay
    suficiente información todavía (ej. recién empezó, o no se ha
    procesado ni 1 caso), para no mostrar una estimación engañosa."""
    inicio = info.get("_inicio_timestamp")
    stats = info.get("stats", {})
    total = stats.get("total", 0)
    procesados = stats.get("ok", 0) + stats.get("err", 0)
    if not inicio or not total or procesados < 1:
        return ""  # sin datos suficientes todavía para estimar nada serio

    transcurrido_seg = time.time() - inicio
    if transcurrido_seg < 5:
        return ""  # demasiado pronto -- cualquier estimación con <5s sería puro ruido

    velocidad = procesados / transcurrido_seg  # casos por segundo
    restantes = max(total - procesados, 0)
    if restantes == 0 or velocidad <= 0:
        return ""

    eta_seg = restantes / velocidad

    def _formatear(segundos):
        segundos = int(segundos)
        horas, resto = divmod(segundos, 3600)
        minutos, _ = divmod(resto, 60)
        if horas > 0:
            return f"{horas}h {minutos}min"
        if minutos > 0:
            return f"{minutos} min"
        return "menos de 1 min"

    return (
        f"Llevan {_formatear(transcurrido_seg)} corriendo · "
        f"Estimado para terminar: ~{_formatear(eta_seg)} más"
    )


# ─────────────────────────────────────────────────────────────
# Armar el texto de estado de un lote
# ─────────────────────────────────────────────────────────────
def _etiqueta_lote(info: dict) -> str:
    """Ej: 'CM · Baru · 200 casos' -- lo que se ve en los botones y en
    los mensajes, para identificar de cuál lote se está hablando."""
    empresa = info.get("empresa") or "?"
    servidor = info.get("servidor") or "?"
    total = info.get("total_casos") or info.get("stats", {}).get("total") or "?"
    return f"{empresa} · {servidor} · {total} casos"


def _texto_estado(clave_lote: str) -> str:
    info = LOTES.get(clave_lote)
    if not info:
        return "No tengo información de ese lote."

    stats = info.get("stats", {})
    total = stats.get("total", 0)
    ok = stats.get("ok", 0)
    err = stats.get("err", 0)
    procesados = ok + err
    pct = round(procesados / total * 100, 1) if total else 0

    lineas = [
        f"<b>{_etiqueta_lote(info)}</b>",
        f"Fuente: {info.get('fuente', '?')}",
        f"Usuario: {info.get('usuario', '?')}",
        "",
    ]
    if info.get("evento") == "terminado":
        if info.get("detenido"):
            lineas.append("⏸ <b>Detenido por el usuario</b>")
        elif info.get("error_general"):
            lineas.append(f"⚠️ <b>Terminó con error:</b> {info['error_general']}")
        else:
            lineas.append("✅ <b>Terminado</b>")
    else:
        lineas.append("🔄 <b>En proceso</b>")

    lineas.append(f"Avance: {procesados} / {total} ({pct}%)")
    lineas.append(f"OK: {ok} · Error: {err}")
    if info.get("version"):
        publicada = _ULTIMA_PUBLICADA["version"]
        atrasada = (publicada and _version_tupla(info["version"]) is not None
                    and _version_tupla(info["version"]) < (_version_tupla(publicada) or (0, 0, 0)))
        lineas.append(f"Extractor: v{info['version']}" + (f" ⚠️ hay una más nueva (v{publicada})" if atrasada else ""))
    if info.get("modo_busqueda"):
        lineas.append(f"Búsqueda: {info['modo_busqueda']}")
    if info.get("evento") == "terminado" and (info.get("sin_descargar") or info.get("incompletos_maestro")):
        lineas.append(
            f"Para reintentar: {info.get('sin_descargar', 0)} sin descargar nada · "
            f"{info.get('incompletos_maestro', 0)} incompletos con maestro en otra empresa"
        )
    if info.get("evento") != "terminado":
        texto_eta = _texto_tiempo_estimado(info)
        if texto_eta:
            lineas.append(texto_eta)
    ultima = info.get("_ultima_actualizacion")
    if ultima:
        lineas.append(f"\n<i>Última actualización: {ultima}</i>")
    return "\n".join(lineas)


def _lotes_terminados_recientes(horas=48):
    """Igual que `_lotes_activos_recientes`, pero solo los que YA
    terminaron (evento == "terminado") -- se usa para /eliminar, porque
    a propósito NO se permite borrar un lote que sigue "en proceso" (si
    de verdad se quedó atascado, lo correcto es revisarlo en el
    Extractor, no simplemente esconderlo del bot)."""
    ahora = time.time()
    terminados = {}
    for clave, info in LOTES.items():
        ts = info.get("_timestamp", 0)
        if ahora - ts <= horas * 3600 and info.get("evento") == "terminado":
            terminados[clave] = info
    return terminados


def _lotes_activos_recientes(horas=48):
    """Lotes de los que se tiene noticia en las últimas N horas -- para
    no ofrecer para siempre un lote de hace 2 semanas que ya nadie
    recuerda."""
    ahora = time.time()
    activos = {}
    for clave, info in LOTES.items():
        ts = info.get("_timestamp", 0)
        if ahora - ts <= horas * 3600:
            activos[clave] = info
    return activos


def _revisar_lotes_atascados():
    """Revisa TODOS los lotes que siguen 'en proceso' (no terminados) y
    avisa si alguno lleva más de UMBRAL_ATASCADO_MINUTOS sin reportar
    ningún avance -- señal de que probablemente se congeló.

    IMPORTANTE sobre cuándo se llama esto: Railway puede DORMIR este
    servicio cuando no hay tráfico (sleepApplication=true) -- un hilo de
    fondo con un "cada N minutos" NO serviría, porque mientras el
    contenedor esté dormido, ningún hilo corre. Por eso esto se llama de
    forma OPORTUNISTA, dentro de /aviso -- cada vez que CUALQUIER
    Extractor manda un aviso (lo cual ya pasa periódicamente mientras
    algo esté corriendo), se aprovecha ese momento -- en el que el
    servicio ya está despierto de todas formas -- para revisar el
    estado de TODOS los lotes, no solo el que acaba de avisar.

    Para no mandar la misma alerta una y otra vez por el mismo lote
    atascado, se marca `_alertado_atascado` en el propio registro del
    lote -- se limpia solo cuando ese lote vuelve a mandar progreso real
    (ver recibir_aviso), así que si se destraba solo, puede volver a
    alertar si se vuelve a atascar más adelante."""
    ahora = time.time()
    con_LOCK_ya_tomado = False
    lotes_atascados = []
    with LOCK:
        for clave, info in LOTES.items():
            if info.get("evento") == "terminado":
                continue
            ts = info.get("_timestamp", 0)
            minutos_sin_noticias = (ahora - ts) / 60
            if minutos_sin_noticias >= UMBRAL_ATASCADO_MINUTOS and not info.get("_alertado_atascado"):
                info["_alertado_atascado"] = True
                lotes_atascados.append((clave, info, minutos_sin_noticias))
        if lotes_atascados:
            _guardar_estado_disco()
    for clave, info, minutos in lotes_atascados:
        _enviar_a_todos(
            f"⏱ <b>Posible lote atascado</b>\n\n"
            f"<b>{_etiqueta_lote(info)}</b>\n"
            f"Fuente: {info.get('fuente', '?')}\n\n"
            f"Lleva {minutos:.0f} minutos sin reportar ningún avance nuevo "
            f"-- si el Extractor sigue corriendo, puede valer la pena revisarlo."
        )


def _texto_quien_activo():
    """Lista las "fuentes" (PCs) con algún lote activo (no terminado)
    ahora mismo -- útil cuando trabajan varias personas y se quiere
    saber quién tiene el Extractor corriendo algo en este momento."""
    activos = _lotes_activos_recientes()
    en_proceso = {clave: info for clave, info in activos.items() if info.get("evento") != "terminado"}
    if not en_proceso:
        return "No hay ninguna fuente con un proceso activo ahora mismo."
    lineas = ["<b>🖥 Quién está trabajando ahora:</b>", ""]
    for info in en_proceso.values():
        stats = info.get("stats", {})
        total, ok, err = stats.get("total", 0), stats.get("ok", 0), stats.get("err", 0)
        procesados = ok + err
        lineas.append(
            f"• {info.get('fuente', '?')} — {_etiqueta_lote(info)} "
            f"({procesados}/{total})"
        )
    return "\n".join(lineas)


def _texto_resumen_dia(fecha_str=None):
    """Arma el texto de /resumen -- usa HISTORIAL_TERMINADOS (no LOTES),
    así cuenta bien aunque el mismo lote se haya corrido más de una vez
    en el día. `fecha_str` en formato YYYY-MM-DD; por defecto, hoy
    (hora de Colombia)."""
    fecha_str = fecha_str or _ahora_colombia().strftime("%Y-%m-%d")
    entradas_del_dia = [e for e in HISTORIAL_TERMINADOS if e.get("fecha") == fecha_str]

    if not entradas_del_dia:
        etiqueta_fecha = "hoy" if fecha_str == _ahora_colombia().strftime("%Y-%m-%d") else fecha_str
        return f"No hay ningún lote terminado registrado para {etiqueta_fecha}."

    total_casos = total_ok = total_err = 0
    detenidos = 0
    # Agrupado por servidor (ej. "Bahía: 3 lotes, 45 OK, 5 error") --
    # así, si un servidor en particular tuvo un mal día, se nota de una
    # vez sin tener que sumar a mano cada lote por separado.
    por_servidor = {}
    for e in entradas_del_dia:
        stats = e.get("stats", {})
        t, ok, err = stats.get("total", 0), stats.get("ok", 0), stats.get("err", 0)
        total_casos += t; total_ok += ok; total_err += err
        if e.get("detenido"):
            detenidos += 1
        servidor = e.get("servidor") or "?"
        acumulado = por_servidor.setdefault(servidor, {"lotes": 0, "ok": 0, "err": 0})
        acumulado["lotes"] += 1
        acumulado["ok"] += ok
        acumulado["err"] += err

    pct_error_global = (total_err / total_casos * 100) if total_casos else 0
    etiqueta_fecha = "Hoy" if fecha_str == _ahora_colombia().strftime("%Y-%m-%d") else fecha_str

    lineas = [
        f"<b>📊 Resumen — {etiqueta_fecha}</b>",
        "",
        f"Lotes terminados: {len(entradas_del_dia)}" + (f" ({detenidos} detenido(s) por el usuario)" if detenidos else ""),
        f"Casos totales: {total_casos} · OK: {total_ok} · Error: {total_err} ({pct_error_global:.0f}% de error)",
        "",
        "<b>Por servidor:</b>",
    ]
    for servidor, acc in sorted(por_servidor.items(), key=lambda kv: -kv[1]["err"]):
        pct = (acc["err"] / (acc["ok"] + acc["err"]) * 100) if (acc["ok"] + acc["err"]) else 0
        marca = " ⚠️" if pct >= UMBRAL_ERRORES_ALERTA else ""
        lineas.append(f"• {servidor}: {acc['lotes']} lote(s) — OK {acc['ok']} · Error {acc['err']}{marca}")

    return "\n".join(lineas)


# ─────────────────────────────────────────────────────────────
# Endpoint: recibe avisos del Extractor
# ─────────────────────────────────────────────────────────────
@app.route("/aviso", methods=["POST"])
def recibir_aviso():
    datos = request.get_json(silent=True) or {}

    if TELEGRAM_AVISO_TOKEN and datos.get("token") != TELEGRAM_AVISO_TOKEN:
        return jsonify({"ok": False, "error": "token inválido"}), 403

    clave_lote = datos.get("clave_lote")
    if not clave_lote:
        return jsonify({"ok": False, "error": "falta clave_lote"}), 400

    _registrar_y_avisar_pc(datos.get("fuente"), datos.get("version"))
    _disparar_revision_version()

    # Caso especial: "borrado" -- cuando alguien le da al botón "Borrar
    # progreso" en el Extractor, ese lote deja de existir DE VERDAD, no
    # es solo "otro estado más" -- por eso se ELIMINA de la lista de
    # lotes activos (en vez de actualizarlo con datos.update, que lo
    # dejaría ahí mostrando "en proceso" o "terminado" para siempre,
    # aunque ya no exista nada que consultar). Sin esto, preguntar
    # "/estado" después de borrar un progreso seguiría mostrando el
    # último dato viejo, como si el lote siguiera vivo.
    if datos.get("evento") == "borrado":
        with LOCK:
            info_borrada = LOTES.pop(clave_lote, None)
            _guardar_estado_disco()
        if info_borrada:
            _enviar_a_todos(
                f"🗑 <b>Progreso borrado</b>\n\n"
                f"<b>{_etiqueta_lote({**info_borrada, **datos})}</b>\n"
                f"Fuente: {datos.get('fuente', info_borrada.get('fuente', '?'))}\n\n"
                f"Ya no hay ningún proceso activo para este lote."
            )
        return jsonify({"ok": True})

    with LOCK:
        info = LOTES.get(clave_lote, {})
        inicio_previo = info.get("_inicio_timestamp")  # se preserva entre avisos, ver abajo
        info.update(datos)
        info["_timestamp"] = time.time()
        info["_ultima_actualizacion"] = _ahora_colombia().strftime("%Y-%m-%d %H:%M:%S")
        # "_inicio_timestamp": el momento real en que este lote empezó
        # (el PRIMER aviso que se recibió de él) -- NECESARIO para
        # calcular el tiempo estimado de finalización (velocidad =
        # procesados / tiempo transcurrido desde el inicio). Se guarda
        # UNA SOLA VEZ: si ya existía de un aviso anterior, se conserva
        # (info.update(datos) no lo toca porque el Extractor nunca manda
        # un campo con ese nombre); si no existía (este es el primer
        # aviso que se ve de este lote), se fija a ahora mismo.
        info["_inicio_timestamp"] = inicio_previo or time.time()
        # Si este lote había sido marcado como "posiblemente atascado" y
        # ahora vuelve a mandar noticias (de lo que sea: progreso o
        # terminado), se limpia esa marca -- si se vuelve a atascar más
        # adelante, puede volver a alertar.
        info.pop("_alertado_atascado", None)
        LOTES[clave_lote] = info
        _guardar_estado_disco()

    # Aviso AUTOMÁTICO al INICIAR -- todos los registrados se enteran
    # sin tener que preguntar /estado.
    if datos.get("evento") == "iniciado":
        stats = datos.get("stats", {}) or {}
        total = stats.get("total", datos.get("total_casos", "?"))
        _enviar_a_todos(
            f"▶️ <b>Lote iniciado</b>\n\n"
            f"<b>{_etiqueta_lote(info)}</b>\n"
            f"Fuente: {datos.get('fuente', info.get('fuente', '?'))}\n"
            f"Casos: {total}\n\n"
            f"Te aviso cuando termine (o si se atasca). También puedes escribir /estado."
        )

    # Avisos de sesión / token (el Extractor los manda al renovar o pausar)
    _evt_token = (datos.get("evento") or "").strip()
    if _evt_token in ("token_renovado", "token_pausa", "token_reanudado", "token_error", "token_aviso"):
        _msg = (datos.get("mensaje") or "").strip()
        _etiq = _etiqueta_lote(info) if info else (clave_lote or "—")
        _fuente = datos.get("fuente") or (info or {}).get("fuente") or "?"
        _iconos = {
            "token_renovado": "🔄",
            "token_pausa": "⏸",
            "token_reanudado": "▶",
            "token_error": "⚠️",
            "token_aviso": "⏳",
        }
        _titulos = {
            "token_renovado": "Token renovado",
            "token_pausa": "Lote en pausa (sesión)",
            "token_reanudado": "Sesión restablecida",
            "token_error": "Error al renovar token",
            "token_aviso": "Token por vencer",
        }
        _icon = _iconos.get(_evt_token, "ℹ️")
        _titulo = _titulos.get(_evt_token, "Sesión")
        if not _msg:
            _msg = _titulo
        _enviar_a_todos(
            f"{_icon} <b>{_titulo}</b>\n\n"
            f"<b>{_etiq}</b>\n"
            f"Fuente: {_fuente}\n\n"
            f"{_msg}"
        )

    # Aviso AUTOMÁTICO cuando el lote termina -- sin que el usuario
    # tenga que preguntar nada.
    if datos.get("evento") == "terminado":
        _registrar_en_historial(clave_lote, datos)
        stats = datos.get("stats", {})
        total = stats.get("total", 0)
        err = stats.get("err", 0)
        pct_error = (err / total * 100) if total else 0

        if datos.get("detenido"):
            encabezado = "⏸ <b>Lote detenido por el usuario</b>"
        elif datos.get("error_general"):
            encabezado = "🛑 <b>Lote terminó con error general</b>"
        elif pct_error >= UMBRAL_ERRORES_ALERTA:
            encabezado = f"⚠️ <b>Lote terminado — {pct_error:.0f}% de error, revisa</b>"
        else:
            encabezado = "✅ <b>Lote terminado</b>"

        _enviar_a_todos(f"{encabezado}\n\n{_texto_estado(clave_lote)}")

        # Excel de reintentos deshabilitado (no se generan ni se envían por Telegram)


    # Oportunista: ya que el servicio está despierto atendiendo este
    # aviso, se aprovecha para revisar TODOS los lotes (no solo este) en
    # busca de alguno que lleve mucho tiempo sin reportar nada.
    _revisar_lotes_atascados()

    return jsonify({"ok": True})


# ─────────────────────────────────────────────────────────────
# Endpoint: webhook de Telegram (mensajes y clics de botones)
# ─────────────────────────────────────────────────────────────
@app.route("/webhook", methods=["POST"])
def webhook_telegram():
    # Con TELEGRAM_WEBHOOK_SECRET definido, solo se aceptan mensajes que traigan el secreto que
    # Telegram adjunta (lo registra /configurar-webhook). Evita mensajes falsificados.
    if TELEGRAM_WEBHOOK_SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token") != TELEGRAM_WEBHOOK_SECRET:
        return jsonify({"ok": False, "error": "no autorizado"}), 403
    update = request.get_json(silent=True) or {}

    # Clic en un botón ("¿cuál lote?") -- responde al chat de quien le
    # dio clic, tomado del propio callback_query (no de un fijo).
    if "callback_query" in update:
        cq = update["callback_query"]
        data = cq.get("data", "")
        chat_id = cq.get("message", {}).get("chat", {}).get("id")
        if chat_id:
            _registrar_usuario(chat_id)
        _responder_callback(cq["id"])

        if data.startswith(("ord:", "okord:")) or data == "cancelar-orden":
            if chat_id:
                _manejar_callback_orden(chat_id, data)
            return jsonify({"ok": True})

        # El prefijo decide la acción:
        #   "ver:<clave>"            -> botones de /estado (ya existía)
        #   "borrar:<clave>"         -> PRIMER clic en /eliminar -- ahora
        #                               NO borra de una vez, pide confirmar
        #   "confirmar-borrar:<clave>" -> SEGUNDO clic, confirmando -- recién
        #                               aquí se borra de verdad
        #   "cancelar-borrar"        -> el usuario se arrepintió, no se borra nada
        # Cualquier dato viejo sin prefijo (de un despliegue anterior a
        # este cambio) se trata como "ver", para no romper botones que
        # ya estuvieran mostrados en chats antiguos al momento de
        # actualizar el bot.
        if data.startswith("confirmar-borrar:"):
            clave_lote = data[len("confirmar-borrar:"):]
            with LOCK:
                info_borrada = LOTES.pop(clave_lote, None)
                if info_borrada:
                    _guardar_estado_disco()
            if info_borrada:
                _enviar_mensaje(
                    chat_id,
                    f"🗑 <b>Eliminado de la lista</b>\n\n<b>{_etiqueta_lote(info_borrada)}</b>"
                )
            else:
                _enviar_mensaje(chat_id, "Ese lote ya no estaba en la lista (puede que alguien más ya lo haya eliminado).")
        elif data == "cancelar-borrar":
            _enviar_mensaje(chat_id, "De acuerdo, no se eliminó nada.")
        elif data.startswith("borrar:"):
            # PRIMER clic -- no se borra todavía, se pide confirmar. Esto
            # evita borrar algo sin querer con un solo clic apresurado.
            clave_lote = data[len("borrar:"):]
            info = LOTES.get(clave_lote)
            if not info:
                _enviar_mensaje(chat_id, "Ese lote ya no está en la lista.")
            else:
                _enviar_mensaje(
                    chat_id,
                    f"¿Seguro que quieres eliminar este lote de la lista?\n\n<b>{_etiqueta_lote(info)}</b>",
                    botones=[("✅ Sí, eliminar", f"confirmar-borrar:{clave_lote}"), ("❌ No, cancelar", "cancelar-borrar")],
                )
        elif data.startswith("img:"):
            clave_lote = data[len("img:"):]
            imagen = _generar_imagen_estado(clave_lote)
            if imagen:
                _enviar_foto(chat_id, imagen)
            else:
                _enviar_mensaje(chat_id, "No se pudo generar la imagen de ese lote.")
        else:
            clave_lote = data[len("ver:"):] if data.startswith("ver:") else data
            _enviar_mensaje(chat_id, _texto_estado(clave_lote))
        return jsonify({"ok": True})

    # Mensaje de texto normal -- el chat_id de quien escribió viene en
    # el propio mensaje (message.chat.id), NUNCA se usa un chat_id fijo
    # para responder preguntas.
    mensaje = update.get("message", {})
    chat_id = mensaje.get("chat", {}).get("id")
    texto = (mensaje.get("text") or "").strip().lower()
    print(f"[webhook] mensaje recibido de {chat_id}: {texto[:50]!r}", flush=True)

    if not chat_id:
        # Update sin chat identificable (raro, pero no debe tronar) --
        # no hay a quién responder.
        return jsonify({"ok": True})

    # CUALQUIER mensaje registra al usuario para avisos automáticos
    # (antes solo /start lo hacía: quien solo usaba /estado nunca recibía
    # "lote terminado" push).
    es_nuevo = _registrar_usuario(chat_id)

    if _tiene_clave_pendiente(chat_id):
        if texto.startswith("/"):                      # escribió otro comando: se abandona la orden
            _cancelar_clave_pendiente(chat_id)
            if texto.startswith("/cancelar"):
                _enviar_mensaje(chat_id, "De acuerdo, no se envió ninguna orden.")
                return jsonify({"ok": True})
        else:
            _procesar_intento_clave(chat_id, (mensaje.get("text") or "").strip(), mensaje.get("message_id"))
            return jsonify({"ok": True})

    orden_pedida = _detectar_orden(texto)
    if orden_pedida:
        _iniciar_flujo_orden(chat_id, orden_pedida)
        return jsonify({"ok": True})

    if texto in _PALABRAS_CLAVE_AYUDA or _coincide_alguna(texto, _PALABRAS_CLAVE_AYUDA):
        saludo_registro = (
            "✅ Quedaste registrado -- de ahora en más te aviso automáticamente "
            "cuando un lote inicie o termine (igual que a los demás).\n\n"
            if es_nuevo else
            "✅ Ya estabas registrado -- sigues recibiendo los avisos automáticos.\n\n"
        )
        _enviar_mensaje(
            chat_id,
            f"👋 Hola, soy el bot de avisos del Extractor de Documentos Digitales.\n\n"
            f"{saludo_registro}"
            "<b>Lo que me puedes preguntar</b> (no hace falta el comando exacto, "
            "también entiendo frases naturales):\n"
            "• \"¿cómo vas?\", \"avance\" — el estado ahora mismo (/estado).\n"
            "• \"resumen del día\", \"cómo nos fue hoy\" — el balance de todos los "
            "lotes terminados hoy (/resumen).\n"
            "• \"¿quién está trabajando?\" — qué PCs tienen algo activo (/quien).\n"
            "• \"mándame una imagen\" — una tarjeta con la barra de progreso "
            "del lote (/imagen; no es una captura de pantalla del Extractor, "
            "es un gráfico generado con los mismos datos).\n"
            "• \"elimina el lote\" — borra de la lista un lote ya terminado, "
            "pidiendo confirmación antes (/eliminar).\n\n"
            "<b>Órdenes (piden contraseña)</b>:\n"
            "• /detener — detiene un lote en proceso.\n"
            "• /reanudar — retoma un lote detenido donde quedó.\n"
            "• /reiniciar — lo detiene y lo reanuda.\n"
            "Siempre pido confirmación con un botón y luego la contraseña de órdenes.\n\n"
            "También te aviso <b>sin que preguntes nada</b> (a todos los registrados) "
            "cuando un lote <b>inicia</b> o <b>termina</b> (con alerta si hubo muchos errores), "
            "si se borró el progreso, o si un lote lleva mucho tiempo sin reportar avance."
        )
        return jsonify({"ok": True})

    if _coincide_alguna(texto, _PALABRAS_CLAVE_RESUMEN):
        _enviar_mensaje(chat_id, _texto_resumen_dia())
        return jsonify({"ok": True})

    if _coincide_alguna(texto, _PALABRAS_CLAVE_QUIEN):
        _enviar_mensaje(chat_id, _texto_quien_activo())
        return jsonify({"ok": True})

    if _coincide_alguna(texto, _PALABRAS_CLAVE_IMAGEN):
        activos = _lotes_activos_recientes()
        if not activos:
            _enviar_mensaje(chat_id, "No tengo ningún proceso activo o reciente para mostrar en imagen.")
        elif len(activos) == 1:
            (unica_clave,) = activos.keys()
            imagen = _generar_imagen_estado(unica_clave)
            if imagen:
                _enviar_foto(chat_id, imagen)
            else:
                _enviar_mensaje(chat_id, "No se pudo generar la imagen de ese lote.")
        else:
            botones = [(_etiqueta_lote(info), f"img:{clave}") for clave, info in activos.items()]
            _enviar_mensaje(chat_id, "¿De cuál lote quieres la imagen?", botones=botones)
        return jsonify({"ok": True})

    if _coincide_alguna(texto, _PALABRAS_CLAVE_ELIMINAR):
        # A propósito, solo ofrece lotes YA TERMINADOS -- uno que sigue
        # "en proceso" no se deja eliminar desde aquí, ni aunque parezca
        # atascado; si de verdad se quedó colgado, lo correcto es
        # revisarlo en el Extractor (ahí vive el progreso real), no
        # simplemente esconderlo de la lista del bot.
        terminados = _lotes_terminados_recientes()
        if not terminados:
            _enviar_mensaje(chat_id, "No tengo ningún lote terminado para eliminar ahora mismo.")
        else:
            botones = [(_etiqueta_lote(info), f"borrar:{clave}") for clave, info in terminados.items()]
            _enviar_mensaje(chat_id, "¿Cuál lote terminado quieres eliminar de la lista?", botones=botones)
        return jsonify({"ok": True})

    if _es_pregunta_de_estado(texto):
        activos = _lotes_activos_recientes()
        if not activos:
            _enviar_mensaje(chat_id, "No tengo ningún proceso activo o reciente registrado.")
        elif len(activos) == 1:
            (unica_clave,) = activos.keys()
            _enviar_mensaje(chat_id, _texto_estado(unica_clave))
        else:
            botones = [(_etiqueta_lote(info), f"ver:{clave}") for clave, info in activos.items()]
            _enviar_mensaje(chat_id, "¿Cuál lote quieres consultar?", botones=botones)
        return jsonify({"ok": True})

    _enviar_mensaje(chat_id, "No entendí ese mensaje. Escribe /ayuda para ver qué me puedes preguntar.")
    return jsonify({"ok": True})


# ─────────────────────────────────────────────────────────────
# Órdenes remotas: detener / reanudar / reiniciar un lote desde Telegram
# ─────────────────────────────────────────────────────────────
# Cómo funciona: el Extractor corre en cada PC (detrás de su red), así que este bot NO
# puede llamarlo directamente. Por eso se usa una COLA: el bot guarda la orden y el
# Extractor -- que ya habla con el bot -- la consulta cada ~10 s (POST /comandos),
# la ejecuta y reporta el resultado (POST /comandos/resultado). Nada entra al PC desde afuera.
#
# Seguridad: (1) solo TELEGRAM_ADMIN_IDS pueden pedir órdenes; (2) siempre se pide
# confirmar con un botón; (3) la orden solo la recoge quien conozca TELEGRAM_AVISO_TOKEN;
# (4) una orden no recogida en VIGENCIA_ORDEN_SEG se descarta.
# ─────────────────────────────────────────────────────────────
# Versiones del Extractor: qué versión corre cada PC y aviso de «salió una nueva»
# ─────────────────────────────────────────────────────────────
# Cada PC manda su `version` en los avisos y en la consulta de órdenes (el Extractor v1.2.1 o más nuevo). El bot mira
# GitHub (último release) cada REVISION_VERSION_CADA_MIN minutos y, si hay una más nueva que la que algún PC reporta,
# avisa a todos los registrados: UN aviso y recordatorios diarios, máximo MAX_AVISOS_VERSION, mientras algún PC siga atrás.
FUENTES_VERSION = {}     # fuente -> {"version": "1.2.1", "visto": timestamp}
AVISO_VERSION = {"ultima": "", "avisos": 0, "ts": 0.0}   # estado de los avisos de la última versión conocida
_REVISION_VERSION = {"ts": 0.0, "en_curso": False}
_ULTIMA_PUBLICADA = {"version": ""}                      # última versión publicada en GitHub vista por el bot


def _version_tupla(texto):
    """'v1.2.10' -> (1, 2, 10). Devuelve None si no tiene forma de versión."""
    m = re.fullmatch(r"\s*[vV]?(\d+)\.(\d+)\.(\d+)\s*", str(texto or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def _guardar_versiones_disco():
    try:
        _escribir_json(ARCHIVO_VERSIONES, {"fuentes": FUENTES_VERSION, "aviso": AVISO_VERSION,
                                           "publicada": _ULTIMA_PUBLICADA["version"]})
    except Exception as e:
        print(f"[versiones] no se pudo guardar versiones_extractor.json: {e}", flush=True)


def _cargar_versiones_disco():
    try:
        d = _leer_guardado(ARCHIVO_VERSIONES)
        if d is not None:
            FUENTES_VERSION.update(d.get("fuentes") or {})
            AVISO_VERSION.update(d.get("aviso") or {})
            _ULTIMA_PUBLICADA["version"] = d.get("publicada") or ""
    except Exception as e:
        print(f"[versiones] no se pudo leer versiones_extractor.json: {e}", flush=True)


def _registrar_version_fuente(fuente, version):
    """Anota que `fuente` (un PC) se reportó y qué versión corre, si la mandó y tiene forma de versión (un Extractor
    anterior a la 1.2.1 no la manda: el PC queda anotado con versión vacía). Devuelve True si es un PC que no se conocía."""
    fuente = str(fuente or "").strip()
    if not fuente:
        return False
    t = _version_tupla(version)
    with LOCK:
        previa = FUENTES_VERSION.get(fuente)
        v = ".".join(str(x) for x in t) if t else (previa or {}).get("version", "")
        FUENTES_VERSION[fuente] = {"version": v, "visto": time.time()}
        if previa is None or previa.get("version") != v:
            _guardar_versiones_disco()
    return previa is None


def _avisar_pc_nuevo(fuente):
    version = FUENTES_VERSION.get(fuente, {}).get("version") or ""
    _enviar_a_todos(
        f"🖥 <b>Nuevo PC conectado</b>\n\n"
        f"Nombre: <b>{fuente}</b>\n"
        + (f"Extractor: v{version}" if version else "Extractor: versión anterior a la 1.2.1 (no informa su versión)")
        + "\n\nYa recibirá y mandará avisos como los demás."
    )


def _registrar_y_avisar_pc(fuente, version):
    """Registra el PC y, si es nuevo, avisa a todos en un hilo aparte (no retrasa la respuesta al Extractor).
    Durante GRACIA_NUEVO_PC_MIN minutos tras iniciar el bot solo registra: al reiniciarse puede perder la lista."""
    es_nuevo = _registrar_version_fuente(fuente, version)
    if es_nuevo and time.time() - _ARRANQUE_BOT >= GRACIA_NUEVO_PC_MIN * 60:
        nombre = str(fuente).strip()
        threading.Thread(target=_avisar_pc_nuevo, args=(nombre,), name="aviso-pc-nuevo", daemon=True).start()
        return True
    return False


def _pcs_desactualizados(ultima):
    """[(fuente, version)] de los PC vistos hace poco cuya versión es anterior a `ultima`."""
    objetivo = _version_tupla(ultima)
    if objetivo is None:
        return []
    limite = time.time() - DIAS_PC_ACTIVO * 86400
    atrasados = []
    with LOCK:
        for fuente, d in FUENTES_VERSION.items():
            t = _version_tupla(d.get("version"))
            if d.get("visto", 0) >= limite and t is not None and t < objetivo:
                atrasados.append((fuente, d["version"]))
    return sorted(atrasados)


def _consultar_ultima_version():
    """Última versión publicada en GitHub (release más reciente, sin borradores ni pre-release). None si falla."""
    try:
        r = req_lib.get(f"https://api.github.com/repos/{REPO_EXTRACTOR}/releases/latest", timeout=10,
                         headers={"Accept": "application/vnd.github+json", "User-Agent": "bot-extractor"})
        if not r.ok:
            return None
        t = _version_tupla((r.json() or {}).get("tag_name"))
        return ".".join(str(x) for x in t) if t else None
    except Exception as e:
        print(f"[versiones] no se pudo consultar GitHub: {e}", flush=True)
        return None


def _revisar_version_nueva(ahora=None):
    """Una revisión: consulta GitHub y manda el aviso o recordatorio que toque. Pensada para llamarse en un hilo."""
    ahora = ahora if ahora is not None else time.time()
    ultima = _consultar_ultima_version()
    if not ultima:
        return False
    enviar = None
    with LOCK:
        _ULTIMA_PUBLICADA["version"] = ultima
        if not AVISO_VERSION["ultima"]:
            # Primera vez que el bot ve una versión: solo la anota (no avisa de algo que ya existía al instalar el bot).
            AVISO_VERSION.update(ultima=ultima, avisos=MAX_AVISOS_VERSION, ts=ahora)
        elif _version_tupla(ultima) > (_version_tupla(AVISO_VERSION["ultima"]) or (0, 0, 0)):
            AVISO_VERSION.update(ultima=ultima, avisos=0, ts=0.0)      # salió una nueva: se reinician los avisos
    if AVISO_VERSION["ultima"] == ultima:
        atrasados = _pcs_desactualizados(ultima)
        with LOCK:
            n, ts = AVISO_VERSION["avisos"], AVISO_VERSION["ts"]
            if n == 0:
                enviar = ("nueva", atrasados)
            elif n < MAX_AVISOS_VERSION and atrasados and ahora - ts >= RECORDATORIO_VERSION_HORAS * 3600:
                enviar = ("recordatorio", atrasados)
            if enviar:
                AVISO_VERSION.update(avisos=n + 1, ts=ahora)
            _guardar_versiones_disco()
    if enviar:
        tipo, atrasados = enviar
        titulo = "🆕 <b>Salió una versión nueva del Extractor</b>" if tipo == "nueva" else "⏰ <b>Recordatorio: hay PC sin actualizar</b>"
        lineas = [titulo, "", f"Última versión: <b>v{ultima}</b>"]
        if atrasados:
            lineas.append("PC con una versión anterior:")
            lineas += [f"• {f} — v{v}" for f, v in atrasados]
        lineas += ["", "En cada PC: botón «Actualizaciones» del programa (nube con flecha) → Buscar → Instalar."]
        _enviar_a_todos("\n".join(lineas))
    return bool(enviar)


def _disparar_revision_version():
    """Llamada barata desde los avisos/consultas: como mucho una revisión cada REVISION_VERSION_CADA_MIN minutos y en
    un hilo aparte (nunca retrasa la respuesta al Extractor)."""
    ahora = time.time()
    with LOCK:
        if _REVISION_VERSION["en_curso"] or ahora - _REVISION_VERSION["ts"] < REVISION_VERSION_CADA_MIN * 60:
            return False
        _REVISION_VERSION.update(ts=ahora, en_curso=True)

    def _correr():
        try:
            _revisar_version_nueva(ahora)
        except Exception as e:
            print(f"[versiones] error en la revisión: {e}", flush=True)
        finally:
            _REVISION_VERSION["en_curso"] = False

    threading.Thread(target=_correr, name="revision-version", daemon=True).start()
    return True


_cargar_versiones_disco()


ORDENES = {}   # id -> {id, comando, fuente, clave_lote, pedido_por, ts, estado, mensaje}
ETIQUETA_ORDEN = {"d": "detener", "r": "reanudar", "x": "reiniciar"}
NOMBRE_ORDEN = {"detener": "DETENER", "reanudar": "REANUDAR", "reiniciar": "REINICIAR (detener y reanudar)"}

_PALABRAS_DETENER = ("/detener", "/parar", "detener el proceso", "detén el proceso", "deten el proceso",
                     "detener el lote", "detén el lote", "deten el lote", "para el proceso", "parar el proceso",
                     "para el lote", "parar el lote", "frena el proceso")
_PALABRAS_REANUDAR = ("/reanudar", "/continuar", "/iniciar", "reanuda el proceso", "reanudar el proceso",
                      "continúa el proceso", "continua el proceso", "reanuda el lote", "reanudar el lote",
                      "inicia de nuevo", "iniciar de nuevo", "arranca de nuevo")
_PALABRAS_REINICIAR = ("/reiniciar", "reinicia el proceso", "reiniciar el proceso", "reinicia el lote", "reiniciar el lote")


def _cargar_ordenes_disco():
    try:
        datos = _leer_guardado(ARCHIVO_ORDENES)
        if datos is not None:
            ORDENES.update(datos)
    except Exception as e:
        print(f"[telegram] no se pudieron cargar las órdenes: {e}", flush=True)


def _guardar_ordenes_disco():
    try:
        recientes = {k: v for k, v in ORDENES.items() if time.time() - v.get("ts", 0) < 86400}
        _escribir_json(ARCHIVO_ORDENES, recientes)
    except Exception as e:
        print(f"[telegram] no se pudieron guardar las órdenes: {e}", flush=True)


_cargar_ordenes_disco()


def _es_admin(chat_id) -> bool:
    return str(chat_id) in TELEGRAM_ADMIN_IDS


def _puede_ordenar(chat_id) -> bool:
    """Puede iniciar el flujo de una orden: es administrador, o hay una contraseña general definida."""
    return _es_admin(chat_id) or bool(TELEGRAM_CLAVE_ORDENES)


# ── Contraseña de las órdenes: estado por chat ──────────────────
ESPERA_CLAVE = {}   # chat_id -> {comando, clave_lote, ts}   (orden confirmada, falta escribir la clave)
INTENTOS_CLAVE = {}  # chat_id -> {"n": fallos seguidos, "hasta": timestamp de fin de bloqueo}


def _segundos_bloqueado(chat_id) -> int:
    est = INTENTOS_CLAVE.get(str(chat_id))
    if est and est.get("hasta", 0) > time.time():
        return int(est["hasta"] - time.time()) + 1
    return 0


def _tiene_clave_pendiente(chat_id) -> bool:
    pend = ESPERA_CLAVE.get(str(chat_id))
    if not pend:
        return False
    if time.time() - pend["ts"] > VIGENCIA_CLAVE_SEG:
        ESPERA_CLAVE.pop(str(chat_id), None)
        return False
    return True


def _cancelar_clave_pendiente(chat_id):
    ESPERA_CLAVE.pop(str(chat_id), None)


def _pedir_clave(chat_id, comando: str, clave_lote: str):
    espera = _segundos_bloqueado(chat_id)
    if espera:
        _enviar_mensaje(chat_id, f"🔒 Demasiados intentos fallidos. Intenta de nuevo en {espera // 60 + 1} min.")
        return
    ESPERA_CLAVE[str(chat_id)] = {"comando": comando, "clave_lote": clave_lote, "ts": time.time()}
    _enviar_mensaje(
        chat_id,
        f"🔑 Escribe la <b>contraseña</b> para enviar la orden <b>{NOMBRE_ORDEN[comando]}</b> "
        f"(tienes {VIGENCIA_CLAVE_SEG // 60} min; borro tu mensaje apenas la lea). "
        f"Para cancelar, escribe /cancelar."
    )


def _borrar_mensaje(chat_id, message_id):
    """Borra el mensaje con la contraseña del chat (mejor esfuerzo): que no quede escrita en el historial."""
    if not (TELEGRAM_BOT_TOKEN and message_id):
        return
    try:
        req_lib.post(f"{API_TELEGRAM}/deleteMessage", json={"chat_id": chat_id, "message_id": message_id}, timeout=10)
    except Exception as e:
        print(f"[telegram] no se pudo borrar el mensaje con la clave: {e}", flush=True)


def _procesar_intento_clave(chat_id, texto_original: str, message_id):
    """El chat tenía una orden esperando contraseña y escribió algo: ¿es la clave?"""
    import hmac
    clave_chat = str(chat_id)
    espera = _segundos_bloqueado(chat_id)
    if espera:
        _cancelar_clave_pendiente(chat_id)
        _borrar_mensaje(chat_id, message_id)
        _enviar_mensaje(chat_id, f"🔒 Demasiados intentos fallidos. Intenta de nuevo en {espera // 60 + 1} min.")
        return
    pend = ESPERA_CLAVE.get(clave_chat)
    _borrar_mensaje(chat_id, message_id)            # SIEMPRE se borra lo que escribió (puede ser la clave)
    if hmac.compare_digest(texto_original.encode("utf-8"), TELEGRAM_CLAVE_ORDENES.encode("utf-8")) and TELEGRAM_CLAVE_ORDENES:
        INTENTOS_CLAVE.pop(clave_chat, None)
        _cancelar_clave_pendiente(chat_id)
        if not LOTES.get(pend["clave_lote"]):
            _enviar_mensaje(chat_id, "Ese lote ya no está en la lista.")
            return
        _encolar_y_avisar(chat_id, pend["comando"], pend["clave_lote"])
        return
    est = INTENTOS_CLAVE.setdefault(clave_chat, {"n": 0, "hasta": 0})
    est["n"] += 1
    if est["n"] >= MAX_INTENTOS_CLAVE:
        est["n"] = 0
        est["hasta"] = time.time() + BLOQUEO_CLAVE_SEG
        _cancelar_clave_pendiente(chat_id)
        _enviar_mensaje(chat_id, f"🔒 Contraseña incorrecta {MAX_INTENTOS_CLAVE} veces. Orden cancelada y bloqueado {BLOQUEO_CLAVE_SEG // 60} min.")
    else:
        _enviar_mensaje(chat_id, f"❌ Contraseña incorrecta ({est['n']}/{MAX_INTENTOS_CLAVE}). Inténtalo de nuevo o escribe /cancelar.")


def _detectar_orden(texto: str):
    """'detener' | 'reanudar' | 'reiniciar' | None, según el texto (ya en minúsculas)."""
    if _coincide_alguna(texto, _PALABRAS_REINICIAR):
        return "reiniciar"
    if _coincide_alguna(texto, _PALABRAS_DETENER):
        return "detener"
    if _coincide_alguna(texto, _PALABRAS_REANUDAR):
        return "reanudar"
    return None


def _lotes_para_orden(comando: str) -> dict:
    """Lotes a los que tiene sentido darle esa orden: detener -> los que siguen en proceso;
    reanudar/reiniciar -> cualquiera reciente (típicamente uno detenido)."""
    activos = _lotes_activos_recientes()
    if comando == "detener":
        return {c: i for c, i in activos.items() if i.get("evento") != "terminado"}
    return activos


def _clave_corta(comando: str) -> str:
    return {v: k for k, v in ETIQUETA_ORDEN.items()}[comando]


def _iniciar_flujo_orden(chat_id, comando: str):
    if not _puede_ordenar(chat_id):
        _enviar_mensaje(
            chat_id,
            "🔒 Las órdenes (detener / reanudar / reiniciar) no están habilitadas para ti. "
            "Tú sí puedes consultar con /estado.\n\n"
            f"Tu chat_id es <code>{chat_id}</code> — pídele al administrador que defina la contraseña de "
            "órdenes (<code>TELEGRAM_CLAVE_ORDENES</code>) o que agregue tu chat_id a "
            "<code>TELEGRAM_ADMIN_IDS</code>."
        )
        return
    if _segundos_bloqueado(chat_id) and not _es_admin(chat_id):
        _enviar_mensaje(chat_id, f"🔒 Demasiados intentos fallidos. Intenta de nuevo en {_segundos_bloqueado(chat_id) // 60 + 1} min.")
        return
    candidatos = _lotes_para_orden(comando)
    if not candidatos:
        _enviar_mensaje(chat_id, {
            "detener": "No hay ningún lote en proceso que detener ahora mismo.",
        }.get(comando, "No tengo ningún lote reciente al que darle esa orden."))
        return
    if len(candidatos) == 1:
        (clave,) = candidatos.keys()
        _pedir_confirmacion_orden(chat_id, comando, clave)
        return
    botones = [(_etiqueta_lote(i) + f" · {i.get('fuente', '?')}", f"ord:{_clave_corta(comando)}:{c}") for c, i in candidatos.items()]
    _enviar_mensaje(chat_id, f"¿Cuál lote quieres {comando}?", botones=botones)


def _pedir_confirmacion_orden(chat_id, comando: str, clave_lote: str):
    info = LOTES.get(clave_lote)
    if not info:
        _enviar_mensaje(chat_id, "Ese lote ya no está en la lista.")
        return
    extra = ""
    if comando in ("reanudar", "reiniciar"):
        extra = ("\n\nSe retoma donde quedó: los casos ya resueltos no se vuelven a procesar. "
                 "Solo funciona si el Extractor de ese PC sigue abierto con la sesión iniciada.")
    if comando in ("detener", "reiniciar"):
        extra += "\n\nLos casos que ya están en curso terminan; se guarda el avance."
    _enviar_mensaje(
        chat_id,
        f"¿Seguro que quieres <b>{NOMBRE_ORDEN[comando]}</b> este lote?\n\n"
        f"<b>{_etiqueta_lote(info)}</b>\nFuente: {info.get('fuente', '?')}{extra}",
        botones=[("✅ Sí, enviar la orden", f"okord:{_clave_corta(comando)}:{clave_lote}"), ("❌ No, cancelar", "cancelar-orden")],
    )


def _crear_orden(comando: str, clave_lote: str, chat_id):
    info = LOTES.get(clave_lote) or {}
    orden = {
        "id": uuid.uuid4().hex[:8], "comando": comando, "fuente": info.get("fuente", ""),
        "clave_lote": clave_lote, "pedido_por": str(chat_id), "ts": time.time(),
        "estado": "pendiente", "mensaje": "",
    }
    with LOCK:
        ORDENES[orden["id"]] = orden
        _guardar_ordenes_disco()
    return orden


def _manejar_callback_orden(chat_id, data: str):
    if data == "cancelar-orden":
        _enviar_mensaje(chat_id, "De acuerdo, no se envió ninguna orden.")
        return
    if not _puede_ordenar(chat_id):
        _enviar_mensaje(chat_id, "🔒 Las órdenes no están habilitadas para ti.")
        return
    try:
        prefijo, corta, clave_lote = data.split(":", 2)
        comando = ETIQUETA_ORDEN[corta]
    except Exception:
        _enviar_mensaje(chat_id, "No entendí esa opción.")
        return
    if prefijo == "ord":      # eligió el lote -> falta confirmar
        _pedir_confirmacion_orden(chat_id, comando, clave_lote)
        return
    # prefijo == "okord": confirmado
    if not LOTES.get(clave_lote):
        _enviar_mensaje(chat_id, "Ese lote ya no está en la lista.")
        return
    if _es_admin(chat_id):                 # los administradores no necesitan escribir la contraseña
        _encolar_y_avisar(chat_id, comando, clave_lote)
    else:
        _pedir_clave(chat_id, comando, clave_lote)


def _encolar_y_avisar(chat_id, comando: str, clave_lote: str):
    orden = _crear_orden(comando, clave_lote, chat_id)
    _enviar_mensaje(
        chat_id,
        f"📨 Orden <b>{NOMBRE_ORDEN[comando]}</b> enviada a <b>{orden['fuente'] or '?'}</b>.\n"
        f"El Extractor la recoge en unos segundos (hasta ~15 s) y te aviso cuando la ejecute. "
        f"Si no responde en {VIGENCIA_ORDEN_SEG // 60} min, se descarta."
    )


@app.route("/comandos", methods=["POST"])
def entregar_comandos():
    """Lo llama el EXTRACTOR cada pocos segundos: devuelve las órdenes pendientes de SU fuente."""
    datos = request.get_json(silent=True) or {}
    if TELEGRAM_AVISO_TOKEN and datos.get("token") != TELEGRAM_AVISO_TOKEN:
        return jsonify({"ok": False, "error": "token inválido"}), 403
    fuente = datos.get("fuente", "")
    _registrar_y_avisar_pc(fuente, datos.get("version"))
    _disparar_revision_version()
    ahora = time.time()
    entregar = []
    with LOCK:
        for o in ORDENES.values():
            if o["estado"] != "pendiente":
                continue
            if ahora - o["ts"] > VIGENCIA_ORDEN_SEG:
                o["estado"] = "vencida"
                o["mensaje"] = "El Extractor no la recogió a tiempo."
                continue
            if o["fuente"] == fuente:
                o["estado"] = "entregada"
                entregar.append({k: o[k] for k in ("id", "comando", "clave_lote")})
        if entregar:
            _guardar_ordenes_disco()
    return jsonify({"ok": True, "comandos": entregar})


@app.route("/comandos/resultado", methods=["POST"])
def resultado_comando():
    """El Extractor reporta qué pasó con una orden; se le avisa a quien la pidió (y a los demás admins)."""
    datos = request.get_json(silent=True) or {}
    if TELEGRAM_AVISO_TOKEN and datos.get("token") != TELEGRAM_AVISO_TOKEN:
        return jsonify({"ok": False, "error": "token inválido"}), 403
    with LOCK:
        o = ORDENES.get(datos.get("id", ""))
        if not o:
            return jsonify({"ok": False, "error": "orden desconocida"}), 404
        ok = bool(datos.get("ok"))
        o["estado"] = "ejecutada" if ok else "fallida"
        o["mensaje"] = str(datos.get("mensaje", ""))[:500]
        copia = dict(o)
        _guardar_ordenes_disco()
    icono = "✅" if ok else "❌"
    texto = (f"{icono} <b>{NOMBRE_ORDEN.get(copia['comando'], copia['comando'])}</b> — {copia['fuente']}\n"
             f"{copia['mensaje']}")
    destinos = {copia["pedido_por"]} | set(TELEGRAM_ADMIN_IDS)
    for d in destinos:
        _enviar_mensaje(d, texto)
    return jsonify({"ok": True})


# ─────────────────────────────────────────────────────────────
# Endpoints de salud / configuración
# ─────────────────────────────────────────────────────────────
@app.route("/")
def salud():
    return jsonify({
        "ok": True,
        "servicio": "Bot de Telegram - Extractor de Documentos Digitales",
        "telegram_configurado": bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID),
        "lotes_en_memoria": len(LOTES),
        "repo_extractor": REPO_EXTRACTOR,
        "ultima_version_extractor": _ULTIMA_PUBLICADA["version"] or None,
        "datos_persistentes": bool(DATOS_PERSISTENTES or _DB["ok"]),
        "base_de_datos": _estado_base_de_datos(),
        "pcs_conocidos": len(FUENTES_VERSION),
        "pcs_con_version": sum(1 for d in FUENTES_VERSION.values() if d.get("version")),
    })


@app.route("/configurar-webhook")
def configurar_webhook():
    """Visita esta URL UNA VEZ (desde el navegador) después de desplegar,
    para decirle a Telegram dónde mandar los mensajes que te escriban Y
    para configurar el menú de comandos (/estado, /help) que aparece
    como sugerencia al escribir "/" en el chat. No hace falta volver a
    correrla salvo que cambie la URL del servicio."""
    if not TELEGRAM_BOT_TOKEN:
        return jsonify({"ok": False, "error": "TELEGRAM_BOT_TOKEN no configurado"}), 400
    # request.url_root arma la URL con el protocolo que Flask ve POR
    # DENTRO del contenedor -- y Railway (como casi cualquier plataforma
    # con proxy/balanceador delante) le entrega el trafico al contenedor
    # como http:// plano, aunque hacia afuera la URL publica sea https://.
    # Sin esto, Telegram rechaza el webhook con "An HTTPS URL must be
    # provided" -- se fuerza https:// a mano, ya que Railway SIEMPRE
    # expone sus dominios *.up.railway.app en https.
    host_sin_protocolo = request.url_root.split("://", 1)[-1].rstrip("/")
    url_publica = f"https://{host_sin_protocolo}/webhook"
    try:
        cuerpo_webhook = {"url": url_publica}
        if TELEGRAM_WEBHOOK_SECRET:
            cuerpo_webhook["secret_token"] = TELEGRAM_WEBHOOK_SECRET
        resp = req_lib.post(f"{API_TELEGRAM}/setWebhook", json=cuerpo_webhook, timeout=10)
        _configurar_comandos()
        return jsonify({"ok": True, "webhook_configurado_en": url_publica, "respuesta_telegram": resp.json()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


if __name__ == "__main__":
    puerto = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=puerto, debug=False)
