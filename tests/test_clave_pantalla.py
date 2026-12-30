# -*- coding: utf-8 -*-
"""v10: cada PC pone su clave de 4 números para que se pueda pedir la foto de su pantalla. Sin red.
Con TEST_DATABASE_URL prueba también que quede en una base real y no se lea.  python -m unittest discover -s tests -v"""
import json, os, time, unittest
from unittest import mock
import sys; sys.path.insert(0, os.path.dirname(__file__))
from test_consultas import Base, bot, b64

HV, HB = "a" * 32, "b" * 32


class BaseClave(Base):
    def setUp(self):
        super().setUp()
        extra = [mock.patch.object(bot, "TELEGRAM_ADMIN_IDS", {"111", "222"}), mock.patch.object(bot, "TELEGRAM_CHAT_ID", "111"),
                 mock.patch.object(bot, "PC_PRIVADO", set()), mock.patch.object(bot, "TELEGRAM_BOT_TOKEN", "tok-telegram"),
                 mock.patch.object(bot, "ARCHIVO_PANTALLA", bot.ARCHIVO_ESTADO.parent / "claves_pantalla.json"),
                 mock.patch.object(bot, "ARCHIVO_EQUIPOS", bot.ARCHIVO_ESTADO.parent / "equipos.json")]
        for p in extra: p.start(); self.parches.append(p)
        self.vaciar(); self.pc("PC VICTOR", "1.6.1"); self.pc("PC-B", "1.6.1")

    def tearDown(self): self.vaciar(); super().tearDown()
    def vaciar(self):
        bot._poner_pantalla({}); bot.ESPERA_PANTALLA.clear(); bot.EQUIPOS.clear(); bot.ESPERA_NOMBRE.clear()

    def pide(self, ruta, fuente="PC VICTOR", equipo="SNET018", huella=HV, token="clave", **k):
        return self.c.post(ruta, json={"token": token, "fuente": fuente, "equipo": equipo, "huella": huella, "version": "1.6.1", **k})
    def poner(self, clave="4821", **k): return self.pide("/clave-pantalla", clave=clave, **k)
    def tiene(self, **k): return self.pide("/clave-pantalla/estado", **k).get_json()["tiene"]
    def fotos_pedidas(self): return [o["fuente"] for o in bot.ORDENES.values() if o["comando"] == "pantalla"]


class TestPonerla(BaseClave):
    def test_se_crea_y_se_sabe_que_ya_la_tiene(self):
        self.assertFalse(self.tiene()); self.assertTrue(self.poner().get_json()["ok"]); self.assertTrue(self.tiene())
        self.assertFalse(self.tiene(fuente="PC-B", equipo="SNET099", huella=HB)); self.assertEqual(self.enviados, [])

    def test_solo_cuatro_numeros(self):
        for mala in ("", "123", "12345", "12a4", "١٢٣٤", "12 4"): self.assertEqual(self.poner(mala).status_code, 400, mala)
        self.assertFalse(self.tiene())

    def test_no_queda_escrita_en_ningun_lado(self):
        self.poner("4821"); guardado = bot.ARCHIVO_PANTALLA.read_text(encoding="utf-8")
        self.assertNotIn('"4821"', guardado); self.assertEqual(set(json.loads(guardado)["claves"]["SNET018"]), {"sal", "huella", "marca", "pc", "desde"})
        huella = bot.PANTALLA["claves"]["SNET018"]["huella"]; self.poner("4821"); self.assertNotEqual(bot.PANTALLA["claves"]["SNET018"]["huella"], huella)

    def test_otro_equipo_no_puede_cambiarla(self):
        self.poner()
        for h in (HB, ""): self.assertEqual(self.poner("0000", huella=h).status_code, 409)
        self.assertEqual(self.poner("0000", token="x").status_code, 403)
        self.hablar(111, "/pantalla victor"); self.hablar(111, "0000"); self.assertEqual(self.fotos_pedidas(), [])

    def test_si_la_base_falla_no_dice_que_quedo(self):
        with mock.patch.object(bot, "DATABASE_URL", "x"), mock.patch.dict(bot._DB, {"ok": False}), mock.patch.object(bot, "_db_encolar"), mock.patch.object(bot, "_db_esperar"):
            r = self.poner(); self.assertEqual(r.status_code, 503); self.assertIn("No se pudo guardar", r.get_json()["error"])
        self.assertFalse(self.tiene())


class TestPedirLaFoto(BaseClave):
    def setUp(self): super().setUp(); self.poner("4821")

    def test_tambien_los_administradores_y_dura_12_horas(self):
        for quien in (111, 222):
            self.hablar(quien, "/pantalla victor"); self.assertIn("Escribe la clave de <b>PC VICTOR</b>", self.enviados[-1][1])
        self.assertEqual(self.fotos_pedidas(), [])
        self.hablar(111, "4821"); self.assertEqual(self.fotos_pedidas(), ["PC VICTOR"]); bot._borrar_mensaje.assert_called_with(111, 5)
        self.hablar(111, "/pantalla victor"); self.assertEqual(len(self.fotos_pedidas()), 2)               # no la vuelve a pedir
        bot.PANTALLA["permisos"]["111|SNET018"] = time.time() - 1
        self.hablar(111, "/pantalla victor"); self.assertEqual(len(self.fotos_pedidas()), 2)               # ya vencieron
        self.hablar(222, "/pantalla"); self.assertEqual({t for t, _ in self.enviados[-1][2]}, {"PC-A", "PC-B", "PC VICTOR"})

    def test_sin_clave_el_pc_sigue_como_antes(self):
        self.hablar(222, "/pantalla pc-b"); self.assertEqual(self.fotos_pedidas(), ["PC-B"])

    def test_quien_no_tiene_permiso_general_ni_llega_a_la_clave(self):
        self.hablar(999, "/pantalla victor"); self.assertIn("contraseña", self.enviados[-1][1]); self.assertEqual(bot.ESPERA_PANTALLA, {})
        self.hablar(999, "secreta"); self.assertIn("Escribe la clave", self.enviados[-1][1])
        self.hablar(999, "4821"); self.assertEqual(self.fotos_pedidas(), ["PC VICTOR"])

    def test_tres_fallos_bloquean_y_el_noveno_todo_el_dia(self):
        self.hablar(222, "/pantalla victor"); self.hablar(222, "1111"); self.assertIn("quedan 2 intentos", self.enviados[-1][1])
        self.hablar(222, "2222"); self.assertIn("queda 1 intento.", self.enviados[-1][1])
        self.hablar(222, "3333"); self.assertIn("15 min", self.enviados[-1][1])
        self.hablar(222, "/pantalla victor"); self.assertIn("Demasiados intentos", self.enviados[-1][1]); self.assertEqual(bot.ESPERA_PANTALLA, {})
        self.hablar(111, "/pantalla victor"); self.hablar(111, "4821"); self.assertEqual(len(self.fotos_pedidas()), 1)      # a otra persona no la afecta
        self.assertIn("222|SNET018", json.loads(bot.ARCHIVO_PANTALLA.read_text(encoding="utf-8"))["fallos"])                 # sobrevive a un reinicio
        for _ in range(2):
            bot.PANTALLA["fallos"]["222|SNET018"]["hasta"] = 0; self.hablar(222, "/pantalla victor")
            for n in ("1111", "2222", "3333"): self.hablar(222, n)
        self.assertIn("24 h", self.enviados[-1][1])

    def test_algo_que_no_son_4_numeros_no_gasta_intento(self):
        self.hablar(222, "/pantalla victor"); self.hablar(222, "hola"); self.assertIn("4 números", self.enviados[-1][1])
        self.assertEqual(bot.PANTALLA["fallos"], {}); self.hablar(222, "/cancelar"); self.assertEqual(bot.ESPERA_PANTALLA, {})

    def test_si_se_tarda_se_borra_igual_y_otra_cosa_se_atiende_normal(self):
        self.hablar(222, "/pantalla victor"); bot.ESPERA_PANTALLA["222"]["ts"] -= 999; self.hablar(222, "4821")
        self.assertIn("Se acabó el tiempo", self.enviados[-1][1]); self.assertEqual(self.fotos_pedidas(), [])
        self.hablar(222, "/pantalla victor"); bot.ESPERA_PANTALLA["222"]["ts"] -= 999; bot._borrar_mensaje.reset_mock(); self.hablar(222, "como vas")
        self.assertIn("En proceso", self.enviados[-1][1]); bot._borrar_mensaje.assert_not_called()

    def test_la_clave_no_sale_en_el_registro_de_railway(self):
        self.hablar(222, "/pantalla victor")
        with mock.patch("builtins.print") as p: self.hablar(222, "4821")
        self.assertNotIn("4821", str(p.mock_calls))

    def test_cambiarla_quita_los_permisos_y_avisa(self):
        self.hablar(111, "/pantalla victor"); self.hablar(111, "4821"); self.hablar(222, "/pantalla victor"); self.enviados.clear()
        self.poner("7000"); self.assertEqual({e[0] for e in self.enviados}, {"111", "222"}); self.assertIn("cambió la clave", self.enviados[0][1])
        self.assertNotIn("7000", str(self.enviados)); self.assertEqual(bot.ESPERA_PANTALLA, {})
        self.hablar(111, "/pantalla victor"); self.hablar(111, "4821"); self.assertIn("incorrecta", self.enviados[-1][1])
        self.hablar(111, "7000"); self.assertEqual(len(self.fotos_pedidas()), 2)

    def test_cambiar_el_nombre_del_pc_no_la_quita(self):
        self.c.post("/comandos", json={"token": "clave", "fuente": "OTRO NOMBRE", "equipo": "SNET018", "huella": HV, "version": "1.6.1"})
        self.hablar(222, "/pantalla otro"); self.assertIn("Escribe la clave", self.enviados[-1][1]); self.assertEqual(self.fotos_pedidas(), [])

    def test_si_el_pc_esta_cerrado_lo_dice_sin_pedir_la_clave(self):
        self.pc("PC VICTOR", "1.6.1", hace=600); self.hablar(222, "/pantalla victor"); self.assertIn("no está conectado", self.enviados[-1][1])

    def test_si_no_se_pudieron_leer_las_claves_no_se_muestra_nada(self):
        bot._poner_pantalla({})
        with mock.patch.object(bot, "_DB_SIN_CARGAR", {"claves_pantalla"}), mock.patch.object(bot, "_db_cargar", return_value=("error", None)):
            self.hablar(111, "/pantalla victor"); self.assertIn("No pude revisar", self.enviados[-1][1]); self.assertEqual(self.fotos_pedidas(), [])

    def test_si_cambia_el_token_del_bot_el_pc_debe_crear_otra(self):
        with mock.patch.object(bot, "TELEGRAM_BOT_TOKEN", "otro"):
            self.assertFalse(self.tiene()); self.hablar(111, "/pantalla victor"); self.assertIn("crear su clave otra vez", self.enviados[-1][1])


class TestFotoAlDetenerse(BaseClave):
    def test_si_para_solo_la_foto_llega_aunque_tenga_clave(self):
        self.poner(); r = self.c.post("/foto-parada", json={"token": "clave", "fuente": "PC VICTOR", "motivo": "Error: x", "detenido": False, "archivo_b64": b64(b"JPG")})
        self.assertTrue(r.get_json()["ok"]); self.assertEqual({f[0] for f in self.fotos}, {"111", "222", "333", "999"})

    def test_si_lo_detuvo_una_persona_hay_boton_y_pide_la_clave(self):
        self.poner(); self.c.post("/aviso", json={"token": "clave", "evento": "terminado", "detenido": True, "clave_lote": "L" * 16, "fuente": "PC VICTOR", "stats": {"total": 9, "ok": 2, "err": 0}})
        self.assertEqual(self.fotos, []); self.assertEqual({e[0] for e in self.enviados}, {"111", "222", "333", "999"}); texto, boton = self.enviados[-1][1], self.enviados[-1][2][0]
        self.assertIn("detenido", texto); self.boton(222, boton[1]); self.assertIn("Escribe la clave", self.enviados[-1][1])
        self.boton(333, boton[1]); self.assertIn("contraseña", self.enviados[-1][1]); self.hablar(333, "secreta"); self.assertIn("Escribe la clave", self.enviados[-1][1])
        self.hablar(333, "4821"); self.assertEqual(self.fotos_pedidas(), ["PC VICTOR"])

    def test_pc_privado_vale_hasta_que_tenga_clave(self):
        with mock.patch.object(bot, "PC_PRIVADO", {"PC VICTOR"}):
            self.hablar(222, "/pantalla victor"); self.assertIn("privado", self.enviados[-1][1])
            self.poner(); self.hablar(222, "/pantalla victor"); self.assertIn("Escribe la clave", self.enviados[-1][1])


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "sin base de pruebas")
class TestEnLaBase(BaseClave):
    def test_queda_en_la_base_y_vuelve_al_reiniciar(self):
        with mock.patch.object(bot, "DATABASE_URL", os.environ["TEST_DATABASE_URL"]):
            self.assertTrue(bot._db_preparar()); self.assertEqual(self.poner("4821").status_code, 200)
            estado, valor = bot._db_cargar("claves_pantalla"); self.assertEqual(estado, "ok"); self.assertNotIn("4821", [valor["claves"]["SNET018"][x] for x in ("sal", "huella", "marca", "pc")])
            bot._poner_pantalla({}); bot._cargar_pantalla(); self.hablar(111, "/pantalla victor"); self.hablar(111, "4821"); self.assertEqual(self.fotos_pedidas(), ["PC VICTOR"])
            bot._db_esperar()


if __name__ == "__main__":
    unittest.main()
