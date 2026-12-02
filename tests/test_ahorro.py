# -*- coding: utf-8 -*-
"""Modo ahorro de Railway: el bot debe poder dormirse y nada en el código debe mantenerlo despierto. Sin red.
Ejecutar:  python -m unittest discover -s tests -v"""
import json, pathlib, re, unittest

BASE = pathlib.Path(__file__).resolve().parent.parent


class TestModoAhorro(unittest.TestCase):
    def test_railway_json_deja_dormir_al_bot(self):
        cfg = json.loads((BASE / "railway.json").read_text(encoding="utf-8"))
        self.assertIs(cfg["deploy"]["sleepApplication"], True)

    def test_el_codigo_no_tiene_bucles_ni_temporizadores_propios(self):
        codigo = (BASE / "app.py").read_text(encoding="utf-8")
        bucles = [m.start() for m in re.finditer(r"^\s*while\s+True\s*:", codigo, re.M)]
        # Único permitido: el que vacía la cola de guardado en la base y TERMINA solo cuando ya no queda nada.
        ini = codigo.index("def _db_vaciar_cola():")
        fin = codigo.index("def _db_encolar(")
        self.assertEqual(len(bucles), 1, "un bucle infinito mantiene despierto al bot")
        self.assertTrue(ini < bucles[0] < fin)
        self.assertIn("return", codigo[ini:fin])
        self.assertNotIn("threading.Timer", codigo)
        self.assertNotIn("apscheduler", codigo.lower())

    def test_los_hilos_solo_nacen_de_un_aviso_o_consulta(self):
        codigo = (BASE / "app.py").read_text(encoding="utf-8")
        nombres = set(re.findall(r'name="([a-z\-]+)"', "\n".join(l for l in codigo.splitlines() if "threading.Thread(" in l)))
        self.assertEqual(nombres, {"aviso-pc-nuevo", "revision-version", "guardado-db"})


if __name__ == "__main__":
    unittest.main()
