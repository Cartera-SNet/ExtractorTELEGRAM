# -*- coding: utf-8 -*-
"""v10: /version. Sin red.   python -m unittest discover -s tests -v"""
import os, sys, time, tempfile, pathlib, unittest
from unittest import mock
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave", "TELEGRAM_CHAT_ID": "111"})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot


class TestVersion(unittest.TestCase):
    def setUp(self):
        self.enviados = []; self.github = "1.6.0"
        self.p = [mock.patch.object(bot, "ARCHIVO_VERSIONES", pathlib.Path(tempfile.mkdtemp()) / "v.json"), mock.patch.object(bot, "TELEGRAM_WEBHOOK_SECRET", ""), mock.patch.object(bot, "_registrar_usuario", return_value=False),
                  mock.patch.object(bot, "_consultar_ultima_version", lambda: self.github),
                  mock.patch.dict(bot._ULTIMA_PUBLICADA, {"version": "1.5.1"}),
                  mock.patch.object(bot, "_enviar_mensaje", lambda c, t, botones=None: self.enviados.append(t))]
        for p in self.p: p.start()
        for d in (bot.FUENTES_VERSION, bot.LOTES, bot.NOMBRES_PC, bot.ESPERA_CLAVE): d.clear()
        ya = time.time()
        bot.FUENTES_VERSION.update({"PC-ANGIE": {"version": "1.2.9", "visto": ya - 3 * 86400}, "PC-DANIELA": {"version": "1.6.0", "visto": ya},
                                    "PC-X": {"version": "", "visto": ya - 7200}, "PC-VIEJO": {"version": "1.2.6", "visto": ya - 26 * 86400}})

    def tearDown(self):
        for p in self.p: p.stop()
        for d in (bot.FUENTES_VERSION, bot.LOTES, bot.NOMBRES_PC): d.clear()

    def pedir(self, texto="/version"):
        self.enviados.clear()
        bot.app.test_client().post("/webhook", json={"message": {"chat": {"id": 999}, "text": texto, "message_id": 1}})
        return self.enviados[0]

    def test_agrupa_los_pc(self):
        t = self.pedir()
        orden = ["v1.6.0</b>", "Faltan por actualizar</b> (1)", "PC-ANGIE", "Sin comparar</b> (1)", "PC-X", "Al día</b> (1)", "PC-DANIELA", "Sin reportar", "PC-VIEJO"]
        pos = [t.index(x) for x in orden]; self.assertEqual(pos, sorted(pos))
        self.assertIn("Actualizaciones", t); self.assertIn("conectado ahora", t); self.assertIn("visto hace 26 días", t)

    def test_avisa_si_tiene_un_lote_corriendo_y_usa_el_nombre_puesto(self):
        bot.LOTES["L"] = {"fuente": "PC-ANGIE", "evento": "progreso", "_timestamp": time.time()}; bot.NOMBRES_PC["PC-ANGIE"] = "Angie <1>"
        t = self.pedir(); self.assertIn("lote corriendo", t); self.assertIn("Angie &lt;1&gt;</b> — v1.2.9 · conectado ahora", t)

    def test_github_caido_o_sin_pc(self):
        self.github = None; t = self.pedir(); self.assertIn("v1.5.1", t); self.assertIn("no pude consultar GitHub", t)
        bot._ULTIMA_PUBLICADA["version"] = ""; self.assertIn("No pude consultar", self.pedir())
        bot.FUENTES_VERSION.clear(); self.assertIn("ningún PC", self.pedir())

    def test_solo_sale_escribiendo_el_comando(self):
        for x in ("/version", "/VERSION", "/version@MiBot"): self.assertIn("Versiones del Extractor", self.pedir(x), x)
        for x in ("/estado", "/help", "¿Qué versión tiene cada PC?", "cuáles faltan por actualizar"):
            self.pedir(x); self.assertNotIn("Versiones del Extractor", "".join(self.enviados), x)


if __name__ == "__main__":
    unittest.main()
