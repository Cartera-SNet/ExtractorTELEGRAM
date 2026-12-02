# -*- coding: utf-8 -*-
"""La tarjeta de /imagen: se genera para cada estado del lote y es un PNG válido del tamaño esperado.
Ejecutar:  python -m unittest discover -s tests -v"""
import os, sys, io, time, unittest
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave"})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot
from PIL import Image


class TestImagenEstado(unittest.TestCase):
    def lote(self, evento="progreso", ok=7, err=0, seg=239, **extra):
        bot.LOTES.clear()
        bot.LOTES["L"] = {"fuente": "PC oficina", "empresa": "CM", "servidor": "Baru", "total_casos": 419, "evento": evento,
                          "stats": {"total": 419, "ok": ok, "err": err}, "_inicio_timestamp": time.time() - seg,
                          "_ultima_actualizacion": "2026-12-02 10:20:41", **extra}

    def png(self):
        datos = bot._generar_imagen_estado("L")
        im = Image.open(io.BytesIO(datos)); im.load()
        return im

    def test_en_proceso_terminado_detenido_y_con_error_generan_png_1100x400(self):
        for kw in ({}, {"evento": "terminado", "ok": 412, "err": 7}, {"evento": "terminado", "detenido": True},
                   {"evento": "terminado", "error_general": "boom"}, {"version": "1.2.2"}):
            self.lote(**kw)
            im = self.png()
            self.assertEqual(im.size, (1100, 400), kw)
            self.assertEqual(im.format, "PNG")

    def test_casos_limite_no_rompen(self):
        self.lote(ok=0, err=0, seg=0)                                   # recién iniciado
        self.png()
        self.lote("terminado", ok=0, err=419, seg=100)                  # todo con error
        self.png()
        bot.LOTES["L"]["stats"] = {"total": 0, "ok": 0, "err": 0}       # sin total
        self.png()
        bot.LOTES["L"].pop("_inicio_timestamp"); self.png()             # sin hora de inicio

    def test_lote_desconocido_devuelve_none(self):
        bot.LOTES.clear()
        self.assertIsNone(bot._generar_imagen_estado("no-existe"))

    def test_la_imagen_cambia_con_el_avance(self):
        self.lote(ok=7); a = bot._generar_imagen_estado("L")
        self.lote(ok=300); b = bot._generar_imagen_estado("L")
        self.assertNotEqual(a, b)


if __name__ == "__main__":
    unittest.main()
