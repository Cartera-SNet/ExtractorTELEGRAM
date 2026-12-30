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
import html
import hashlib
import hmac
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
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
# De dónde lee /version cuál es la última versión publicada del Extractor.
REPO_EXTRACTOR = os.environ.get("REPO_EXTRACTOR", "Cartera-SNet/ExtractorDDigitales").strip()
GRACIA_NUEVO_PC_MIN = 15   # tras (re)iniciar el bot no se avisa de «PC nuevo»: al volver todos los PC no son nuevos de verdad
_ARRANQUE_BOT = time.time()
DIAS_PC_ACTIVO = 14   # un PC que no reporta hace más de esto deja de contarse como «desactualizado»

# ── Órdenes remotas (detener / reanudar / reiniciar un lote desde Telegram) ──
# Solo las personas listadas aquí pueden dar órdenes (el resto sigue pudiendo CONSULTAR).
# Si TELEGRAM_ADMIN_IDS no se define, solo vale el dueño: TELEGRAM_CHAT_ID.
TELEGRAM_ADMIN_IDS = {x.strip() for x in os.environ.get("TELEGRAM_ADMIN_IDS", "").split(",") if x.strip()}
if not TELEGRAM_ADMIN_IDS and TELEGRAM_CHAT_ID:
    TELEGRAM_ADMIN_IDS = {str(TELEGRAM_CHAT_ID).strip()}
# Para un PC que todavía NO tiene su clave (v10): su pantalla solo la ve el dueño (TELEGRAM_CHAT_ID). Con clave, manda la clave. Acepta el nombre del PC o su ID; varios, separados por coma.
def _nombre_simple(texto) -> str:
    """«pc-victor», «PC_Victor» y «PC VICTOR» son el mismo."""
    return " ".join(re.split(r"[\s_-]+", str(texto or "").strip().upper())).strip()


PC_PRIVADO = {_nombre_simple(x) for x in os.environ.get("PC_PRIVADO", "").split(",") if _nombre_simple(x)}
if PC_PRIVADO and not str(TELEGRAM_CHAT_ID or "").strip():
    print("[arranque] AVISO: PC_PRIVADO está puesta pero falta TELEGRAM_CHAT_ID: nadie podrá ver la pantalla de ese PC.", flush=True)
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
ARCHIVO_NOMBRES_PC = DIR_DATOS / "nombres_pc.json"
ARCHIVO_CLAVES_PC = DIR_DATOS / "claves_pc.json"
ARCHIVO_EQUIPOS = DIR_DATOS / "equipos.json"
ARCHIVO_PANTALLA = DIR_DATOS / "claves_pantalla.json"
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


# Datos que solo valen para un lote que ya terminó o se detuvo: si el lote vuelve a correr, se quitan.
_CAMPOS_DE_FIN = ("detenido", "error_general", "sin_descargar", "incompletos_maestro")


def _limpiar_lote(info: dict) -> bool:
    """Deja el registro de un lote listo para guardar (True si cambió algo):
    - quita «token», la clave con que el Extractor se identifica ante el bot: se revisa al llegar y no se guarda;
    - si el lote está en marcha, quita lo que quedó de una parada anterior (si no, seguiría figurando «detenido»)."""
    sobran = ["token"] + (list(_CAMPOS_DE_FIN) if info.get("evento") != "terminado" else [])
    quitados = [c for c in sobran if c in info]
    for c in quitados:
        del info[c]
    return bool(quitados)


def _cargar_estado_disco():
    global LOTES
    try:
        datos = _leer_guardado(ARCHIVO_ESTADO)
        if datos is not None:
            LOTES.update(datos)
            print(f"[arranque] {len(LOTES)} lote(s) recuperados de estado_lotes.json", flush=True)
            limpiados = sum([_limpiar_lote(i) for i in LOTES.values()])
            if limpiados:                              # lo que guardaron versiones anteriores (v7 o antes)
                _guardar_estado_disco()
                print(f"[arranque] {limpiados} lote(s) limpiados (clave o marca de parada vieja)", flush=True)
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
# Nombres para mostrar de los PC (/renombrar)
# ─────────────────────────────────────────────────────────────
# El nombre REAL de cada PC es el que él mismo manda (la variable FUENTE_EXTRACTOR de ese PC). Con /renombrar un
# administrador le pone un nombre distinto SOLO para mostrarlo en este bot. El nombre real no se toca: las órdenes
# (detener / reanudar / reiniciar), el historial y la versión de cada PC siguen usando el real.
NOMBRES_PC = {}           # nombre real del PC -> nombre para mostrar
MAX_LARGO_NOMBRE_PC = 30
ESPERA_NOMBRE = {}        # chat_id -> {"fuente": nombre real, "ts": momento}   (eligió el PC, falta escribir el nombre nuevo)
VIGENCIA_NOMBRE_SEG = 300


def _cargar_nombres_pc_disco():
    try:
        datos = _leer_guardado(ARCHIVO_NOMBRES_PC)
        if isinstance(datos, dict):
            NOMBRES_PC.update({str(k): str(v) for k, v in datos.items() if str(v).strip()})
    except Exception as e:
        print(f"[arranque] no se pudo leer nombres_pc.json: {e}", flush=True)


def _guardar_nombres_pc_disco():
    try:
        _escribir_json(ARCHIVO_NOMBRES_PC, NOMBRES_PC, indent=2)
    except Exception as e:
        print(f"[estado] no se pudo guardar nombres_pc.json: {e}", flush=True)


def _nombre_pc(fuente):
    """Nombre con el que se muestra un PC: el que le puso un administrador con /renombrar, o el real."""
    fuente = str(fuente or "").strip()
    if not fuente:
        return "?"
    return NOMBRES_PC.get(fuente) or fuente


_cargar_nombres_pc_disco()


# ── Claves por PC (las crea /vincular; aquí solo se guarda la huella de cada una) ──
CLAVES_PC = {}       # nombre del PC -> {"huella", "desde", "equipo", "permitido_por"}


def _cargar_claves_pc():
    try:
        CLAVES_PC.update(_leer_guardado(ARCHIVO_CLAVES_PC) or {})
    except Exception as e:
        print(f"[arranque] no se pudo leer claves_pc.json: {e}", flush=True)


def _guardar_claves_pc():
    try:
        _escribir_json(ARCHIVO_CLAVES_PC, CLAVES_PC)
    except Exception as e:
        print(f"[estado] no se pudo guardar claves_pc.json: {e}", flush=True)


def _autorizado(datos) -> bool:
    """¿Lo manda un Extractor nuestro? Vale la clave general (TELEGRAM_AVISO_TOKEN) o la clave propia de ESE PC."""
    token = str(datos.get("token") or "").encode("utf-8")
    if TELEGRAM_AVISO_TOKEN and hmac.compare_digest(token, TELEGRAM_AVISO_TOKEN.encode("utf-8")):
        return True
    propia = (CLAVES_PC.get(str(datos.get("fuente") or "").strip()) or {}).get("huella")
    if propia and hmac.compare_digest(hashlib.sha256(token).hexdigest(), propia):
        return True
    return not TELEGRAM_AVISO_TOKEN and not CLAVES_PC


_cargar_claves_pc()


# ── ID de cada equipo: su nombre de Windows (SNET035). Es único: dos equipos no pueden compartirlo ──
# El ID lo manda el Extractor solo (nadie lo escribe) y no cambia aunque al PC se le ponga otro nombre en el bot.
# La «huella» distingue dos equipos que se llamen igual en Windows. El primero que llega se queda con el ID.
EQUIPOS = {}         # ID -> {"huella", "pc": nombre con el que reporta, "desde", "visto"}
_AVISO_ID_REPETIDO = {}      # (ID, huella) -> cuándo se avisó


def _cargar_equipos():
    try:
        EQUIPOS.update(_leer_guardado(ARCHIVO_EQUIPOS) or {})
    except Exception as e:
        print(f"[arranque] no se pudo leer equipos.json: {e}", flush=True)


def _guardar_equipos():
    try:
        _escribir_json(ARCHIVO_EQUIPOS, EQUIPOS)
    except Exception as e:
        print(f"[estado] no se pudo guardar equipos.json: {e}", flush=True)


def _datos_equipo(datos):
    """(ID, huella) tal como los manda el Extractor, ya limpios."""
    return (re.sub(r"[^A-Z0-9._-]", "", str(datos.get("equipo") or "").upper())[:40],
            re.sub(r"[^0-9a-f]", "", str(datos.get("huella") or ""))[:32])


def _es_otro_equipo(eid, huella) -> bool:
    guardada = (EQUIPOS.get(eid) or {}).get("huella")
    return bool(guardada and huella and guardada != huella)


def _anotar_equipo(eid, huella, pc, reemplazar=False) -> bool:
    """Registra el equipo. False si ese ID ya es de otro (no se toca nada)."""
    with LOCK:
        if not reemplazar and _es_otro_equipo(eid, huella):
            return False
        previo = EQUIPOS.get(eid) or {}
        nuevo = {"huella": huella or previo.get("huella", ""), "pc": pc, "desde": previo.get("desde") or time.time(), "visto": time.time()}
        cambio = (previo.get("huella"), previo.get("pc")) != (nuevo["huella"], pc)
        EQUIPOS[eid] = nuevo
        if cambio:
            _guardar_equipos()
    return True


def _id_de(fuente) -> str:
    """ID del equipo que reporta con ese nombre ('' si todavía no lo ha mandado: Extractor anterior a la 1.6.0)."""
    return next((eid for eid, e in sorted(EQUIPOS.items(), key=lambda x: -x[1].get("visto", 0)) if e.get("pc") == fuente), "")


_cargar_equipos()


def _pcs_conocidos():
    """Nombres reales de todos los PC que alguna vez reportaron (por versión, lotes o historial), ordenados."""
    nombres = set(FUENTES_VERSION)
    nombres.update(i.get("fuente") for i in LOTES.values())
    nombres.update(e.get("fuente") for e in HISTORIAL_TERMINADOS)
    limpios = {str(n).strip() for n in nombres if n and str(n).strip() not in ("", "?")}
    return sorted(limpios, key=str.lower)


def _id_pc(fuente):
    """Código corto y estable de un PC para los botones (Telegram limita lo que cabe en un botón)."""
    return hashlib.sha1(str(fuente).encode("utf-8")).hexdigest()[:10]


def _texto_pc_con_real(fuente):
    return fuente if _nombre_pc(fuente) == fuente else f"{_nombre_pc(fuente)} ({fuente})"


def _validar_nombre_pc(fuente, nuevo):
    """(nombre_limpio, None) si sirve, o (None, motivo explicado para quien escribe)."""
    limpio = " ".join(str(nuevo or "").split())
    if not limpio:
        return None, "No escribiste ningún nombre. Escríbelo de nuevo, o /cancelar para no cambiar nada."
    if len(limpio) > MAX_LARGO_NOMBRE_PC:
        return None, (f"Ese nombre es muy largo ({len(limpio)} letras). Usa máximo {MAX_LARGO_NOMBRE_PC}. "
                      "Escríbelo de nuevo, o /cancelar.")
    if any(c in limpio for c in "<>&") or any(ord(c) < 32 for c in limpio):
        return None, "Ese nombre tiene signos que no puedo mostrar (< > &). Escríbelo de nuevo sin ellos, o /cancelar."
    if limpio == fuente:
        return limpio, None                      # es el nombre original: equivale a quitar el nombre nuevo
    otros = [p for p in _pcs_conocidos() if p != fuente] + [v for k, v in NOMBRES_PC.items() if k != fuente]
    if any(limpio.lower() == o.lower() for o in otros):
        return None, "Ya hay otro PC que se muestra con ese nombre. Escribe uno distinto, o /cancelar."
    return limpio, None


def _iniciar_renombrar(chat_id):
    if not _es_admin(chat_id):
        _enviar_mensaje(chat_id, "🔒 Solo los administradores del bot pueden cambiar el nombre de un PC. "
                                 "Pídeselo a un administrador.")
        return
    pcs = _pcs_conocidos()
    if not pcs:
        _enviar_mensaje(chat_id, "Todavía ningún PC ha reportado al bot, así que no hay nada que renombrar. "
                                 "Aparecen aquí cuando el Extractor de ese PC manda su primer aviso.")
        return
    botones = [(_texto_pc_con_real(p), f"renpc:{_id_pc(p)}") for p in pcs]
    _enviar_mensaje(chat_id, "¿A cuál PC le quieres cambiar el nombre? (Es solo cómo se ve en este bot.)", botones=botones)


def _elegir_pc_para_renombrar(chat_id, id_pc):
    if not _es_admin(chat_id):
        _enviar_mensaje(chat_id, "🔒 Solo los administradores del bot pueden cambiar el nombre de un PC.")
        return
    fuente = next((p for p in _pcs_conocidos() if _id_pc(p) == id_pc), None)
    if not fuente:
        _enviar_mensaje(chat_id, "Ese PC ya no está en la lista. Escribe /renombrar para ver la lista de nuevo.")
        return
    ESPERA_PANTALLA.pop(str(chat_id), None)
    ESPERA_NOMBRE[str(chat_id)] = {"fuente": fuente, "ts": time.time()}
    actual = html.escape(_nombre_pc(fuente))
    texto = (f"✏️ Vas a cambiar el nombre de <b>{actual}</b>.\n\n"
             f"Escribe ahora el nombre nuevo (máximo {MAX_LARGO_NOMBRE_PC} letras). Por ejemplo: <b>PC VICTOR</b>")
    if _nombre_pc(fuente) != fuente:
        texto += f"\n\nPara volver al nombre original (<b>{html.escape(fuente)}</b>) escribe /original."
    texto += "\nPara no cambiar nada escribe /cancelar."
    _enviar_mensaje(chat_id, texto)


def _tiene_nombre_pendiente(chat_id) -> bool:
    pend = ESPERA_NOMBRE.get(str(chat_id))
    if pend and time.time() - pend["ts"] > VIGENCIA_NOMBRE_SEG:
        ESPERA_NOMBRE.pop(str(chat_id), None)
        return False
    return bool(pend)


def _quitar_nombre_pc(chat_id, fuente):
    with LOCK:
        NOMBRES_PC.pop(fuente, None)
        _guardar_nombres_pc_disco()
    ESPERA_NOMBRE.pop(str(chat_id), None)
    _enviar_mensaje(chat_id, f"✅ Listo: ese PC vuelve a mostrarse con su nombre original, <b>{html.escape(fuente)}</b>.")


def _procesar_nombre_nuevo(chat_id, texto_original):
    """Recibe el nombre que escribió un administrador. Si no sirve, le explica y sigue esperando."""
    pend = ESPERA_NOMBRE.get(str(chat_id))
    if not pend or not _es_admin(chat_id):
        ESPERA_NOMBRE.pop(str(chat_id), None)
        return
    fuente = pend["fuente"]
    limpio, motivo = _validar_nombre_pc(fuente, texto_original)
    if motivo:
        pend["ts"] = time.time()
        _enviar_mensaje(chat_id, "⚠️ " + motivo)
        return
    if limpio == fuente:
        _quitar_nombre_pc(chat_id, fuente)
        return
    with LOCK:
        NOMBRES_PC[fuente] = limpio
        _guardar_nombres_pc_disco()
    ESPERA_NOMBRE.pop(str(chat_id), None)
    _enviar_mensaje(
        chat_id,
        f"✅ Listo: <b>{html.escape(fuente)}</b> ahora se muestra como <b>{html.escape(limpio)}</b> en todos los mensajes "
        "del bot (estado, imagen, avisos y órdenes).\n\n"
        "El PC en sí no cambió: sigue recibiendo sus órdenes y guardando su historial igual que antes."
    )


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


def _destinos_fotos() -> list:
    """A quién le llegan las fotos automáticas: a todo el que está en el bot. Si no hay contraseña para entrar
    (TELEGRAM_CLAVE_ORDENES), cualquiera podría registrarse, así que solo a los administradores."""
    with LOCK:
        todos = set(USUARIOS_REGISTRADOS) if TELEGRAM_CLAVE_ORDENES else set()
    return sorted(todos | set(TELEGRAM_ADMIN_IDS))


def _enviar_foto_a_todos(foto: bytes, pie: str) -> bool:
    """True si al menos una persona la recibió. Va en varios hilos: un chat que tarde no atrasa a los demás."""
    with ThreadPoolExecutor(max_workers=6) as ex:
        return any(list(ex.map(lambda c: _enviar_foto(c, foto, pie), _destinos_fotos())))


def _en_hilo(funcion, *args):
    """Lo que habla con Telegram desde una petición del Extractor va aparte, para no hacerlo esperar."""
    threading.Thread(target=funcion, args=args, daemon=True).start()


def _enviar_a_todos(texto: str, botones=None):
    """Manda un mensaje AUTOMÁTICO a TODOS los chat_id registrados
    (cualquier persona que haya entrado al bot). Si no hay nadie registrado, no hace nada."""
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
        _enviar_mensaje(chat_id, texto, botones=botones) if botones else _enviar_mensaje(chat_id, texto)


def _enviar_foto(chat_id, contenido_bytes: bytes, texto_pie: str = ""):
    """Manda la tarjeta de estado como foto PNG (sendPhoto)."""
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        return False
    jpg = contenido_bytes[:2] == b"\xff\xd8"
    try:
        r = req_lib.post(
            f"{API_TELEGRAM}/sendPhoto",
            data={"chat_id": chat_id, "caption": texto_pie, "parse_mode": "HTML"},
            files={"photo": ("pantalla.jpg", contenido_bytes, "image/jpeg") if jpg else ("estado.png", contenido_bytes, "image/png")},
            timeout=20,
        )
        if not r.ok:
            print(f"[telegram] no aceptó la foto para {chat_id}: {r.status_code}", flush=True)
        return bool(r.ok)
    except Exception as e:
        print(f"[telegram] error enviando foto a {chat_id}: {type(e).__name__}", flush=True)
        return False


def _enviar_documento(chat_id, nombre_archivo: str, contenido_bytes: bytes, texto_pie: str = ""):
    """Manda un archivo (ej. el Excel de errores) a UN chat, vía
    sendDocument de Telegram -- a diferencia de sendMessage, este
    endpoint necesita multipart/form-data (el archivo va como
    'files', no como json)."""
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        return False
    try:
        r = req_lib.post(
            f"{API_TELEGRAM}/sendDocument",
            data={"chat_id": chat_id, "caption": texto_pie, "parse_mode": "HTML"},
            files={"document": (nombre_archivo, contenido_bytes)},
            timeout=50,
        )
        if not r.ok:
            print(f"[telegram] no aceptó el archivo para {chat_id}: {r.status_code}", flush=True)
        return bool(r.ok)
    except Exception as e:
        print(f"[telegram] error enviando documento a {chat_id}: {type(e).__name__}", flush=True)
        return False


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
        {"command": "version", "description": "Versión de cada PC y cuáles faltan por actualizar"},
        {"command": "errores", "description": "Casos con error y su motivo"},
        {"command": "caso", "description": "Buscar un caso: /caso 499330"},
        {"command": "pendientes", "description": "Excel con los casos por repetir"},
        {"command": "excel", "description": "Excel de resultados de un lote"},
        {"command": "log", "description": "Registro de un PC"},
        {"command": "pantalla", "description": "Foto de la pantalla de un PC"},
        {"command": "renombrar", "description": "Cambiar el nombre con que se ve un PC (administradores)"},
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


_PALABRAS_RENOMBRAR = ("renombrar pc", "cambiar nombre del pc", "cambiar el nombre del pc", "cambiar nombre de un pc",
                       "cambiar el nombre de un pc", "cambiarle el nombre al pc", "ponerle nombre al pc")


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
    sub = f"Fuente: {_nombre_pc(info.get('fuente'))}" + (f"  ·  {info['empresa']}" if info.get("empresa") else "")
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
        f"Fuente: {_nombre_pc(info.get('fuente'))}",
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
        lineas.append(f"Extractor: v{info['version']}")      # si hay una más nueva solo se dice en /version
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


# ── ¿Se atascó? ──
# Un proceso está atascado si pasa UMBRAL_ATASCADO_MINUTOS sin TERMINAR ningún caso, aunque el PC siga dando señales.
#   1.º  foto de la pantalla a todos, sin pedir clave (si no se puede, un aviso que dice por qué).
#   2.º  a los SEGUNDO_AVISO_MINUTOS sigue igual: un aviso más, sin foto, con un botón que sí pide la clave. Y no se insiste.
#   Cuando vuelve a terminar casos se avisa, y si se atasca más adelante empieza otra vez por la foto.
# Lo que se guarda en cada lote:  _avance = {n: casos terminados, ts: desde cuándo está en ese número}
#                                 _atasco = {ts, orden: id de la foto pedida, avisado: ya se avisó, segundo: ya salió el 2.º}
# No hay un reloj propio: Railway duerme el servicio cuando no hay tráfico. Se revisa cada vez que un Extractor habla con el bot.
SEGUNDO_AVISO_MINUTOS = float(os.environ.get("SEGUNDO_AVISO_MINUTOS", "30"))
ESPERA_FOTO_SEG = 120                  # si la foto no llega en este tiempo, se avisa sin ella
OLVIDAR_LOTE_HORAS = 24                # un lote del que no se sabe nada hace más de esto ya no se vigila
DATO_AUTOMATICA = "automatica"         # marca de la foto que pide el bot por su cuenta


def _casos_hechos(info) -> int:
    st = info.get("stats") or {}
    try:
        return int(st.get("ok") or 0) + int(st.get("err") or 0)
    except (TypeError, ValueError):
        return 0


def _texto_minutos(minutos) -> str:
    m = int(minutos)
    return f"{m} min" if m < 120 else f"{m // 60} horas"


def _boton_pantalla(fuente):
    return ("📷 Ver la pantalla", f"con:f:{_id_pc(fuente)}")


def _anotar_avance(info, evento):
    """(con LOCK tomado) Se llama con cada aviso. Devuelve el mensaje «siguió trabajando» si venía de un atasco ya avisado."""
    if evento == "terminado":
        info.pop("_avance", None); info.pop("_atasco", None); info.pop("_alertado_atascado", None)
        return ""
    n, previo = _casos_hechos(info), info.get("_avance")
    if evento != "iniciado" and previo and previo.get("n") == n:
        return ""
    info["_avance"] = {"n": n, "ts": time.time()}
    atasco, viejo = info.pop("_atasco", None) or {}, info.pop("_alertado_atascado", None)
    if evento == "iniciado" or not previo or not (atasco.get("avisado") or viejo):
        return ""
    total = (info.get("stats") or {}).get("total") or info.get("total_casos") or "?"
    return f"✅ <b>{html.escape(_nombre_pc(info.get('fuente')))}</b> siguió trabajando, ya va en {n} de {total}."


def _texto_atasco(info, minutos, sigue=False) -> str:
    total = (info.get("stats") or {}).get("total") or info.get("total_casos") or "?"
    return (f"⏱ <b>{html.escape(_nombre_pc(info.get('fuente')))}</b> {'sigue' if sigue else 'está'} atascado\n"
            f"{html.escape(str(info.get('empresa') or '?'))} · {html.escape(str(info.get('servidor') or '?'))}\n"
            f"Lleva {_texto_minutos(minutos)} sin terminar ningún caso. Va en {_casos_hechos(info)} de {total}.")


def _por_que_no_hay_foto(fuente) -> str:
    d = FUENTES_VERSION.get(fuente) or {}
    if time.time() - d.get("visto", 0) > PC_CONECTADO_SEG:
        return "El PC no responde: puede estar apagado, suspendido, sin internet o con el programa cerrado."
    t = _version_tupla(d.get("version"))
    if t is None or t < VERSION_CONSULTAS:
        return "Ese PC tiene una versión anterior del programa y no puede mandar la foto. Hay que actualizarlo."
    return "El PC no mandó la foto."


def _entregar_foto_atasco(orden, datos) -> bool:
    """Llegó (o no se pudo tomar) la foto que pidió el bot: a todos, sin clave."""
    with LOCK:
        info = dict(LOTES.get(orden.get("clave_lote")) or {})
        atasco = info.get("_atasco") or {}
        if atasco.get("orden") != orden["id"] or atasco.get("avisado"):
            return False                                          # ya siguió, terminó, o ya se avisó sin foto
        LOTES[orden["clave_lote"]]["_atasco"]["avisado"] = True
        _guardar_estado_disco()
    texto = _texto_atasco(info, (time.time() - (info.get("_avance") or {}).get("ts", time.time())) / 60)
    try:
        foto = base64.b64decode(datos.get("archivo_b64") or "", validate=True) if datos.get("ok") else b""
    except Exception:
        foto = b""
    if foto and _enviar_foto_a_todos(foto, f"{texto}\n🕐 {_ahora_colombia().strftime('%H:%M:%S')}"):
        return True
    motivo = html.escape(str(datos.get("mensaje") or "")[:300]) if not datos.get("ok") else ""
    _enviar_a_todos(f"{texto}\n\n{motivo or 'El PC no mandó la foto.'}")
    return False


def _revisar_lotes_atascados():
    """Mira todos los procesos en marcha y avisa lo que haga falta. Es barato: solo escribe si hay algo que avisar."""
    ahora, pedir_foto, avisos, cambio = time.time(), [], [], False
    with LOCK:
        for clave, info in LOTES.items():
            if info.get("evento") == "terminado" or ahora - info.get("_timestamp", 0) > OLVIDAR_LOTE_HORAS * 3600:
                continue
            if not info.get("_avance"):                            # lote de antes de esta versión: se empieza a contar desde su último aviso
                info["_avance"] = {"n": _casos_hechos(info), "ts": info.get("_timestamp", ahora)}
                if info.pop("_alertado_atascado", None):
                    info["_atasco"] = {"ts": ahora, "avisado": True, "segundo": True}
                cambio = True
            minutos, atasco = (ahora - info["_avance"]["ts"]) / 60, info.get("_atasco")
            if minutos < UMBRAL_ATASCADO_MINUTOS:
                continue
            if not atasco:
                info["_atasco"] = atasco = {"ts": ahora}
                cambio = True
                if _pc_listo(info.get("fuente"))[0]:
                    atasco["orden"] = uuid.uuid4().hex[:8]
                    pedir_foto.append((clave, info.get("fuente"), atasco["orden"]))
                else:
                    atasco["avisado"] = True
                    avisos.append((f"{_texto_atasco(info, minutos)}\n\n{_por_que_no_hay_foto(info.get('fuente'))}", None))
            elif not atasco.get("avisado"):
                if ahora - atasco["ts"] > ESPERA_FOTO_SEG:          # se pidió la foto y no llegó
                    atasco["avisado"], cambio = True, True
                    avisos.append((f"{_texto_atasco(info, minutos)}\n\n{_por_que_no_hay_foto(info.get('fuente'))}", None))
            elif not atasco.get("segundo") and ahora - atasco["ts"] >= SEGUNDO_AVISO_MINUTOS * 60:
                atasco["segundo"], cambio = True, True
                listo = _pc_listo(info.get("fuente"))[0]
                avisos.append((_texto_atasco(info, minutos, sigue=True) + ("" if listo else f"\n\n{_por_que_no_hay_foto(info.get('fuente'))}"),
                               [_boton_pantalla(info.get("fuente"))] if listo else None))
        for clave, fuente, oid in pedir_foto:
            ORDENES[oid] = {"id": oid, "comando": "pantalla", "fuente": fuente, "clave_lote": clave, "dato": DATO_AUTOMATICA, "busqueda": "",
                            "pedido_por": "", "ts": ahora, "estado": "pendiente", "mensaje": ""}
        if pedir_foto:
            _guardar_ordenes_disco()
        if cambio:
            _guardar_estado_disco()
    for texto, botones in avisos:
        _en_hilo(_enviar_a_todos, texto, botones)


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
            f"• {_nombre_pc(info.get('fuente'))} — {_etiqueta_lote(info)} "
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

    if not _autorizado(datos):
        return jsonify({"ok": False, "error": "token inválido"}), 403

    clave_lote = datos.get("clave_lote")
    if not clave_lote:
        return jsonify({"ok": False, "error": "falta clave_lote"}), 400

    _registrar_y_avisar_pc(datos.get("fuente"), datos.get("version"))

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
                f"Fuente: {_nombre_pc(datos.get('fuente') or info_borrada.get('fuente'))}\n\n"
                f"Ya no hay ningún proceso activo para este lote."
            )
        return jsonify({"ok": True})

    with LOCK:
        info = LOTES.get(clave_lote, {})
        inicio_previo = info.get("_inicio_timestamp")  # se preserva entre avisos, ver abajo
        info.update(datos)
        _limpiar_lote(info)      # nunca se guarda la clave; y si el lote volvió a correr, ya no está «detenido»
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
        # ¿Terminó algún caso desde el último aviso? De eso depende saber si está atascado (ver _revisar_lotes_atascados).
        siguio = _anotar_avance(info, datos.get("evento"))
        if datos.get("evento") == "iniciado":          # un PC solo corre un proceso: si dejó otro a medias, ese ya no se vigila
            for c, otro in LOTES.items():
                if c != clave_lote and otro.get("fuente") == info.get("fuente") and otro.get("evento") != "terminado":
                    otro["_avance"] = {"n": _casos_hechos(otro), "ts": time.time()}
                    otro["_atasco"] = {"ts": time.time(), "avisado": True, "segundo": True}
        info.pop("continua", None)                     # solo sirve para el mensaje de este aviso
        LOTES[clave_lote] = info
        _guardar_estado_disco()
    if siguio:
        _enviar_a_todos(siguio)

    # Aviso AUTOMÁTICO al INICIAR -- todos los registrados se enteran
    # sin tener que preguntar /estado.
    if datos.get("evento") == "iniciado" and datos.get("continua"):      # se actualizó con un proceso en marcha y siguió
        _enviar_a_todos(
            f"🔄 <b>{html.escape(_nombre_pc(info.get('fuente')))}</b> se actualizó"
            f"{' a la v' + html.escape(str(datos.get('version'))) if datos.get('version') else ''} y siguió donde iba\n\n"
            f"{_etiqueta_lote(info)}\n"
            f"Va en {_casos_hechos(info)} de {(info.get('stats') or {}).get('total') or info.get('total_casos') or '?'}."
        )
    elif datos.get("evento") == "iniciado":
        stats = datos.get("stats", {}) or {}
        total = stats.get("total", datos.get("total_casos", "?"))
        _enviar_a_todos(
            f"▶️ <b>Lote iniciado</b>\n\n"
            f"<b>{_etiqueta_lote(info)}</b>\n"
            f"Fuente: {_nombre_pc(datos.get('fuente') or info.get('fuente'))}\n"
            f"Casos: {total}\n\n"
            f"Te aviso cuando termine (o si se atasca). También puedes escribir /estado."
        )

    # Avisos de sesión / token (el Extractor los manda al renovar o pausar)
    _evt_token = (datos.get("evento") or "").strip()
    if _evt_token in ("token_renovado", "token_pausa", "token_reanudado", "token_error", "token_aviso"):
        _msg = (datos.get("mensaje") or "").strip()
        _etiq = _etiqueta_lote(info) if info else (clave_lote or "—")
        _fuente = _nombre_pc(datos.get("fuente") or (info or {}).get("fuente"))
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

        # Lo detuvo una persona: sin foto, con un botón para quien quiera verla. (Si paró por un error, la foto llega sola.)
        fuente = info.get("fuente")
        ver = [_boton_pantalla(fuente)] if datos.get("detenido") and _pc_listo(fuente)[0] else None
        _enviar_a_todos(f"{encabezado}\n\n{_texto_estado(clave_lote)}", botones=ver)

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
        _responder_callback(cq["id"])
        if chat_id and not _puede_entrar(chat_id):
            _pedir_entrada(chat_id)
            return jsonify({"ok": True})
        if chat_id:
            _registrar_usuario(chat_id)

        if data.startswith("renpc:"):
            if chat_id:
                _elegir_pc_para_renombrar(chat_id, data[len("renpc:"):])
            return jsonify({"ok": True})

        if data.startswith("vin:"):
            if chat_id:
                _manejar_callback_vincular(chat_id, data)
            return jsonify({"ok": True})

        if data.startswith("con:"):
            if chat_id:
                _manejar_callback_consulta(chat_id, data)
            return jsonify({"ok": True})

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
    # Si se le pidió la contraseña, lo que escribió puede ser la contraseña: no se anota en el registro de Railway.
    secreto = bool(TELEGRAM_CLAVE_ORDENES) and texto == TELEGRAM_CLAVE_ORDENES.strip().lower()      # la escribió cuando ya no se le pedía
    secreto = secreto or not chat_id or not _puede_entrar(chat_id) or _tiene_clave_pendiente(chat_id) or str(chat_id) in ESPERA_PANTALLA
    print(f"[webhook] mensaje recibido de {chat_id}: {'(no se anota)' if secreto else repr(texto[:50])}", flush=True)

    if not chat_id:
        # Update sin chat identificable (raro, pero no debe tronar) --
        # no hay a quién responder.
        return jsonify({"ok": True})

    # Los avisos traen datos de pacientes: quien escribe por primera vez pone la contraseña una sola vez.
    if not _puede_entrar(chat_id):
        if _tiene_clave_pendiente(chat_id) and not texto.startswith("/"):
            _procesar_intento_clave(chat_id, (mensaje.get("text") or "").strip(), mensaje.get("message_id"))
        else:
            _pedir_entrada(chat_id)
        return jsonify({"ok": True})

    # Los de siempre quedan registrados con cualquier mensaje (así reciben los avisos automáticos).
    es_nuevo = _registrar_usuario(chat_id)

    if _tiene_nombre_pendiente(chat_id):
        if texto.startswith("/original"):
            if _es_admin(chat_id):
                _quitar_nombre_pc(chat_id, ESPERA_NOMBRE[str(chat_id)]["fuente"])
            else:
                ESPERA_NOMBRE.pop(str(chat_id), None)
            return jsonify({"ok": True})
        if texto.startswith("/"):                      # escribió otro comando: se abandona el cambio de nombre
            ESPERA_NOMBRE.pop(str(chat_id), None)
            if texto.startswith("/cancelar"):
                _enviar_mensaje(chat_id, "De acuerdo, no se cambió ningún nombre.")
                return jsonify({"ok": True})
        else:
            _procesar_nombre_nuevo(chat_id, (mensaje.get("text") or "").strip())
            return jsonify({"ok": True})

    if texto.startswith("/renombrar") or _coincide_alguna(texto, _PALABRAS_RENOMBRAR):
        _iniciar_renombrar(chat_id)
        return jsonify({"ok": True})

    if _tiene_clave_pendiente(chat_id):
        if texto.startswith("/"):                      # escribió otro comando: se abandona la orden
            _cancelar_clave_pendiente(chat_id)
            if texto.startswith("/cancelar"):
                _enviar_mensaje(chat_id, "De acuerdo, cancelado.")
                return jsonify({"ok": True})
        else:
            _procesar_intento_clave(chat_id, (mensaje.get("text") or "").strip(), mensaje.get("message_id"))
            return jsonify({"ok": True})

    if str(chat_id) in ESPERA_PANTALLA and not re.fullmatch(r"[0-9]{4}", texto) and time.time() - ESPERA_PANTALLA[str(chat_id)]["ts"] > VIGENCIA_CLAVE_SEG:
        ESPERA_PANTALLA.pop(str(chat_id), None)        # la foto se quedó sin clave hace rato y esto es otra cosa: se atiende normal
    if str(chat_id) in ESPERA_PANTALLA:
        if texto.startswith("/"):                      # escribió otro comando: se abandona la foto
            ESPERA_PANTALLA.pop(str(chat_id), None)
            if texto.startswith("/cancelar"):
                _enviar_mensaje(chat_id, "De acuerdo, cancelado.")
                return jsonify({"ok": True})
        else:
            _recibir_clave_pantalla(chat_id, texto, mensaje.get("message_id"))
            return jsonify({"ok": True})

    if re.fullmatch(r"/versi[oó]n(@\w+)?", texto):      # solo con el comando: nunca sale por su cuenta
        _enviar_mensaje(chat_id, _texto_versiones())
        return jsonify({"ok": True})

    consulta = _detectar_consulta(texto)
    if consulta:
        _iniciar_consulta(chat_id, *consulta)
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
            "• /version — la versión de cada PC y cuáles faltan por actualizar.\n"
            "• \"mándame una imagen\" — una tarjeta con la barra de progreso "
            "del lote (/imagen; no es una captura de pantalla del Extractor, "
            "es un gráfico generado con los mismos datos).\n"
            "• \"elimina el lote\" — borra de la lista un lote ya terminado, "
            "pidiendo confirmación antes (/eliminar).\n"
            "• /renombrar — cambia el nombre con que se ve un PC en el bot (solo administradores).\n\n"
            "<b>Ver más detalle (pide contraseña)</b>:\n"
            "• /errores — los casos que fallaron y por qué.\n"
            "• /caso 499330 — qué pasó con un caso (también sirve escribir solo el número).\n"
            "• /pendientes — Excel con los casos por repetir, listo para volver a cargar.\n"
            "• /excel — Excel de resultados.\n"
            "• /log — el registro de un PC.\n"
            "• /pantalla — foto de lo que muestra un PC. Si ese PC tiene clave, te la pido.\n\n"
            "<b>Órdenes (piden contraseña)</b>:\n"
            "• /detener — detiene un lote en proceso.\n"
            "• /reanudar — retoma un lote detenido donde quedó.\n"
            "• /reiniciar — lo detiene y lo reanuda.\n"
            "Siempre pido confirmación con un botón y luego la contraseña de órdenes.\n\n"
            "También te aviso <b>sin que preguntes nada</b> (a todos los registrados) "
            "cuando un lote <b>inicia</b> o <b>termina</b> (con alerta si hubo muchos errores), "
            f"o si se borró el progreso. Si un proceso se detiene solo o lleva {UMBRAL_ATASCADO_MINUTOS:g} minutos sin "
            "terminar ningún caso, te llega la <b>foto de la pantalla</b>, sin pedirla ni escribir clave."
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
# Versiones del Extractor: qué versión corre cada PC (se consulta con /version)
# ─────────────────────────────────────────────────────────────
# Cada PC manda su `version` en los avisos y en la consulta de órdenes (el Extractor v1.2.1 o más nuevo). El bot la anota.
# NO hay avisos ni recordatorios automáticos de versión: GitHub solo se consulta cuando alguien escribe /version.
FUENTES_VERSION = {}     # fuente -> {"version": "1.2.1", "visto": timestamp}
_ULTIMA_PUBLICADA = {"version": ""}                      # última versión publicada en GitHub vista por el bot


def _version_tupla(texto):
    """'v1.2.10' -> (1, 2, 10). Devuelve None si no tiene forma de versión."""
    m = re.fullmatch(r"\s*[vV]?(\d+)\.(\d+)\.(\d+)\s*", str(texto or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def _guardar_versiones_disco():
    try:
        _escribir_json(ARCHIVO_VERSIONES, {"fuentes": FUENTES_VERSION, "publicada": _ULTIMA_PUBLICADA["version"]})
    except Exception as e:
        print(f"[versiones] no se pudo guardar versiones_extractor.json: {e}", flush=True)


def _cargar_versiones_disco():
    try:
        d = _leer_guardado(ARCHIVO_VERSIONES)
        if d is not None:
            FUENTES_VERSION.update(d.get("fuentes") or {})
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
        f"Nombre: <b>{_nombre_pc(fuente)}</b>\n"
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


def _hace_cuanto(ts) -> str:
    seg = max(0, time.time() - ts)
    if seg < 120:
        return "conectado ahora"
    if seg < 3600:
        return f"visto hace {int(seg // 60)} min"
    if seg < 86400:
        return f"visto hace {int(seg // 3600)} h"
    dias = int(seg // 86400)
    return f"visto hace {dias} día" + ("s" if dias != 1 else "")


def _texto_versiones() -> str:
    """/version: la última publicada en GitHub y qué versión tiene cada PC. Solo sale al pedirla; no hay avisos automáticos."""
    recien = _consultar_ultima_version()
    if recien and recien != _ULTIMA_PUBLICADA["version"]:
        with LOCK:
            _ULTIMA_PUBLICADA["version"] = recien
            _guardar_versiones_disco()
    ultima = _ULTIMA_PUBLICADA["version"]
    objetivo = _version_tupla(ultima)
    with LOCK:
        fuentes = {f: dict(d) for f, d in FUENTES_VERSION.items()}
        lotes = [dict(i) for i in LOTES.values()]
    if not fuentes:
        return "Todavía ningún PC ha reportado al bot."
    corriendo = set()
    for i in lotes:                                  # un aviso de lote también cuenta como «visto»
        d = fuentes.get(i.get("fuente"))
        if d is None:
            continue
        d["visto"] = max(d.get("visto", 0), i.get("_timestamp", 0))
        if i.get("evento") != "terminado" and time.time() - i.get("_timestamp", 0) < UMBRAL_ATASCADO_MINUTOS * 60:
            corriendo.add(i.get("fuente"))
    grupos = {"falta": [], "sin": [], "dia": [], "inactivo": []}
    for f, d in sorted(fuentes.items(), key=lambda x: _nombre_pc(x[0]).lower()):
        t = _version_tupla(d.get("version"))
        linea = f"• {(_id_de(f) + ' · ') if _id_de(f) else ''}<b>{html.escape(_nombre_pc(f))}</b> — {'v' + d['version'] if t else 'versión desconocida'} · {_hace_cuanto(d.get('visto', 0))}"
        if time.time() - d.get("visto", 0) > DIAS_PC_ACTIVO * 86400:
            grupos["inactivo"].append(linea)
        elif t is None or objetivo is None:
            grupos["sin"].append(linea)
        elif t < objetivo:
            grupos["falta"].append(linea + ("\n   Tiene un lote corriendo: actualízalo cuando termine." if f in corriendo else ""))
        else:
            grupos["dia"].append(linea)
    lineas = ["🆙 <b>Versiones del Extractor</b>", "",
              f"Última publicada: <b>v{ultima}</b>" + ("" if recien else " (no pude consultar GitHub ahora; es la última que vi)")
              if ultima else "No pude consultar en GitHub cuál es la última publicada."]
    for clave, titulo in (("falta", "⚠️ <b>Faltan por actualizar</b>"), ("sin", "❔ <b>Sin comparar</b>"),
                          ("dia", "✅ <b>Al día</b>"), ("inactivo", f"💤 <b>Sin reportar hace más de {DIAS_PC_ACTIVO:g} días</b>")):
        if grupos[clave]:
            lineas += ["", f"{titulo} ({len(grupos[clave])})", *grupos[clave]]
    if grupos["falta"]:
        lineas += ["", "Cómo se actualiza: en ese PC, botón «Actualizaciones» (la nube) → Buscar → Instalar."]
    return "\n".join(lineas)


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


def _puede_entrar(chat_id) -> bool:
    """¿Ya está en el bot? Sin contraseña definida en Railway, entra cualquiera (como antes)."""
    return not TELEGRAM_CLAVE_ORDENES or _es_admin(chat_id) or str(chat_id) in USUARIOS_REGISTRADOS


def _pedir_entrada(chat_id):
    espera = _segundos_bloqueado(chat_id)
    if espera:
        _enviar_mensaje(chat_id, f"🔒 Demasiados intentos fallidos. Intenta de nuevo en {espera // 60 + 1} min.")
        return
    ESPERA_CLAVE[str(chat_id)] = {"entrada": True, "ts": time.time()}
    _enviar_mensaje(chat_id, "👋 Hola. Para entrar, escribe la <b>contraseña</b> del bot.\n\nSolo se pide esta vez, y borro tu mensaje apenas lo lea.")


def _pedir_clave(chat_id, comando: str, clave_lote: str):
    espera = _segundos_bloqueado(chat_id)
    if espera:
        _enviar_mensaje(chat_id, f"🔒 Demasiados intentos fallidos. Intenta de nuevo en {espera // 60 + 1} min.")
        return
    ESPERA_PANTALLA.pop(str(chat_id), None)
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
        if pend.get("entrada"):
            _registrar_usuario(chat_id)
            _enviar_mensaje(chat_id, "✅ Listo, ya estás en el bot. Te aviso cuando un proceso empiece, termine o se atasque.\n\nEscribe /ayuda para ver qué puedes pedir.")
            return
        if pend.get("consulta") or pend.get("boton"):
            CONSULTA_PERMITIDA[clave_chat] = time.time() + CONSULTA_HORAS * 3600
            if pend.get("boton"):
                _manejar_callback_consulta(chat_id, pend["boton"])
            else:
                _elegir_destino_consulta(chat_id, *pend["consulta"])
            return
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
        _enviar_mensaje(chat_id, f"🔒 Contraseña incorrecta {MAX_INTENTOS_CLAVE} veces. Cancelado y bloqueado {BLOQUEO_CLAVE_SEG // 60} min.")
    else:
        _enviar_mensaje(chat_id, f"❌ Contraseña incorrecta ({est['n']}/{MAX_INTENTOS_CLAVE}). Inténtalo de nuevo"
                                 + ("." if pend.get("entrada") else " o escribe /cancelar."))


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
    botones = [(_etiqueta_lote(i) + f" · {_nombre_pc(i.get('fuente'))}", f"ord:{_clave_corta(comando)}:{c}") for c, i in candidatos.items()]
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
        f"<b>{_etiqueta_lote(info)}</b>\nFuente: {_nombre_pc(info.get('fuente'))}{extra}",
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
        f"📨 Orden <b>{NOMBRE_ORDEN[comando]}</b> enviada a <b>{_nombre_pc(orden['fuente'])}</b>.\n"
        f"El Extractor la recoge en unos segundos (hasta ~15 s) y te aviso cuando la ejecute. "
        f"Si no responde en {VIGENCIA_ORDEN_SEG // 60} min, se descarta."
    )


# ─────────────────────────────────────────────────────────────
# Consultas a un PC (v9): /errores /caso /pendientes /excel /log /pantalla
# ─────────────────────────────────────────────────────────────
# Viajan por la misma cola que las órdenes, pero solo LEEN: el Extractor de ese PC prepara la respuesta y la manda a
# /comandos/resultado (con el archivo dentro, si lleva). El bot la reenvía a quien la pidió y NO guarda el archivo.
#
# Quién puede: los administradores, o quien escriba la contraseña de órdenes (vale CONSULTA_HORAS horas en ese chat).
# Se exige porque los archivos y la foto pueden traer datos de pacientes, y cualquiera puede escribirle al bot.
# Las fotos que un PC manda solo al detenerse (/foto-parada) van ÚNICAMENTE a los administradores.
CONSULTAS = {"errores": "e", "pendientes": "p", "excel": "x", "log": "l", "pantalla": "f", "caso": "c"}
CONSULTA_DE = {v: k for k, v in CONSULTAS.items()}
NOMBRE_CONSULTA = {"errores": "los casos con error", "pendientes": "los casos por repetir", "excel": "el Excel de resultados",
                   "log": "el registro", "pantalla": "la foto de la pantalla", "caso": "el caso"}
VERSION_CONSULTAS = (1, 6, 0)          # el Extractor responde consultas desde esta versión
PC_CONECTADO_SEG = 90                  # un Extractor abierto pregunta cada ~10 s: si calla más que esto, está cerrado
CONSULTA_HORAS = float(os.environ.get("CONSULTA_HORAS", "12"))
MAX_FOTO_PARADA_SEG = 60               # máximo una foto de parada por PC en este tiempo
CONSULTA_PERMITIDA = {}                # chat_id -> hasta cuándo (solo memoria: si el bot se reinicia, se pide otra vez)
BUSQUEDAS_CASO = {}                    # id -> {chat, caso, faltan: {fuente}, halladas: n, revisados: [fuente], ts}
_ULTIMA_FOTO_PARADA = {}               # fuente -> momento

_FRASES_CONSULTA = (
    ("pantalla", ("foto de la pantalla", "foto de pantalla", "captura de pantalla", "pantallazo")),
    ("errores", ("casos con error", "casos fallaron", "casos que fallaron", "que errores", "qué errores")),
    ("pendientes", ("casos pendientes", "casos por repetir", "casos faltan", "excel de pendientes")),
    ("excel", ("el excel", "excel de resultados")),
)


def _detectar_consulta(texto: str):
    """(comando, dato) si el texto (en minúsculas) pide una consulta; None si no."""
    m = re.match(r"/(errores|caso|pendientes|excel|log|pantalla)(?:@\w+)?(?:\s+(.*))?$", texto, re.S)
    if m:
        return m.group(1), (m.group(2) or "").strip()
    if re.fullmatch(r"\d{4,12}", texto):                         # solo un número: es un caso
        return "caso", texto
    if not texto.startswith("/"):
        for comando, frases in _FRASES_CONSULTA:
            if _coincide_alguna(texto, frases):
                return comando, ""
    return None


def _es_pc_privado(fuente) -> bool:
    return bool(PC_PRIVADO) and any(_nombre_simple(x) in PC_PRIVADO for x in (fuente, _nombre_pc(fuente), _id_de(fuente)) if x)


def _puede_ver_pantalla(chat_id, fuente) -> bool:
    """Con clave propia, la puede pedir quien la sepa. Sin clave: la de un PC privado (PC_PRIVADO) solo la ve el dueño."""
    if _equipo_con_clave(fuente):
        return True
    dueno = str(TELEGRAM_CHAT_ID or "").strip()
    return not _es_pc_privado(fuente) or (bool(dueno) and str(chat_id) == dueno)


def _consulta_autorizada(chat_id) -> bool:
    return _es_admin(chat_id) or CONSULTA_PERMITIDA.get(str(chat_id), 0) > time.time()


def _pc_listo(fuente):
    """(True, '') si ese PC puede contestar ahora, o (False, motivo)."""
    d = FUENTES_VERSION.get(fuente) or {}
    t = _version_tupla(d.get("version"))
    if t is None or t < VERSION_CONSULTAS:
        necesita = ".".join(str(x) for x in VERSION_CONSULTAS)
        return False, f"tiene el Extractor {'v' + d['version'] if d.get('version') else 'sin versión conocida'} y hace falta la v{necesita}"
    if time.time() - d.get("visto", 0) > PC_CONECTADO_SEG:
        return False, "no está conectado: el Extractor debe estar abierto en ese PC"
    return True, ""


def _iniciar_consulta(chat_id, comando: str, dato: str = ""):
    if comando == "caso":
        dato = re.sub(r"\D", "", dato)
        if not dato:
            _enviar_mensaje(chat_id, "Escribe el número del caso. Por ejemplo: /caso 499330")
            return
    if _consulta_autorizada(chat_id):
        _elegir_destino_consulta(chat_id, comando, dato)
    else:
        _pedir_permiso_consulta(chat_id, consulta=(comando, dato))


def _pedir_permiso_consulta(chat_id, **pendiente):
    """Pide la contraseña y, al escribirla bien, sigue con lo que la persona quería: `consulta` (un comando) o `boton`."""
    if not TELEGRAM_CLAVE_ORDENES:
        _enviar_mensaje(chat_id, "🔒 Esta consulta es solo para los administradores del bot.\n\n"
                                 f"Tu chat_id es <code>{chat_id}</code>: pídele a un administrador que te agregue.")
        return
    espera = _segundos_bloqueado(chat_id)
    if espera:
        _enviar_mensaje(chat_id, f"🔒 Demasiados intentos fallidos. Intenta de nuevo en {espera // 60 + 1} min.")
        return
    ESPERA_PANTALLA.pop(str(chat_id), None)
    ESPERA_CLAVE[str(chat_id)] = {**pendiente, "ts": time.time()}
    _enviar_mensaje(chat_id, "🔑 Escribe la <b>contraseña</b> para ver esta información. "
                             f"Te sirve por {CONSULTA_HORAS:g} horas en este chat, y borro tu mensaje apenas la lea.\n"
                             "Para cancelar, escribe /cancelar.")


def _elegir_destino_consulta(chat_id, comando: str, dato: str):
    if comando == "caso":
        _buscar_caso(chat_id, dato)
        return
    letra = CONSULTAS[comando]
    if comando in ("log", "pantalla"):                           # son del PC, no de un lote
        limite = time.time() - 48 * 3600
        pcs = [f for f in _pcs_conocidos() if (FUENTES_VERSION.get(f) or {}).get("visto", 0) >= limite]
        if dato:
            pcs = [f for f in pcs if dato in f.lower() or dato in _nombre_pc(f).lower() or dato in _id_de(f).lower()]
        if comando == "pantalla":
            visibles = [f for f in pcs if _puede_ver_pantalla(chat_id, f)]
            if dato and pcs and not visibles:
                _enviar_mensaje(chat_id, "🔒 Ese PC es privado.")
                return
            pcs = visibles
        opciones = [(_nombre_pc(f), f"con:{letra}:{_id_pc(f)}") for f in pcs]
        nada = f"No encontré un PC activo que se llame «{html.escape(dato)}»." if dato else "Ningún PC se ha conectado en los últimos dos días."
        pregunta = "¿De cuál PC?"
    else:
        lotes = _lotes_activos_recientes()
        if dato:
            lotes = {c: i for c, i in lotes.items() if any(dato in x.lower() for x in (str(i.get("fuente", "")), _nombre_pc(i.get("fuente")), _id_de(i.get("fuente"))))}
        opciones = [(f"{_nombre_pc(i.get('fuente'))} · {_etiqueta_lote(i)}", f"con:{letra}:{c}") for c, i in lotes.items()]
        nada = f"No encontré lotes recientes de «{html.escape(dato)}»." if dato else "No hay lotes de los últimos dos días."
        pregunta = "¿De cuál lote?"
    if not opciones:
        _enviar_mensaje(chat_id, nada)
    elif len(opciones) == 1:
        _manejar_callback_consulta(chat_id, opciones[0][1])
    else:
        _enviar_mensaje(chat_id, pregunta, botones=opciones)


def _manejar_callback_consulta(chat_id, data: str):
    """Botones «con:<letra>:<lote o PC>[:<opción>]»."""
    if not _consulta_autorizada(chat_id):
        _pedir_permiso_consulta(chat_id, boton=data)
        return
    partes = data.split(":")
    comando = CONSULTA_DE.get(partes[1]) if len(partes) >= 3 else None
    if not comando or comando == "caso":
        _enviar_mensaje(chat_id, "No entendí esa opción.")
        return
    clave = opcion = ""
    if comando in ("log", "pantalla"):
        fuente = next((f for f in _pcs_conocidos() if _id_pc(f) == partes[2]), None)
        opcion = partes[3] if len(partes) > 3 else ""
        if fuente is None:
            _enviar_mensaje(chat_id, "Ese PC ya no está en la lista.")
            return
        if comando == "pantalla" and not _puede_ver_pantalla(chat_id, fuente):
            _enviar_mensaje(chat_id, "🔒 Ese PC es privado.")
            return
        if comando == "pantalla":
            if not _pantalla_lista():
                _enviar_mensaje(chat_id, "⚠️ No pude revisar la clave de ese PC. Inténtalo en un minuto.")
                return
            eid = _equipo_con_clave(fuente)
            if eid and _pc_listo(fuente)[0] and PANTALLA["permisos"].get(f"{chat_id}|{eid}", 0) < time.time():
                _pedir_clave_pantalla(chat_id, fuente, eid)
                return
        if comando == "log" and opcion not in ("p", "t"):
            _enviar_mensaje(chat_id, f"¿Qué registro de <b>{html.escape(_nombre_pc(fuente))}</b> quieres?", botones=[
                ("📄 El que se ve en la pantalla", f"con:l:{partes[2]}:p"), ("🔬 Técnico, para soporte", f"con:l:{partes[2]}:t")])
            return
    else:
        clave = partes[2]
        fuente = (LOTES.get(clave) or {}).get("fuente")
        if not fuente:
            _enviar_mensaje(chat_id, "Ese lote ya no está en la lista.")
            return
    listo, motivo = _pc_listo(fuente)
    if not listo:
        _enviar_mensaje(chat_id, f"⚠️ <b>{html.escape(_nombre_pc(fuente))}</b> {motivo}.")
        return
    _crear_consulta(chat_id, comando, fuente, clave, {"t": "tecnico", "p": "pantalla"}.get(opcion, ""))
    _enviar_mensaje(chat_id, f"⏳ Pidiendo {NOMBRE_CONSULTA[comando]} a <b>{html.escape(_nombre_pc(fuente))}</b>. Llega en unos segundos.")


def _crear_consulta(chat_id, comando, fuente, clave_lote="", dato="", busqueda=""):
    orden = {"id": uuid.uuid4().hex[:8], "comando": comando, "fuente": fuente, "clave_lote": clave_lote, "dato": dato,
             "busqueda": busqueda, "pedido_por": str(chat_id), "ts": time.time(), "estado": "pendiente", "mensaje": ""}
    with LOCK:
        ORDENES[orden["id"]] = orden
        _guardar_ordenes_disco()
    return orden


def _buscar_caso(chat_id, no_caso: str):
    """El bot no guarda los casos: se le pregunta a todos los PC conectados y cada uno busca en sus lotes."""
    limite = time.time() - 48 * 3600
    pcs = [f for f in _pcs_conocidos() if (FUENTES_VERSION.get(f) or {}).get("visto", 0) >= limite]
    listos, no_listos = [], []
    for f in pcs:
        ok, motivo = _pc_listo(f)
        (listos if ok else no_listos).append((f, motivo))
    aviso = "".join(f"\n• {html.escape(_nombre_pc(f))} {m}." for f, m in no_listos)
    if not listos:
        _enviar_mensaje(chat_id, f"⚠️ Ahora mismo no hay ningún PC que pueda buscar el caso {no_caso}." + aviso)
        return
    bid = uuid.uuid4().hex[:8]
    with LOCK:
        for viejo in [k for k, b in BUSQUEDAS_CASO.items() if time.time() - b["ts"] > VIGENCIA_ORDEN_SEG]:
            del BUSQUEDAS_CASO[viejo]
        BUSQUEDAS_CASO[bid] = {"caso": no_caso, "faltan": {f for f, _ in listos}, "revisados": [], "halladas": 0, "ts": time.time()}
    _enviar_mensaje(chat_id, f"⏳ Buscando el caso {no_caso} en {', '.join(html.escape(_nombre_pc(f)) for f, _ in listos)}."
                    + (f"\n\nNo pude preguntar en:{aviso}" if aviso else ""))
    for f, _ in listos:
        _crear_consulta(chat_id, "caso", f, dato=no_caso, busqueda=bid)


_ICONO_ESTADO = {"COMPLETO": "✅", "INCOMPLETO": "🟡", "SIN DOCUMENTOS": "❌", "ERROR": "❌", "SIN PROCESAR": "⏳"}


def _texto_caso(fuente, datos) -> str:
    lineas = [f"🔎 <b>Caso {html.escape(str(datos.get('caso', '')))}</b> · {html.escape(_nombre_pc(fuente))}"]
    for e in (datos.get("encontrados") or [])[:3]:
        v = {k: html.escape(str(e.get(k) or "")) for k in ("empresa", "estado", "factura", "siras", "cedula", "tarjeta", "motivo", "lote_actualizado")}
        lineas += ["", f"{_ICONO_ESTADO.get(e.get('estado'), '•')} <b>{v['estado']}</b> · {v['empresa']}" + (f" · Factura {v['factura']}" if v["factura"] else "")]
        if e.get("estado") in ("COMPLETO", "INCOMPLETO"):
            lineas.append(f"SIRAS: {v['siras'] or '–'} · Cédula: {v['cedula'] or '–'} · Tarjeta: {v['tarjeta'] or '–'}")
        if v["motivo"]:
            lineas.append(v["motivo"])
        lineas.append(f"<i>Lote actualizado: {v['lote_actualizado']}</i>")
    return "\n".join(lineas)


def _texto_errores(fuente, clave_lote, datos) -> str:
    """Los casos con error agrupados por motivo (cabe en un mensaje de Telegram)."""
    info = LOTES.get(clave_lote) or {}
    titulo = f"<b>{html.escape(_nombre_pc(fuente))}</b>" + (f" · {html.escape(_etiqueta_lote(info))}" if info else "")
    total = int(datos.get("total") or 0)
    if not total:
        return f"✅ {titulo}\n\nNingún caso con error hasta ahora."
    grupos = {}
    for par in datos.get("casos") or []:
        grupos.setdefault(str(par[1]), []).append(str(par[0]))
    texto = f"❌ {titulo}\n\n<b>{total} caso(s) con error</b>"
    for motivo, casos in sorted(grupos.items(), key=lambda g: -len(g[1])):
        muestra = ", ".join(casos[:40]) + (f" y {len(casos) - 40} más" if len(casos) > 40 else "")
        bloque = f"\n\n<b>{html.escape(motivo[:200])}</b> ({len(casos)})\n{html.escape(muestra)}"
        if len(texto) + len(bloque) > 3700:
            texto += "\n\nHay más motivos: pide /excel para verlos todos."
            break
        texto += bloque
    return texto + "\n\nPara volver a cargarlos: /pendientes"


def _entregar_consulta(orden, datos):
    """Llegó la respuesta de un PC: se le manda SOLO a quien la pidió. Devuelve True si salió bien."""
    if orden.get("dato") == DATO_AUTOMATICA:
        return _entregar_foto_atasco(orden, datos)
    chat, comando, fuente = orden["pedido_por"], orden["comando"], orden["fuente"]
    ok, mensaje, info = bool(datos.get("ok")), html.escape(str(datos.get("mensaje") or "")[:500]), datos.get("datos") or {}
    pc = f"<b>{html.escape(_nombre_pc(fuente))}</b>"
    if comando == "caso":
        encontrados = info.get("encontrados") or []
        with LOCK:
            b = BUSQUEDAS_CASO.get(orden.get("busqueda"))
            if b:
                b["faltan"].discard(fuente); b["revisados"].append(fuente); b["halladas"] += len(encontrados)
            cerrar = b if b and not b["faltan"] else None
            if cerrar:
                BUSQUEDAS_CASO.pop(orden.get("busqueda"), None)
        if ok and encontrados:
            _enviar_mensaje(chat, _texto_caso(fuente, info))
        elif b is None:                                          # el bot se reinició a mitad de la búsqueda
            _enviar_mensaje(chat, f"El caso {html.escape(orden.get('dato', ''))} no está en los lotes de {pc}.")
        if cerrar and not cerrar["halladas"]:
            _enviar_mensaje(chat, f"No encontré el caso {cerrar['caso']} en los lotes guardados de "
                            + ", ".join(html.escape(_nombre_pc(f)) for f in cerrar["revisados"]) + ".")
        return ok
    if not ok:
        _enviar_mensaje(chat, f"⚠️ {pc}: {mensaje or 'no pudo preparar la respuesta.'}")
        return False
    if comando == "errores":
        _enviar_mensaje(chat, _texto_errores(fuente, orden.get("clave_lote"), info))
        return True
    try:
        contenido = base64.b64decode(datos.get("archivo_b64") or "", validate=True)
    except Exception:
        contenido = b""
    nombre = re.sub(r"[^\w.\-]", "_", str(datos.get("nombre_archivo") or "archivo"))[:80]
    if comando == "pendientes":
        repetir = int(info.get("con_error") or 0) + int(info.get("sin_documentos") or 0) + int(info.get("sin_procesar") or 0)
        if not repetir:
            _enviar_mensaje(chat, f"✅ {pc}: no hay casos por repetir.")
            return True
        pie = (f"📋 Casos por repetir de {pc}\n❌ Con error: {info.get('con_error', 0)} · Sin documentos: {info.get('sin_documentos', 0)}"
               f" · ⏳ Sin procesar: {info.get('sin_procesar', 0)}\nCárgalo en el Extractor, en «Factura/Caso».")
    elif comando == "excel":
        pie = f"📗 Resultados de {pc}: {info.get('casos', 0)} de {info.get('total', 0)} casos" + (" (el lote no ha terminado)" if info.get("parcial") else "")
    elif comando == "log":
        pie = f"📄 Registro de {pc}" + (" (solo la parte final, por tamaño)" if info.get("recortado") else "")
    else:
        pie = f"🖥 Pantalla de {pc} · {_ahora_colombia().strftime('%H:%M:%S')}"
    enviado = bool(contenido) and (_enviar_foto(chat, contenido, pie) if comando == "pantalla" else _enviar_documento(chat, nombre, contenido, pie))
    if not enviado:
        _enviar_mensaje(chat, f"⚠️ {pc}: el archivo no se pudo entregar. Pídelo otra vez.")
    return enviado


# ── Clave de la pantalla (v10): cada PC crea la suya, de 4 números, en el Extractor (v1.6.1 o más nuevo) ──
# Para pedir la foto de un PC con clave hay que escribirla, también los administradores. Va con el ID del equipo, así que
# cambiarle el nombre al PC no la quita. Se cambia solo desde ese mismo PC.
# 4 números se adivinan probando: por eso la huella lleva además un secreto que NO está en la base (el token del bot) y los
# intentos fallidos se bloquean y se guardan (reiniciar el bot no los borra).
MAX_INTENTOS_PANTALLA = 3              # cada tantos fallos, 15 min de espera
MAX_FALLOS_PANTALLA_DIA = 9            # al llegar aquí, un día entero
PANTALLA = {"claves": {}, "permisos": {}, "fallos": {}}   # ID -> clave | «chat|ID» -> hasta | «chat|ID» -> {n, hasta}
ESPERA_PANTALLA = {}                   # chat_id -> {fuente, equipo, ts}
_PANTALLA_REINTENTO = {"ts": 0.0}


def _poner_pantalla(datos):
    for k in PANTALLA:
        PANTALLA[k].clear()
        PANTALLA[k].update((datos or {}).get(k) or {})


def _cargar_pantalla():
    try:
        _poner_pantalla(_leer_guardado(ARCHIVO_PANTALLA))
    except Exception as e:
        print(f"[arranque] no se pudo leer claves_pantalla.json: {e}", flush=True)


def _guardar_pantalla():
    """(con LOCK tomado)"""
    ahora = time.time()
    for k in [k for k, h in PANTALLA["permisos"].items() if h < ahora]:
        del PANTALLA["permisos"][k]
    for k in [k for k, f in PANTALLA["fallos"].items() if ahora - max(f.get("hasta", 0), f.get("ts", 0)) > 86400]:
        del PANTALLA["fallos"][k]
    try:
        _escribir_json(ARCHIVO_PANTALLA, PANTALLA)
    except Exception as e:
        print(f"[estado] no se pudo guardar claves_pantalla.json: {e}", flush=True)


def _pantalla_lista() -> bool:
    """False si al arrancar no se pudieron leer las claves: mientras tanto no se muestra ninguna pantalla (podría tener clave)."""
    clave = ARCHIVO_PANTALLA.stem
    if clave not in _DB_SIN_CARGAR:
        return True
    if time.time() - _PANTALLA_REINTENTO["ts"] < 20:
        return False
    _PANTALLA_REINTENTO["ts"] = time.time()
    estado, valor = _db_cargar(clave)
    if estado == "error":
        return False
    with LOCK:
        _poner_pantalla(valor)
        _DB_SIN_CARGAR.discard(clave)
    return True


def _secreto_pantalla() -> bytes:
    return hashlib.sha256(("clave-pantalla:" + (TELEGRAM_BOT_TOKEN or "")).encode("utf-8")).digest()


def _marca_secreto() -> str:
    return hashlib.sha256(_secreto_pantalla()).hexdigest()[:12]


def _huella_pantalla(numeros: str, sal: str) -> str:
    return hashlib.scrypt(numeros.encode("ascii"), salt=bytes.fromhex(sal) + _secreto_pantalla(), n=2 ** 14, r=8, p=1).hex()


def _tiene_clave_pantalla(eid) -> bool:
    """¿Su clave sirve? (si cambió el token del bot, las claves viejas ya no se pueden comprobar: el PC debe crear otra)"""
    return (PANTALLA["claves"].get(eid) or {}).get("marca") == _marca_secreto()


def _equipo_con_clave(fuente) -> str:
    """ID del equipo que reporta con ese nombre y tiene clave ('' si ninguno)."""
    ids = [e for e, d in EQUIPOS.items() if d.get("pc") == fuente and e in PANTALLA["claves"]]
    ids += [e for e, c in PANTALLA["claves"].items() if e not in EQUIPOS and c.get("pc") == fuente]
    return max(ids, key=lambda e: (EQUIPOS.get(e) or {}).get("visto", 0), default="")


def _quitar_de_equipo(eid):
    """(con LOCK tomado) Al cambiar la clave, la anterior deja de servir de inmediato en todos los chats."""
    for k in ("permisos", "fallos"):
        for x in [x for x in PANTALLA[k] if x.split("|", 1)[1] == eid]:
            del PANTALLA[k][x]
    for c in [c for c, p in ESPERA_PANTALLA.items() if p["equipo"] == eid]:
        del ESPERA_PANTALLA[c]


def _texto_espera(seg) -> str:
    return f"{int(seg // 3600) + 1} h" if seg > 3600 else f"{int(seg // 60) + 1} min"


def _pedir_clave_pantalla(chat_id, fuente, eid):
    falta = (PANTALLA["fallos"].get(f"{chat_id}|{eid}") or {}).get("hasta", 0) - time.time()
    if falta > 0:
        _enviar_mensaje(chat_id, f"🔒 Demasiados intentos. Inténtalo en {_texto_espera(falta)}.")
        return
    if not _tiene_clave_pantalla(eid):
        _enviar_mensaje(chat_id, f"🔒 <b>{html.escape(_nombre_pc(fuente))}</b> debe crear su clave otra vez, desde el programa.")
        return
    ESPERA_CLAVE.pop(str(chat_id), None)
    ESPERA_NOMBRE.pop(str(chat_id), None)
    ESPERA_PANTALLA[str(chat_id)] = {"fuente": fuente, "equipo": eid, "ts": time.time()}
    _enviar_mensaje(chat_id, f"🔑 Escribe la clave de <b>{html.escape(_nombre_pc(fuente))}</b>.\n\n"
                             "Borro tu mensaje apenas lo lea. Para cancelar: /cancelar")


def _recibir_clave_pantalla(chat_id, texto: str, message_id):
    """El chat tenía una foto esperando la clave y escribió algo."""
    pend = ESPERA_PANTALLA.get(str(chat_id))
    _borrar_mensaje(chat_id, message_id)
    if not pend:
        return
    if time.time() - pend["ts"] > VIGENCIA_CLAVE_SEG:
        ESPERA_PANTALLA.pop(str(chat_id), None)
        _enviar_mensaje(chat_id, "⌛ Se acabó el tiempo. Escribe /pantalla otra vez.")
        return
    if not re.fullmatch(r"[0-9]{4}", texto):
        _enviar_mensaje(chat_id, "La clave son 4 números. Escríbela otra vez o /cancelar.")
        return
    eid, fuente, k = pend["equipo"], pend["fuente"], f"{chat_id}|{pend['equipo']}"
    guardada = dict(PANTALLA["claves"].get(eid) or {})
    bien = _tiene_clave_pantalla(eid) and hmac.compare_digest(_huella_pantalla(texto, guardada["sal"]), guardada["huella"])
    with LOCK:
        if ESPERA_PANTALLA.get(str(chat_id)) is not pend or (PANTALLA["claves"].get(eid) or {}).get("huella") != guardada.get("huella"):
            return                                    # cambió la clave (o ya se respondió) mientras se revisaba
        if bien:
            ESPERA_PANTALLA.pop(str(chat_id), None)
            PANTALLA["fallos"].pop(k, None)
            PANTALLA["permisos"][k] = time.time() + CONSULTA_HORAS * 3600
        else:
            f = PANTALLA["fallos"].setdefault(k, {"n": 0, "hasta": 0})
            f["n"] += 1
            f["ts"] = time.time()
            quedan = MAX_INTENTOS_PANTALLA - f["n"] % MAX_INTENTOS_PANTALLA if f["n"] % MAX_INTENTOS_PANTALLA else 0
            espera = 0
            if not quedan:
                espera = 86400 if f["n"] >= MAX_FALLOS_PANTALLA_DIA else BLOQUEO_CLAVE_SEG
                f["hasta"] = time.time() + espera
                f["n"] = 0 if f["n"] >= MAX_FALLOS_PANTALLA_DIA else f["n"]
                ESPERA_PANTALLA.pop(str(chat_id), None)
        _guardar_pantalla()
    if bien:
        _manejar_callback_consulta(chat_id, f"con:f:{_id_pc(fuente)}")
    elif quedan:
        _enviar_mensaje(chat_id, f"❌ Clave incorrecta. Te {'queda 1 intento' if quedan == 1 else f'quedan {quedan} intentos'}.")
    else:
        _enviar_mensaje(chat_id, f"🔒 Clave incorrecta. Podrás intentarlo en {_texto_espera(espera - 1)}.")


def _equipo_de_la_peticion():
    """(datos, ID, error). La clave de un PC solo la toca ese mismo equipo: tienen que coincidir su ID y su huella."""
    datos = request.get_json(silent=True) or {}
    if not _autorizado(datos):
        return datos, "", (jsonify({"ok": False, "error": "token inválido"}), 403)
    eid, huella = _datos_equipo(datos)
    fuente = " ".join(str(datos.get("fuente") or "").split())[:80]
    if not eid or not fuente:
        return datos, "", (jsonify({"ok": False, "error": "No se pudo leer el nombre de Windows de este equipo."}), 400)
    guardada = (EQUIPOS.get(eid) or {}).get("huella")
    if (guardada and guardada != huella) or not _anotar_equipo(eid, huella, fuente):
        return datos, "", (jsonify({"ok": False, "error": "Otro equipo ya usa este ID. Avisa a soporte."}), 409)
    if not _pantalla_lista():
        return datos, "", (jsonify({"ok": False, "error": "El bot no pudo leer sus datos. Inténtalo en un minuto."}), 503)
    return datos, eid, None


@app.route("/clave-pantalla/estado", methods=["POST"])
def estado_clave_pantalla():
    """El Extractor pregunta si este equipo ya tiene clave."""
    _, eid, error = _equipo_de_la_peticion()
    return error or jsonify({"ok": True, "tiene": _tiene_clave_pantalla(eid)})


@app.route("/clave-pantalla", methods=["POST"])
def poner_clave_pantalla():
    """El Extractor crea o cambia la clave. No pide la anterior: quien está en ese PC ya está viendo la pantalla."""
    datos, eid, error = _equipo_de_la_peticion()
    if error:
        return error
    numeros = str(datos.get("clave") or "")
    if not re.fullmatch(r"[0-9]{4}", numeros):
        return jsonify({"ok": False, "error": "La clave son 4 números."}), 400
    sal = secrets.token_hex(16)
    huella = _huella_pantalla(numeros, sal)
    pc = EQUIPOS[eid]["pc"]
    with LOCK:
        previa = PANTALLA["claves"].get(eid)
        cambio = previa is not None
        PANTALLA["claves"][eid] = {"sal": sal, "huella": huella, "marca": _marca_secreto(), "pc": pc, "desde": time.time()}
        _quitar_de_equipo(eid)
        _guardar_pantalla()
    if DATABASE_URL:                                  # se confirma que quedó en la base: si no, al reiniciar el bot el PC quedaría sin clave
        _db_esperar(12)
        if not _DB["ok"]:
            with LOCK:
                if previa:
                    PANTALLA["claves"][eid] = previa
                else:
                    PANTALLA["claves"].pop(eid, None)
                _guardar_pantalla()
            return jsonify({"ok": False, "error": "No se pudo guardar la clave. Inténtalo en un minuto."}), 503
    if cambio:
        for admin in TELEGRAM_ADMIN_IDS:
            _enviar_mensaje(admin, f"🔑 <b>{html.escape(eid)} · {html.escape(_nombre_pc(pc))}</b> cambió la clave de su pantalla.")
    return jsonify({"ok": True})


_cargar_pantalla()


@app.route("/foto-parada", methods=["POST"])
def recibir_foto_parada():
    """Un PC manda la foto de su pantalla porque su proceso paró solo, por un error. Llega a todos sin pedir clave; no se
    guarda. Si lo detuvo una persona no se manda (lo hacen los Extractor anteriores a la v1.6.2): ya salió el aviso con botón."""
    datos = request.get_json(silent=True) or {}
    if not _autorizado(datos):
        return jsonify({"ok": False, "error": "token inválido"}), 403
    fuente = str(datos.get("fuente") or "?")
    if datos.get("detenido"):
        return jsonify({"ok": True, "omitida": True})
    try:
        foto = base64.b64decode(datos.get("archivo_b64") or "", validate=True)
    except Exception:
        foto = b""
    if not foto:
        return jsonify({"ok": False, "error": "falta la foto"}), 400
    with LOCK:
        if time.time() - _ULTIMA_FOTO_PARADA.get(fuente, 0) < MAX_FOTO_PARADA_SEG:
            return jsonify({"ok": True, "omitida": True})
        _ULTIMA_FOTO_PARADA[fuente] = time.time()
    pie = (f"🛑 <b>{html.escape(_nombre_pc(fuente))}</b> se detuvo solo · {_ahora_colombia().strftime('%H:%M:%S')}\n"
           f"{html.escape(str(datos.get('empresa') or ''))} · {html.escape(str(datos.get('servidor') or ''))}\n"
           f"{html.escape(str(datos.get('motivo') or '')[:300])}")
    return jsonify({"ok": _enviar_foto_a_todos(foto, pie)})


# ─────────────────────────────────────────────────────────────
# Conectar un PC desde el propio programa (sin PowerShell ni claves)
# ─────────────────────────────────────────────────────────────
# En el Extractor se escribe el nombre del PC y queda conectado de una vez: el bot crea una clave SOLO para ese PC y se la
# entrega al programa. A los administradores les llega el aviso con un botón «Quitar».
#   - Solo se pregunta («Permitir» / «No permitir») cuando el nombre o el ID ya son de otro equipo, o cuando a ese equipo lo
#     quitaron antes: así nadie se hace pasar por un PC que ya existe ni vuelve a entrar solo.
#   - La solicitud la identifica un secreto largo que inventa el programa; sin él no se puede recoger la clave.
#   - De cada clave solo se guarda su huella (SHA-256). Sirve únicamente con el nombre de ese PC.
#   - Los PC que usan TELEGRAM_AVISO_TOKEN (variables de Windows) siguen funcionando igual.
VIGENCIA_SOLICITUD_SEG = 600
MAX_SOLICITUDES = 5                    # esperando respuesta a la vez
MAX_SOLICITUDES_HORA = 20
SOLICITUDES = {}                       # huella del secreto -> {id, nombre, equipo, estado, clave, ts}   (solo memoria)
_HORAS_SOLICITUD = []                  # momentos de las últimas solicitudes (tope por hora)


def _huella(texto) -> str:
    return hashlib.sha256(str(texto).encode("utf-8")).hexdigest()


def _limpiar_solicitudes():
    """(con LOCK tomado)"""
    ahora = time.time()
    for h in [h for h, s in SOLICITUDES.items() if ahora - s["ts"] > VIGENCIA_SOLICITUD_SEG]:
        del SOLICITUDES[h]
    _HORAS_SOLICITUD[:] = [t for t in _HORAS_SOLICITUD if ahora - t < 3600]


def _error_vincular(mensaje, codigo=400):
    return jsonify({"ok": False, "error": mensaje}), codigo


def _dar_clave(s, quien):
    """(con LOCK tomado) Crea la clave de ese PC y deja la solicitud aprobada."""
    s["clave"] = secrets.token_urlsafe(32)
    CLAVES_PC[s["nombre"]] = {"huella": _huella(s["clave"]), "desde": time.time(), "equipo": s["equipo"], "permitido_por": quien}
    _guardar_claves_pc()
    s["estado"] = "aprobada"


def _avisar_conectado(eid, nombre):
    for admin in TELEGRAM_ADMIN_IDS:
        _enviar_mensaje(admin, f"🖥 <b>{html.escape(eid)} · {html.escape(nombre)}</b> se conectó.\n\nSi no lo reconoces, quítalo.",
                        botones=[("❌ Quitar", f"vin:quitar:{eid}")])


def _quitar_equipo(eid) -> str:
    """Saca un PC del bot: su clave deja de servir en el momento. Queda marcado para que no vuelva a entrar solo."""
    with LOCK:
        e = EQUIPOS.get(eid)
        if not e or e.get("quitado"):
            return ""
        nombre = e.get("pc", "")
        for n in [n for n, c in CLAVES_PC.items() if c.get("equipo") == eid or n == nombre]:
            del CLAVES_PC[n]
        EQUIPOS[eid] = {"huella": e.get("huella", ""), "pc": "", "desde": e.get("desde"), "visto": 0, "quitado": time.time()}
        PANTALLA["claves"].pop(eid, None)
        _quitar_de_equipo(eid)
        FUENTES_VERSION.pop(nombre, None)
        NOMBRES_PC.pop(nombre, None)
        for c in [c for c, i in LOTES.items() if i.get("fuente") == nombre and i.get("evento") != "terminado"]:
            del LOTES[c]                                          # si no, se daría por atascado
        _guardar_claves_pc(); _guardar_equipos(); _guardar_pantalla(); _guardar_versiones_disco(); _guardar_nombres_pc_disco(); _guardar_estado_disco()
    return nombre or eid


@app.route("/vincular", methods=["POST"])
def pedir_vinculo():
    """La llama el Extractor para conectarse. No exige clave: justamente la está pidiendo."""
    datos = request.get_json(silent=True) or {}
    secreto = str(datos.get("solicitud") or "")
    nombre = " ".join(str(datos.get("nombre") or "").split())
    if not re.fullmatch(r"[0-9a-f]{64}", secreto):
        return _error_vincular("Solicitud no válida.")
    if len(nombre) < 2 or len(nombre) > MAX_LARGO_NOMBRE_PC:
        return _error_vincular(f"Escribe un nombre de máximo {MAX_LARGO_NOMBRE_PC} letras.")
    if re.search(r"[<>&\x00-\x1f]", nombre):
        return _error_vincular("El nombre no puede llevar los signos < > &.")
    # Mayúsculas aparte, es el mismo nombre: se usa como ya estaba escrito.
    conocido = next((p for p in _pcs_conocidos() if p.lower() == nombre.lower()), None)
    nombre = conocido or nombre
    eid, huella = _datos_equipo(datos)
    if not eid:
        return _error_vincular("No se pudo leer el nombre de Windows de este equipo.")
    previo = EQUIPOS.get(eid) or {}
    id_ajeno = bool(previo.get("huella")) and previo["huella"] != huella         # sin huella tampoco: no se puede saber si es el mismo
    if id_ajeno and time.time() - EQUIPOS[eid].get("visto", 0) < 600:
        return _error_vincular(f"Otro equipo ya usa el ID {eid}. Avisa a soporte.", 409)
    es_el_mismo = str(datos.get("fuente") or "").lower() == nombre.lower() and _autorizado(datos)
    es_suyo = es_el_mismo or (bool(conocido) and not id_ajeno and eid in (_id_de(conocido), (CLAVES_PC.get(conocido) or {}).get("equipo")))
    if conocido and not es_suyo and time.time() - (FUENTES_VERSION.get(conocido) or {}).get("visto", 0) < PC_CONECTADO_SEG:
        return _error_vincular("Ya hay otro PC conectado con ese nombre. Escribe uno distinto.", 409)
    # ¿Hay algo que revisar? El nombre es de otro (o así se muestra otro), el ID es de otro, o a este equipo lo quitaron.
    ajeno = bool(conocido) and not es_suyo
    ajeno = ajeno or any(v.lower() == nombre.lower() and k != nombre for k, v in NOMBRES_PC.items())
    preguntar = id_ajeno or ajeno or bool(previo.get("quitado"))
    if preguntar and not TELEGRAM_ADMIN_IDS:
        return _error_vincular("Ese nombre ya está en uso. Escribe uno distinto." if ajeno else "Este equipo no se puede conectar. Avisa a soporte.", 409)
    with LOCK:
        _limpiar_solicitudes()
        for h in [h for h, s in SOLICITUDES.items() if s["estado"] == "esperando" and s["nombre"] == nombre]:
            del SOLICITUDES[h]                                     # repitió la solicitud: vale la última
        if sum(s["estado"] == "esperando" for s in SOLICITUDES.values()) >= MAX_SOLICITUDES or len(_HORAS_SOLICITUD) >= MAX_SOLICITUDES_HORA:
            return _error_vincular("Hay muchas solicitudes. Inténtalo en unos minutos.", 429)
        s = {"id": uuid.uuid4().hex[:8], "nombre": nombre, "equipo": eid, "huella": huella, "estado": "esperando",
             "clave": "", "ts": time.time()}
        SOLICITUDES[_huella(secreto)] = s
        _HORAS_SOLICITUD.append(time.time())
        if not preguntar:
            _dar_clave(s, "automático")
    t = _version_tupla(datos.get("version"))
    if not preguntar:
        _registrar_version_fuente(nombre, datos.get("version"))    # ya es conocido: no hace falta el aviso de «PC nuevo»
        _anotar_equipo(eid, huella, nombre)
        if not es_el_mismo:
            _en_hilo(_avisar_conectado, eid, nombre)
        return jsonify({"ok": True, "nombre": nombre, "conectado": True, "vence_seg": VIGENCIA_SOLICITUD_SEG})
    texto = (f"🖥 <b>Un PC quiere conectarse</b>\n\nID: <b>{html.escape(eid)}</b>\nNombre: <b>{html.escape(nombre)}</b>\n"
             + (f"Extractor: v{'.'.join(map(str, t))}\n" if t else "")
             + (f"\n⚠️ El ID {html.escape(eid)} estaba en otro equipo. Permítelo solo si le reinstalaron Windows.\n" if id_ajeno
                else "\n⚠️ A este equipo lo quitaste antes.\n" if previo.get("quitado") and not (ajeno and conocido in FUENTES_VERSION)
                else "\n⚠️ Ya existe un PC con ese nombre. Permítelo solo si es el mismo.\n")
             + f"\nSi no lo esperabas, no lo permitas. Vence en {VIGENCIA_SOLICITUD_SEG // 60} minutos.")
    for admin in TELEGRAM_ADMIN_IDS:
        _enviar_mensaje(admin, texto, botones=[("✅ Permitir", f"vin:si:{s['id']}"), ("❌ No permitir", f"vin:no:{s['id']}")])
    return jsonify({"ok": True, "nombre": nombre, "conectado": False, "vence_seg": VIGENCIA_SOLICITUD_SEG,
                    "motivo": "equipo" if id_ajeno else "quitado" if previo.get("quitado") else "nombre"})


@app.route("/vincular/estado", methods=["POST"])
def estado_vinculo():
    """El Extractor pregunta si ya lo aprobaron. Solo quien tiene el secreto de la solicitud recibe la clave."""
    secreto = str((request.get_json(silent=True) or {}).get("solicitud") or "")
    with LOCK:
        _limpiar_solicitudes()
        s = dict(SOLICITUDES.get(_huella(secreto)) or {})
    if not s:
        return jsonify({"ok": True, "estado": "vencida"})
    r = {"ok": True, "estado": s["estado"], "nombre": s["nombre"]}
    if s["estado"] == "aprobada":
        r["clave"] = s["clave"]
    return jsonify(r)


def _manejar_callback_vincular(chat_id, data: str):
    """Botones «vin:si|no:<solicitud>» y «vin:quitar|quitarya:<ID del equipo>». Solo administradores."""
    if not _es_admin(chat_id):
        _enviar_mensaje(chat_id, "🔒 Solo los administradores del bot pueden permitir o quitar un PC.")
        return
    _, decision, sid = (data.split(":", 2) + ["", ""])[:3]
    if decision == "quitar":
        e = EQUIPOS.get(sid) or {}
        if not e or e.get("quitado"):
            _enviar_mensaje(chat_id, "Ese PC ya no está en el bot.")
        else:
            _enviar_mensaje(chat_id, f"¿Quitar <b>{html.escape(sid)} · {html.escape(e.get('pc', ''))}</b>?\n\nDeja de aparecer en el bot. "
                                     "Si quiere volver, te pregunto primero.", botones=[("❌ Sí, quitar", f"vin:quitarya:{sid}"), ("Cancelar", "vin:nada:")])
        return
    if decision == "quitarya":
        nombre = _quitar_equipo(sid)
        _enviar_mensaje(chat_id, f"✅ Se quitó <b>{html.escape(sid)} · {html.escape(nombre)}</b>." if nombre else "Ese PC ya no está en el bot.")
        return
    if decision == "nada":
        _enviar_mensaje(chat_id, "De acuerdo, sigue conectado.")
        return
    with LOCK:
        _limpiar_solicitudes()
        s = next((x for x in SOLICITUDES.values() if x["id"] == sid), None)
        estado = s["estado"] if s else "vencida"
        if estado == "esperando":
            if decision == "si":
                _dar_clave(s, str(chat_id))
            else:
                s["estado"] = "rechazada"
    if estado == "vencida":
        _enviar_mensaje(chat_id, "Esa solicitud ya venció. Inténtalo otra vez en ese PC.")
    elif estado != "esperando":
        _enviar_mensaje(chat_id, "Esa solicitud ya fue respondida.")
    elif decision == "si":
        _registrar_version_fuente(s["nombre"], None)               # ya es conocido: no hace falta el aviso de «PC nuevo»
        _anotar_equipo(s["equipo"], s["huella"], s["nombre"], reemplazar=True)
        _enviar_mensaje(chat_id, f"✅ <b>{html.escape(s['equipo'])} · {html.escape(s['nombre'])}</b> quedó conectado.")
    else:
        _enviar_mensaje(chat_id, f"❌ No se permitió <b>{html.escape(s['nombre'])}</b>.")


# ─────────────────────────────────────────────────────────────
# Bitácora: qué está pasando en cada PC (tablas en Neon)
# ─────────────────────────────────────────────────────────────
# El Extractor manda cada pocos segundos lo que fue anotando (POST /bitacora) y cómo está ahora. El PC no tiene la clave de
# la base: escribe solo a través del bot. Sin nombres de pacientes, cédulas ni PDF: número de caso, factura, estado y motivo.
#   extractor.pcs      una fila por equipo (la llave es el ID, no se puede repetir): cómo está ahora
#   extractor.casos    una fila por caso y lote: el último resultado
#   extractor.eventos  lo que va pasando (incluye errores y avisos)
# Las vistas v_pcs, v_casos, v_eventos y v_errores muestran lo mismo en hora de Colombia, para DBeaver.
BITACORA_DIAS = int(os.environ.get("BITACORA_DIAS", "60"))         # eventos y casos más viejos se borran solos
MAX_BITACORA_ITEMS = 300
_BITACORA = {"lista": False, "limpieza": 0.0}

_SQL_BITACORA = f"""
CREATE TABLE IF NOT EXISTS {ESQUEMA_DB}.pcs (
  id_equipo text PRIMARY KEY, pc text NOT NULL, estado text NOT NULL DEFAULT '', version text, usuario text, empresa text, servidor text, lote text,
  total int, ok int, con_error int, casos_en_curso text, ultima_linea text, actualizado timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS {ESQUEMA_DB}.casos (
  lote text NOT NULL, caso text NOT NULL, id_equipo text NOT NULL, pc text NOT NULL, factura text, empresa text, servidor text, estado text, motivo text,
  siras text, cedula text, tarjeta text, segundos real, detalle text, intentos int NOT NULL DEFAULT 1, uid text,
  actualizado timestamptz NOT NULL, PRIMARY KEY (lote, caso, id_equipo));
CREATE INDEX IF NOT EXISTS casos_por_caso ON {ESQUEMA_DB}.casos (caso);
CREATE INDEX IF NOT EXISTS casos_por_fecha ON {ESQUEMA_DB}.casos (actualizado);
CREATE TABLE IF NOT EXISTS {ESQUEMA_DB}.eventos (
  id bigserial PRIMARY KEY, uid text NOT NULL UNIQUE, id_equipo text NOT NULL, pc text NOT NULL, ts timestamptz NOT NULL, nivel text NOT NULL, tipo text NOT NULL,
  mensaje text NOT NULL, detalle text, lote text, caso text, usuario text, empresa text, servidor text);
CREATE INDEX IF NOT EXISTS eventos_por_pc ON {ESQUEMA_DB}.eventos (id_equipo, ts DESC);
CREATE INDEX IF NOT EXISTS eventos_por_fecha ON {ESQUEMA_DB}.eventos (ts);
CREATE OR REPLACE VIEW {ESQUEMA_DB}.v_pcs AS SELECT id_equipo, pc,
  CASE WHEN estado = 'trabajando' AND actualizado < now() - interval '5 minutes' THEN 'sin señal (estaba trabajando)' ELSE estado END AS estado,
  version, usuario, empresa, servidor, ok, con_error, total, casos_en_curso, ultima_linea, lote,
  to_char(actualizado AT TIME ZONE 'America/Bogota', 'YYYY-MM-DD HH24:MI:SS') AS ultima_senal FROM {ESQUEMA_DB}.pcs ORDER BY id_equipo;
CREATE OR REPLACE VIEW {ESQUEMA_DB}.v_casos AS SELECT to_char(actualizado AT TIME ZONE 'America/Bogota', 'YYYY-MM-DD HH24:MI:SS') AS hora,
  id_equipo, pc, caso, factura, estado, motivo, siras, cedula, tarjeta, segundos, intentos, empresa, servidor, detalle, lote
  FROM {ESQUEMA_DB}.casos ORDER BY actualizado DESC;
CREATE OR REPLACE VIEW {ESQUEMA_DB}.v_eventos AS SELECT to_char(ts AT TIME ZONE 'America/Bogota', 'YYYY-MM-DD HH24:MI:SS') AS hora,
  id_equipo, pc, nivel, tipo, caso, mensaje, detalle, usuario, empresa, servidor, lote FROM {ESQUEMA_DB}.eventos ORDER BY ts DESC, id DESC;
CREATE OR REPLACE VIEW {ESQUEMA_DB}.v_errores AS SELECT to_char(ts AT TIME ZONE 'America/Bogota', 'YYYY-MM-DD HH24:MI:SS') AS hora,
  id_equipo, pc, caso, mensaje, detalle, empresa, servidor, lote FROM {ESQUEMA_DB}.eventos WHERE nivel = 'error' ORDER BY ts DESC, id DESC;
"""


def _txt_db(valor, largo=200):
    return str(valor if valor is not None else "").replace("\x00", "").encode("utf-8", "replace").decode("utf-8")[:largo]


def _num_db(valor, tipo=int):
    try:
        return tipo(valor)
    except (TypeError, ValueError, OverflowError):
        return None


def _momento_db(valor):
    """Hora que anotó el PC. Si su reloj está muy corrido (o el dato no sirve), la de aquí."""
    ahora = time.time()
    t = _num_db(valor, float)
    return t if t is not None and ahora - 90 * 86400 < t < ahora + 300 else ahora


def _guardar_bitacora(eid, fuente, version, items, ahora_pc):
    """Escribe todo en UNA conexión que se abre y se cierra (el modo ahorro no admite conexiones abiertas)."""
    from psycopg2.extras import execute_values
    casos, eventos = {}, []
    for x in items:
        uid = _txt_db(x.get("uid"), 64)
        if not uid:
            continue
        ts = _momento_db(x.get("ts"))
        if x.get("tipo") == "caso":
            k = (_txt_db(x.get("lote"), 40), _txt_db(x.get("caso"), 30))
            if k[1]:
                casos.pop(k, None)                                  # dos resultados del mismo caso: vale el último
                casos[k] = (*k, eid, fuente, _txt_db(x.get("factura"), 60), _txt_db(x.get("empresa"), 40), _txt_db(x.get("servidor"), 80),
                            _txt_db(x.get("estado"), 40), _txt_db(x.get("motivo"), 600), _txt_db(x.get("siras"), 20), _txt_db(x.get("cedula"), 20),
                            _txt_db(x.get("tarjeta"), 20), _num_db(x.get("segundos"), float), _txt_db(x.get("detalle"), 600), uid, ts)
        else:
            eventos.append((uid, eid, fuente, ts, _txt_db(x.get("nivel") or "info", 10), _txt_db(x.get("tipo") or "aviso", 30), _txt_db(x.get("mensaje"), 1000),
                            _txt_db(x.get("detalle"), 3000), _txt_db(x.get("lote"), 40), _txt_db(x.get("caso"), 30), _txt_db(x.get("usuario"), 80),
                            _txt_db(x.get("empresa"), 40), _txt_db(x.get("servidor"), 80)))
    con = _db_conectar()
    try:
        with con, con.cursor() as cur:
            if not _BITACORA["lista"]:
                cur.execute(_SQL_BITACORA)
            if eventos:
                execute_values(cur, f"INSERT INTO {ESQUEMA_DB}.eventos (uid, id_equipo, pc, ts, nivel, tipo, mensaje, detalle, lote, caso, usuario, empresa, servidor) "
                                    "VALUES %s ON CONFLICT (uid) DO NOTHING", eventos, template="(%s,%s,%s,to_timestamp(%s),%s,%s,%s,%s,%s,%s,%s,%s,%s)")
            if casos:
                execute_values(cur, f"INSERT INTO {ESQUEMA_DB}.casos AS c (lote, caso, id_equipo, pc, factura, empresa, servidor, estado, motivo, siras, cedula, tarjeta, "
                                    "segundos, detalle, uid, actualizado) VALUES %s ON CONFLICT (lote, caso, id_equipo) DO UPDATE SET pc = EXCLUDED.pc, factura = EXCLUDED.factura, "
                                    "empresa = EXCLUDED.empresa, servidor = EXCLUDED.servidor, estado = EXCLUDED.estado, motivo = EXCLUDED.motivo, "
                                    "siras = EXCLUDED.siras, cedula = EXCLUDED.cedula, tarjeta = EXCLUDED.tarjeta, segundos = EXCLUDED.segundos, "
                                    "detalle = EXCLUDED.detalle, uid = EXCLUDED.uid, actualizado = EXCLUDED.actualizado, intentos = c.intentos + 1 "
                                    "WHERE c.uid IS DISTINCT FROM EXCLUDED.uid AND c.actualizado <= EXCLUDED.actualizado",
                               list(casos.values()), template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,to_timestamp(%s))")
            if ahora_pc:
                a = ahora_pc
                cur.execute(f"INSERT INTO {ESQUEMA_DB}.pcs (id_equipo, pc, estado, version, usuario, empresa, servidor, lote, total, ok, con_error, casos_en_curso, "
                            "ultima_linea, actualizado) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT (id_equipo) DO UPDATE SET "
                            "pc = EXCLUDED.pc, estado = EXCLUDED.estado, version = EXCLUDED.version, usuario = EXCLUDED.usuario, empresa = EXCLUDED.empresa, "
                            "servidor = EXCLUDED.servidor, lote = EXCLUDED.lote, total = EXCLUDED.total, ok = EXCLUDED.ok, con_error = EXCLUDED.con_error, "
                            "casos_en_curso = EXCLUDED.casos_en_curso, ultima_linea = EXCLUDED.ultima_linea, actualizado = now()",
                            (eid, fuente, _txt_db(a.get("estado"), 60), _txt_db(version, 20), _txt_db(a.get("usuario"), 80), _txt_db(a.get("empresa"), 40),
                             _txt_db(a.get("servidor"), 80), _txt_db(a.get("lote"), 40), _num_db(a.get("total")), _num_db(a.get("ok")), _num_db(a.get("con_error")),
                             _txt_db(a.get("casos_en_curso"), 200), _txt_db(a.get("ultima_linea"), 500)))
            limpiar = time.time() - _BITACORA["limpieza"] > 86400
            if limpiar:
                cur.execute(f"DELETE FROM {ESQUEMA_DB}.eventos WHERE ts < now() - make_interval(days => %s)", (BITACORA_DIAS,))
                cur.execute(f"DELETE FROM {ESQUEMA_DB}.casos WHERE actualizado < now() - make_interval(days => %s)", (BITACORA_DIAS,))
    finally:
        con.close()
    _BITACORA["lista"] = True
    if limpiar:
        _BITACORA["limpieza"] = time.time()


def _avisar_id_repetido(eid, huella, fuente):
    """A los administradores, una vez al día por equipo. Lo del segundo equipo NO se mezcla con lo del primero."""
    with LOCK:
        if time.time() - _AVISO_ID_REPETIDO.get((eid, huella), 0) < 86400:
            return
        _AVISO_ID_REPETIDO[(eid, huella)] = time.time()
        dueno = (EQUIPOS.get(eid) or {}).get("pc", "?")
    for admin in TELEGRAM_ADMIN_IDS:
        _enviar_mensaje(admin, f"⚠️ <b>Dos equipos con el mismo ID: {html.escape(eid)}</b>\n\nYa lo usa <b>{html.escape(dueno)}</b> y ahora también "
                               f"<b>{html.escape(fuente)}</b>.\n\n• Si son dos equipos: cambia el nombre de Windows del segundo.\n"
                               "• Si es el mismo y le reinstalaron Windows: en ese PC, avioncito → Cambiar nombre → Conectar, y permítelo aquí.")


@app.route("/bitacora", methods=["POST"])
def recibir_bitacora():
    """Lo que fue pasando en un PC. Si la base falla responde 503: el PC lo conserva y lo vuelve a mandar."""
    datos = request.get_json(silent=True) or {}
    if not _autorizado(datos):
        return jsonify({"ok": False, "error": "token inválido"}), 403
    fuente = _txt_db(datos.get("fuente"), 80).strip()
    items = [x for x in (datos.get("items") or []) if isinstance(x, dict)][:MAX_BITACORA_ITEMS]
    if not fuente:
        return jsonify({"ok": False, "error": "falta el nombre del PC"}), 400
    eid, huella = _datos_equipo(datos)
    if not eid:
        return jsonify({"ok": False, "error": "falta el ID del equipo"}), 400
    if not _anotar_equipo(eid, huella, fuente):
        _avisar_id_repetido(eid, huella, fuente)
        return jsonify({"ok": False, "error": f"otro equipo ya usa el ID {eid}"}), 409
    if not DATABASE_URL:
        return jsonify({"ok": True, "guardado": False})
    try:
        _guardar_bitacora(eid, fuente, datos.get("version"), items, datos.get("ahora") if isinstance(datos.get("ahora"), dict) else None)
    except Exception as e:
        print(f"[bitacora] no se pudo guardar lo de «{fuente}»: {type(e).__name__}: {str(e)[:200]}", flush=True)
        return jsonify({"ok": False, "error": "base de datos no disponible"}), 503
    return jsonify({"ok": True, "guardado": True})


@app.route("/comandos", methods=["POST"])
def entregar_comandos():
    """Lo llama el EXTRACTOR cada pocos segundos: devuelve las órdenes pendientes de SU fuente."""
    datos = request.get_json(silent=True) or {}
    if not _autorizado(datos):
        return jsonify({"ok": False, "error": "token inválido"}), 403
    fuente = datos.get("fuente", "")
    eid, huella = _datos_equipo(datos)
    if eid and fuente:                                             # desde la v1.6.1: el ID se sabe desde el primer momento
        _anotar_equipo(eid, huella, fuente)
    _registrar_y_avisar_pc(fuente, datos.get("version"))
    _revisar_lotes_atascados()                                    # antes de entregar: si hace falta una foto, sale en esta misma vuelta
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
                entregar.append({k: o[k] for k in ("id", "comando", "clave_lote", "dato") if k in o})
        if entregar:
            _guardar_ordenes_disco()
    return jsonify({"ok": True, "comandos": entregar})


@app.route("/comandos/resultado", methods=["POST"])
def resultado_comando():
    """El Extractor reporta qué pasó con una orden; se le avisa a quien la pidió (y a los demás admins)."""
    datos = request.get_json(silent=True) or {}
    if not _autorizado(datos):
        return jsonify({"ok": False, "error": "token inválido"}), 403
    with LOCK:
        o = ORDENES.get(datos.get("id", ""))
        if not o:
            return jsonify({"ok": False, "error": "orden desconocida"}), 404
        if datos.get("fuente") and datos["fuente"] != o["fuente"]:
            return jsonify({"ok": False, "error": "esa orden es de otro PC"}), 403
        if o["comando"] in CONSULTAS and o["estado"] in ("ejecutada", "fallida"):
            return jsonify({"ok": True, "repetida": True})       # el PC reintentó: ya se entregó
        ok = bool(datos.get("ok"))
        o["estado"] = "ejecutada" if ok else "fallida"
        o["mensaje"] = str(datos.get("mensaje", ""))[:500]
        copia = dict(o)
        _guardar_ordenes_disco()
    if copia["comando"] in CONSULTAS:
        _entregar_consulta(copia, datos)
        return jsonify({"ok": True})
    icono = "✅" if ok else "❌"
    texto = (f"{icono} <b>{NOMBRE_ORDEN.get(copia['comando'], copia['comando'])}</b> — {_nombre_pc(copia['fuente'])}\n"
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
