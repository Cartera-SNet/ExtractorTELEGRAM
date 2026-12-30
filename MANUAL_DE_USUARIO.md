# Manual de usuario: bot del Extractor de Documentos Digitales (v10)

## Qué es
Un bot de Telegram que te avisa cómo van los lotes del Extractor en cada PC. También puede detenerlos o reanudarlos a distancia.

## Primer uso
1. Abre el bot en Telegram y escribe `/start`.
2. Quedas registrado: desde ahí te llegan los avisos.

## Qué puedes pedirle
| Quieres | Escribe |
|---|---|
| Ver cómo va un lote | `/estado` o «cómo vas» |
| Verlo en una imagen | `/imagen` |
| El balance de hoy | `/resumen` |
| Saber qué PC están trabajando | `/quien` |
| Ver los casos que fallaron y por qué | `/errores` |
| Saber qué pasó con un caso | `/caso 499330`, o solo el número |
| Un Excel con los casos por repetir | `/pendientes` |
| El Excel de resultados | `/excel` |
| El registro de un PC | `/log` |
| Ver la pantalla de un PC | `/pantalla` (pide la clave de ese PC) |
| Saber qué versión tiene cada PC y cuáles faltan por actualizar | `/version` |
| Quitar de la lista un lote terminado | `/eliminar` (pide confirmar) |
| Cambiar el nombre con que se ve un PC | `/renombrar` (solo administradores) |
| Detener un lote | `/detener` (pide confirmar y contraseña) |
| Seguir un lote detenido | `/reanudar` (pide confirmar y contraseña) |
| Detener y reanudar un lote | `/reiniciar` (pide confirmar y contraseña) |
| Ver la ayuda | `/ayuda` |

## Conectar un PC nuevo
1. En ese PC abre el Extractor (v1.6.0 o más nuevo), pulsa el **avioncito**, escribe el nombre y pulsa **Conectar**.
2. A los administradores les llega «Un PC quiere conectarse». Toca **✅ Permitir**.
3. Listo. No hay que copiar claves ni usar PowerShell.

El mensaje muestra el **ID** del equipo (su nombre de Windows, como `SNET035`) y el nombre que le pusieron. El ID no se puede repetir: si dos equipos traen el mismo, el bot te avisa y no mezcla sus datos.

También puedes buscar por ID: `/pantalla snet035`, `/errores snet035`.

Si no esperabas la solicitud, toca **❌ No permitir**. Vence sola en 10 minutos.

## Errores, Excel, registro y pantalla
- **Quién puede:** los administradores. Los demás escriben la contraseña de órdenes una vez y les sirve 12 horas en ese chat.
- **Qué PC responde:** el que tenga el Extractor **v1.6.0** o más nuevo y **abierto**. Si no puede, el bot te dice por qué.
- Si hay varios PC, el bot te pregunta cuál. También puedes escribirlo: `/errores daniela`.
- **`/pendientes`** se vuelve a cargar tal cual en el Extractor, en «Factura/Caso».
- **`/log`** tiene dos opciones: el que se ve en la pantalla y el técnico, para soporte.
- **`/pantalla`** muestra todo lo que esté abierto en ese PC. Puede traer datos de pacientes: no la reenvíes.
- **Clave de la pantalla:** cada PC tiene la suya, de 4 números, y la crea en el Extractor (v1.6.1 o más nuevo). El bot se la pide a todos, también a los administradores. La escribes una vez y te sirve 12 horas para ese PC. El bot borra tu mensaje.
- Con 3 claves incorrectas hay que esperar 15 minutos; con 9, un día.
- **¿Se olvidó la clave?** Se crea otra en ese mismo PC: avioncito → **Cambiar clave**. Desde Telegram no se puede. A los administradores les llega un aviso cuando cambia.
- Un PC que todavía no tiene clave se puede ver como antes, solo con el permiso del bot.
- La respuesta le llega solo a quien la pidió. El bot no guarda los archivos ni las fotos.

## Avisos que llegan solos
**Foto al detenerse:** si un proceso se detiene por un error o porque alguien lo paró, llega una foto de la pantalla de ese PC, solo a los administradores. Si ese PC tiene clave, llega el aviso sin la foto, con un botón para pedirla. Se apaga en cada PC: *Opciones avanzadas* → «Foto a Telegram si se detiene».

**PC privado (solo para un PC que aún no tiene clave):** la pantalla se puede reservar para el dueño del bot. Cuando el PC crea su clave, esto deja de usarse. A los demás no les sale en `/pantalla` y la foto al detenerse le llega solo al dueño. Se configura en Railway: `PC_PRIVADO` = nombre o ID del PC (por ejemplo `PC VICTOR`). El dueño es el número que está en `TELEGRAM_CHAT_ID`.

Lote iniciado, lote terminado o detenido, progreso borrado, sesión renovada o en pausa, posible lote atascado y PC nuevo.

## Qué guarda
Los lotes, el historial, los PC, las órdenes y quiénes reciben avisos. Todo queda en Neon, en el esquema `extractor`. No guarda claves que se puedan leer: de cada una solo queda una huella.

## Problemas frecuentes
| Pasa esto | Haz esto |
|---|---|
| El bot tarda en contestar | Estaba dormido por ahorro. Espera unos segundos y repite el mensaje. |
| No aparece un PC | Revisa que el Extractor esté abierto y tenga configurada la conexión con el bot. |
| Dice «posible lote atascado» | Mira ese PC. Si sigue trabajando, el aviso no se repite. |
| Una orden no se cumplió | El Extractor de ese PC debe estar abierto y con la sesión iniciada. |

## Novedades de la v10
- Cada PC tiene su propia clave de 4 números para ver su pantalla.
- Si un PC con clave se detiene, llega el aviso sin la foto.
- PC privado: la pantalla de un PC sin clave la ve solo el dueño del bot.
- Conectar un PC nuevo con un toque, desde el programa.
- La base de datos guarda cómo va cada PC, cada caso, los errores y lo que pasa (60 días). Sin nombres de pacientes.
- `/version`: la última versión publicada del Extractor y la que tiene cada PC, separados en «Faltan por actualizar» y «Al día». Si a un PC que falta le está corriendo un lote, lo dice.
- Esa información sale **solo** cuando escribes `/version`. El bot ya no manda avisos ni recordatorios de versión nueva.

## Novedades de la v9
- Comandos nuevos: `/errores`, `/caso`, `/pendientes`, `/excel`, `/log` y `/pantalla`.
- Foto de la pantalla cuando un proceso se detiene.
- La contraseña que escribes en el chat ya no queda en el registro de Railway.

## Novedades de la v8
- Al reanudar un lote, ya no queda guardado como «detenido» en Neon.
- La clave con que el Extractor se conecta al bot ya no se guarda en Neon.
- Incluye `/renombrar` (v7).

## Para quien modifique el código
Todo está en `app.py`. La instalación y las variables están en `README.md`. Pruebas: `python -m unittest discover -s tests -v`.
