# -*- coding: utf-8 -*-
"""Pruebas del bot: /renombrar (nombre para mostrar de cada PC). Sin red: se simula Telegram.
Ejecutar:  python -m unittest discover -s tests -v"""
import os, sys, time, json, tempfile, unittest, pathlib
from unittest import mock
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave", "TELEGRAM_ADMIN_IDS": "111",
                   "TELEGRAM_CHAT_ID": "111", "TELEGRAM_WEBHOOK_SECRET": ""})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot

TMP = pathlib.Path(tempfile.mkdtemp())
for nombre in ("ARCHIVO_ESTADO", "ARCHIVO_USUARIOS", "ARCHIVO_HISTORIAL", "ARCHIVO_ORDENES", "ARCHIVO_VERSIONES", "ARCHIVO_NOMBRES_PC"):
    setattr(bot, nombre, TMP / (nombre.lower() + ".json"))


def mensaje(chat, texto, mid=1):
    return {"message": {"chat": {"id": chat}, "text": texto, "message_id": mid}}


def clic(chat, data):
    return {"callback_query": {"id": "cb1", "data": data, "message": {"chat": {"id": chat}}}}


class Base(unittest.TestCase):
    def setUp(self):
        bot.LOTES.clear(); bot.ORDENES.clear(); bot.ESPERA_CLAVE.clear(); bot.INTENTOS_CLAVE.clear()
        bot.NOMBRES_PC.clear(); bot.ESPERA_NOMBRE.clear(); bot.FUENTES_VERSION.clear(); bot.HISTORIAL_TERMINADOS.clear()
        bot.TELEGRAM_WEBHOOK_SECRET = ""
        bot.TELEGRAM_CLAVE_ORDENES = ""
        bot.TELEGRAM_ADMIN_IDS = {"111"}
        self.enviados = []
        self.p1 = mock.patch.object(bot, "_enviar_mensaje", lambda chat, texto, botones=None: self.enviados.append((str(chat), texto, botones)))
        self.p2 = mock.patch.object(bot, "_responder_callback", lambda *a, **k: None)
        self.p3 = mock.patch.object(bot, "_consultar_ultima_version", lambda: None)
        self.p1.start(); self.p2.start(); self.p3.start()
        self.c = bot.app.test_client()

    def tearDown(self):
        self.p1.stop(); self.p2.stop(); self.p3.stop()

    def lote(self, clave="L1", fuente="PC oficina", evento="progreso", **extra):
        bot.LOTES[clave] = {"fuente": fuente, "empresa": "CM", "servidor": "Baru", "total_casos": 635, "evento": evento,
                            "stats": {"total": 635, "ok": 6, "err": 0}, "_timestamp": time.time(), **extra}

    def hablar(self, chat, texto, mid=1):
        return self.c.post("/webhook", json=mensaje(chat, texto, mid))

    def boton(self, chat, data):
        return self.c.post("/webhook", json=clic(chat, data))

    def renombrar(self, real="PC oficina", nuevo="PC VICTOR", chat=111):
        self.hablar(chat, "/renombrar")
        self.boton(chat, f"renpc:{bot._id_pc(real)}")
        self.hablar(chat, nuevo)

    @property
    def ultimo(self):
        return self.enviados[-1][1]


class TestFlujoDeRenombrar(Base):
    def test_sin_nombre_nuevo_se_muestra_el_real(self):
        self.assertEqual(bot._nombre_pc("PC oficina"), "PC oficina")
        self.assertEqual(bot._nombre_pc(""), "?")
        self.assertEqual(bot._nombre_pc(None), "?")

    def test_flujo_completo_con_botones_y_el_nombre_conserva_mayusculas(self):
        self.lote()
        self.hablar(111, "/renombrar")
        chat, texto, botones = self.enviados[-1]
        self.assertEqual(len(botones), 1)
        self.assertEqual(botones[0][0], "PC oficina")
        self.assertTrue(botones[0][1].startswith("renpc:"))
        self.assertLessEqual(len(botones[0][1].encode()), 64)
        self.boton(111, botones[0][1])
        self.assertIn("PC oficina", self.ultimo); self.assertIn("nombre nuevo", self.ultimo)
        self.hablar(111, "PC VICTOR")
        self.assertEqual(bot.NOMBRES_PC, {"PC oficina": "PC VICTOR"})
        self.assertIn("PC VICTOR", self.ultimo)
        self.assertEqual(bot.ESPERA_NOMBRE, {})

    def test_la_lista_muestra_el_nombre_nuevo_con_el_real_entre_parentesis(self):
        self.lote(); self.renombrar()
        self.hablar(111, "/renombrar")
        self.assertEqual(self.enviados[-1][2][0][0], "PC VICTOR (PC oficina)")

    def test_la_lista_junta_pcs_de_lotes_versiones_e_historial(self):
        self.lote(fuente="PC-A")
        bot.FUENTES_VERSION["PC-B"] = {"version": "1.2.8", "visto": time.time()}
        bot.HISTORIAL_TERMINADOS.append({"fuente": "PC-C"}); bot.HISTORIAL_TERMINADOS.append({"fuente": "?"})
        self.assertEqual(bot._pcs_conocidos(), ["PC-A", "PC-B", "PC-C"])

    def test_sin_pcs_se_explica_en_vez_de_mostrar_una_lista_vacia(self):
        self.hablar(111, "/renombrar")
        self.assertIn("ningún PC", self.ultimo); self.assertIsNone(self.enviados[-1][2])

    def test_tambien_se_entiende_una_frase(self):
        self.lote()
        self.hablar(111, "quiero cambiar el nombre del pc")
        self.assertIsNotNone(self.enviados[-1][2])

    def test_el_nombre_se_limpia_de_espacios(self):
        self.lote(); self.renombrar(nuevo="   PC    VICTOR  ")
        self.assertEqual(bot.NOMBRES_PC["PC oficina"], "PC VICTOR")


class TestPermisos(Base):
    def test_quien_no_es_admin_no_puede_renombrar(self):
        self.lote()
        self.hablar(999, "/renombrar")
        self.assertIn("administradores", self.ultimo); self.assertIsNone(self.enviados[-1][2])
        self.assertEqual(bot.ESPERA_NOMBRE, {})

    def test_un_no_admin_no_puede_forzar_el_cambio_con_un_boton_falso(self):
        self.lote()
        self.boton(999, f"renpc:{bot._id_pc('PC oficina')}")
        self.assertEqual(bot.ESPERA_NOMBRE, {})
        self.hablar(999, "Nombre falso")
        self.assertEqual(bot.NOMBRES_PC, {})

    def test_sin_admins_configurados_nadie_puede(self):
        bot.TELEGRAM_ADMIN_IDS = set()
        self.lote()
        self.hablar(111, "/renombrar")
        self.assertEqual(bot.ESPERA_NOMBRE, {}); self.assertIsNone(self.enviados[-1][2])

    def test_un_pc_que_ya_no_esta_en_la_lista_no_rompe(self):
        self.boton(111, "renpc:inexistente")
        self.assertIn("ya no está", self.ultimo)


class TestValidacion(Base):
    def setUp(self):
        super().setUp()
        self.lote(); self.lote("L2", fuente="PC-ANGIE")
        self.hablar(111, "/renombrar")
        self.boton(111, f"renpc:{bot._id_pc('PC oficina')}")

    def prueba_rechazo(self, texto, palabra):
        self.hablar(111, texto)
        self.assertIn(palabra, self.ultimo)
        self.assertNotIn("PC oficina", bot.NOMBRES_PC)
        self.assertIn("111", bot.ESPERA_NOMBRE)      # sigue esperando: puede corregirlo sin empezar de nuevo

    def test_muy_largo(self):
        self.prueba_rechazo("X" * 31, "muy largo")

    def test_justo_en_el_limite_si_sirve(self):
        self.hablar(111, "X" * 30)
        self.assertEqual(bot.NOMBRES_PC["PC oficina"], "X" * 30)

    def test_signos_que_romperian_el_mensaje(self):
        self.prueba_rechazo("<b>hola</b>", "signos")
        self.prueba_rechazo("A & B", "signos")

    def test_igual_al_de_otro_pc(self):
        self.prueba_rechazo("pc-angie", "otro PC")

    def test_igual_al_nombre_nuevo_de_otro_pc(self):
        bot.NOMBRES_PC["PC-ANGIE"] = "Recepcion"
        self.prueba_rechazo("RECEPCION", "otro PC")

    def test_despues_de_un_error_el_siguiente_intento_funciona(self):
        self.hablar(111, "X" * 40)
        self.hablar(111, "PC VICTOR")
        self.assertEqual(bot.NOMBRES_PC, {"PC oficina": "PC VICTOR"})

    def test_el_nombre_con_html_del_pc_real_se_escapa_en_los_mensajes(self):
        bot.ESPERA_NOMBRE.clear()
        bot.FUENTES_VERSION["PC <x>"] = {"version": "", "visto": time.time()}
        self.boton(111, f"renpc:{bot._id_pc('PC <x>')}")
        self.assertIn("PC &lt;x&gt;", self.ultimo)


class TestQuitarYCancelar(Base):
    def setUp(self):
        super().setUp()
        self.lote(); self.renombrar()

    def test_original_vuelve_al_nombre_real(self):
        self.hablar(111, "/renombrar"); self.boton(111, f"renpc:{bot._id_pc('PC oficina')}")
        self.assertIn("/original", self.ultimo)
        self.hablar(111, "/original")
        self.assertEqual(bot.NOMBRES_PC, {}); self.assertIn("nombre original", self.ultimo)

    def test_escribir_el_nombre_real_tambien_lo_quita(self):
        self.hablar(111, "/renombrar"); self.boton(111, f"renpc:{bot._id_pc('PC oficina')}")
        self.hablar(111, "PC oficina")
        self.assertEqual(bot.NOMBRES_PC, {})

    def test_cancelar_no_cambia_nada(self):
        self.hablar(111, "/renombrar"); self.boton(111, f"renpc:{bot._id_pc('PC oficina')}")
        self.hablar(111, "/cancelar")
        self.assertEqual(bot.NOMBRES_PC, {"PC oficina": "PC VICTOR"}); self.assertEqual(bot.ESPERA_NOMBRE, {})
        self.hablar(111, "Otro nombre")      # ya no hay nada pendiente: es un mensaje cualquiera
        self.assertEqual(bot.NOMBRES_PC, {"PC oficina": "PC VICTOR"})

    def test_otro_comando_abandona_el_cambio_y_se_atiende(self):
        self.hablar(111, "/renombrar"); self.boton(111, f"renpc:{bot._id_pc('PC oficina')}")
        self.hablar(111, "/estado")
        self.assertEqual(bot.ESPERA_NOMBRE, {}); self.assertIn("PC VICTOR", self.ultimo)

    def test_si_pasa_mucho_tiempo_ya_no_cuenta(self):
        self.hablar(111, "/renombrar"); self.boton(111, f"renpc:{bot._id_pc('PC oficina')}")
        bot.ESPERA_NOMBRE["111"]["ts"] -= bot.VIGENCIA_NOMBRE_SEG + 1
        self.hablar(111, "Tarde")
        self.assertEqual(bot.NOMBRES_PC, {"PC oficina": "PC VICTOR"})


class TestDondeSeVe(Base):
    def setUp(self):
        super().setUp()
        self.lote(); self.renombrar()
        self.enviados.clear()

    def test_estado(self):
        self.hablar(111, "/estado")
        self.assertIn("Fuente: PC VICTOR", self.ultimo); self.assertNotIn("PC oficina", self.ultimo)

    def test_quien(self):
        self.hablar(111, "/quien")
        self.assertIn("PC VICTOR", self.ultimo); self.assertNotIn("PC oficina", self.ultimo)

    def test_imagen_se_genera(self):
        self.assertTrue(bot._generar_imagen_estado("L1")[:4] == b"\x89PNG")

    def test_aviso_de_lote_iniciado(self):
        with mock.patch.object(bot, "_enviar_a_todos", lambda t, botones=None: self.enviados.append(("todos", t, None))):
            self.c.post("/aviso", json={"token": "clave", "evento": "iniciado", "clave_lote": "L7", "fuente": "PC oficina",
                                        "empresa": "CM", "servidor": "Baru", "total_casos": 10, "stats": {"total": 10, "ok": 0, "err": 0}})
        texto = next(t for c, t, _ in self.enviados if c == "todos")
        self.assertIn("PC VICTOR", texto); self.assertNotIn("PC oficina", texto)

    def test_aviso_de_token(self):
        with mock.patch.object(bot, "_enviar_a_todos", lambda t, botones=None: self.enviados.append(("todos", t, None))):
            self.c.post("/aviso", json={"token": "clave", "evento": "token_pausa", "clave_lote": "L1", "fuente": "PC oficina",
                                        "mensaje": "Sesión vencida"})
        texto = next(t for c, t, _ in self.enviados if c == "todos")
        self.assertIn("PC VICTOR", texto)

    def test_aviso_de_pc_nuevo(self):
        bot.NOMBRES_PC["PC-NUEVO"] = "Caja 2"
        bot.FUENTES_VERSION["PC-NUEVO"] = {"version": "1.2.8", "visto": time.time()}
        with mock.patch.object(bot, "_enviar_a_todos", lambda t, botones=None: self.enviados.append(("todos", t, None))):
            bot._avisar_pc_nuevo("PC-NUEVO")
        self.assertIn("Caja 2", self.enviados[-1][1])

    def test_aviso_de_lote_atascado(self):
        bot.LOTES["L1"]["_timestamp"] = time.time() - 60 * 60
        with mock.patch.object(bot, "_enviar_a_todos", lambda t, botones=None: self.enviados.append(("todos", t, None))), mock.patch.object(bot, "_en_hilo", lambda f, *a: f(*a)):
            bot._revisar_lotes_atascados()
        texto = next(t for c, t, _ in self.enviados if c == "todos")
        self.assertIn("PC VICTOR", texto); self.assertNotIn("PC oficina", texto)


class TestLasOrdenesSiguenUsandoElNombreReal(Base):
    def setUp(self):
        super().setUp()
        self.lote(); self.renombrar()
        self.enviados.clear()

    def test_la_orden_va_al_pc_real_aunque_se_vea_con_el_nombre_nuevo(self):
        self.hablar(111, "/detener")                      # un solo lote: pide confirmación directo
        self.assertIn("PC VICTOR", self.ultimo)
        self.boton(111, "okord:d:L1")
        self.assertIn("PC VICTOR", self.ultimo)
        (orden,) = bot.ORDENES.values()
        self.assertEqual(orden["fuente"], "PC oficina")
        # El Extractor de ese PC sigue preguntando con su nombre real y recibe la orden.
        r = self.c.post("/comandos", json={"token": "clave", "fuente": "PC oficina"}).get_json()
        self.assertEqual([o["id"] for o in r["comandos"]], [orden["id"]])
        # Con el nombre nuevo NO es el PC: el nombre para mostrar nunca se usa para enrutar.
        otro = self.c.post("/comandos", json={"token": "clave", "fuente": "PC VICTOR"}).get_json()
        self.assertEqual(otro["comandos"], [])

    def test_el_resultado_de_la_orden_se_avisa_con_el_nombre_nuevo(self):
        self.hablar(111, "/detener"); self.boton(111, "okord:d:L1")
        (orden,) = bot.ORDENES.values()
        self.enviados.clear()
        self.c.post("/comandos/resultado", json={"token": "clave", "id": orden["id"], "ok": True, "mensaje": "Deteniendo."})
        self.assertIn("PC VICTOR", self.ultimo)


class TestGuardado(Base):
    def test_se_guarda_en_disco_y_se_recupera(self):
        self.lote(); self.renombrar()
        guardado = json.loads(bot.ARCHIVO_NOMBRES_PC.read_text(encoding="utf-8"))
        self.assertEqual(guardado, {"PC oficina": "PC VICTOR"})
        bot.NOMBRES_PC.clear()
        bot._cargar_nombres_pc_disco()
        self.assertEqual(bot.NOMBRES_PC, {"PC oficina": "PC VICTOR"})

    def test_quitar_el_nombre_tambien_se_guarda(self):
        self.lote(); self.renombrar()
        self.hablar(111, "/renombrar"); self.boton(111, f"renpc:{bot._id_pc('PC oficina')}"); self.hablar(111, "/original")
        self.assertEqual(json.loads(bot.ARCHIVO_NOMBRES_PC.read_text(encoding="utf-8")), {})

    def test_con_base_de_datos_se_guarda_con_la_clave_nombres_pc(self):
        guardados = []
        with mock.patch.object(bot, "DATABASE_URL", "postgres://x"), \
             mock.patch.object(bot, "ARCHIVO_NOMBRES_PC", TMP / "nombres_pc.json"), \
             mock.patch.object(bot, "_db_encolar", lambda clave, texto: guardados.append((clave, json.loads(texto)))):
            self.lote(); self.renombrar()
        self.assertEqual(guardados[-1], ("nombres_pc", {"PC oficina": "PC VICTOR"}))


if __name__ == "__main__":
    unittest.main()
