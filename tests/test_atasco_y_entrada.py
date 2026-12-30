# -*- coding: utf-8 -*-
"""v10: foto automática cuando un proceso se atasca, aviso de que siguió, y contraseña para entrar al bot. Sin red."""
import os, sys, time, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(__file__))
from test_consultas import Base, bot, b64

TODOS = {"111", "222", "333", "999"}


class BaseAtasco(Base):
    def setUp(self):
        super().setUp(); p = mock.patch.object(bot, "_en_hilo", lambda f, *a: f(*a)); p.start(); self.parches.append(p)
        bot.LOTES.clear(); self.avisar("iniciado", 90); self.enviados.clear()

    def avisar(self, evento, hechos, lote="L" * 16, **k):
        return self.c.post("/aviso", json={"token": "clave", "evento": evento, "clave_lote": lote, "fuente": "PC-A", "empresa": "CM", "servidor": "Valle", "version": "1.6.2",
                                           "total_casos": 240, "stats": {"total": 240, "ok": hechos, "err": 0}, **k})
    def pasan(self, minutos, lote="L" * 16):
        i = bot.LOTES[lote]; i["_avance"]["ts"] -= minutos * 60
        if i.get("_atasco"): i["_atasco"]["ts"] -= minutos * 60
        for o in bot.ORDENES.values(): o["ts"] -= minutos * 60
    def foto(self, orden, ok=True, **k): return self.responder(orden, ok, archivo_b64=b64(b"JPG") if ok else "", fuente="PC-A", **k)
    def atascar(self):
        self.pasan(21); (o,) = self.recoger("PC-A"); self.foto(o)


class TestAtasco(BaseAtasco):
    def test_el_latido_no_lo_disimula_y_la_foto_llega_sola_a_todos(self):
        self.pasan(19); self.avisar("progreso", 90); self.assertEqual(self.recoger("PC-A"), [])
        self.pasan(2); self.avisar("progreso", 90)                                     # el PC da señales, pero no termina casos
        (o,) = self.recoger("PC-A"); self.assertEqual(o["comando"], "pantalla"); self.foto(o)
        self.assertEqual({f[0] for f in self.fotos}, TODOS); self.assertEqual(self.enviados, [])
        for t in ("PC-A", "atascado", "21 min", "90 de 240", "CM · Valle"): self.assertIn(t, self.fotos[0][2])
        self.assertEqual(self.recoger("PC-A"), []); self.foto(o); self.assertEqual(len(self.fotos), 4)           # ni otra orden ni repetida

    def test_no_pide_clave_aunque_el_pc_la_tenga(self):
        with mock.patch.object(bot, "_equipo_con_clave", lambda f: "SNET1"): self.atascar()
        self.assertEqual(len(self.fotos), 4)

    def test_segundo_aviso_sin_foto_con_boton_y_no_insiste(self):
        self.atascar(); self.pasan(29); self.avisar("progreso", 90); self.assertEqual(self.enviados, [])
        self.pasan(2); self.recoger("PC-A"); self.assertEqual({e[0] for e in self.enviados}, TODOS); self.assertEqual(len(self.enviados), 4)
        self.assertIn("sigue atascado", self.enviados[0][1]); self.assertIn("52 min", self.enviados[0][1]); self.assertEqual(self.enviados[0][2][0][1], f"con:f:{bot._id_pc('PC-A')}")
        self.assertEqual(len(self.fotos), 4)
        for _ in range(5): self.pasan(60); self.pc("PC-A"); self.avisar("progreso", 90)
        self.assertEqual((len(self.enviados), len(self.fotos)), (4, 4))

    def test_avisa_que_siguio_y_si_se_vuelve_a_atascar_manda_otra_foto(self):
        self.atascar(); self.avisar("progreso", 91); self.assertEqual({e[1] for e in self.enviados}, {"✅ <b>PC-A</b> siguió trabajando, ya va en 91 de 240."})
        self.enviados.clear(); self.avisar("progreso", 95); self.assertEqual(self.enviados, [])
        self.atascar(); self.assertEqual(len(self.fotos), 8); self.assertIn("95 de 240", self.fotos[-1][2])

    def test_si_avanza_antes_de_llegar_la_foto_no_se_dice_nada(self):
        self.pasan(21); (o,) = self.recoger("PC-A"); self.avisar("progreso", 91); self.foto(o)
        self.assertEqual((self.fotos, self.enviados), ([], []))

    def test_si_no_se_puede_la_foto_dice_por_que(self):
        self.pasan(21); (o,) = self.recoger("PC-A"); self.foto(o, ok=False, mensaje="El PC está bloqueado.")
        self.assertEqual({e[0] for e in self.enviados}, TODOS); self.assertIn("El PC está bloqueado.", self.enviados[0][1]); self.assertEqual(self.fotos, [])
        self.enviados.clear(); self.avisar("progreso", 91); self.assertIn("siguió trabajando", self.enviados[0][1])

    def test_pc_apagado_o_con_version_vieja(self):
        self.pc("PC-A", hace=1200); self.pasan(21); self.recoger("PC-OTRO"); self.assertIn("no responde", self.enviados[0][1]); self.assertEqual(bot.ORDENES, {})
        bot.LOTES.clear(); self.enviados.clear(); self.avisar("iniciado", 5, version="1.5.1"); self.enviados.clear(); self.pasan(21); self.avisar("progreso", 5, version="1.5.1")
        self.assertIn("versión anterior", self.enviados[0][1])

    def test_pidio_la_foto_y_no_llego(self):
        self.pasan(21); (o,) = self.recoger("PC-A"); self.pasan(3); self.recoger("PC-A"); self.assertEqual({e[0] for e in self.enviados}, TODOS); self.assertIn("no mandó la foto", self.enviados[0][1])
        self.foto(o); self.assertEqual(self.fotos, [])                                 # llegó tarde: ya se avisó

    def test_terminar_o_empezar_de_nuevo_lo_limpia(self):
        self.atascar(); self.enviados.clear(); self.avisar("terminado", 240); self.assertNotIn("siguió", self.enviados[0][1]); self.assertNotIn("_atasco", bot.LOTES["L" * 16])
        self.avisar("iniciado", 90); self.atascar(); self.assertEqual(len(self.fotos), 8)

    def test_otro_proceso_del_mismo_pc_deja_quieto_al_que_quedo_a_medias(self):
        self.avisar("iniciado", 0, lote="M" * 16); self.pasan(300); self.pasan(1, lote="M" * 16); self.enviados.clear(); self.recoger("PC-A"); self.assertEqual((self.enviados, bot.ORDENES), ([], {}))

    def test_lote_guardado_por_la_version_anterior(self):
        i = bot.LOTES["L" * 16]; del i["_avance"]; i["_alertado_atascado"] = True; self.recoger("PC-A"); self.pasan(90); self.recoger("PC-A"); self.assertEqual((self.enviados, bot.ORDENES), ([], {}))
        self.avisar("progreso", 91); self.atascar(); self.assertEqual(len(self.fotos), 4)

    def test_actualizado_con_un_proceso_en_marcha(self):
        self.avisar("iniciado", 130, continua=True, version="1.6.3"); self.assertIn("se actualizó a la v1.6.3 y siguió donde iba", self.enviados[0][1]); self.assertIn("130 de 240", self.enviados[0][1])
        self.assertNotIn("continua", bot.LOTES["L" * 16]); self.enviados.clear(); self.avisar("iniciado", 130); self.assertIn("Lote iniciado", self.enviados[0][1])


class TestEntrada(Base):
    def test_alguien_nuevo_pone_la_contrasena_una_sola_vez(self):
        for t in ("/start", "/estado", "/version"):
            self.enviados.clear(); self.hablar(777, t); self.assertEqual(len(self.enviados), 1); self.assertIn("contraseña", self.enviados[0][1]); self.assertNotIn("777", bot.USUARIOS_REGISTRADOS)
        self.hablar(777, "mala"); self.assertIn("1/3", self.enviados[-1][1]); self.hablar(777, "secreta"); self.assertIn("ya estás en el bot", self.enviados[-1][1])
        self.assertEqual(bot._borrar_mensaje.call_count, 2); self.assertIn("777", bot.USUARIOS_REGISTRADOS); self.hablar(777, "/estado"); self.assertIn("En proceso", self.enviados[-1][1])

    def test_ni_botones_ni_avisos_ni_fotos_sin_entrar(self):
        self.boton(777, f"ver:{'a' * 16}"); self.assertEqual(len(self.enviados), 1); self.assertIn("contraseña", self.enviados[0][1]); self.assertNotIn("777", bot._destinos_fotos())
        self.enviados.clear(); bot._enviar_a_todos("x"); self.assertNotIn("777", {e[0] for e in self.enviados})

    def test_tres_fallos_bloquean_y_no_se_puede_seguir_probando(self):
        self.hablar(777, "hola")
        for _ in range(3): self.hablar(777, "mala")
        self.assertIn("bloqueado", self.enviados[-1][1])
        for _ in range(2): self.hablar(777, "secreta")
        self.assertIn("Demasiados intentos", self.enviados[-1][1]); self.assertNotIn("777", bot.USUARIOS_REGISTRADOS)

    def test_los_que_ya_estaban_y_los_administradores_siguen_igual(self):
        for c in (111, 999): self.hablar(c, "/estado"); self.assertIn("En proceso", self.enviados[-1][1])

    def test_lo_que_escribe_alguien_nuevo_no_sale_en_el_registro(self):
        with mock.patch("builtins.print") as p: self.hablar(777, "secreta")
        self.assertNotIn("secreta", str(p.mock_calls))


if __name__ == "__main__":
    unittest.main()
