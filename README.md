# Bot de Telegram — avisos del Extractor de Documentos Digitales

Servicio pequeño y separado del Extractor. Recibe avisos cuando un lote arranca o
termina (desde Local, `.exe` o Railway), y responde tus preguntas por Telegram.


## Avisos automáticos a todos los usuarios

Quien escribe al bot por primera vez pone la **contraseña** (`TELEGRAM_CLAVE_ORDENES`) una sola vez y queda **registrado** (sección 18). Los que ya estaban siguen igual.

A **todos** los registrados les llegan, sin preguntar:

- ▶️ Lote iniciado  
- ✅ / ⚠️ / ⏸ Lote terminado (o detenido / con error)  
- 🗑 Progreso borrado  
- 📷 Foto de la pantalla si un proceso se detiene solo o se atasca (sección 18)  

`/estado` sigue disponible para consultar en cualquier momento.

## 1. Desplegar en Railway

1. Crea un **nuevo proyecto** en Railway (aparte del Extractor — son 2 servicios
   distintos).
2. Sube esta carpeta completa (o conéctala a un repo de GitHub, igual que el Extractor).
3. En la pestaña **Variables**, configura:

| Variable | Valor |
|---|---|
| `TELEGRAM_BOT_TOKEN` | El token que te dio @BotFather |
| `TELEGRAM_CHAT_ID` | (opcional, solo para quien ya la tenía antes) Tu chat_id personal -- se registra automáticamente al arrancar, sin necesidad de volver a escribir `/start`. Las personas nuevas no necesitan esta variable: les basta con escribirle `/start` al bot desde su propio Telegram. |
| `TELEGRAM_AVISO_TOKEN` | Una clave inventada por ti (ej. una contraseña larga cualquiera) — la vas a usar también en el Extractor |
| `DATABASE_URL` | (opcional, recomendado) la dirección de la base de datos Neon; con ella el bot no olvida nada y **no necesitas Volume**. Ver sección 11 |
| `UMBRAL_ERRORES_ALERTA` | (opcional) porcentaje de error a partir del cual el aviso se marca como alerta. Por defecto 20 |

💤 **Modo ahorro (se duerme solo):** `railway.json` trae `sleepApplication: true`. Si pasan unos 5 a 10 minutos sin tráfico, Railway duerme el bot; cuando alguien le escribe en Telegram o un Extractor le avisa, despierta solo. Mientras un lote corre, el Extractor le avisa cada 2 minutos y el bot se queda despierto. Ver la sección 10.

4. Espera a que despliegue. Anota la URL pública que Railway le asigna (algo como
   `https://tu-bot-telegram.up.railway.app`).

## 2. Conectar el bot con Telegram (un solo paso, una sola vez)

Con el servicio ya desplegado, abre en el navegador:

```
https://tu-bot-telegram.up.railway.app/configurar-webhook
```

Debe responder algo como `{"ok": true, "webhook_configurado_en": "...", ...}`. Con esto,
Telegram ya sabe que debe mandarle tus mensajes a este servicio, y **además** deja
configurado el menú de comandos (verás `/estado` y `/help` como sugerencia al escribir
"/" en el chat). Solo hace falta hacerlo una vez (o de nuevo si el servicio cambia de URL).

## 3. Conectar el Extractor con este bot

En **cada** lugar donde corras el Extractor (Local, `.exe`, Railway), configura estas
variables de entorno:

| Variable | Valor |
|---|---|
| `TELEGRAM_BOT_URL` | La URL pública de este servicio (ej. `https://tu-bot-telegram.up.railway.app`) |
| `TELEGRAM_AVISO_TOKEN` | La MISMA clave que pusiste en el paso 1 |
| `FUENTE_EXTRACTOR` | Un nombre para identificar de dónde viene (ej. `Local - PC oficina`, `.exe - Victor`, `Railway`) |

En Windows (Local o antes de abrir el `.exe`), esto se hace con:

```powershell
setx TELEGRAM_BOT_URL "https://tu-bot-telegram.up.railway.app"
setx TELEGRAM_AVISO_TOKEN "la-misma-clave-de-arriba"
setx FUENTE_EXTRACTOR "Local - PC oficina"
```

(hay que cerrar y volver a abrir la terminal/el `.exe` después de correr `setx`, para
que tome la variable nueva).

En Railway (si corres el Extractor ahí), se configuran igual que cualquier otra
variable de entorno del servicio, desde la pestaña **Variables**.

Si estas variables **no** se configuran en algún lugar, el Extractor sigue funcionando
exactamente igual que siempre — el aviso a Telegram queda desactivado en silencio, sin
ningún efecto en el procesamiento.

## 4. Varias personas usando el mismo bot

Cualquier persona (desde su propio Telegram, en su propio chat con el bot) le escribe
`/start` y la contraseña **una sola vez** -- eso la registra. Desde ahí:

- Si **pregunta** algo ("¿cómo vas?", "/estado"), la respuesta le llega **a ella**, no a
  ninguna otra persona.
- Cuando **cualquier** lote termina (sin importar en qué PC haya corrido), **todas** las
  personas registradas reciben el aviso automático.

No hace falta tocar el ZIP del Extractor para esto -- cada PC solo necesita sus propias
variables (`TELEGRAM_BOT_URL`, `TELEGRAM_AVISO_TOKEN` iguales en todas; `FUENTE_EXTRACTOR`
distinto en cada una, para identificarlas).

## 5. Usarlo

- Escríbele `/estado`, o simplemente algo natural como "¿cómo vas?", "avance", "cuánto
  llevas" o "cómo va el proceso" — el bot reconoce todas esas variantes.
- Si hay un solo lote corriendo (en cualquiera de las 3 fuentes), responde directo.
- Si hay varios a la vez, te pregunta cuál con botones (ej. "CM · Barú · 200 casos").
- Si no hay ningún lote activo o reciente, te lo dice claramente en vez de quedarse
  callado.
- Cuando un lote termina, te avisa **sin que preguntes nada** — y si el porcentaje de
  error supera el umbral configurado, el aviso viene marcado como alerta.
- `/help` (o `/start`) te recuerda en cualquier momento qué le puedes preguntar.
- `/eliminar` te deja borrar de la lista un lote que **ya terminó** (con botones para
  elegir cuál) — un lote que sigue "en proceso" no se puede eliminar desde aquí, a
  propósito: si de verdad se quedó atascado, hay que revisarlo en el Extractor. Pide
  confirmación (sí/no) antes de borrar de verdad.
- `/resumen` (o "cómo nos fue hoy") — balance de todos los lotes terminados en el día,
  agrupado por servidor, marcando con ⚠️ el que tuvo mucho error.
- `/quien` (o "¿quién está trabajando?") — lista las fuentes (PCs) con un proceso activo
  ahora mismo.
- `/imagen` (o "mándame una imagen") — una tarjeta tipo dashboard con la barra de
  progreso, OK/Error y tiempo estimado, generada con los mismos datos de `/estado` —
  **no** es una captura de pantalla del Extractor (eso no es posible desde aquí), es un
  gráfico, con el mismo diseño de la pantalla del Extractor (v5): logo grande, título en verde, «EMPRESA · Servidor · N Casos», tarjetas TOTAL/OK/ERROR, barra de progreso con el porcentaje grande, ondas verdes en las esquinas y abajo la franja **«Transcurrido | Tiempo restante»**. Si el Extractor manda su versión (v1.2.1 o más nueva), también se muestra. Cuando el lote ya terminó (o se detuvo) la franja solo muestra el tiempo que duró, y ese tiempo queda fijo aunque pidas la imagen más tarde. El «tiempo restante» sigue siendo la cuenta simple del bot (casos hechos entre tiempo transcurrido); mientras no haya al menos un caso terminado y 5 segundos dice «calculando…». La imagen mide 1100×495.
- `/renombrar` — cambia **cómo se ve un PC dentro del bot** (por ejemplo «PC oficina» → «PC VICTOR»). Solo para
  administradores. Ver la sección 12.
- Si un lote lleva más de `UMBRAL_ATASCADO_MINUTOS` (por defecto 20) sin terminar
  ningún caso, llega la foto de la pantalla (sección 18).
- Cuando un lote termina, el bot indica cuántos casos quedaron sin descargar y cuántos incompletos con maestro (sin adjuntar Excel).

## Notas de seguridad

- El `TELEGRAM_AVISO_TOKEN` es tuyo, no de Telegram — inventa uno largo y no lo
  compartas. Sin él (o con uno incorrecto), el endpoint `/aviso` rechaza la petición.
- El `TELEGRAM_BOT_TOKEN` sí es el de Telegram — trátalo como una contraseña. Si alguna
  vez se expone (por ejemplo, pegado en un chat), regenéralo con BotFather
  (`/token` → `Revoke current token`).

## 6. Órdenes remotas: detener / reanudar / reiniciar desde Telegram

Además de consultar, **cualquier persona que sepa la contraseña de órdenes** puede dar órdenes a un lote:

| Comando (o frase natural) | Qué hace |
|---|---|
| `/detener` · «detén el proceso» | Detiene el lote en proceso (terminan los casos en curso; se guarda el avance). |
| `/reanudar` · `/iniciar` · «reanuda el proceso» | Retoma el lote detenido donde quedó, con los mismos ajustes con que arrancó. |
| `/reiniciar` · «reinicia el proceso» | Lo detiene, espera a que terminen los casos en curso y lo reanuda. |

Si hay varios lotes pregunta cuál; luego pide confirmar con un botón y, por último, la **contraseña** (los administradores de `TELEGRAM_ADMIN_IDS` no la necesitan). El bot borra el mensaje donde escribiste la contraseña.

### Cómo funciona (y por qué es seguro)
El Extractor corre en cada PC, detrás de su red, así que el bot **no** puede llamarlo. En cambio el
Extractor **pregunta** al bot cada ~10 s si hay órdenes para su `FUENTE_EXTRACTOR` (`POST /comandos`), la
ejecuta y reporta el resultado (`POST /comandos/resultado`), que te llega por Telegram. Nada entra al PC
desde afuera. Además:

- Hace falta la contraseña (`TELEGRAM_CLAVE_ORDENES`, definida solo en Railway, nunca en el código) o estar en `TELEGRAM_ADMIN_IDS`. Con 3 contraseñas incorrectas seguidas se cancela la orden y esa persona queda bloqueada 15 min (`MAX_INTENTOS_CLAVE`, `BLOQUEO_CLAVE_SEG`). Quien no tiene permiso ni contraseña recibe su `chat_id`.
- La orden solo la recoge quien conozca `TELEGRAM_AVISO_TOKEN`.
- Una orden que el Extractor no recoge en `VIGENCIA_ORDEN_SEG` (600 s) se descarta: nunca se ejecuta algo viejo.
- Con `TELEGRAM_WEBHOOK_SECRET` definido, el bot rechaza mensajes que no vengan de Telegram.

### Variables nuevas en el bot
| Variable | Valor |
|---|---|
| `TELEGRAM_CLAVE_ORDENES` | **La contraseña general** para dar órdenes (cualquiera que la sepa puede, sin importar su chat_id). Si no se define, solo los administradores pueden. |
| `TELEGRAM_ADMIN_IDS` | (opcional) chat_id, separados por coma, de quienes **no necesitan escribir la contraseña**. Si no se define, solo vale `TELEGRAM_CHAT_ID`. Quita tu id de aquí si quieres que hasta tú tengas que escribirla. |
| `TELEGRAM_WEBHOOK_SECRET` | **Recomendado.** Una clave inventada. Después de definirla, vuelve a abrir `/configurar-webhook` para registrarla en Telegram. |
| `VIGENCIA_ORDEN_SEG` | (opcional) segundos que una orden espera ser recogida. Por defecto 600. |

### Variables nuevas en el Extractor (opcionales)
`EXTRACTOR_ORDENES_CADA_SEG` (cada cuántos segundos pregunta al bot; 10 por defecto) y
`EXTRACTOR_REINICIO_ESPERA_MIN` (cuánto espera `/reiniciar` a que terminen los casos en curso; 15 por defecto).

### Límites a tener presentes
- **Reanudar/reiniciar solo funciona mientras el Extractor siga abierto con la sesión iniciada** (los datos del
  lote y la sesión viven en memoria). Si se cerró, el bot lo informa y hay que iniciar desde la pantalla.
  Si la sesión tiene más de ~7 h puede haber vencido: los casos darían error de sesión.
- **No se puede iniciar un lote nuevo** desde Telegram (necesita el Excel de casos).
- Si el PC está apagado o sin internet, la orden no se recoge y vence a los 10 min.

### Al actualizar el bot
1. Sube la carpeta a Railway (o haz push al repo).
2. Define `TELEGRAM_ADMIN_IDS` (y, recomendado, `TELEGRAM_WEBHOOK_SECRET`).
3. Abre de nuevo `https://tu-bot.up.railway.app/configurar-webhook` (registra el secreto y el menú con los comandos nuevos).
4. El Extractor debe ser la versión nueva (la que pregunta por órdenes).

## 7. Avisos nuevos
El aviso de «Lote terminado» ahora indica el **modo de búsqueda** («solo empresa logueada» o «con maestro»), cuántos
casos quedaron **sin descargar** y cuántos **incompletos con maestro en otra empresa**.

## 8. Versión del Extractor
Desde el Extractor **v1.2.1**, cada PC manda su versión en los avisos y en la consulta de órdenes. El bot la anota en `versiones_extractor.json`
(o en Neon) y muestra **«Extractor: vX.Y.Z»** en `/estado` y en el aviso de «Terminado».

**Qué PC faltan por actualizar se ve solo con `/version`** (sección 15). Desde la v10 el bot **no** manda avisos ni recordatorios de versión nueva.

### Aviso de «Nuevo PC conectado»
La primera vez que un PC se reporta (con un aviso o con su consulta de órdenes) el bot manda a todos los registrados: **«🖥 Nuevo PC conectado — Nombre: … · Extractor: vX.Y.Z»** (si el PC tiene un Extractor anterior a la 1.2.1 lo dice). El nombre es el que el PC tiene en `FUENTE_EXTRACTOR`.
- Se avisa **una sola vez** por nombre; actualizarse de versión no cuenta como PC nuevo.
- Durante los **primeros 15 minutos** después de iniciar el bot solo se registran, sin avisar: al reiniciarse el servicio los PC vuelven a reportarse y no son nuevos de verdad.
- Si Railway no conserva `versiones_extractor.json` al reiniciar, un PC que estuvo apagado puede volver a avisarse como nuevo.
- `GET /` (la dirección del bot) muestra `pcs_conocidos` y `pcs_con_version`.

| Variable (opcional) | Valor |
|---|---|
| `REPO_EXTRACTOR` | Repositorio de GitHub con los releases del Extractor. Por defecto `Cartera-SNet/ExtractorDDigitales` (debe ser público). |

**Al actualizar el bot:** sube la carpeta a Railway; no hace falta tocar variables ni volver a abrir `/configurar-webhook`.

## 9. Que el bot no olvide nada al subir un zip (Volume de Railway)
_(Si usas la base Neon de la sección 11, **no necesitas el Volume**.)_

Railway **borra los archivos del servicio cada vez que subes un zip**. Sin hacer nada, el bot olvida los lotes, el historial, los PC y
**las personas registradas** (todos tendrían que escribir `/start` otra vez). Para evitarlo:

1. En Railway crea el Volume: con `Ctrl+K` (o `⌘K` en Mac) busca la opción de **Volume**, o haz clic derecho en el espacio vacío del proyecto y elige la opción de volumen. Cuando te pregunte, elige el servicio del bot (**ExtractorTELEGRAM**) y, como ruta de montaje (*mount path*), pon `/data`.
2. Sube este zip. **No hace falta ninguna variable**: Railway pone `RAILWAY_VOLUME_MOUNT_PATH` solo y el bot la usa.
   (Si prefieres otra carpeta, define `BOT_DATOS_DIR`; esa manda sobre la de Railway.)
3. Comprueba: abre la dirección del bot, debe decir `"datos_persistentes": true`. Escríbele `/start`, sube otro zip y mira que sigues registrado.

Sin Volume todo funciona como siempre (solo que se pierde al subir un zip). Si la carpeta no se puede escribir, el bot lo avisa en sus registros y usa la de siempre.
Los archivos se guardan de forma segura (archivo temporal y cambio de golpe), así un corte a mitad no los daña. Solo se guardan lotes, avances, historial, órdenes,
personas (chat_id) y nombres/versiones de PC; **nunca** los tokens ni las claves.
**Importante con un Volume:** cada vez que subes el bot hay unos segundos de interrupción (Railway no puede tener dos copias con el mismo disco). Un servicio solo puede tener un Volume, y no se pueden usar réplicas.
Si en los registros del bot sale un error de permisos al guardar, agrega la variable `RAILWAY_RUN_UID` con valor `0` y vuelve a subir.

## 10. Modo ahorro: el bot se duerme cuando nadie lo usa
`railway.json` trae `"sleepApplication": true` (en el panel de Railway se llama **Serverless**). Lo que está escrito en `railway.json` **manda sobre el panel**: no hace falta tocar nada allá.

| Situación | Qué pasa |
|---|---|
| Hay un lote corriendo en algún PC | El Extractor avisa cada 2 minutos: el bot **no se duerme**. |
| Nadie corre nada ni le escribe al bot, 5 a 10 minutos | Railway lo **duerme** (casi no gasta). |
| Alguien escribe un comando en Telegram | Se **despierta solo**. La primera respuesta puede tardar unos segundos; si Telegram no logra entregar el mensaje, lo reintenta. |
| Un Extractor manda un aviso | Se despierta. Si el primer intento falla por el arranque, el siguiente aviso (máximo 2 minutos después) sí entra. |

**Hazlo así (en este orden):**
1. Conecta primero la base Neon (sección 11) o crea el Volume (sección 9). Sin ninguno de los dos, al dormirse el bot puede perder lo que tenía en memoria y los archivos de estado.
2. Sube este zip: el cambio solo se aplica con un despliegue nuevo.
3. Comprueba en Railway que el servicio diga que está en modo Serverless / puede dormir, y mira que 10 minutos después de que no pase nada aparezca como dormido.

**Para que de verdad se duerma:** no pongas ningún monitor que visite la dirección del bot cada pocos minutos (tipo UptimeRobot): eso lo mantiene despierto.
**Para volver a dejarlo siempre despierto:** pon `"sleepApplication": false` en `railway.json` y sube de nuevo.
El bot no tiene ningún hilo ni temporizador propio que lo mantenga despierto: las revisiones (como la de lote atascado) se hacen cuando llega un aviso o una consulta.

## 11. Base de datos Neon: que el bot no olvide nada (reemplaza al Volume)
Puedes usar **la misma base Neon** que ya usa el bot del Armador. El bot del Extractor guarda lo suyo en un **esquema propio llamado `extractor`** (una tabla `extractor.estado`), así que **no se mezcla ni toca nada del Armador** (que vive en el esquema normal de la base).

**Qué se guarda:** lotes y avances, PC y sus versiones, historial, órdenes, personas registradas (chat_id) y los nombres que se le pusieron a los PC con `/renombrar`. **Nunca** los tokens ni las claves. Es el mismo contenido que antes iba a archivos.

**Cómo activarlo (una sola vez):**
1. En Railway abre el servicio del bot del Armador → **Variables** → copia el valor de `DATABASE_URL` (trae la contraseña de la base: no lo pegues en chats ni lo guardes en el código).
2. Abre el servicio **ExtractorTELEGRAM** → **Variables** → **New Variable**: nombre `DATABASE_URL`, valor el que copiaste.
3. Sube este zip (trae el conector `psycopg2-binary`). El bot crea solo el esquema y la tabla.
4. Comprueba: abre la dirección del bot, debe decir `"base_de_datos": "conectada"` y `"datos_persistentes": true`.
5. **No crees el Volume.** Si ya tenías uno con datos, el bot los pasa solo a la base la primera vez.

| En el JSON de la dirección del bot | Significa |
|---|---|
| `"base_de_datos": "conectada"` | Guardando en Neon. |
| `"base_de_datos": "con error"` | Hay `DATABASE_URL` pero la última lectura o escritura falló (revisa que el valor esté completo y la base encendida). El bot sigue con archivos y no pierde lo que ya tenía en la base. |
| `"base_de_datos": "no configurada"` | Falta `DATABASE_URL`: funciona como antes (archivos / Volume). |

**Cómo cuida el modo ahorro:** el bot no deja nunca una conexión abierta (una conexión abierta lo mantendría despierto): abre una por operación y la cierra. Las escrituras las hace un hilo que nace al guardar y termina solo.
**Cómo cuida los datos:** si al arrancar no puede leer la base, usa los archivos y **no escribe encima** de la base hasta reiniciar, para no borrar lo que no pudo leer.
**Para volver al sistema anterior:** borra la variable `DATABASE_URL` y sube de nuevo. Lo guardado en la base queda ahí.
**Para quien modifique el código:** la capa está en `app.py` (funciones `_db_*`, `_escribir_json`, `_leer_guardado`). Para probarla contra una base real de pruebas (no la de producción): `TEST_DATABASE_URL=postgresql://... python -m unittest discover -s tests -v`.

## 12. Cambiar cómo se ve el nombre de un PC (`/renombrar`)

**Para qué sirve:** cada PC aparece en el bot con el nombre que él mismo manda (el que se puso en PowerShell, por ejemplo «PC oficina»). Con `/renombrar` un **administrador** le pone otro nombre (por ejemplo «PC VICTOR») y el bot lo muestra así en todos lados: `/estado`, `/quien`, `/imagen`, el aviso de lote iniciado, de lote atascado, de sesión/token, de «Nuevo PC conectado» y las órdenes de detener / reanudar / reiniciar.

**Cómo se hace (paso a paso):**
1. Escribe `/renombrar` al bot.
2. Toca el botón del PC que quieres cambiar. (Si ya tiene un nombre nuevo, el botón lo muestra así: «PC VICTOR (PC oficina)».)
3. Escribe el nombre nuevo, máximo 30 letras, y envíalo. Listo: el bot confirma el cambio.

| Quieres | Haz esto |
|---|---|
| Volver al nombre original de un PC | `/renombrar` → toca el PC → escribe `/original` (o escribe su nombre original) |
| Arrepentirte en medio del cambio | Escribe `/cancelar` |
| Que lo pueda cambiar cualquier persona | No se puede: solo lo hacen los administradores (`TELEGRAM_ADMIN_IDS`, o el dueño `TELEGRAM_CHAT_ID`) |

**Qué NO cambia (importante):**
- Es solo un nombre para mostrar. El nombre **real** del PC sigue siendo el de su variable `FUENTE_EXTRACTOR`. Por eso las órdenes siguen llegando al mismo PC, y el historial y la versión de ese PC siguen guardados con el nombre real.
- En la base de datos (DBeaver) los lotes, el historial y las versiones **siguen mostrando el nombre real**. El nombre nuevo queda guardado aparte, en la clave `nombres_pc`.
- Si quieres que **todo** diga «PC VICTOR», incluida la base, hay que cambiar el nombre en el propio PC (variable `FUENTE_EXTRACTOR`) y no usar `/renombrar`.

**Reglas del nombre:** entre 1 y 30 letras; no puede repetir el de otro PC (ni el real ni el nuevo, sin importar mayúsculas); no puede llevar los signos `<`, `>` ni `&`. Si algo no sirve, el bot lo explica y deja escribirlo de nuevo sin empezar otra vez. Si pasan 5 minutos sin escribir el nombre, el cambio se descarta.

**Problemas frecuentes**

| Pasa esto | Qué hacer |
|---|---|
| El bot dice que solo los administradores pueden | Pídele el cambio a un administrador; no hay otra forma |
| Un PC nuevo no sale en la lista | Sale después de que su Extractor mande el primer aviso al bot |
| Cambié el nombre pero en DBeaver sigue el viejo | Es lo normal: DBeaver muestra el nombre real. Usa la consulta de abajo para ver los dos |

**Ver los dos nombres en DBeaver (solo lectura):**
```sql
WITH f AS (
  SELECT h->>'fuente' AS pc, h->>'usuario' AS usuario, (h->>'fecha') || ' ' || (h->>'hora') AS visto
  FROM extractor.estado e, jsonb_array_elements(e.valor) AS h
  WHERE e.clave = 'historial_terminados'
  UNION ALL
  SELECT l.value->>'fuente', l.value->>'usuario', l.value->>'_ultima_actualizacion'
  FROM extractor.estado e, jsonb_each(e.valor) AS l
  WHERE e.clave = 'estado_lotes'
  UNION ALL
  SELECT x.key, NULL, NULL
  FROM extractor.estado e, jsonb_each(e.valor->'fuentes') AS x
  WHERE e.clave = 'versiones_extractor'
),
alias AS (
  SELECT n.key AS pc, n.value #>> '{}' AS nombre
  FROM extractor.estado e, jsonb_each(e.valor) AS n
  WHERE e.clave = 'nombres_pc'
)
SELECT f.pc AS pc_real,
       COALESCE(a.nombre, f.pc) AS nombre_que_ve_el_bot,
       string_agg(DISTINCT f.usuario, ', ') AS usuarios,
       min(f.visto) AS primera_vez,
       max(f.visto) AS ultima_vez
FROM f
LEFT JOIN alias a ON a.pc = f.pc
WHERE f.pc IS NOT NULL
GROUP BY f.pc, a.nombre
ORDER BY COALESCE(a.nombre, f.pc);
```

**Para quien modifique el código:** todo está en `app.py`, sección «Nombres para mostrar de los PC»: `NOMBRES_PC`, `_nombre_pc()` (úsala siempre que un mensaje muestre un PC), `_iniciar_renombrar`, `_elegir_pc_para_renombrar`, `_procesar_nombre_nuevo`. Nunca uses el nombre para mostrar para enrutar órdenes ni para buscar en el historial: eso va con el nombre real (`info["fuente"]`). Pruebas: `tests/test_nombres_pc.py`.

## Pruebas
```
python -m unittest discover -s tests -v
```

## 13. Qué cambia en la v8
- **Un lote reanudado ya no queda marcado como «detenido» en la base.** Cuando el lote vuelve a correr, el bot borra lo que quedó de la parada anterior (`detenido`, `error_general`, `sin_descargar`, `incompletos_maestro`). En Telegram se veía bien; el dato equivocado estaba en Neon.
- **La clave del bot ya no se guarda.** El Extractor manda `TELEGRAM_AVISO_TOKEN` en cada aviso para identificarse. El bot la revisa y la descarta. Antes quedaba dentro de `estado_lotes`.
- **Limpieza sola:** al arrancar, la v8 quita de la base las claves y marcas viejas que ya estaban guardadas. No hay que correr ningún SQL.
- No cambian los comandos ni los mensajes. Sirve con cualquier versión del Extractor.
- Incluye la v7 (`/renombrar`).

**Recomendado después:** cambia `TELEGRAM_AVISO_TOKEN` por una clave nueva y larga, en Railway y en cada PC con el Extractor. Hazlo cuando no haya lotes corriendo: un PC con la clave vieja deja de avisar.

## 14. Consultas a un PC (v9)
`/errores`, `/caso`, `/pendientes`, `/excel`, `/log`, `/pantalla` y la foto al detenerse. Necesitan el Extractor **v1.6.0** o más nuevo en cada PC.

- **Camino:** usan la misma cola que las órdenes (`/comandos` y `/comandos/resultado`). La respuesta trae `datos`, `nombre_archivo` y `archivo_b64`. El archivo se reenvía a quien lo pidió y **no se guarda**.
- **Permiso:** `TELEGRAM_ADMIN_IDS`, o la contraseña `TELEGRAM_CLAVE_ORDENES`, que vale `CONSULTA_HORAS` horas por chat (variable opcional, por defecto 12). Si el bot se reinicia, se pide otra vez. Ese permiso **no** sirve para dar órdenes.
- **`/caso`:** el bot no guarda los casos. Pregunta a cada PC conectado y junta las respuestas.
- **`POST /foto-parada`:** la llama el Extractor cuando el proceso para solo por un error. Va a todos los registrados, máximo una por minuto por PC (sección 18).
- **`PC_PRIVADO`** (variable opcional, solo para PC que aún no tienen clave; ver sección 17): nombre o ID del PC cuya pantalla solo ve el dueño (`TELEGRAM_CHAT_ID`). Varios, separados por coma: `PC VICTOR,SNET000`. Aplica solo a `/pantalla`; las fotos automáticas, las demás consultas y las órdenes no cambian. Si falta `TELEGRAM_CHAT_ID`, no la ve nadie. Conviene poner también el ID: no cambia si al PC le ponen otro nombre.
- **Conectado:** un PC cuenta como conectado si preguntó por órdenes en los últimos 90 segundos.
- La contraseña escrita en el chat ya no aparece en el registro de Railway.
- Pruebas: `tests/test_consultas.py`.

## 15. `/version` (v10)
Muestra la última versión publicada en GitHub y la de cada PC, por grupos: faltan por actualizar, sin comparar, al día y sin reportar hace más de `DIAS_PC_ACTIVO` días.
Lo puede pedir cualquiera, como `/estado`. **Solo sale al escribir `/version`**: no hay avisos ni recordatorios automáticos, y `REVISION_VERSION_CADA_MIN`, `RECORDATORIO_VERSION_HORAS` y `MAX_AVISOS_VERSION` ya no se usan (si están en Railway, se pueden borrar). Si GitHub no responde, usa la última versión que vio y lo dice.
Pruebas: `tests/test_comando_version.py`.

## 16. Conectar un PC sin variables y bitácora en la base (v10)

### Conectar (`/vincular`)
El Extractor pide conectarse (`POST /vincular`) y, si el nombre y el ID son nuevos (o son los suyos), queda aprobado en el momento (`conectado: true`) y recoge **su propia clave** (`POST /vincular/estado`). También sirve para los Extractor v1.6.0 y v1.6.1.
A los `TELEGRAM_ADMIN_IDS` les llega «se conectó» con el botón «Quitar».

- **Solo se pregunta** («Permitir» / «No permitir») si el nombre es de otro PC (o así se muestra otro con `/renombrar`), si el ID ya lo usa otro equipo (distinta huella o sin huella) o si a ese equipo lo quitaron. `motivo`: `nombre`, `equipo` o `quitado`.
- **Quitar** borra sus claves, su clave de pantalla, su versión, su nombre y sus lotes en marcha, y deja el equipo marcado (`quitado`) en `equipos`.
- El `.exe` es público: alguien ajeno podría conectar un PC con un nombre nuevo. No puede leer nada de los demás, pero sí mandar avisos. Por eso el aviso con «Quitar» y el tope por hora.

- Se guarda solo la huella SHA-256, en `claves_pc`. La clave sirve únicamente con el nombre de ese PC. Para sacar un PC, usa el botón «Quitar» de su aviso.
- Un permiso pendiente vence a los 10 minutos. Tope: 5 pendientes a la vez y 20 conexiones por hora.
- Los PC con `TELEGRAM_AVISO_TOKEN` siguen funcionando. Con todos conectados desde el programa, esa clave se puede cambiar sin tocar los PC.
- La sección 3 (variables con `setx`) ya no hace falta en PC nuevos.

### ID del equipo
Es el nombre de Windows (`SNET035`), lo manda el Extractor solo y es la llave de `extractor.pcs`: una fila por equipo aunque cambie de nombre. `equipos` guarda, por ID, la huella del equipo y su nombre actual.

- Otro equipo con el mismo ID y distinta huella recibe 409: no se guarda nada suyo, su PC lo conserva y a los administradores les llega un aviso (uno al día).
- Si es el mismo equipo con Windows reinstalado, se vuelve a conectar desde el programa y un administrador lo permite.
- Un Extractor anterior a la v1.6.0 no manda ID.

### Bitácora (`POST /bitacora`)
Tablas en el esquema `extractor`; se crean solas:

| Vista (hora de Colombia) | Qué muestra |
|---|---|
| `extractor.v_pcs` | Cómo está cada PC: trabajando, abierto, cerrado o sin señal; casos en curso y última línea |
| `extractor.v_casos` | Último resultado de cada caso, motivo, cuánto tardó e intentos |
| `extractor.v_eventos` | Todo lo que va pasando |
| `extractor.v_errores` | Solo errores, con detalle técnico |

```sql
SELECT * FROM extractor.v_eventos WHERE id_equipo = 'SNET035' LIMIT 50;
SELECT * FROM extractor.v_casos WHERE caso = '499330';
```

- Se borra solo lo de más de `BITACORA_DIAS` días (60). Sin nombres de pacientes, cédulas ni PDF.
- Si la base falla responde 503 y el PC conserva los datos para mandarlos después.
- Un PC apagado de golpe **sin** lote sigue viéndose «abierto»: mira `ultima_senal`.
- Pruebas: `tests/test_vincular_y_bitacora.py` (con `TEST_DATABASE_URL` prueba contra una base real).

## 17. Clave de la pantalla por equipo (v10)
El Extractor v1.6.1 crea la clave (`POST /clave-pantalla`) y pregunta si ya hay (`POST /clave-pantalla/estado`). `/pantalla` la pide a todos, también a los administradores, después del permiso general.

- **Va con el ID del equipo**, no con el nombre. Solo la cambia ese equipo: deben coincidir ID y huella (si no, 409).
- **Dónde queda:** `claves_pantalla` (Neon): claves, permisos (12 h, `CONSULTA_HORAS`) e intentos fallidos. Sobrevive a los reinicios del bot.
- **Cómo se guarda:** scrypt con sal y un secreto que sale de `TELEGRAM_BOT_TOKEN`. Son solo 10.000 combinaciones: sin ese secreto, la base sola no alcanza para adivinarla. Si cambias el token del bot, cada PC debe crear su clave otra vez (el programa la pide solo).
- **Intentos:** 3 fallos, 15 min (`BLOQUEO_CLAVE_SEG`); 9 fallos, 24 h. Por chat y equipo.
- **Si al arrancar no se pudo leer la base**, no se muestra ninguna pantalla hasta poder leerla.
- Al cambiar la clave se quitan los permisos dados y se avisa a los administradores.
- Las fotos automáticas no piden clave (sección 18); el botón «Ver la pantalla» sí.
- **Quitarle la clave a un PC:** borra su entrada en `claves_pantalla` y reinicia el bot.
- Pruebas: `tests/test_clave_pantalla.py`.

## 18. Fotos automáticas, atascos y entrada con contraseña (v10)

### Atascos
Un proceso está atascado si pasa `UMBRAL_ATASCADO_MINUTOS` (20) sin **terminar** ningún caso (`ok + err` no cambia), aunque el PC siga mandando su «sigo vivo».

1. Foto a todos, sin clave: el bot crea una orden `pantalla` con `dato: automatica` y la reparte al llegar. Si el PC no puede (apagado, bloqueado, versión anterior a la v1.6.0) o no la manda en 2 minutos, sale el aviso sin foto y con el motivo.
2. A los `SEGUNDO_AVISO_MINUTOS` (30) igual: un aviso más, sin foto, con botón. No insiste.
3. Al terminar otro caso: «siguió trabajando». Si se vuelve a atascar, empieza por la foto.

Se revisa en `/aviso` y en `/comandos` (`_revisar_lotes_atascados`), no hay reloj propio. El estado va en cada lote: `_avance` y `_atasco`. Un lote sin noticias por más de 24 h, o uno viejo de un PC que ya empezó otro, no se vigila.

### A quién le llegan
A todos los registrados y a los administradores (`_destinos_fotos`). Si `TELEGRAM_CLAVE_ORDENES` no está definida, cualquiera podría registrarse: en ese caso, solo a los administradores.

### Entrar al bot
Con `TELEGRAM_CLAVE_ORDENES` definida, un chat nuevo no recibe ni consulta nada hasta escribir la contraseña una vez (3 fallos, 15 min de espera). Lo que escribe no sale en el registro de Railway.

| Variable (opcional) | Valor |
|---|---|
| `UMBRAL_ATASCADO_MINUTOS` | Minutos sin terminar un caso para avisar. Por defecto 20 |
| `SEGUNDO_AVISO_MINUTOS` | Minutos hasta el segundo aviso. Por defecto 30 |

Pruebas: `tests/test_atasco_y_entrada.py`.

**Publicar:** copia estos archivos sobre la carpeta del repositorio y corre `git add -A`, `git commit -m "Bot v10: conexion directa y foto automatica"`, `git push`.
Si es la primera vez que publicas una versión con comandos nuevos, abre una vez `/configurar-webhook` en la dirección del bot, para que los comandos nuevos salgan en el menú de Telegram.
