# Manual de usuario: bot del Extractor de Documentos Digitales (v10)

## Qué es
Un bot de Telegram que te avisa cómo van los lotes del Extractor en cada PC. También puede detenerlos o reanudarlos a distancia.

## Primer uso
1. Abre el bot en Telegram y escribe `/start`.
2. Escribe la **contraseña** del bot (la misma de las órdenes). Se pide una sola vez y el bot borra tu mensaje.
3. Listo: desde ahí te llegan los avisos.

Quienes ya estaban en el bot siguen igual, no tienen que escribirla.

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
1. En ese PC abre el Extractor (v1.6.2 o más nuevo). La ventana sale sola: escribe el nombre del PC, una clave de 4 números y pulsa **Guardar**.
2. Listo, queda conectado. No hay que permitir nada.
3. A los administradores les llega «SNET082 · PC RECEPCION se conectó», con un botón **❌ Quitar** por si no lo reconocen.

**Quitar un PC:** toca **❌ Quitar** y confirma. Deja de aparecer en el bot. Si quiere volver, el bot te pregunta primero.

**Cuándo sí pregunta («Permitir» / «No permitir»):** solo si el nombre o el equipo ya son de otro PC, o si antes lo quitaste. Así nadie se hace pasar por un PC que ya existe. Vence en 10 minutos.

El **ID** es el nombre de Windows del equipo (`SNET035`). No se puede repetir: si dos equipos traen el mismo, el bot te avisa y no mezcla sus datos. También sirve para buscar: `/pantalla snet035`, `/errores snet035`.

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
Le llegan a todos los que están en el bot.

| Pasa esto | Qué llega |
|---|---|
| Un proceso empieza, termina, o se borró el progreso | El aviso |
| Alguien pulsó Detener | El aviso, con el botón **📷 Ver la pantalla** (pide la clave) |
| Un proceso **se detiene solo** por un error | El aviso y la **foto de la pantalla**, sin pedir clave |
| Lleva **20 minutos sin terminar ningún caso** | La **foto de la pantalla**, sin pedir clave |
| 30 minutos después sigue igual | Un aviso más, sin foto, con el botón **📷 Ver la pantalla** (pide la clave). No insiste más |
| Vuelve a terminar casos | «✅ PC-DANIELA siguió trabajando, ya va en 101 de 240» |
| Se atasca otra vez más adelante | Empieza de nuevo por la foto |
| Se actualizó con un proceso en marcha | «🔄 PC-DANIELA se actualizó y siguió donde iba» |

- Si el PC está apagado, suspendido, sin internet, bloqueado o con una versión anterior a la v1.6.0, llega el aviso **sin foto** y dice por qué.
- La foto puede traer datos de pacientes: no la reenvíes.
- Se apaga en cada PC: Extractor → *Opciones avanzadas* → «Foto a Telegram si se detiene solo o se atasca».
- También avisa cuando se conecta un PC nuevo y cuando se renueva o vence la sesión.

**PC privado (solo para un PC que aún no tiene clave):** su pantalla se puede reservar para el dueño del bot al usar `/pantalla`. Se configura en Railway: `PC_PRIVADO` = nombre o ID del PC. Las fotos automáticas sí llegan a todos.

## Qué guarda
Los lotes, el historial, los PC, las órdenes y quiénes reciben avisos. Todo queda en Neon, en el esquema `extractor`. No guarda claves que se puedan leer: de cada una solo queda una huella.

## Problemas frecuentes
| Pasa esto | Haz esto |
|---|---|
| El bot tarda en contestar | Estaba dormido por ahorro. Espera unos segundos y repite el mensaje. |
| No aparece un PC | Revisa que el Extractor esté abierto y tenga configurada la conexión con el bot. |
| Dice que un PC está atascado | Mira la foto o ve a ese PC. Cuando siga, el bot avisa. |
| A alguien nuevo le pide contraseña | Es normal: es para que los datos no le lleguen a cualquiera. Dale la contraseña del bot. |
| Una orden no se cumplió | El Extractor de ese PC debe estar abierto y con la sesión iniciada. |

## Novedades de la v10
- Cada PC tiene su propia clave de 4 números para ver su pantalla.
- Un PC nuevo queda conectado de una vez, sin «Permitir», y se puede quitar con un botón.
- Foto automática cuando un proceso se detiene solo o se atasca, y aviso cuando sigue.
- Quien entra por primera vez al bot escribe la contraseña una sola vez.
- PC privado: la pantalla de un PC sin clave la ve solo el dueño del bot.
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
