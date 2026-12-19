# Prueba paralela IOL/BYMA (offline)

No se programa ni cambia el tablero. No usa la red, credenciales, consola de bróker ni Telegram. Lee dos archivos y emite un diagnóstico por stdout. No guarda datos ni selecciona un respaldo.

## Entradas

- Snapshot local del esquema del dashboard de CauciónAR.
- Snapshot local autorizado de IOL, rodeado de metadatos explícitos, por ejemplo (datos **ficticios**):

```json
{"currency":"ARS","term_days":7,"quotes":{"meta":{"status_code":200,"timestamp":"2026-12-16T18:02:00Z"},"data":[{"position":1,"bid":{"rate":23.9,"amount":10},"ask":{"rate":24.2,"amount":15}}],"error":null}}
```

```sh
python scripts/iol_shadow.py --byma /ruta/dashboard.json --iol /ruta/iol.json --term 7
```

[Especificación pública de IOL](https://developers.iolinversiones.com/api/llms): los endpoints GET de datos de mercado son `/broker/market-data/repos/terms` (moneda y plazo disponible) y `/broker/market-data/repos/quotes` (moneda e identificador de plazo, autenticación Bearer). La documentación describe un libro bid/ask, no una última operación, y fecha de respuesta, no fecha de cada tasa. No convertir la brecha temporal del diagnóstico en una prueba de frescura o consenso. Si BYMA usó un plazo cercano, ese resultado indica que no coincidió con el plazo exacto de IOL.

Antes de incorporar IOL: confirmar permiso para acceder, conservar y redistribuir datos, validar moneda/plazo/lado/unidad y aclarar la frescura de cada tasa. No guardar tokens, credenciales, respuestas sin filtrar ni snapshots del bróker en el repositorio. No existe verificación en vivo ni habilitación de una fuente alternativa.
