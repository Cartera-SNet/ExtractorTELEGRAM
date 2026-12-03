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

    def test_en_proceso_terminado_detenido_y_con_error_generan_png_1100x495(self):
        for kw in ({}, {"evento": "terminado", "ok": 412, "err": 7}, {"evento": "terminado", "detenido": True},
                   {"evento": "terminado", "error_general": "boom"}, {"version": "1.2.2"}):
            self.lote(**kw)
            im = self.png()
            self.assertEqual(im.size, (1100, 495), kw)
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

    def test_el_tiempo_transcurrido_de_un_lote_terminado_queda_fijo(self):
        # Al terminar, la imagen no sigue contando: pedirla más tarde da exactamente la misma imagen.
        self.lote("terminado", ok=412, err=7, seg=3600)
        bot.LOTES["L"]["_timestamp"] = bot.LOTES["L"]["_inicio_timestamp"] + 3600
        a = bot._generar_imagen_estado("L")
        bot.LOTES["L"]["_inicio_timestamp"] -= 500; bot.LOTES["L"]["_timestamp"] -= 500   # «mismo lote, pero 500 s más tarde en el reloj»
        self.assertEqual(a, bot._generar_imagen_estado("L"))

    def test_formato_hms_siempre_con_horas(self):
        self.assertEqual(bot._formatear_hms(0), "00:00:00")
        self.assertEqual(bot._formatear_hms(235 * 60 + 3), "03:55:03")
        self.assertEqual(bot._formatear_hms(-5), "00:00:00")

    def test_el_logo_pierde_su_fondo_blanco_pero_no_el_blanco_de_adentro(self):
        bot._LOGO_CACHE = None
        logo = bot._cargar_logo(alto_px=320)
        self.assertEqual(logo.getpixel((2, 2))[3], 0)            # esquina: transparente
        self.assertEqual(logo.getpixel((317, 317))[3], 0)
        self.assertEqual(logo.getpixel((160, 160))[3], 255)      # centro del dibujo: se conserva
        bot._LOGO_CACHE = None

    def test_el_titulo_no_se_cruza_con_las_tarjetas(self):
        # El título más largo posible tiene que terminar antes de donde empiezan las tarjetas TOTAL/OK/ERROR.
        f = bot._cargar_fuente(25, negrita=True)
        for titulo in ("Buscando documentos…", "Detenido por el usuario", "Proceso finalizado", "Terminó con error"):
            self.assertLess(232 + f.getlength(titulo), 555 - 8, titulo)

    def test_las_tarjetas_muestran_los_numeros_del_lote(self):
        # Una imagen con números distintos es una imagen distinta (y no se rompe con cifras de 4 dígitos).
        self.lote(ok=1234, err=56, total=2000); a = bot._generar_imagen_estado("L")
        self.lote(ok=12, err=5, total=2000); b = bot._generar_imagen_estado("L")
        self.assertNotEqual(a, b)


if __name__ == "__main__":
    unittest.main()
