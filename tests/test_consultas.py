# -*- coding: utf-8 -*-
"""v9: /errores /caso /pendientes /excel /log /pantalla y la foto al detenerse. Sin red.
Ejecutar:  python -m unittest discover -s tests -v"""
import os, sys, io, time, base64, tempfile, unittest, pathlib, contextlib
from unittest import mock
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave", "TELEGRAM_CHAT_ID": "111"})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot

L1, L2 = "a" * 16, "b" * 16


def b64(x): return base64.b64encode(x).decode()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.enviados, self.archivos, self.fotos = [], [], []
        self.parches = [mock.patch.object(bot, n, tmp / n) for n in ("ARCHIVO_ESTADO", "ARCHIVO_USUARIOS", "ARCHIVO_ORDENES", "ARCHIVO_VERSIONES")]
        self.parches += [
            mock.patch.object(bot, "TELEGRAM_AVISO_TOKEN", "clave"), mock.patch.object(bot, "TELEGRAM_WEBHOOK_SECRET", ""),
            mock.patch.object(bot, "TELEGRAM_ADMIN_IDS", {"111"}), mock.patch.object(bot, "TELEGRAM_CLAVE_ORDENES", "secreta"),
            mock.patch.object(bot, "DATABASE_URL", ""),
            mock.patch.object(bot, "_responder_callback"), mock.patch.object(bot, "_borrar_mensaje"), mock.patch.object(bot, "_avisar_pc_nuevo"),
            mock.patch.object(bot, "_enviar_mensaje", lambda c, t, botones=None: self.enviados.append((str(c), t, botones))),
            mock.patch.object(bot, "_enviar_documento", lambda c, n, b, pie="": self.archivos.append((str(c), n, b, pie)) or True),
            mock.patch.object(bot, "_enviar_foto", lambda c, b, pie="": self.fotos.append((str(c), b, pie)) or True)]
        for p in self.parches: p.start()
        for d in (bot.LOTES, bot.ORDENES, bot.ESPERA_CLAVE, bot.INTENTOS_CLAVE, bot.CONSULTA_PERMITIDA, bot.BUSQUEDAS_CASO,
                  bot.FUENTES_VERSION, bot._ULTIMA_FOTO_PARADA, bot.NOMBRES_PC): d.clear()
        bot.HISTORIAL_TERMINADOS.clear(); bot.USUARIOS_REGISTRADOS.clear(); bot.USUARIOS_REGISTRADOS.update({"111", "222", "333", "999"})
        self.c = bot.app.test_client()
        self.pc("PC-A"); self.lote(L1, "PC-A")

    def tearDown(self):
        for p in self.parches: p.stop()
        for d in (bot.LOTES, bot.ORDENES, bot.FUENTES_VERSION, bot.CONSULTA_PERMITIDA, bot.ESPERA_CLAVE): d.clear()

    def pc(self, fuente, version="1.6.0", hace=0): bot.FUENTES_VERSION[fuente] = {"version": version, "visto": time.time() - hace}
    def lote(self, clave, fuente): bot.LOTES[clave] = {"fuente": fuente, "empresa": "CM", "servidor": "Valle", "total_casos": 9, "evento": "progreso", "stats": {}, "_timestamp": time.time()}
    def hablar(self, chat, texto): self.c.post("/webhook", json={"message": {"chat": {"id": chat}, "text": texto, "message_id": 5}})
    def boton(self, chat, data): self.c.post("/webhook", json={"callback_query": {"id": "x", "data": data, "message": {"chat": {"id": chat}}}})
    def recoger(self, fuente, version="1.6.0"): return self.c.post("/comandos", json={"token": "clave", "fuente": fuente, "version": version}).get_json()["comandos"]
    def responder(self, orden, ok=True, **k): return self.c.post("/comandos/resultado", json={"token": "clave", "id": orden["id"], "ok": ok, "mensaje": "", **k})


class TestPermiso(Base):
    def test_un_desconocido_no_ve_nada_sin_la_contrasena(self):
        for t in ("/errores", "/caso 499330", "499330", "/pendientes", "/excel", "/log", "/pantalla", "pásame el excel"):
            bot.ESPERA_CLAVE.clear(); self.hablar(999, t)
            self.assertIn("Escribe la <b>contraseña</b>", self.enviados[-1][1], t)
        self.assertEqual(bot.ORDENES, {})

    def test_sin_contrasena_configurada_solo_administradores(self):
        with mock.patch.object(bot, "TELEGRAM_CLAVE_ORDENES", ""):
            self.hablar(999, "/pantalla")
        self.assertIn("administradores", self.enviados[-1][1]); self.assertEqual(bot.ORDENES, {})

    def test_un_boton_viejo_o_falso_no_se_salta_el_permiso(self):
        self.boton(999, f"con:f:{bot._id_pc('PC-A')}"); self.boton(999, f"con:x:{L1}")
        self.assertEqual(bot.ORDENES, {})

    def test_con_la_contrasena_sigue_solo_y_vale_unas_horas(self):
        self.hablar(999, "/errores"); self.hablar(999, "mala"); self.assertEqual(bot.ORDENES, {})
        self.hablar(999, "secreta")
        self.assertEqual([o["comando"] for o in bot.ORDENES.values()], ["errores"])
        self.hablar(999, "/pendientes"); self.assertEqual(len(bot.ORDENES), 2)      # ya no la pide
        bot.CONSULTA_PERMITIDA["999"] = time.time() - 1
        self.hablar(999, "/excel"); self.assertIn("contraseña", self.enviados[-1][1]); self.assertEqual(len(bot.ORDENES), 2)

    def test_el_permiso_de_consulta_no_sirve_para_dar_ordenes(self):
        self.hablar(999, "/errores"); self.hablar(999, "secreta")
        self.boton(999, f"okord:d:{L1}")
        self.assertNotIn("detener", [o["comando"] for o in bot.ORDENES.values()])
        self.assertIn("contraseña", self.enviados[-1][1])

    def test_la_contrasena_no_queda_en_el_registro_de_railway(self):
        self.hablar(999, "/errores"); s = io.StringIO()
        with contextlib.redirect_stdout(s): self.hablar(999, "secreta")
        self.assertNotIn("secreta", s.getvalue())


class TestDestino(Base):
    def test_version_vieja_y_pc_cerrado_se_explican_y_no_se_encola(self):
        self.pc("PC-A", "1.2.9"); self.hablar(111, "/errores")
        self.assertIn("v1.2.9", self.enviados[-1][1]); self.assertIn("v1.6.0", self.enviados[-1][1])
        self.pc("PC-A", hace=600); self.hablar(111, "/errores")
        self.assertIn("no está conectado", self.enviados[-1][1]); self.assertEqual(bot.ORDENES, {})

    def test_con_varios_pregunta_y_por_nombre_va_directo(self):
        self.pc("PC-B"); self.lote(L2, "PC-B")
        self.hablar(111, "/errores"); self.assertEqual({b[1] for b in self.enviados[-1][2]}, {f"con:e:{L1}", f"con:e:{L2}"})
        self.hablar(111, "/pantalla"); self.assertEqual(len(self.enviados[-1][2]), 2)
        self.hablar(111, "/errores pc-b"); (o,) = bot.ORDENES.values(); self.assertEqual((o["fuente"], o["clave_lote"]), ("PC-B", L2))
        for _, d in [b for e in self.enviados for b in (e[2] or [])]: self.assertLessEqual(len(d.encode()), 64)

    def test_log_pregunta_cual_registro(self):
        self.hablar(111, "/log"); botones = self.enviados[-1][2]
        self.boton(111, botones[1][1]); (o,) = self.recoger("PC-A")
        self.assertEqual((o["comando"], o["dato"]), ("log", "tecnico"))


class TestRespuestas(Base):
    def pedir(self, texto):
        self.hablar(111, texto); (o,) = self.recoger("PC-A"); self.enviados.clear(); return o

    def test_errores_agrupa_por_motivo_y_escapa(self):
        o = self.pedir("/errores")
        self.responder(o, datos={"total": 3, "casos": [["1", "Timeout <x>."], ["2", "Sin sesión."], ["3", "Timeout <x>."]]})
        (chat, t, _), = self.enviados
        self.assertEqual(chat, "111"); self.assertIn("Timeout &lt;x&gt;.</b> (2)\n1, 3", t); self.assertLess(t.index("Timeout"), t.index("Sin sesión"))

    def test_errores_enormes_caben_en_un_mensaje(self):
        o = self.pedir("/errores")
        self.responder(o, datos={"total": 400, "casos": [[str(100000 + i), f"Motivo {i % 60} " + "x" * 150] for i in range(400)]})
        self.assertLess(len(self.enviados[0][1]), 4096)

    def test_los_archivos_van_solo_a_quien_los_pidio_y_una_vez(self):
        bot.USUARIOS_REGISTRADOS.update({"111", "555"})
        o = self.pedir("/pendientes")
        k = dict(datos={"con_error": 2, "sin_documentos": 1, "sin_procesar": 4}, nombre_archivo="casos.xlsx", archivo_b64=b64(b"XLS"))
        self.responder(o, **k); self.assertTrue(self.responder(o, **k).get_json()["repetida"])
        (a,) = self.archivos; self.assertEqual(a[:3], ("111", "casos.xlsx", b"XLS")); self.assertIn("Con error: 2", a[3])
        self.assertNotIn("WExT", str(bot.ORDENES))                               # el archivo no se guarda

    def test_pendientes_vacio_excel_log_y_pantalla(self):
        self.responder(self.pedir("/pendientes"), datos={"con_error": 0, "sin_documentos": 0, "sin_procesar": 0})
        self.assertIn("no hay casos por repetir", self.enviados[-1][1])
        self.responder(self.pedir("/excel"), datos={"casos": 5, "total": 9, "parcial": True}, nombre_archivo="i.xlsx", archivo_b64=b64(b"E"))
        self.assertIn("5 de 9", self.archivos[-1][3]); self.assertIn("no ha terminado", self.archivos[-1][3])
        self.responder(self.pedir("/pantalla"), nombre_archivo="p.jpg", archivo_b64=b64(b"JPG"))
        self.assertEqual(self.fotos[-1][:2], ("111", b"JPG"))

    def test_si_el_pc_no_puede_se_dice_el_motivo(self):
        self.responder(self.pedir("/pantalla"), ok=False, mensaje="El PC está bloqueado.")
        self.assertIn("bloqueado", self.enviados[-1][1]); self.assertEqual(self.fotos, [])

    def test_sin_la_clave_del_bot_nadie_entrega_nada(self):
        o = self.pedir("/pantalla")
        self.assertEqual(self.c.post("/comandos/resultado", json={"token": "x", "id": o["id"], "ok": True}).status_code, 403)


class TestCaso(Base):
    def test_busca_en_todos_y_avisa_una_sola_vez_si_no_esta(self):
        self.pc("PC-B"); self.pc("PC-V", "1.2.9")
        self.hablar(111, "499330")
        self.assertIn("PC-V", self.enviados[-1][1]); self.enviados.clear()
        for pc in ("PC-A", "PC-B"):
            (o,) = self.recoger(pc); self.assertEqual(o["dato"], "499330"); self.responder(o, datos={"caso": "499330", "encontrados": []})
        self.assertEqual(len(self.enviados), 1); self.assertIn("No encontré", self.enviados[0][1])

    def test_si_un_pc_lo_tiene_llega_su_resultado_y_no_el_no_encontre(self):
        self.pc("PC-B"); self.hablar(111, "/caso 499330"); self.enviados.clear()
        (a,), (b,) = self.recoger("PC-A"), self.recoger("PC-B")
        self.responder(a, datos={"caso": "499330", "encontrados": [{"empresa": "CM", "estado": "ERROR", "factura": "F1", "motivo": "Se agotó el tiempo."}]})
        self.responder(b, datos={"caso": "499330", "encontrados": []})
        (e,) = self.enviados; self.assertIn("Se agotó el tiempo.", e[1]); self.assertIn("F1", e[1])

    def test_sin_numero_explica_como_se_escribe(self):
        self.hablar(111, "/caso"); self.assertIn("/caso 499330", self.enviados[-1][1])


class TestFotoDeParada(Base):
    def mandar(self, token="clave", **k):
        return self.c.post("/foto-parada", json={"token": token, "fuente": "PC-A", "motivo": "Error: se cayó la red.", "detenido": False, "archivo_b64": b64(b"JPG"), **k})

    def test_si_para_solo_llega_a_todos_y_una_por_minuto(self):
        self.assertTrue(self.mandar().get_json()["ok"]); self.assertTrue(self.mandar().get_json()["omitida"])
        self.assertEqual(sorted(f[0] for f in self.fotos), ["111", "222", "333", "999"]); self.assertIn("se detuvo solo", self.fotos[0][2]); self.assertIn("se cayó la red", self.fotos[0][2])

    def test_si_la_detuvo_una_persona_no_se_manda(self):
        self.assertTrue(self.mandar(detenido=True).get_json()["omitida"]); self.assertEqual((self.fotos, self.enviados), ([], []))

    def test_sin_contrasena_en_railway_solo_a_los_administradores(self):
        with mock.patch.object(bot, "TELEGRAM_CLAVE_ORDENES", ""): self.mandar()
        self.assertEqual([f[0] for f in self.fotos], ["111"])

    def test_exige_la_clave_y_una_foto(self):
        self.assertEqual(self.mandar(token="x").status_code, 403); self.assertEqual(self.mandar(archivo_b64="@@").status_code, 400)
        self.assertEqual(self.fotos, [])


class TestPcPrivado(Base):
    """PC_PRIVADO: la pantalla de ese PC solo la ve el dueño (111); 222 también es administrador y 333 entró con la contraseña."""
    def setUp(self):
        super().setUp()
        extra = [mock.patch.object(bot, "PC_PRIVADO", {"PC VICTOR"}), mock.patch.object(bot, "TELEGRAM_CHAT_ID", "111"),
                 mock.patch.object(bot, "TELEGRAM_ADMIN_IDS", {"111", "222"})]
        for p in extra: p.start(); self.parches.append(p)
        bot.CONSULTA_PERMITIDA["333"] = time.time() + 999
        self.pc("PC VICTOR"); self.pc("PC-B"); self.lote(L2, "PC VICTOR")

    def parar(self, fuente): return self.c.post("/foto-parada", json={"token": "clave", "fuente": fuente, "motivo": "x", "detenido": False, "archivo_b64": b64(b"JPG")})
    def pcs_en_botones(self): return {t for t, _ in self.enviados[-1][2]}

    def test_el_dueno_la_ve_y_puede_pedir_las_demas(self):
        self.hablar(111, "/pantalla"); self.assertEqual(self.pcs_en_botones(), {"PC-A", "PC-B", "PC VICTOR"})
        self.hablar(111, "/pantalla victor"); (o,) = bot.ORDENES.values(); self.assertEqual((o["fuente"], o["comando"]), ("PC VICTOR", "pantalla"))
        self.hablar(111, "/pantalla pc-b"); self.assertEqual(len(bot.ORDENES), 2)

    def test_a_los_demas_no_les_sale_ni_escribiendolo_ni_con_un_boton_viejo(self):
        for quien in (222, 333):
            self.hablar(quien, "/pantalla"); self.assertEqual(self.pcs_en_botones(), {"PC-A", "PC-B"})
            self.hablar(quien, "/pantalla victor"); self.assertIn("privado", self.enviados[-1][1])
            self.boton(quien, f"con:f:{bot._id_pc('PC VICTOR')}"); self.assertIn("privado", self.enviados[-1][1])
        self.assertEqual(bot.ORDENES, {})
        self.hablar(222, "/pantalla pc-b"); (o,) = bot.ORDENES.values(); self.assertEqual(o["fuente"], "PC-B")

    def test_si_para_solo_la_foto_va_a_todos_tambien_la_del_privado(self):
        self.parar("PC VICTOR"); self.assertEqual({f[0] for f in self.fotos}, {"111", "222", "333", "999"})

    def test_cambiarle_el_nombre_o_usar_el_id_no_la_abre(self):
        bot.NOMBRES_PC["PC VICTOR"] = "OTRO NOMBRE"
        self.hablar(222, "/pantalla otro"); self.assertIn("privado", self.enviados[-1][1])
        with mock.patch.object(bot, "PC_PRIVADO", {"SNET777"}), mock.patch.dict(bot.EQUIPOS, {"SNET777": {"pc": "PC-B", "visto": time.time()}}):
            self.hablar(222, "/pantalla snet777"); self.assertIn("privado", self.enviados[-1][1])
        self.assertEqual(bot.ORDENES, {})

    def test_sin_dueno_no_la_ve_nadie_y_lo_demas_sigue_igual(self):
        with mock.patch.object(bot, "TELEGRAM_CHAT_ID", ""):
            self.hablar(111, "/pantalla victor"); self.assertIn("privado", self.enviados[-1][1])
        self.hablar(222, "/errores victor"); (o,) = bot.ORDENES.values(); self.assertEqual((o["fuente"], o["comando"]), ("PC VICTOR", "errores"))

    def test_el_nombre_se_reconoce_como_lo_escriban(self):
        for t in ("PC VICTOR", "pc-victor", " Pc_Victor "): self.assertEqual(bot._nombre_simple(t), "PC VICTOR")


class TestLoDeSiempre(Base):
    def test_los_otros_comandos_no_cambian(self):
        self.hablar(999, "/estado"); self.assertIn("En proceso", self.enviados[-1][1])
        self.assertIsNone(bot._detectar_consulta("/imagen")); self.assertIsNone(bot._detectar_consulta("/parar"))
        self.assertIsNone(bot._detectar_consulta("cómo vas")); self.assertIsNone(bot._detectar_consulta("resumen del día"))


if __name__ == "__main__":
    unittest.main()
