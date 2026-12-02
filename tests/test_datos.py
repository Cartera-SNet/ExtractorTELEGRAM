# -*- coding: utf-8 -*-
"""Dónde guarda el bot sus archivos (Volume de Railway) y que escriba sin dañarlos. Sin red.
Ejecutar:  python -m unittest discover -s tests -v"""
import os, sys, json, tempfile, unittest, pathlib
from unittest import mock
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave", "TELEGRAM_CHAT_ID": "111"})
os.environ.pop("BOT_DATOS_DIR", None); os.environ.pop("RAILWAY_VOLUME_MOUNT_PATH", None)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot

BASE = pathlib.Path(bot.__file__).resolve().parent


class TestCarpetaDeDatos(unittest.TestCase):
    def con_env(self, **env):
        limpio = {k: v for k, v in os.environ.items() if k not in ("BOT_DATOS_DIR", "RAILWAY_VOLUME_MOUNT_PATH")}
        limpio.update(env)
        return mock.patch.dict(os.environ, limpio, clear=True)

    def test_sin_configurar_usa_la_carpeta_del_programa(self):
        with self.con_env():
            self.assertEqual(bot._carpeta_de_datos(), (BASE, False))

    def test_con_volume_de_railway_lo_usa_solo(self):
        d = pathlib.Path(tempfile.mkdtemp()) / "data"
        with self.con_env(RAILWAY_VOLUME_MOUNT_PATH=str(d)):
            self.assertEqual(bot._carpeta_de_datos(), (d, True))
        self.assertTrue(d.is_dir())

    def test_bot_datos_dir_manda_sobre_el_volume(self):
        a, b = pathlib.Path(tempfile.mkdtemp()), pathlib.Path(tempfile.mkdtemp())
        with self.con_env(BOT_DATOS_DIR=str(a), RAILWAY_VOLUME_MOUNT_PATH=str(b)):
            self.assertEqual(bot._carpeta_de_datos(), (a, True))

    def test_carpeta_que_no_se_puede_escribir_cae_a_la_del_programa(self):
        archivo = pathlib.Path(tempfile.mkdtemp()) / "no_es_carpeta.txt"; archivo.write_text("x")
        with self.con_env(BOT_DATOS_DIR=str(archivo / "sub")):
            self.assertEqual(bot._carpeta_de_datos(), (BASE, False))

    def test_los_archivos_de_estado_salen_de_la_carpeta_elegida(self):
        """Arranque real del bot en otro proceso con BOT_DATOS_DIR: todos los archivos van a esa carpeta."""
        import subprocess
        d = tempfile.mkdtemp()
        codigo = ("import sys; sys.path.insert(0, %r); import app as b; "
                  "print(b.DATOS_PERSISTENTES, *[getattr(b, n).parent for n in ('ARCHIVO_ESTADO','ARCHIVO_USUARIOS',"
                  "'ARCHIVO_HISTORIAL','ARCHIVO_ORDENES','ARCHIVO_VERSIONES')])" % str(BASE))
        env = {"PATH": os.environ.get("PATH", ""), "BOT_DATOS_DIR": d, "TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_AVISO_TOKEN": "c"}
        salida = subprocess.run([sys.executable, "-I", "-c", codigo], env=env, capture_output=True, text=True, timeout=60).stdout.strip().splitlines()[-1]
        self.assertEqual(salida.split(), ["True"] + [d] * 5)


class TestGuardadoYRecuperacion(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.parches = [mock.patch.object(bot, n, self.tmp / (n.lower() + ".json"))
                        for n in ("ARCHIVO_ESTADO", "ARCHIVO_USUARIOS", "ARCHIVO_HISTORIAL", "ARCHIVO_ORDENES", "ARCHIVO_VERSIONES")]
        for p in self.parches: p.start()
        bot.LOTES.clear(); bot.USUARIOS_REGISTRADOS.clear(); bot.HISTORIAL_TERMINADOS.clear(); bot.FUENTES_VERSION.clear()
        bot.ORDENES.clear()

    def tearDown(self):
        for p in self.parches: p.stop()
        bot.LOTES.clear(); bot.USUARIOS_REGISTRADOS.clear(); bot.HISTORIAL_TERMINADOS.clear(); bot.FUENTES_VERSION.clear()
        bot.ORDENES.clear()

    def test_lo_guardado_se_recupera_despues_de_reiniciar(self):
        bot.LOTES["L1"] = {"fuente": "PC-A", "stats": {"total": 5, "ok": 1, "err": 0}}
        bot._guardar_estado_disco()
        bot._registrar_usuario("777")
        bot._registrar_version_fuente("PC-A", "1.2.2")
        bot.ORDENES["o1"] = {"id": "o1", "ts": __import__("time").time(), "estado": "pendiente"}; bot._guardar_ordenes_disco()
        # «reinicio»: se vacía la memoria y se carga de los archivos
        bot.LOTES.clear(); bot.USUARIOS_REGISTRADOS.clear(); bot.FUENTES_VERSION.clear(); bot.ORDENES.clear()
        bot._cargar_estado_disco(); bot._cargar_usuarios_disco(); bot._cargar_versiones_disco(); bot._cargar_ordenes_disco()
        self.assertEqual(bot.LOTES["L1"]["fuente"], "PC-A")
        self.assertIn("777", bot.USUARIOS_REGISTRADOS)
        self.assertEqual(bot.FUENTES_VERSION["PC-A"]["version"], "1.2.2")
        self.assertIn("o1", bot.ORDENES)

    def test_escritura_atomica_no_deja_temporales(self):
        bot._escribir_json(bot.ARCHIVO_ESTADO, {"a": 1})
        self.assertEqual(json.loads(bot.ARCHIVO_ESTADO.read_text(encoding="utf-8")), {"a": 1})
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["archivo_estado.json"])

    def test_si_falla_al_escribir_el_archivo_anterior_queda_intacto(self):
        bot._escribir_json(bot.ARCHIVO_ESTADO, {"bueno": True})
        with self.assertRaises(TypeError):
            bot._escribir_json(bot.ARCHIVO_ESTADO, {"malo": object()})          # no se puede guardar como JSON
        self.assertEqual(json.loads(bot.ARCHIVO_ESTADO.read_text(encoding="utf-8")), {"bueno": True})
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["archivo_estado.json"])   # y no queda basura

    def test_la_direccion_de_salud_dice_si_los_datos_se_conservan(self):
        r = bot.app.test_client().get("/").get_json()
        self.assertIn("datos_persistentes", r)


if __name__ == "__main__":
    unittest.main()
