# Guía de uso

English version: [User guide](usage.md).

Todo se queda en tu ordenador. Fiskal no tiene cuenta de usuario y no envía
nada a ningún sitio.

1. [Antes de empezar](#1-antes-de-empezar)
2. [Instalar y arrancar](#2-instalar-y-arrancar)
3. [Crear una cuenta](#3-crear-una-cuenta)
4. [Centros de coste y categorías](#4-centros-de-coste-y-categorías)
5. [Rutina mensual](#5-rutina-mensual)
6. [Informes](#6-informes)
7. [Cargos recurrentes y cargos dobles](#7-cargos-recurrentes-y-cargos-dobles)
8. [Movimientos manuales, plantillas, efectivo](#8-movimientos-manuales-plantillas-efectivo)
9. [Ajustes y copia de seguridad](#9-ajustes-y-copia-de-seguridad)
10. [Preguntas](#10-preguntas)
11. [Problemas](#11-problemas)

## 1. Antes de empezar

Necesitas un extracto de tu banco. Fiskal lee dos formatos:

- **Openbank**: la exportación de movimientos del portal web (`.xls`, `.html`
  o `.htm`). No la abras para volver a guardarla; se estropea. La exportación
  tiene como máximo 1000 movimientos: si tu cuenta tiene mucha actividad,
  exporta periodos más cortos.
- **Revolut**: el CSV que la web de Revolut produce al elegir **Excel** para
  un periodo. En Revolut, abre el extracto de la cuenta, elige el periodo y
  elige la descarga **Excel**; no abras y vuelvas a guardar el CSV. Fiskal lee
  la exportación en español.

- **Movimiento**: una línea del extracto.
- **Pendiente**: sin revisar. **Validado**: revisado y aceptado.
- **Centro de coste**: a quién o a qué pertenece (tú, el hogar, un piso).
- **Categoría**: qué tipo es (alquiler, alimentación).

## 2. Instalar y arrancar

1. Instala git, Python 3.12+ y uv, y luego descarga e instala Fiskal. Sigue la
   [instalación](installation.es.md).
2. En una terminal, en la carpeta `fiskal`, ejecuta:

   ```bash
   uv run streamlit run src/fiskal/ui/launcher.py
   ```

3. El navegador abre Fiskal. Si no, abre tú la dirección:
   normalmente `http://localhost:8501`. Si ese puerto está ocupado, Streamlit
   usa el siguiente libre (8502 en adelante) y también abre el navegador.

Deja la terminal abierta mientras trabajas. Para parar, pulsa `Ctrl+C` en ella.

La barra lateral tiene un selector de **Idioma** (English o Español). Se
recuerda.

**Tu perfil** es un archivo con todos tus datos. Fiskal lo crea en el primer
arranque, en tu carpeta personal: `.local/share/Fiskal/default/fiskal.db`. Mira
el [directorio de perfil local](profile-directory.md) (en inglés).

## 3. Crear una cuenta

1. Abre **Importar** y luego **Cuentas y titulares**.
2. Escribe el **Nombre de la cuenta**. La **Moneda** es `EUR`; cámbiala si hace
   falta.
3. Opcional: **Últimos cuatro dígitos** y **Titulares** (añade antes uno con
   **Añadir titular**).
4. Pulsa **Crear cuenta**.

## 4. Centros de coste y categorías

Cada movimiento tiene un centro de coste y una categoría. Fiskal trae los
centros de coste **Personal** y **Hogar** y una lista de categorías. Basta para
empezar.

Para añadir un centro de coste, por ejemplo un piso alquilado:

1. **Ajustes** → **Centros de coste** → **+ Crear centro de coste**.
2. Escribe un **Nombre** y pulsa **Crear centro de coste**.

Las categorías funcionan igual en **Categorías**. Elige el **Tipo** (*Gasto* o
*Ingreso*). Una categoría de ingreso necesita también un **Origen del
ingreso**.

Ejemplos:

- Dentista, 60,00: *Personal* + *Salud*.
- Factura de luz compartida: *Hogar* + *Servicios*.
- Alquiler que cobras de un piso: *Piso A* + *Ingresos por alquiler*.

Un elemento que siguen usando movimientos, reglas, plantillas o valores por
defecto de cuentas no se puede eliminar. Cambia los movimientos en
**Movimientos** (los importados validados a mano y los emparejados están
bloqueados allí), las reglas en **Ajustes** → **Reglas** y las plantillas en
**Ajustes** → **Plantillas** (se pueden editar, no eliminar). Los valores por
defecto de cuentas aún no se pueden cambiar en la aplicación.

Tampoco se puede desactivar un elemento que asigna una regla activa o el valor
por defecto de una cuenta activa.

## 5. Rutina mensual

### Resumen rápido de Inicio

**Inicio** muestra un resumen rápido sobre los enlaces: un gráfico circular de
tus gastos (netos de reembolsos) por **Categoría** o **Centro de coste**, y un
gráfico de **Balance** de ingresos menos gastos por mes, con barras verdes
cuando los ingresos superan a los gastos y rojas en caso contrario. Elige
**Lo que va de año** (de enero a hoy) o **El mes pasado** (solo el mes
anterior); ambos gráficos siguen el periodo elegido. Las categorías o centros de
coste cuyos reembolsos superan a sus gastos se listan bajo el gráfico circular
en lugar de dibujarse. Las cifras siguen las mismas reglas que Informes: solo
movimientos validados, los reembolsos restan de su categoría y los ahorros, las
inversiones y las transferencias internas quedan fuera.

### Importar un extracto

1. Abre **Importar**.
2. Elige la **Cuenta**.
3. Elige el **Banco** (Openbank o Revolut).
4. Añade el archivo en **Archivo bancario**.
5. Pulsa **Importar extracto**.

El **Resumen de la importación** muestra lo añadido. Lee los **Avisos** si
salen. **Aún pendientes** es lo que debes revisar ahora. Importar un archivo
dos veces es seguro; nada se duplica. En Revolut, las filas en una moneda
distinta del EUR rechazan el archivo, y la cuenta también debe estar en EUR; las
filas no completadas, con un producto distinto del habitual o con un tipo no
reconocido se omiten y se avisan.

Una recarga de Revolut cuenta como ingreso hasta que importas la cuenta que la
pagó y confirmas el par en **Validar**; entonces es una transferencia interna.
Una recarga con comisión puede no proponerse como par, porque la comisión cambia
su importe y ya no coincide con el cargo de la tarjeta.

Un reembolso de tarjeta de Revolut se importa con el tipo reembolso, y Fiskal
conserva ese tipo que dio el banco: reclasificar, desemparejar o revertir lo
restaura en lugar de volver a convertirlo en ingreso. Una regla que crees o una
validación manual pueden cambiarlo a propósito; tu historial ya no lo hace.
**Validar** también propone el tipo reembolso, tanto en un movimiento como en
un grupo.

Tu historial solo aprende entre movimientos del mismo sentido: entradas de
entradas y salidas de salidas. Así, un reembolso nunca cambia lo que se propone
para la próxima compra en esa tienda, y el primer reembolso de una tienda llega
sin categoría propuesta.

Para deshacer: **Revertir una importación** → elígela. Verás cuántos
movimientos se borrarán, cuántos ya están validados y cuántos están emparejados
como transferencias internas. Marca la confirmación y pulsa **Revertir
importación**. Las reglas que creaste se conservan; un movimiento emparejado que
sigue en otra importación vuelve a **Validar**. Un mes cerrado bloquea la
reversión hasta que lo reabras.

### Validar

Abre **Validar**.

Primero van las **Propuestas de transferencia interna** (dinero movido entre tus
cuentas). Pulsa **Confirmar par** si los dos movimientos son tuyos, o
**Rechazar**.

Después, cada movimiento pendiente muestra un **Tipo**, una **Categoría** y un
**Centro de coste** propuestos:

1. Corrige lo que esté mal. Elige una categoría si no hay ninguna.
2. Pulsa **Validar**.

Los siguientes 25 movimientos aparecen según avanzas. Una confirmación breve
aparece en una esquina de la pantalla y desaparece sola; los errores y avisos se
quedan en la página.

**Ahorra tiempo con una regla.** Marca **Crear regla a partir de esta
corrección** y revisa el **Patrón de la regla** (un texto corto, como el nombre
de una tienda). Fiskal valida los demás movimientos pendientes que lo
contienen, y las próximas importaciones también.

Una regla solo se aplica a movimientos de su propio sentido: una regla de gasto
se aplica a salidas de dinero, una de ingreso o reembolso a entradas, y una de
ahorro a cualquiera de los dos. Una regla creada desde un reembolso nunca
clasifica compras posteriores de la misma tienda, y al revés. Si el tipo que
eliges no coincide con el sentido del movimiento, Fiskal valida el movimiento
pero no crea la regla, y te avisa.

**Muchos a la vez.** Pon **Vista** en **Por concepto (guiado)**. Los
movimientos con la misma descripción se agrupan. Elige tipo, categoría y centro
de coste y pulsa **Clasificar el grupo**. Si un aviso dice que los importes
difieren mucho, desmarca **Crear también una regla para esta descripción**.
¿Error? **Grupos validados recientemente** → **Devolver grupo a pendiente**.

### Revisar tus movimientos

**Movimientos** lista todo. Escribe en **Buscar** para encontrar un
movimiento. Abre **Búsqueda avanzada** para el resto de filtros (**Periodo**,
**Cuenta**, **Categoría**, **Estado**); una nota sobre ella indica cuántos
están activos. Los totales sobre la tabla cubren todo el resultado. Solo se
listan los 500 últimos.

- El estado **Validado por regla** muestra lo que aceptaron tus reglas. Para
  corregir uno, usa **Devolver a la cola**.
- Para añadir una nota: **Editar un movimiento** → elígelo → **Nota** →
  guardar. Los importes y fechas del banco no cambian.
- ¿Validado por error? En **Editar un movimiento**, cambia el tipo, la
  categoría o el centro de coste, marca la casilla que confirma el cambio y
  guarda. Solo cambia ese movimiento. En un mes cerrado, reábrelo antes.

### Cerrar el mes

1. Abre **Cierre de mes**. Se abre en el mes abierto más antiguo; elige otro
   **Mes** si hace falta.
2. Pulsa **Cerrar mes**. No debe haber movimientos pendientes.

Un mes cerrado rechaza importaciones. Para cambiarlo: **Reabrir mes**. El
**Historial** registra cada cierre y reapertura.

## 6. Informes

Abre **Informes**: **Resumen anual**, **Vista por centro de coste** y **Vista
de ingresos**. Los filtros de cuenta, categoría y centro de coste valen para las
tres.

**Vista** tiene dos opciones:

- **Caja**: cada movimiento en su fecha de pago.
- **Coste real**: los gastos que cubren varios meses se reparten por igual. Un
  seguro anual de 120,00 muestra 10,00 al mes.

Se dejan fuera los movimientos pendientes, sin clasificar, las transferencias
internas y los gastos de la cuenta en efectivo (sección 8); la página dice
cuántos. Cada vista tiene su propio botón **Descargar … (CSV)** que guarda su
tabla para una hoja de cálculo.

## 7. Cargos recurrentes y cargos dobles

Abre **Cargos recurrentes**.

Fiskal **propone** los gastos que se repiten (mensual, trimestral, anual) con un
importe parecido. Cada propuesta muestra el último cargo y la última subida. Abre
**Fechas de los cargos** bajo una propuesta para ver la fecha de cada cargo (y su
importe cuando no son iguales), y así encontrarlos en **Movimientos**.

- **Sí, es recurrente**: confirmas que es un cargo recurrente. Si luego sube el
  precio, verás un aviso (**Entendido** lo quita).
- **No es recurrente**: no es un cargo recurrente y se oculta. **Proponer de
  nuevo** lo recupera.

Ningún botón cambia, valida ni borra movimientos. Confirmar o descartar un
cargo se aplica a todas las entradas de la misma contraparte.

**Inicio** muestra cuántas propuestas esperan revisión. Un cargo mensual
necesita al menos tres cargos para detectarse. Para cambiarlo, mira **Ajustes**
→ **Cargos recurrentes**.

**Posibles cargos dobles** lista gastos con la misma descripción y el mismo
importe exacto, en la misma cuenta, con 3 días o menos entre ellos; cada alerta
muestra ambos movimientos. Un pago mensual separado por un mes no se marca.
Comprueba tu recibo. Algunas alertas son falsas. **Descartar** oculta una;
**Mostrar de nuevo** la recupera.

## 8. Movimientos manuales, plantillas, efectivo

**Cuenta en efectivo.** Sirve para anotar el efectivo que gastas y ver en qué
se fue el dinero que sacaste. Nunca recibe un extracto y queda fuera de los
saldos y de sus comprobaciones. Crea una cuenta (sección 3) y marca **Cuenta
en efectivo (sin importación bancaria)**; después añade los gastos como
movimientos manuales.

El efectivo se cuenta una sola vez. La retirada de efectivo del banco es el
gasto (categoría *Varios*); si no quieres que cuente como gasto, pon su **Tipo**
en *Ahorro / inversión*. Los gastos de la cuenta en efectivo son solo para que
los veas y filtres: los informes no los suman y indican cuántos han dejado
fuera. Los ingresos de la cuenta en efectivo cuentan como ingresos.

**Movimiento manual** (uno que no está en ningún extracto):

1. **Movimientos** → **Nuevo movimiento manual**.
2. Rellena **Cuenta**, **Fecha**, **Descripción**, **Importe**. Los gastos son
   negativos (`-2.50`); los ingresos, positivos.
3. Elige **Tipo**, **Categoría**, **Centro de coste**.
4. Pulsa **Crear movimiento**.

Ante un aviso de posible duplicado, marca **Lo entiendo y quiero guardar de
todos modos** y pulsa **Aplicar de todos modos**. Para cambiar o eliminar un
movimiento: **Editar un movimiento**.

**Plantilla** (el mismo movimiento cada mes, que no está en el banco):

1. **Ajustes** → **Plantillas** → **+ Crear plantilla**.
2. Rellena los campos, el **Día del mes** y el **Mes inicial**.
3. Pulsa **Crear plantilla**.

Se crean los meses desde el mes inicial hasta hoy, y uno más cada mes. No uses
nunca una plantilla para algo que está en tu extracto.

## 9. Ajustes y copia de seguridad

**Ajustes** tiene seis secciones: **Centros de coste**, **Categorías**,
**Reglas**, **Plantillas**, **Cargos recurrentes**, **Copia de seguridad**. En
**Reglas** puedes editar, desactivar o eliminar reglas; las nuevas salen de
**Validar**.

**Haz una copia de tus datos:**

1. **Ajustes** → **Copia de seguridad**.
2. Pulsa **Descargar copia de seguridad**.
3. El navegador suele guardarlo en **Descargas** sin preguntar; la página
   muestra el nombre del archivo. Muévelo a un sitio seguro, como un disco
   externo.

Hazla tras cada rutina mensual. El archivo contiene todos tus datos
financieros; mantenlo privado. Fiskal todavía no restaura copias; guárdala
igualmente.

## 10. Preguntas

**¿Se envían mis datos a algún sitio?** No.

**¿Puedo importar un archivo dos veces?** Sí. Nada se duplica.

**¿Puedo usar otro banco?** Fiskal lee exportaciones de Openbank y Revolut.
Habrá más bancos.

**¿Puedo editar un importe o una fecha importados?** No. Puedes editar la nota,
el tipo, la categoría y el centro de coste.

**He validado mal.** Si fue una regla: **Devolver a la cola**. Si fue un grupo:
**Devolver grupo a pendiente**. Un movimiento suelto: **Editar un movimiento**,
cambia su clasificación y confirma.

**¿Por qué no se cierra mi mes?** Tiene movimientos pendientes.

**¿Por qué falta un movimiento en un informe?** Los informes omiten los
pendientes, los sin clasificar y las transferencias.

**¿Por qué mi categoría no sale en español?** Los nombres que escribes nunca se
traducen.

## 11. Problemas

| Problema | Qué hacer |
|---|---|
| `uv: command not found` | Instala uv: [instalación](installation.es.md). |
| El navegador no muestra nada | Abre `http://localhost:8501`. Si ese puerto estaba ocupado al arrancar Fiskal, prueba con `8502` en adelante. Si cerraste la pestaña y no la encuentras, pulsa `Ctrl+C` en la terminal y arranca Fiskal otra vez. |
| Subida rechazada o error al importar | Usa el archivo original del banco (Openbank `.xls`/`.html` o Revolut `.csv`). No lo vuelvas a guardar. |
| Revolut omite filas al importar | Los **Avisos** del resumen las listan (no completadas, producto inusual o tipo no reconocido). Solo se importan las filas completadas en EUR. |
| «añade movimientos a los meses cerrados» | **Cierre de mes** → **Reabrir mes**, importa y vuelve a cerrar. |
| «Crea una cuenta arriba…» | Crea primero una cuenta (sección 3). |
| «Elige una categoría antes de confirmar.» | Elige una categoría y pulsa **Validar**. |
| Error de importe en **Crear movimiento** | Los gastos son negativos (`-30.00`), los ingresos positivos. |
| Todo está en inglés | Cambia el **Idioma** en la barra lateral. |
| La página parece atascada | Recarga la pestaña. Lo guardado está a salvo. |

¿Algo que no está aquí? Infórmalo en <https://github.com/Ibizus/fiskal/issues>
sin extractos reales ni capturas de tus finanzas.

Mira también la [prueba de usabilidad](usability-test.md) (en inglés) y el
[glosario](../GLOSSARY.md) (en inglés).
