"""Chats autorizados: USERS_JSON más TG_CHAT_ID, sin duplicados."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import caucion_alerta as ca  # noqa: E402


def ids(users):
    return [str(u["chat_id"]) for u in users]


class Usuarios(unittest.TestCase):
    def test_tg_chat_id_se_suma_a_users_json(self):
        raw = json.dumps([{"name": "Otro", "chat_id": 111, "capital": 1000}])
        self.assertEqual(ids(ca.get_users(raw, "222")), ["111", "222"])

    def test_no_duplica_si_ya_esta(self):
        raw = json.dumps([{"name": "Pablo", "chat_id": "222", "capital": 5}])
        users = ca.get_users(raw, "222")
        self.assertEqual(ids(users), ["222"])
        self.assertEqual(users[0]["capital"], 5)

    def test_lista_vacia_igual_autoriza_tg_chat_id(self):
        self.assertEqual(ids(ca.get_users("[]", "222")), ["222"])

    def test_users_json_invalido_usa_tg_chat_id(self):
        self.assertEqual(ids(ca.get_users("{no es json", "222")), ["222"])

    def test_solo_users_json(self):
        raw = json.dumps([{"chat_id": 111}, {"name": "sin chat"}])
        self.assertEqual(ids(ca.get_users(raw, "")), ["111"])

    def test_nada_configurado(self):
        self.assertEqual(ca.get_users("", ""), [])

    def test_chat_de_tg_chat_id_puede_mandar_comandos(self):
        import comandos
        users = ca.get_users(json.dumps([{"chat_id": 111}]), "222")
        upd = [{"update_id": 5, "message": {"chat": {"id": 222}, "text": "/tasa"}}]
        replies, offset = comandos.handle_updates(upd, [u["chat_id"] for u in users], {"tasa": lambda a: "ok"})
        self.assertEqual(replies, [("222", "ok")])
        self.assertEqual(offset, 6)


if __name__ == "__main__":
    unittest.main()
