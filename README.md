# Bot de Telegram — avisos del Extractor de Documentos Digitales

Servicio pequeño y separado del Extractor. Recibe avisos cuando un lote arranca o
termina (desde Local, `.exe` o Railway), y responde tus preguntas por Telegram.


## Avisos automáticos a todos los usuarios

Cualquier persona que escriba al bot (**/start**, **/estado**, o cualquier mensaje) queda **registrada**.

A **todos** los registrados les llegan, sin preguntar:

- ▶️ Lote iniciado  
- ✅ / ⚠️ / ⏸ Lote terminado (o detenido / con error)  
- 🗑 Progreso borrado  
- ⏱ Posible lote atascado  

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
`/start` **una sola vez** -- eso la registra. Desde ahí:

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
- Si un lote lleva más de `UMBRAL_ATASCADO_MINUTOS` (por defecto 20) sin reportar
  ningún avance nuevo, el bot avisa que posiblemente se atascó — sin spamear, solo una
  vez por atasco (si se destraba y se vuelve a atascar después, puede avisar de nuevo).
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

## 8. Versión del Extractor y aviso de «salió una versión nueva»
Desde el Extractor **v1.2.1**, cada PC manda su versión en los avisos y en la consulta de órdenes. El bot:

- Muestra **«Extractor: vX.Y.Z»** en `/estado` y en el aviso de «Terminado» (con ⚠️ si ya hay una más nueva).
- Cada `REVISION_VERSION_CADA_MIN` minutos (60) mira el **último release** del repositorio del Extractor en GitHub.
  La consulta se hace cuando llega un aviso o una consulta de un PC, así que no mantiene el servicio despierto por sí sola.
- Si sale una versión nueva, manda **un aviso** a todos los registrados con la lista de PC que siguen en una versión anterior,
  y un **recordatorio cada 24 h** mientras algún PC siga atrás. Máximo **3 mensajes** por versión (`MAX_AVISOS_VERSION`).
  Si todos ya actualizaron, no hay recordatorio.
- La primera vez que el bot ve una versión **solo la anota** (no avisa de algo que ya existía cuando lo instalaste).
- Un PC que no reporta hace más de 14 días no cuenta como «desactualizado». Un Extractor viejo que no manda versión sigue funcionando igual.
- Se guarda en `versiones_extractor.json` (junto a los demás archivos de estado).

### Aviso de «Nuevo PC conectado»
La primera vez que un PC se reporta (con un aviso o con su consulta de órdenes) el bot manda a todos los registrados: **«🖥 Nuevo PC conectado — Nombre: … · Extractor: vX.Y.Z»** (si el PC tiene un Extractor anterior a la 1.2.1 lo dice). El nombre es el que el PC tiene en `FUENTE_EXTRACTOR`.
- Se avisa **una sola vez** por nombre; actualizarse de versión no cuenta como PC nuevo.
- Durante los **primeros 15 minutos** después de iniciar el bot solo se registran, sin avisar: al reiniciarse el servicio los PC vuelven a reportarse y no son nuevos de verdad.
- Si Railway no conserva `versiones_extractor.json` al reiniciar, un PC que estuvo apagado puede volver a avisarse como nuevo.
- `GET /` (la dirección del bot) muestra `pcs_conocidos` y `pcs_con_version`.

| Variable (opcional) | Valor |
|---|---|
| `REPO_EXTRACTOR` | Repositorio de GitHub con los releases del Extractor. Por defecto `Cartera-SNet/ExtractorDDigitales` (debe ser público). |
| `REVISION_VERSION_CADA_MIN` | Cada cuántos minutos mirar GitHub. Por defecto 60. |
| `RECORDATORIO_VERSION_HORAS` | Horas entre recordatorios. Por defecto 24. |
| `MAX_AVISOS_VERSION` | Tope de mensajes por versión (aviso + recordatorios). Por defecto 3. |

**Al actualizar el bot:** sube la carpeta a Railway; no hace falta tocar variables ni volver a abrir `/configurar-webhook`.
Los avisos de versión empiezan cuando publiques el release **v1.2.1** del Extractor y los PC (ya con v1.2.1) empiecen a reportar.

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
El bot no tiene ningún hilo ni temporizador propio que lo mantenga despierto: las revisiones (lote atascado, versión nueva) se hacen cuando llega un aviso o una consulta.

## 11. Base de datos Neon: que el bot no olvide nada (reemplaza al Volume)
Puedes usar **la misma base Neon** que ya usa el bot del Armador. El bot del Extractor guarda lo suyo en un **esquema propio llamado `extractor`** (una tabla `extractor.estado`), así que **no se mezcla ni toca nada del Armador** (que vive en el esquema normal de la base).

**Qué se guarda:** lotes y avances, PC y sus versiones, historial, órdenes y personas registradas (chat_id). **Nunca** los tokens ni las claves. Es el mismo contenido que antes iba a archivos.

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

## Pruebas
```
python -m unittest discover -s tests -v
```
