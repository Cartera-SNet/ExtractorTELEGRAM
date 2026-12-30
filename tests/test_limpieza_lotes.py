# -*- coding: utf-8 -*-
"""v8: la clave no se guarda y un lote reanudado deja de figurar «detenido». Sin red.
Ejecutar:  python -m unittest discover -s tests -v"""
import os, sys, json, tempfile, unittest, pathlib
from unittest import mock
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave", "TELEGRAM_CHAT_ID": "111"})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot

FIN = {"detenido": True, "error_general": None, "sin_descargar": 90, "incompletos_maestro": 2}


class TestLimpieza(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.parches = [mock.patch.object(bot, n, self.tmp / (n.lower() + ".json"))
                        for n in ("ARCHIVO_ESTADO", "ARCHIVO_HISTORIAL", "ARCHIVO_VERSIONES")]
        self.parches += [mock.patch.object(bot, "TELEGRAM_AVISO_TOKEN", "clave"), mock.patch.object(bot, "DATABASE_URL", ""),
                         mock.patch.object(bot, "_enviar_a_todos")]
        for p in self.parches: p.start()
        bot.LOTES.clear(); bot.HISTORIAL_TERMINADOS.clear()
        self.c = bot.app.test_client()

    def tearDown(self):
        for p in self.parches: p.stop()
        bot.LOTES.clear(); bot.HISTORIAL_TERMINADOS.clear()

    def aviso(self, evento, token="clave", **extra):
        return self.c.post("/aviso", json={"token": token, "evento": evento, "clave_lote": "L", "fuente": "PC-X", "empresa": "CM",
                                           "servidor": "S", "stats": {"total": 100, "ok": 10, "err": 0}, **extra})

    def guardado(self):
        return json.loads((self.tmp / "archivo_estado.json").read_text(encoding="utf-8"))["L"]

    def test_la_clave_no_se_guarda_pero_se_sigue_exigiendo(self):
        self.assertEqual(self.aviso("progreso", token="otra").status_code, 403)
        self.assertEqual(self.aviso("progreso").status_code, 200)
        self.assertNotIn("token", self.guardado())
        self.aviso("terminado", **FIN)
        self.assertNotIn("token", self.guardado())
        self.assertNotIn("clave\"", (self.tmp / "archivo_historial.json").read_text(encoding="utf-8"))

    def test_detenido_se_conserva_hasta_que_el_lote_vuelve_a_correr(self):
        self.aviso("iniciado"); inicio = self.guardado()["_inicio_timestamp"]
        self.aviso("terminado", **FIN)
        self.assertIs(self.guardado()["detenido"], True)
        self.assertIn("Detenido por el usuario", bot._texto_estado("L"))
        for evento in ("iniciado", "progreso", "token_renovado"):
            self.aviso("terminado", **FIN); self.aviso(evento)
            for campo in FIN: self.assertNotIn(campo, self.guardado(), evento)
        self.assertIn("En proceso", bot._texto_estado("L"))
        self.assertEqual(self.guardado()["_inicio_timestamp"], inicio)
        self.assertIs(bot.HISTORIAL_TERMINADOS[0]["detenido"], True)      # el historial no se toca

    def test_al_arrancar_limpia_lo_que_dejo_la_version_anterior(self):
        base = {"token": "clave", "stats": {"total": 5, "ok": 5, "err": 0}, **FIN}
        (self.tmp / "archivo_estado.json").write_text(json.dumps({"L": {**base, "evento": "progreso"}, "T": {**base, "evento": "terminado"}}), encoding="utf-8")
        bot._cargar_estado_disco()
        disco = json.loads((self.tmp / "archivo_estado.json").read_text(encoding="utf-8"))
        self.assertEqual(disco["L"], {"stats": base["stats"], "evento": "progreso"})
        self.assertNotIn("token", disco["T"]); self.assertIs(disco["T"]["detenido"], True)


if __name__ == "__main__":
    unittest.main()
