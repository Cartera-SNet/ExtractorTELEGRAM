# -*- coding: utf-8 -*-
"""Pruebas del aviso de «salió una versión nueva del Extractor». Sin red: GitHub y Telegram se simulan.
Ejecutar:  python -m unittest discover -s tests -v"""
import os, sys, time, tempfile, unittest, pathlib
from unittest import mock
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave", "TELEGRAM_ADMIN_IDS": "111",
                   "TELEGRAM_CHAT_ID": "111", "TELEGRAM_WEBHOOK_SECRET": ""})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot

TMP = pathlib.Path(tempfile.mkdtemp())
for nombre in ("ARCHIVO_ESTADO", "ARCHIVO_USUARIOS", "ARCHIVO_HISTORIAL", "ARCHIVO_ORDENES", "ARCHIVO_VERSIONES"):
    setattr(bot, nombre, TMP / (nombre.lower() + ".json"))

DIA = 86400


class Base(unittest.TestCase):
    def setUp(self):
        bot.LOTES.clear(); bot.FUENTES_VERSION.clear()
        bot.AVISO_VERSION.update(ultima="", avisos=0, ts=0.0)
        bot._ULTIMA_PUBLICADA["version"] = ""
        bot._REVISION_VERSION.update(ts=0.0, en_curso=False)
        self.enviados = []
        self.p = mock.patch.object(bot, "_enviar_a_todos", lambda texto: self.enviados.append(texto))
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def github(self, version):
        return mock.patch.object(bot, "_consultar_ultima_version", lambda: version)


class TestVersionTupla(unittest.TestCase):
    def test_formas_validas_e_invalidas(self):
        self.assertEqual(bot._version_tupla("v1.2.10"), (1, 2, 10))
        self.assertEqual(bot._version_tupla("1.2.0"), (1, 2, 0))
        self.assertIsNone(bot._version_tupla("latest"))
        self.assertIsNone(bot._version_tupla(None))
        self.assertGreater(bot._version_tupla("1.2.10"), bot._version_tupla("1.2.9"))   # numérico, no de texto


class TestAvisoVersionNueva(Base):
    def test_la_primera_vez_solo_anota_y_no_avisa(self):
        with self.github("1.2.0"):
            self.assertFalse(bot._revisar_version_nueva(1000))
        self.assertEqual(self.enviados, [])
        self.assertEqual(bot.AVISO_VERSION["ultima"], "1.2.0")

    def test_version_mas_nueva_avisa_una_vez_con_los_pc_atrasados(self):
        bot._registrar_version_fuente("PC-A", "1.2.0"); bot._registrar_version_fuente("PC-B", "1.2.1")
        with self.github("1.2.0"):
            bot._revisar_version_nueva(1000)
        with self.github("1.2.1"):
            self.assertTrue(bot._revisar_version_nueva(2000))
            self.assertFalse(bot._revisar_version_nueva(2001))        # no repite el mismo aviso
        self.assertEqual(len(self.enviados), 1)
        t = self.enviados[0]
        self.assertIn("v1.2.1", t); self.assertIn("PC-A — v1.2.0", t); self.assertNotIn("PC-B", t)

    def test_recordatorio_a_las_24h_maximo_3_avisos_en_total(self):
        bot._registrar_version_fuente("PC-A", "1.2.0")
        with self.github("1.2.0"):
            bot._revisar_version_nueva(0)
        with self.github("1.2.1"):
            bot._revisar_version_nueva(100)                            # aviso 1
            self.assertFalse(bot._revisar_version_nueva(100 + DIA - 60))   # aún no pasan 24 h
            self.assertTrue(bot._revisar_version_nueva(100 + DIA))     # recordatorio (2)
            self.assertTrue(bot._revisar_version_nueva(100 + 2 * DIA)) # recordatorio (3)
            self.assertFalse(bot._revisar_version_nueva(100 + 3 * DIA))  # tope
        self.assertEqual(len(self.enviados), 3)
        self.assertIn("Recordatorio", self.enviados[1])

    def test_si_todos_ya_actualizaron_no_hay_recordatorio(self):
        bot._registrar_version_fuente("PC-A", "1.2.0")
        with self.github("1.2.0"):
            bot._revisar_version_nueva(0)
        with self.github("1.2.1"):
            bot._revisar_version_nueva(100)
            bot._registrar_version_fuente("PC-A", "1.2.1")             # ya se actualizó
            self.assertFalse(bot._revisar_version_nueva(100 + DIA))
        self.assertEqual(len(self.enviados), 1)

    def test_otra_version_nueva_reinicia_los_avisos(self):
        bot._registrar_version_fuente("PC-A", "1.2.0")
        with self.github("1.2.0"):
            bot._revisar_version_nueva(0)
        with self.github("1.2.1"):
            bot._revisar_version_nueva(100)
        with self.github("1.3.0"):
            self.assertTrue(bot._revisar_version_nueva(200))
        self.assertIn("v1.3.0", self.enviados[-1])

    def test_github_caido_no_avisa_ni_rompe(self):
        with self.github(None):
            self.assertFalse(bot._revisar_version_nueva(1000))
        self.assertEqual(self.enviados, [])

    def test_pc_sin_reportar_hace_mas_de_14_dias_no_cuenta(self):
        bot._registrar_version_fuente("PC-VIEJO", "1.0.0")
        bot.FUENTES_VERSION["PC-VIEJO"]["visto"] = time.time() - 15 * DIA
        self.assertEqual(bot._pcs_desactualizados("1.2.1"), [])

    def test_version_basura_no_se_toma_como_version_y_sin_nombre_no_se_registra(self):
        bot._registrar_version_fuente("PC-A", "abc"); bot._registrar_version_fuente("", "1.2.0")
        self.assertEqual(list(bot.FUENTES_VERSION), ["PC-A"])
        self.assertEqual(bot.FUENTES_VERSION["PC-A"]["version"], "")
        self.assertEqual(bot._pcs_desactualizados("1.2.1"), [])        # sin versión no se marca como atrasado


class TestPcNuevo(Base):
    """Aviso «Nuevo PC conectado» la primera vez que un PC se reporta."""
    def setUp(self):
        super().setUp()
        self.t = mock.patch.object(bot.threading, "Thread", lambda target=None, args=(), **k: type("T", (), {"start": staticmethod(lambda: target(*args))})())
        self.t.start()
        self.a = mock.patch.object(bot, "_ARRANQUE_BOT", time.time() - 3600)     # el bot lleva 1 h encendido
        self.a.start()

    def tearDown(self):
        self.t.stop(); self.a.stop(); super().tearDown()

    def test_avisa_la_primera_vez_con_nombre_y_version(self):
        self.assertTrue(bot._registrar_y_avisar_pc("PC-NUEVO", "1.2.2"))
        self.assertEqual(len(self.enviados), 1)
        self.assertIn("Nuevo PC conectado", self.enviados[0]); self.assertIn("PC-NUEVO", self.enviados[0]); self.assertIn("v1.2.2", self.enviados[0])

    def test_no_repite_el_aviso_del_mismo_pc(self):
        bot._registrar_y_avisar_pc("PC-NUEVO", "1.2.2")
        self.assertFalse(bot._registrar_y_avisar_pc("PC-NUEVO", "1.2.2"))
        self.assertFalse(bot._registrar_y_avisar_pc("PC-NUEVO", "1.3.0"))      # actualizarse tampoco es «PC nuevo»
        self.assertEqual(len(self.enviados), 1)

    def test_pc_con_extractor_viejo_sin_version_tambien_se_avisa_y_se_dice(self):
        bot._registrar_y_avisar_pc("PC-VIEJO", None)
        self.assertIn("anterior a la 1.2.1", self.enviados[0])

    def test_sin_nombre_no_avisa(self):
        self.assertFalse(bot._registrar_y_avisar_pc("", "1.2.2")); self.assertEqual(self.enviados, [])

    def test_justo_despues_de_reiniciar_el_bot_solo_registra_sin_avisar(self):
        with mock.patch.object(bot, "_ARRANQUE_BOT", time.time() - 60):
            self.assertFalse(bot._registrar_y_avisar_pc("PC-A", "1.2.2"))
        self.assertEqual(self.enviados, [])
        self.assertIn("PC-A", bot.FUENTES_VERSION)                              # quedó anotado: después ya no es «nuevo»
        self.assertFalse(bot._registrar_y_avisar_pc("PC-A", "1.2.2")); self.assertEqual(self.enviados, [])

    def test_desde_el_endpoint_de_avisos_y_el_de_ordenes(self):
        c = bot.app.test_client()
        with mock.patch.object(bot, "_disparar_revision_version", lambda: False):
            c.post("/aviso", json={"token": "clave", "evento": "progreso", "clave_lote": "L1", "fuente": "PC-X", "version": "1.2.2",
                                   "stats": {"total": 5, "ok": 0, "err": 0}})
            c.post("/comandos", json={"token": "clave", "fuente": "PC-Y", "version": "1.2.2"})
            c.post("/comandos", json={"token": "clave", "fuente": "PC-Y", "version": "1.2.2"})
        nuevos = [t for t in self.enviados if "Nuevo PC conectado" in t]
        self.assertEqual(len(nuevos), 2)
        self.assertTrue(any("PC-X" in t for t in nuevos) and any("PC-Y" in t for t in nuevos))


class TestRegistroDesdeAvisos(Base):
    def setUp(self):
        super().setUp()
        self.c = bot.app.test_client()
        self.d = mock.patch.object(bot, "_disparar_revision_version", lambda: False); self.d.start()

    def tearDown(self):
        self.d.stop(); super().tearDown()

    def test_aviso_y_consulta_de_ordenes_registran_la_version(self):
        self.c.post("/aviso", json={"token": "clave", "evento": "progreso", "clave_lote": "L1", "fuente": "PC-A",
                                    "version": "1.2.1", "stats": {"total": 10, "ok": 1, "err": 0}})
        self.assertEqual(bot.FUENTES_VERSION["PC-A"]["version"], "1.2.1")
        self.c.post("/comandos", json={"token": "clave", "fuente": "PC-B", "version": "v1.1.0"})
        self.assertEqual(bot.FUENTES_VERSION["PC-B"]["version"], "1.1.0")

    def test_extractor_viejo_sin_version_sigue_funcionando(self):
        r = self.c.post("/aviso", json={"token": "clave", "evento": "progreso", "clave_lote": "L1", "fuente": "PC-A",
                                        "stats": {"total": 10, "ok": 1, "err": 0}})
        self.assertEqual(r.status_code, 200); self.assertEqual(bot.FUENTES_VERSION["PC-A"]["version"], "")

    def test_estado_muestra_version_y_marca_si_hay_una_mas_nueva(self):
        bot.LOTES["L1"] = {"fuente": "PC-A", "empresa": "BH", "servidor": "Bahia", "total_casos": 10, "evento": "terminado",
                           "stats": {"total": 10, "ok": 10, "err": 0}, "version": "1.2.0"}
        self.assertIn("Extractor: v1.2.0", bot._texto_estado("L1")); self.assertNotIn("más nueva", bot._texto_estado("L1"))
        bot._ULTIMA_PUBLICADA["version"] = "1.2.1"
        self.assertIn("hay una más nueva (v1.2.1)", bot._texto_estado("L1"))

    def test_disparador_no_consulta_github_mas_de_una_vez_por_hora(self):
        self.d.stop()
        llamadas = []
        with mock.patch.object(bot, "_revisar_version_nueva", lambda ahora=None: llamadas.append(1)):
            self.assertTrue(bot._disparar_revision_version())
            for _ in range(50):
                if not bot._REVISION_VERSION["en_curso"]: break
                time.sleep(0.01)
            self.assertFalse(bot._disparar_revision_version())
        self.assertEqual(len(llamadas), 1)
        self.d.start()


if __name__ == "__main__":
    unittest.main()
