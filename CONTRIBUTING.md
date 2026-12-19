# Contribuir a CauciónAR

¿Es tu primera vez en el proyecto? Probá la demo y contanos qué te costó entender o hacer. El tablero está en español y aceptamos issues y PRs en español o inglés.

## 1. Probá la demo sin credenciales

Necesitás Git y Python 3.11. Cloná el repo y creá un entorno virtual:

```bash
git clone https://github.com/mellialiaga/ars-repo-rate-alerts.git
cd ars-repo-rate-alerts
python -m venv .venv
```

Activá el entorno con `source .venv/bin/activate` en macOS o Linux, o con `.venv\Scripts\Activate.ps1` en PowerShell. Después ejecutá:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python scripts/simular.py
```

La simulación imprime los mensajes que habría enviado y la ruta de una carpeta temporal. Copiá la ruta donde dice `Dashboard simulado en:`:

```bash
python -m http.server 8000 --bind 127.0.0.1 --directory "<ruta-impresa>"
```

Abrí <http://localhost:8000>. Deberías ver un aviso **DEMO · Datos sintéticos** y el tablero. El gráfico carga Plotly desde una CDN; la simulación no consulta BYMA ni envía mensajes a Telegram.

## 2. Elegí un aporte chico y verificable

- **Probar el arranque desde cero.** Usá un clon limpio. Si una instrucción no funciona en tu sistema, indicá qué comando falló y proponé la corrección.
- **Revisar el tablero en el celular.** Con la demo abierta, probá un ancho de 360 px en el navegador de escritorio. Si una tasa o su hora se corta, adjuntá una captura de la demo e indicá el navegador y el ancho.
- **Agregar una prueba de regresión.** Si encontrás un caso de datos atrasados que no está cubierto, usá datos sintéticos y agregá una prueba que falle antes del arreglo y pase después. Una lectura vieja no se debe mostrar como actual.

## 3. Abrí un issue o un PR

Para reportar un problema, indicá **sistema operativo, versión de Python, pasos, resultado esperado y resultado real**. Revisá primero los [issues abiertos](https://github.com/mellialiaga/ars-repo-rate-alerts/issues) para no duplicar reportes. Si ya tenés una solución, abrí un PR desde tu fork, explicá qué verificaste y pedí revisión.

No incluyas tokens, IDs de chat reales, montos personales, archivos `.env` ni capturas de Telegram. No hace falta activar workflows de producción, configurar un bot ni operar con dinero real para colaborar.
