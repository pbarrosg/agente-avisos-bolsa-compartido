# Tu agente de avisos de bolsa

Vigila unas 50 acciones y fondos cotizados y 4 criptomonedas, y te avisa al móvil de posibles compras y ventas, destacando
las muy claras. También prueba sus propias señales con 10.000 € **ficticios**. Es gratis y sirve para cualquier bróker:
**Trade Republic, Coinbase, Trading 212**… **Nunca toca tu dinero**: si quieres comprar o vender de verdad, lo haces tú en tu app.

> Es una herramienta automática, no un consejo de inversión. Está en pruebas y no ha demostrado que gane dinero.
> Una acción que ha caído mucho puede seguir cayendo. Con las criptos el riesgo es mayor: en su histórico, estas señales
> no han mostrado una ventaja clara.

## Ponlo en marcha (unos 15 minutos, mejor desde un ordenador)

**1. Crea tu copia.** Entra en [GitHub](https://github.com/signup) y crea una cuenta gratuita si no tienes.
En esta página pulsa el botón verde **Use this template → Create a new repository**. Ponle un nombre, marca
**Private** y pulsa **Create repository**. A partir de aquí, trabaja siempre en *tu* copia.

**2. Prepara el móvil.** Instala la app **ntfy** (Google Play o App Store). Pulsa **+** e inventa un nombre de canal
largo y difícil de adivinar, por ejemplo `bolsa-` seguido de 12 letras y números al azar. Quien conozca ese nombre
puede leer tus avisos, así que no lo compartas.

**3. Dile a tu copia cuál es tu canal.** En tu repositorio: **Settings → Secrets and variables → Actions →
New repository secret**. En *Name* escribe `NTFY_TOPIC`; en *Secret*, el nombre de tu canal. Pulsa **Add secret**.

**4. Pruébalo.** Pestaña **Actions → Agente de alertas → Run workflow**, marca *Solo enviar una notificación de
prueba* y pulsa el botón verde. En un par de minutos te llegará al móvil.

Ya está. Funciona solo cada media hora, de lunes a viernes, con las bolsas abiertas; las criptos, también de noche y en
fin de semana, con menos frecuencia. El primer día recibirás un aviso largo
con todo lo que ya había caído; después, solo las novedades y algún recordatorio.

**Comprueba al día siguiente** que en la pestaña *Actions* hay ejecuciones nuevas. Si no hay ninguna, mira
«No se ejecuta solo», más abajo.

## Tu cartera de prueba

Trade Republic y Coinbase no ofrecen una cuenta de práctica para particulares, así que el agente lleva la suya. No tienes que abrir nada.

- Empieza con 10.000 € ficticios y compra unos 200 € (o 200 dólares) en cada señal nueva. No compra si hay una alerta roja.
- Vende cuando una compra llega a su límite de pérdidas o a su objetivo de ganancias.
- **Cobra comisiones genéricas** en cada compra y venta, para que el resultado no salga mejor de la cuenta. Son orientativas:

| | Por operación | Del importe | Si no cotiza en euros |
|---|---|---|---|
| Acciones y fondos | 1 € | 0,1 % | 0,25 % más |
| Criptomonedas | 0 € | 1 % | – |

Pon las de tu bróker en `comisiones`, al final de `config.yaml`. Los impuestos no se tienen en cuenta.

Cada viernes por la noche te llega un resumen. Para verlo cuando quieras: *Actions → Resumen de mi cartera simulada → Run workflow*.
Para empezar de cero, borra el archivo `state/cartera_simulada.json`.

## Usarlo con tu bróker

| Bróker | Para encontrar el valor del aviso |
|---|---|
| **Trade Republic** | Copia el **ISIN** que viene en el aviso y pégalo en el buscador de la app |
| **Coinbase** | Solo criptos: búscalas por sus siglas (BTC, ETH, SOL, XRP) |
| **Trading 212** | Busca las siglas que aparecen entre corchetes |

No todos los brókers tienen todos los valores, y el precio puede variar un poco. El ISIN identifica la empresa, así que en Trade Republic
puedes ver el precio en euros aunque el aviso lo dé en dólares.

**Avisos de venta de tus compras reales.** El agente no ve tu cuenta. Si compras algo, apúntalo en `mis_posiciones`, dentro de
`config.yaml`: valor, cantidad y precio medio **en euros**. Hay un ejemplo preparado. Tu copia tiene que ser **Private**.

## Qué significan los avisos

| Aviso | Significado |
|---|---|
| 🟢 COMPRA | Ha caído bastante. Puede estar barata o puede caer por un buen motivo |
| 🎯 SEÑAL MUY CLARA | Ha caído un 20 % o más desde su máximo del último año **y** su RSI es 30 o menos, sin noticias malas detectadas |
| 🎯 SEÑAL MUY CLARA (criptos) | Igual, pero más exigente: caída del 40 % o más y RSI de 25 o menos |
| 🔴 VENTA | Una compra tuya o de la cartera simulada ha llegado a su límite de pérdidas o a su objetivo de ganancias |
| 🎯 VENTA MUY CLARA | Límite de pérdidas **y** noticia mala, u objetivo de ganancias **y** RSI de 70 o más |
| 🧪 dinero ficticio | Lo ha hecho la cartera de prueba. No es una operación real |
| [tu posición] | Se refiere a una compra que apuntaste en `mis_posiciones` |
| ⚠️ ALERTA ROJA | Hay un titular preocupante sobre la empresa. Léelo antes de nada |
| «-22 % desde máximo de 252 sesiones» | Lo que ha bajado desde su precio más alto del último año (252 días de bolsa) |
| RSI14 | Termómetro de 0 a 100. Por debajo de 30, se ha vendido mucho en poco tiempo |
| (recordatorio) | No es nuevo: la señal sigue activa |

## Cambiar tu lista de valores

Abre `config.yaml` y pulsa el lápiz ✏️. Para **quitar** un valor, borra su bloque entero, desde `- symbol:` hasta el
siguiente. Para **añadir** uno, copia un bloque y cambia `symbol` (el código de [Yahoo Finance](https://finance.yahoo.com),
por ejemplo `ITX.MC`) y `name`, y borra las líneas `t212` y `search`. En `drop_from_high`, `value` es el porcentaje de caída que
dispara el aviso. Pulsa **Commit changes**. Si te llega un correo de GitHub diciendo que *Tests* ha fallado, hay un
error en el archivo: deshaz el cambio.

## Si algo falla

- **No llega la prueba:** el nombre del canal en ntfy y en el secreto debe ser idéntico, sin espacios.
- **No se ejecuta solo:** la programación de GitHub a veces se retrasa o no arranca. Alternativa gratuita:
  1. En GitHub: foto de perfil → **Settings → Developer settings → Personal access tokens → Fine-grained tokens →
     Generate new token**. Dale acceso **solo a tu repositorio**, con el permiso **Actions: Read and write**. Cópialo.
  2. En [cron-job.org](https://cron-job.org), crea una tarea cada 30 minutos con la dirección
     `https://api.github.com/repos/TU_USUARIO/TU_REPOSITORIO/actions/workflows/alerts.yml/dispatches`,
     método **POST**, cabeceras `Authorization: Bearer TU_TOKEN` y `Accept: application/vnd.github+json`, y cuerpo
     `{"ref":"main","inputs":{"dry_run":"false"}}`.
  3. El token caduca: apúntate la fecha. No se lo des a nadie.
- **Pararlo:** *Actions → Agente de alertas → ⋯ → Disable workflow*.

## Opcional: cuenta de práctica de Trading 212

La cartera simulada ya sirve para probar. Si además tienes Trading 212 y prefieres su cuenta de práctica, genera **en la
cuenta de práctica** una clave (**Configuración → API**), guárdala en los secretos `T212_DEMO_API_KEY` y
`T212_DEMO_API_SECRET` como en el paso 3 y cambia `mode: "paper"` por `mode: "demo"` en `config.yaml`. Las criptos no
funcionan en ese modo.

No envíes nunca una clave por chat ni la escribas en un archivo. Este agente no necesita ninguna clave de Trade Republic ni de Coinbase:
si alguien te la pide, no se la des.
