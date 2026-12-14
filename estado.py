# -*- coding: utf-8 -*-
"""
Estado privado del bot (PSA-07).

El repo es público, así que el estado operativo (avisos enviados, umbrales,
sensibilidad, tus respuestas y el cursor de Telegram) se guarda cifrado en
data/state.enc con la clave del secreto PSA_STATE_KEY. Sin la clave el archivo
no se puede leer ni modificar sin que se note (Fernet: AES con HMAC).

- La clave se deriva de PSA_STATE_KEY con scrypt y una sal aleatoria guardada
  junto al archivo; cada guardado usa sal nueva.
- Si el archivo existe y no se puede abrir (clave equivocada o archivo
  alterado) se lanza EstadoIlegible y NUNCA se reemplaza por un estado vacío:
  se perderían los umbrales y lo aprendido.
- La primera vez, si todavía existe el docs/data/state.json viejo (público), se
  importa y después se borra.
"""

import base64
import json
import os

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

FORMATO = "psa-estado-v1"


class EstadoIlegible(Exception):
    """El estado cifrado existe pero no se puede abrir."""


class FaltaClave(Exception):
    """Producción sin PSA_STATE_KEY: no se corre para no publicar el estado."""


def _fernet(clave: str, sal: bytes) -> Fernet:
    if not clave:
        raise FaltaClave("PSA_STATE_KEY está vacía")
    kdf = Scrypt(salt=sal, length=32, n=2 ** 15, r=8, p=1)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(clave.encode("utf-8"))))


def cifrar(estado: dict, clave: str) -> dict:
    sal = os.urandom(16)
    datos = json.dumps(estado, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return {
        "formato": FORMATO,
        "sal": base64.b64encode(sal).decode("ascii"),
        "datos": _fernet(clave, sal).encrypt(datos).decode("ascii"),
    }


def descifrar(sobre: dict, clave: str) -> dict:
    if not isinstance(sobre, dict) or sobre.get("formato") != FORMATO:
        raise EstadoIlegible("formato desconocido")
    try:
        sal = base64.b64decode(sobre["sal"])
        datos = _fernet(clave, sal).decrypt(sobre["datos"].encode("ascii"))
    except InvalidToken:
        raise EstadoIlegible("clave incorrecta o archivo alterado") from None
    except (KeyError, ValueError, TypeError) as e:
        raise EstadoIlegible(f"archivo incompleto ({type(e).__name__})") from None
    estado = json.loads(datos.decode("utf-8"))
    if not isinstance(estado, dict):
        raise EstadoIlegible("el contenido no es un objeto")
    return estado


def cargar(ruta: str, clave: str, ruta_vieja: str | None = None) -> dict:
    """Lee el estado cifrado; si no existe, importa el state.json viejo o arranca vacío."""
    if os.path.exists(ruta):
        try:
            with open(ruta, encoding="utf-8") as f:
                sobre = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            raise EstadoIlegible(f"no se pudo leer {ruta} ({type(e).__name__})") from None
        return descifrar(sobre, clave)
    if ruta_vieja and os.path.exists(ruta_vieja):
        try:
            with open(ruta_vieja, encoding="utf-8") as f:
                viejo = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            raise EstadoIlegible(f"no se pudo importar {ruta_vieja} ({type(e).__name__})") from None
        return viejo if isinstance(viejo, dict) else {}
    return {}


def guardar(ruta: str, estado: dict, clave: str, ruta_vieja: str | None = None) -> None:
    """Escribe el estado cifrado (de forma atómica) y borra el state.json viejo."""
    os.makedirs(os.path.dirname(ruta) or ".", exist_ok=True)
    temporal = ruta + ".tmp"
    with open(temporal, "w", encoding="utf-8") as f:
        json.dump(cifrar(estado, clave), f)
        f.write("\n")
    os.replace(temporal, ruta)
    if ruta_vieja and os.path.exists(ruta_vieja):
        os.remove(ruta_vieja)
