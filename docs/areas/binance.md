# Conexión de Binance (solo lectura)

La API lee el saldo USDT de la cuenta spot de Binance cada 5 minutos y lo guarda como un saldo más de una cuenta de tipo `binance` en `usd`. No existe ninguna llamada de retiro, transferencia, orden ni trading: el código solo implementa las dos lecturas firmadas de abajo.

## Decisiones

- USDT se trata como un dólar: el monto es la suma de `free` y `locked` del activo `USDT`, y el saldo se guarda en `usd`.
- Cada consulta guarda un saldo nuevo por `AccountsService.record_balance`, con las tasas BCV y USDT vigentes. Los saldos guardados nunca se recalculan.
- La clave y el secreto se guardan cifrados con Fernet (`cryptography`). La clave de cifrado sale de `BINANCE_ENCRYPTION_KEY`, nunca del código ni de la base.
- La clave de API debe ser de solo lectura y estar restringida a la IP del VPS. Se verifica al conectar y, si no cumple, no se guarda nada.

## Endpoints de Binance usados (`src/app/binance/client.py`)

Verificados contra la documentación oficial:

| Uso | Endpoint | Documentación |
|---|---|---|
| Saldos | `GET https://api.binance.com/api/v3/account` | https://developers.binance.com/docs/binance-spot-api-docs/rest-api/account-endpoints |
| Restricciones de la clave | `GET https://api.binance.com/sapi/v1/account/apiRestrictions` | https://developers.binance.com/docs/wallet/account/api-key-permission |
| Firma | HMAC SHA256 del query string con el secreto, hex; cabecera `X-MBX-APIKEY`; `timestamp` y `recvWindow` | https://developers.binance.com/docs/binance-spot-api-docs/rest-api/request-security |

La firma se prueba con el ejemplo documentado por Binance. Un test recorre el paquete y falla si aparece cualquier ruta distinta de estas dos.

## Regla de la clave (`ApiRestrictions.violations`)

Se rechaza (`422`) si falta lectura (`enableReading`), si no tiene restricción de IP (`ipRestrict`), o si tiene activo cualquiera de: retiros, transferencias internas o universales, trading spot/margin, margin, futuros, opciones, FIX trade o portfolio margin.

## Endpoints HTTP (`Authorization: Bearer <access_token>`)

| Método y ruta | Respuesta |
|---|---|
| `PUT /binance/connection` | `200 {"account_id"}`; verifica, cifra y guarda; crea o reutiliza la cuenta `binance`/`usd`. Reemplaza la clave si ya había una. `422` si la clave no es de solo lectura, `502` si Binance falla, `503` si falta `BINANCE_ENCRYPTION_KEY` |
| `GET /binance/connection` | `200 {"connected", "last_synced_at", "last_error"}`. Nunca devuelve clave ni secreto |
| `DELETE /binance/connection` | `204`, idempotente. Borra la clave y el secreto; la cuenta y sus saldos se conservan |

## Sincronización (`scripts/sync_binance.py`)

Corre en el `scheduler` cada 5 minutos (`*/5 * * * *`). Sin conexión activa no hace nada. En éxito guarda un saldo y fija `last_synced_at`; en fallo fija `last_error` (sin secretos), no guarda saldo y sale con código `1`.

## Secretos y logs

- La clave y el secreto nunca se registran. Los errores se registran sin el query string, que contiene la firma, y los loggers `httpx` y `httpcore` se mantienen en `WARNING` porque `httpx` registra la URL completa en `INFO`.
- Hay como máximo una conexión (índice único sobre una constante en `binance_connections`).
- Sin `BINANCE_ENCRYPTION_KEY` el resto de la API arranca normal; solo `PUT /binance/connection` responde `503`.
