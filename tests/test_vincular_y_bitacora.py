# -*- coding: utf-8 -*-
"""v10: conectar un PC con un toque (/vincular) y bitácora en la base. Sin red.
Las pruebas de la base solo corren con TEST_DATABASE_URL (una base de pruebas, NO la de producción)."""
import os, sys, time, tempfile, pathlib, unittest
from unittest import mock
os.environ.update({"TELEGRAM_BOT_TOKEN": "tok-telegram", "TELEGRAM_AVISO_TOKEN": "clave", "TELEGRAM_CHAT_ID": "111"})
os.environ.pop("DATABASE_URL", None)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app as bot

URL = os.environ.get("TEST_DATABASE_URL", "")
S1, S2 = "a" * 64, "b" * 64
H1, H2 = "1" * 32, "2" * 32


class Base(unittest.TestCase):
    def setUp(self):
        tmp = pathlib.Path(tempfile.mkdtemp()); self.enviados = []
        self.p = [mock.patch.object(bot, n, tmp / n) for n in ("ARCHIVO_CLAVES_PC", "ARCHIVO_EQUIPOS", "ARCHIVO_VERSIONES", "ARCHIVO_ORDENES", "ARCHIVO_USUARIOS", "ARCHIVO_ESTADO")]
        self.p += [mock.patch.object(bot, "TELEGRAM_AVISO_TOKEN", "clave"), mock.patch.object(bot, "TELEGRAM_ADMIN_IDS", {"111"}),
                   mock.patch.object(bot, "TELEGRAM_WEBHOOK_SECRET", ""), mock.patch.object(bot, "_responder_callback"), mock.patch.object(bot, "_avisar_pc_nuevo"),
                   mock.patch.object(bot, "_enviar_a_todos"), mock.patch.object(bot, "_enviar_mensaje", lambda c, t, botones=None: self.enviados.append((str(c), t, botones)))]
        for p in self.p: p.start()
        for d in (bot.EQUIPOS, bot._AVISO_ID_REPETIDO, bot.CLAVES_PC, bot.SOLICITUDES, bot._HORAS_SOLICITUD, bot.FUENTES_VERSION, bot.LOTES, bot.ORDENES, bot.NOMBRES_PC): d.clear()
        bot.HISTORIAL_TERMINADOS.clear(); self.c = bot.app.test_client()

    def tearDown(self):
        for p in self.p: p.stop()
        for d in (bot.EQUIPOS, bot.CLAVES_PC, bot.SOLICITUDES, bot.FUENTES_VERSION, bot.ORDENES, bot.LOTES): d.clear()

    def pedir(self, nombre="PC-KAREN", s=S1, **k): return self.c.post("/vincular", json={"solicitud": s, "nombre": nombre, "equipo": "SNET111", "huella": H1, "version": "1.6.0", **k})
    def estado(self, s=S1): return self.c.post("/vincular/estado", json={"solicitud": s}).get_json()
    def tocar(self, chat, i): self.c.post("/webhook", json={"callback_query": {"id": "x", "data": self.boton[i][1], "message": {"chat": {"id": chat}}}})
    @property
    def boton(self): return next(e[2] for e in reversed(self.enviados) if e[2])
    def comandos(self, fuente, token): return self.c.post("/comandos", json={"token": token, "fuente": fuente, "version": "1.6.0"})


class TestVincular(Base):
    def test_un_toque_y_queda_conectado_con_clave_propia(self):
        self.assertTrue(self.pedir().get_json()["ok"])
        self.assertEqual(self.enviados[0][0], "111"); self.assertIn("PC-KAREN", self.enviados[0][1]); self.assertIn("SNET111", self.enviados[0][1])
        self.assertEqual(self.estado()["estado"], "esperando")
        self.tocar(111, 0)
        r = self.estado(); self.assertEqual(r["estado"], "aprobada"); clave = r["clave"]
        self.assertEqual(self.comandos("PC-KAREN", clave).status_code, 200)
        self.assertEqual(self.comandos("PC-DANIELA", clave).status_code, 403)          # esa clave no sirve para otro PC
        self.assertEqual(self.comandos("PC-DANIELA", "clave").status_code, 200)        # los de antes siguen igual
        self.assertNotIn(clave, str(bot.CLAVES_PC)); self.assertEqual(self.estado(S2)["estado"], "vencida")

    def test_solo_un_administrador_permite(self):
        self.pedir(); self.tocar(999, 0)
        self.assertEqual(self.estado()["estado"], "esperando"); self.assertEqual(bot.CLAVES_PC, {})

    def test_no_permitir_y_responder_dos_veces(self):
        self.pedir(); self.tocar(111, 1); self.assertEqual(self.estado()["estado"], "rechazada")
        self.tocar(111, 0); self.assertIn("ya fue respondida", self.enviados[-1][1]); self.assertEqual(bot.CLAVES_PC, {})

    def test_vence(self):
        self.pedir(); b = self.boton
        for s in bot.SOLICITUDES.values(): s["ts"] -= bot.VIGENCIA_SOLICITUD_SEG + 1
        self.assertEqual(self.estado()["estado"], "vencida"); self.tocar(111, 0); self.assertIn("venció", self.enviados[-1][1]); self.assertEqual(bot.CLAVES_PC, {})

    def test_nombre_de_otro_pc(self):
        bot.FUENTES_VERSION["PC-KAREN"] = {"version": "1.6.0", "visto": time.time()}
        r = self.pedir("pc-karen"); self.assertEqual(r.status_code, 409); self.assertIn("otro PC conectado", r.get_json()["error"])
        self.assertTrue(self.pedir("PC-KAREN", token="clave", fuente="PC-KAREN").get_json()["ok"])     # es el mismo PC
        bot.FUENTES_VERSION["PC-KAREN"]["visto"] -= 9999                               # apagado (o reinstalado): se advierte y decide el administrador
        self.pedir("pc-karen"); self.assertIn("Ya existe un PC con ese nombre", self.enviados[-1][1]); self.assertIn("PC-KAREN", self.enviados[-1][1])

    def test_id_de_otro_equipo(self):
        bot._anotar_equipo("SNET111", H2, "PC-OTRO")
        r = self.pedir(); self.assertEqual(r.status_code, 409); self.assertIn("ya usa el ID SNET111", r.get_json()["error"])
        bot.EQUIPOS["SNET111"]["visto"] -= 9999                                       # apagado: puede ser el mismo con Windows reinstalado; decide el administrador
        self.pedir(); self.assertIn("reinstalaron Windows", self.enviados[-1][1]); self.assertEqual(bot.EQUIPOS["SNET111"]["huella"], H2)
        self.tocar(111, 0); self.assertEqual((bot.EQUIPOS["SNET111"]["huella"], bot.EQUIPOS["SNET111"]["pc"]), (H1, "PC-KAREN")); self.assertEqual(self.pedir(equipo="").status_code, 400)

    def test_el_id_se_ve_en_version_y_sirve_para_buscar(self):
        bot.FUENTES_VERSION["PC-ANGIE"] = {"version": "1.6.0", "visto": time.time()}; bot._anotar_equipo("SNET035", H1, "PC-ANGIE")
        with mock.patch.object(bot, "_consultar_ultima_version", lambda: "1.6.0"): self.assertIn("SNET035 · <b>PC-ANGIE</b>", bot._texto_versiones())
        self.c.post("/webhook", json={"message": {"chat": {"id": 111}, "text": "/pantalla snet035", "message_id": 1}})
        self.assertEqual([o["fuente"] for o in bot.ORDENES.values()], ["PC-ANGIE"])

    def test_datos_malos_y_tope(self):
        for k in ({"s": "x"}, {"nombre": ""}, {"nombre": "x" * 31}, {"nombre": "<b>"}): self.assertEqual(self.pedir(**k).status_code, 400, k)
        self.assertEqual(self.enviados, [])
        codigos = [self.pedir(f"PC-{i}", f"{i:064x}").status_code for i in range(7)]
        self.assertEqual(codigos, [200] * 5 + [429] * 2)
        with mock.patch.object(bot, "TELEGRAM_ADMIN_IDS", set()): self.assertEqual(self.pedir().status_code, 409)

    def test_un_pc_no_puede_responder_la_orden_de_otro(self):
        self.pedir(); self.tocar(111, 0); clave = self.estado()["clave"]
        o = bot._crear_consulta("111", "pantalla", "PC-DANIELA")
        r = self.c.post("/comandos/resultado", json={"token": clave, "fuente": "PC-KAREN", "id": o["id"], "ok": True}); self.assertEqual(r.status_code, 403)


class TestBitacoraSinBase(Base):
    def mandar(self, token="clave", **k): return self.c.post("/bitacora", json={"token": token, "fuente": "PC-A", "equipo": "SNET035", "huella": H1, "version": "1.6.0", "items": [], **k})

    def test_exige_clave_y_avisa_si_la_base_falla(self):
        self.assertEqual(self.mandar("mala").status_code, 403)
        self.assertEqual(self.mandar().get_json(), {"ok": True, "guardado": False})
        with mock.patch.object(bot, "DATABASE_URL", "postgresql://x"), mock.patch.object(bot, "_db_conectar", side_effect=RuntimeError("caída")):
            self.assertEqual(self.mandar(items=[{"uid": "1", "tipo": "error", "mensaje": "x"}]).status_code, 503)


@unittest.skipUnless(URL, "define TEST_DATABASE_URL para probar contra una base real")
class TestBitacoraConBase(Base):
    def setUp(self):
        super().setUp(); self.q = [mock.patch.object(bot, "DATABASE_URL", URL)]
        for x in self.q: x.start()
        bot._BITACORA.update(lista=False, limpieza=0.0); self.sql("DROP SCHEMA IF EXISTS extractor CASCADE"); bot._db_preparar()

    def tearDown(self):
        bot._db_esperar()
        for x in self.q: x.stop()
        super().tearDown()

    def sql(self, q):
        con = bot._db_conectar()
        try:
            with con, con.cursor() as c:
                c.execute(q); return c.fetchall() if c.description else None
        finally: con.close()

    def mandar(self, items, ahora=None, pc="PC-A", equipo="SNET035", huella=H1, codigo=200):
        r = self.c.post("/bitacora", json={"token": "clave", "fuente": pc, "equipo": equipo, "huella": huella, "version": "1.6.0", "items": items, "ahora": ahora})
        self.assertEqual(r.status_code, codigo); return r

    def test_guarda_no_repite_y_se_lee_facil(self):
        ya = time.time()
        ev = {"uid": "e1", "ts": ya, "tipo": "error", "nivel": "error", "mensaje": "Caso 499330: se agotó el tiempo", "caso": "499330", "detalle": "Trace\x00 \ud800", "lote": "L"}
        caso = lambda uid, estado, ts: {"uid": uid, "ts": ts, "tipo": "caso", "lote": "L", "caso": "499330", "factura": "F1", "estado": estado, "motivo": "m", "segundos": 95.4}
        self.mandar([ev, caso("c1", "ERROR", ya - 5)], {"estado": "trabajando", "total": 9, "ok": 1, "con_error": 1, "casos_en_curso": "499331", "ultima_linea": "x"})
        self.mandar([ev, caso("c1", "ERROR", ya - 5)])                                 # el PC repitió el envío
        self.assertEqual(self.sql("select count(*) from extractor.eventos"), [(1,)]); self.assertEqual(self.sql("select estado, intentos from extractor.casos"), [("ERROR", 1)])
        self.mandar([caso("c2", "COMPLETO", ya)]); self.assertEqual(self.sql("select estado, intentos from extractor.casos"), [("COMPLETO", 2)])
        self.assertEqual(self.sql("select id_equipo, pc, estado, version, casos_en_curso from extractor.v_pcs"), [("SNET035", "PC-A", "trabajando", "1.6.0", "499331")])
        self.assertEqual(self.sql("select caso, mensaje from extractor.v_errores"), [("499330", "Caso 499330: se agotó el tiempo")])
        self.sql("update extractor.pcs set actualizado = now() - interval '10 minutes'"); self.assertIn("sin señal", self.sql("select estado from extractor.v_pcs")[0][0])

    def test_el_id_no_se_repite_ni_cambia_con_el_nombre(self):
        ev = lambda uid: [{"uid": uid, "tipo": "x", "mensaje": uid}]
        self.mandar(ev("1"), {"estado": "abierto"}); self.mandar(ev("2"), {"estado": "abierto"}, pc="PC-NUEVO NOMBRE")
        self.assertEqual(self.sql("select id_equipo, pc from extractor.pcs"), [("SNET035", "PC-NUEVO NOMBRE")])          # mismo equipo: una sola fila
        self.mandar(ev("3"), {"estado": "abierto"}, pc="PC-INTRUSO", huella=H2, codigo=409); self.mandar(ev("3"), pc="PC-INTRUSO", huella=H2, codigo=409)
        self.assertEqual(self.sql("select id_equipo, pc from extractor.pcs"), [("SNET035", "PC-NUEVO NOMBRE")]); self.assertEqual(self.sql("select count(*) from extractor.eventos"), [(2,)])
        avisos = [t for c, t, _ in self.enviados if "mismo ID" in t]; self.assertEqual(len(avisos), 1); self.assertIn("PC-INTRUSO", avisos[0])
        self.mandar(ev("4"), {"estado": "abierto"}, pc="PC-B", equipo="SNET036", huella=H2)
        self.assertEqual([r[0] for r in self.sql("select id_equipo from extractor.v_pcs")], ["SNET035", "SNET036"])
        self.mandar([], equipo="", codigo=400)

    def test_datos_raros_no_traban_y_lo_viejo_se_borra(self):
        self.mandar([{"uid": "1", "ts": "hoy", "mensaje": None, "segundos": []}, {"uid": "", "mensaje": "sin id"}, {"uid": "2", "tipo": "caso", "caso": "5", "segundos": "x", "ts": 1}], {"estado": "abierto", "total": "??"})
        self.assertEqual(self.sql("select count(*) from extractor.eventos"), [(1,)])
        self.sql("update extractor.eventos set ts = now() - interval '61 days'"); self.sql("update extractor.casos set actualizado = now() - interval '61 days'")
        bot._BITACORA["limpieza"] = 0.0; self.mandar([]); self.assertEqual(self.sql("select (select count(*) from extractor.eventos) + (select count(*) from extractor.casos)"), [(0,)])


if __name__ == "__main__":
    unittest.main()
