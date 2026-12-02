# -*- coding: utf-8 -*-
"""Base de datos (Neon) como reemplazo del Volume: esquema propio, sin conexiones abiertas, sin pisar datos. Sin red.
Las pruebas «contra una base real» solo corren si defines TEST_DATABASE_URL (una base de pruebas, NO la de producción):
    TEST_DATABASE_URL=postgresql://usuario@host/db python -m unittest discover -s tests -v"""
import os, sys, json, tempfile, unittest, pathlib
from unittest import mock
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave", "TELEGRAM_CHAT_ID": "111"})
os.environ.pop("DATABASE_URL", None); os.environ.pop("BOT_DATOS_DIR", None); os.environ.pop("RAILWAY_VOLUME_MOUNT_PATH", None)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot

URL_PRUEBA = os.environ.get("TEST_DATABASE_URL", "")
BASE = pathlib.Path(bot.__file__).resolve().parent


def _limpio():
    bot._DB.update(ok=False, error="")
    bot._DB_SIN_CARGAR.clear()
    bot._DB_COLA.clear()


class TestSinBase(unittest.TestCase):
    def setUp(self):
        _limpio()

    def test_sin_database_url_no_toca_la_base_y_usa_archivos(self):
        d = pathlib.Path(tempfile.mkdtemp())
        ruta = d / "estado_lotes.json"
        with mock.patch.object(bot, "DATABASE_URL", ""), mock.patch.object(bot, "_db_conectar", side_effect=AssertionError("no debe conectar")):
            bot._escribir_json(ruta, {"a": 1})
            self.assertEqual(bot._leer_guardado(ruta), {"a": 1})
            self.assertEqual(bot._estado_base_de_datos(), "no configurada")
            self.assertIsNone(bot._leer_guardado(d / "no_existe.json"))

    def test_raiz_informa_el_estado_de_la_base(self):
        c = bot.app.test_client()
        with mock.patch.object(bot, "DATABASE_URL", ""):
            r = c.get("/").get_json()
        self.assertEqual(r["base_de_datos"], "no configurada")
        with mock.patch.object(bot, "DATABASE_URL", "postgresql://x"):
            bot._DB["ok"] = True
            r = c.get("/").get_json()
            self.assertEqual((r["base_de_datos"], r["datos_persistentes"]), ("conectada", True))
            bot._DB["ok"] = False
            self.assertEqual(c.get("/").get_json()["base_de_datos"], "con error")

    def test_si_la_lectura_falla_usa_el_archivo_y_no_pisa_la_base(self):
        d = pathlib.Path(tempfile.mkdtemp())
        ruta = d / "usuarios_registrados.json"
        ruta.write_text(json.dumps(["111"]), encoding="utf-8")
        bot._DB["ok"] = True
        with mock.patch.object(bot, "DATABASE_URL", "postgresql://x"), \
             mock.patch.object(bot, "_db_conectar", side_effect=RuntimeError("sin red")):
            self.assertEqual(bot._leer_guardado(ruta), ["111"])          # sigue con el archivo
            self.assertIn("usuarios_registrados", bot._DB_SIN_CARGAR)
            bot._db_guardar_texto("usuarios_registrados", "[]")           # no debe intentar escribir (ni romper)

    def test_si_la_base_ya_fallo_no_se_insiste_en_cada_archivo(self):
        d = pathlib.Path(tempfile.mkdtemp())
        for n in ("estado_lotes", "ordenes_remotas"):
            (d / f"{n}.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(bot, "DATABASE_URL", "postgresql://x"), \
             mock.patch.object(bot, "_db_conectar", side_effect=AssertionError("no debe intentar")):
            for n in ("estado_lotes", "ordenes_remotas"):
                self.assertEqual(bot._leer_guardado(d / f"{n}.json"), {})
        self.assertEqual(bot._DB_SIN_CARGAR, {"estado_lotes", "ordenes_remotas"})

    def test_clave_sin_cargar_no_se_escribe_aunque_la_base_vuelva_con_datos(self):
        bot._DB_SIN_CARGAR.add("estado_lotes")
        con = mock.MagicMock()
        with mock.patch.object(bot, "DATABASE_URL", "postgresql://x"), \
             mock.patch.object(bot, "_db_cargar", return_value=("ok", {"viejo": 1})), \
             mock.patch.object(bot, "_db_conectar", return_value=con):
            bot._db_guardar_texto("estado_lotes", "{}")
        con.cursor.assert_not_called()                                    # la base tenía datos: no se pisan
        self.assertIn("estado_lotes", bot._DB_SIN_CARGAR)

    def test_las_operaciones_cierran_su_conexion(self):
        """Una conexión abierta mantiene despierto al bot: cada operación debe cerrar la suya, aunque falle."""
        con = mock.MagicMock()
        cur = con.__enter__.return_value = con
        con.cursor.return_value.__enter__.return_value.fetchone.return_value = None
        with mock.patch.object(bot, "DATABASE_URL", "postgresql://x"), mock.patch.object(bot, "_db_conectar", return_value=con):
            bot._db_preparar(); bot._db_cargar("k"); bot._db_guardar_texto("k", "{}")
        self.assertEqual(con.close.call_count, 3)
        con2 = mock.MagicMock(); con2.__enter__.return_value = con2
        con2.cursor.side_effect = RuntimeError("boom")
        with mock.patch.object(bot, "DATABASE_URL", "postgresql://x"), mock.patch.object(bot, "_db_conectar", return_value=con2):
            self.assertEqual(bot._db_cargar("k"), ("error", None))
        con2.close.assert_called_once()

    def test_requirements_trae_el_conector(self):
        self.assertIn("psycopg2", (BASE / "requirements.txt").read_text(encoding="utf-8"))

    def test_las_tablas_van_en_un_esquema_propio(self):
        self.assertEqual(bot.ESQUEMA_DB, "extractor")


@unittest.skipUnless(URL_PRUEBA, "define TEST_DATABASE_URL para probar contra una base real")
class TestContraBaseReal(unittest.TestCase):
    def setUp(self):
        _limpio()
        import psycopg2
        self.con = psycopg2.connect(URL_PRUEBA)
        self.con.autocommit = True
        self.con.cursor().execute("DROP SCHEMA IF EXISTS extractor CASCADE")
        p = mock.patch.object(bot, "DATABASE_URL", URL_PRUEBA); p.start(); self.addCleanup(p.stop)
        self.addCleanup(self.con.close)

    def test_preparar_crea_solo_el_esquema_extractor(self):
        cur = self.con.cursor()
        cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
        antes = cur.fetchone()[0]
        self.assertTrue(bot._db_preparar())
        self.assertTrue(bot._db_preparar())                                # repetirlo no daña nada
        cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
        self.assertEqual(cur.fetchone()[0], antes)                          # no toca las tablas de otros bots
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='extractor'")
        self.assertEqual([r[0] for r in cur.fetchall()], ["estado"])

    def test_guardar_y_leer_con_tildes_y_se_actualiza(self):
        bot._db_preparar()
        d = pathlib.Path(tempfile.mkdtemp())
        ruta = d / "estado_lotes.json"
        bot._escribir_json(ruta, {"BH · Bahía": {"avance": 3, "nota": "ñandú ✔"}}); bot._db_esperar()
        self.assertEqual(bot._leer_guardado(ruta), {"BH · Bahía": {"avance": 3, "nota": "ñandú ✔"}})
        bot._escribir_json(ruta, {"nuevo": 1}); bot._db_esperar()
        ruta.unlink()                                                       # sin archivo: lo que manda es la base
        self.assertEqual(bot._leer_guardado(ruta), {"nuevo": 1})

    def test_si_la_base_esta_vacia_migra_desde_el_archivo(self):
        bot._db_preparar()
        d = pathlib.Path(tempfile.mkdtemp())
        ruta = d / "usuarios_registrados.json"
        ruta.write_text(json.dumps(["111", "222"]), encoding="utf-8")
        self.assertEqual(bot._leer_guardado(ruta), ["111", "222"])         # base vacía → archivo (por ejemplo el del Volume)
        self.assertNotIn("usuarios_registrados", bot._DB_SIN_CARGAR)        # y ya se puede escribir en la base
        bot._escribir_json(ruta, ["111", "222", "333"]); bot._db_esperar()
        ruta.unlink()
        self.assertEqual(bot._leer_guardado(ruta), ["111", "222", "333"])

    def test_varias_escrituras_seguidas_quedan_con_la_ultima(self):
        bot._db_preparar()
        d = pathlib.Path(tempfile.mkdtemp())
        ruta = d / "ordenes_remotas.json"
        for i in range(30):
            bot._escribir_json(ruta, {"n": i})
        bot._db_esperar()
        self.assertEqual(bot._db_cargar("ordenes_remotas"), ("ok", {"n": 29}))
        self.assertIsNone(bot._DB_HILO)                                     # el hilo termina solo: nada queda corriendo

    def test_claves_independientes(self):
        bot._db_preparar()
        d = pathlib.Path(tempfile.mkdtemp())
        bot._escribir_json(d / "estado_lotes.json", {"a": 1}); bot._escribir_json(d / "historial_terminados.json", [1, 2])
        bot._db_esperar()
        self.assertEqual(bot._db_cargar("estado_lotes"), ("ok", {"a": 1}))
        self.assertEqual(bot._db_cargar("historial_terminados"), ("ok", [1, 2]))
        self.assertEqual(bot._db_cargar("otra"), ("vacio", None))


if __name__ == "__main__":
    unittest.main()
