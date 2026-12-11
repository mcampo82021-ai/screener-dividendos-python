# Screener de dividendos en Python

> **English summary.** A reduced, public version of the dividend screener behind the *Taladro de Dividendos* method. It covers three layers: **Base** (dividend ETFs), **Motor** (stocks with growing dividends, priced with a dividend discount model) and **Impulsor** (REITs and income ETFs). It ranks candidates with a transparent 100-point score built only from public data (Yahoo Finance through `yfinance`, plus SEC EDGAR as a fallback for ROE). It is an educational project and gives no investment advice.

Proyecto educativo. No es asesoría financiera ni recomendación de compra o venta.

## Qué hace

Ordena candidatos para analizar en las tres capas del método del Taladro de Dividendos. Ninguna salida es una orden de compra.

| Script | Capa | Qué entrega |
| --- | --- | --- |
| `taladro_screener.py` | Motor: acciones con dividendo creciente | Filtro de descubrimiento (nivel 1), filtro mínimo de compra (`BUY_GATE`), precio máximo por descuento de dividendos (DDRM), semáforo, prueba de sensibilidad y puntaje /100 |
| `etf_base_screener.py` | Base: ETFs de dividendo | Filtros de entrada y puntaje /100 por rendimiento, renta, riesgo, coste, historial y eficiencia |
| `impulsor_screener.py` | Impulsor: REITs y ETFs de renta | Puntaje /100 de la renta y su riesgo, filtro mínimo de compra para REITs con el criterio de deuda en dos tramos |

### El precio máximo (capa Motor)

```
D0  = dividendos regulares de los últimos 12 meses
g   = el menor entre el CAGR del dividendo a 5 años y ROE × (1 − payout), con tope de 7%
r   = 9%
Precio máximo = D0 × (1 + g) / (r − g)
```

El semáforo compara el precio con ese máximo:
- **Descuento:** el precio es menor o igual al 80% del máximo.
- **Margen estrecho:** el precio está bajo el máximo, con un margen menor.
- **Caro:** el precio supera el máximo.
- **Sin datos:** falta algún dato para calcularlo.

La prueba de sensibilidad recalcula el máximo con g un punto menor. Si el máximo cae más de un tercio, el resultado se marca como frágil.

## Instalación

Requisitos: Python 3.14 (es la versión probada) y conexión a internet.

```bash
git clone https://github.com/mcampo82021-ai/screener-dividendos-python.git
cd screener-dividendos-python

python3.14 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

La SEC exige que cada consulta lleve un User-Agent con un nombre y un correo de contacto. El screener lo lee de una variable de entorno y no trae ningún valor por defecto:

```bash
export SEC_USER_AGENT="Tu Nombre tu-correo@ejemplo.com"
```

Sin esa variable el screener funciona igual. Solo deja en N/D el ROE de respaldo que se pide a la SEC cuando Yahoo no lo entrega.

## Uso

```bash
# Capa Motor
python taladro_screener.py                 # lista corta de ejemplo: JNJ, PG, KO, PEP, TXN
python taladro_screener.py MSFT ADP        # tus tickers
python taladro_screener.py --sp500         # todo el S&P 500, desde Wikipedia (tarda varios minutos)

# Capa Base
python etf_base_screener.py                # ejemplo: SCHD, VYM, DGRO, VIG, HDV
python etf_base_screener.py SCHD VYM       # tus tickers

# Capa Impulsor
python impulsor_screener.py                # REITs de ejemplo: O y NNN
```

**Dónde quedan los resultados:**
- Motor: `output/motor_AAAAMMDD/` (CSV y Excel).
- Base: `output/etf_base/`.
- Impulsor: `output/impulsor/`.

Las descargas se guardan por día en `cache/`. Puedes cambiar ambas carpetas con las variables `TALADRO_OUTPUT_DIR` y `TALADRO_CACHE_DIR`.

**Ejemplo de salida:** `ejemplo/muestra_motor_5_tickers.csv` tiene la capa Motor con los 5 tickers de ejemplo, generada el 11-dic-2026. Son datos de ese día: sirven para ver el formato, no para decidir nada.

### Pruebas

```bash
python test_filtro_deuda_reit.py           # criterio de deuda de REITs, sin red
python test_ficha_incompleta_impulsor.py   # puntaje de REITs con una ficha incompleta, sin red
```

### Fichas manuales del Impulsor

Yahoo Finance no entrega AFFO, ocupación, deuda a tasa fija, vencimientos, calificación crediticia ni la estrategia de opciones de un ETF. Por eso el Impulsor usa una ficha por ticker:

- **REITs (`REIT_REF`):** trae 2 fichas de ejemplo, O y NNN, con datos del segundo y tercer trimestre de 2026. Los datos de deuda de esas fichas tienen su fuente, URL y página en `FUENTES_DEUDA_REIT`.
- **ETFs de renta (`ETF_RENTA_REF`):** viene vacía. Para usarla, copia `PLANTILLA_ETF_RENTA`, complétala con el prospecto del fondo y agrega el ticker a `ETF_RENTA`.

Un ticker sin ficha no se puntúa. Así se evita que un dato ausente reciba puntos por defecto.

## Umbrales

Todos los filtros, tramos y puntajes están publicados, explicados uno por uno, en **[sentidoinversor.com/umbrales-screener/](https://sentidoinversor.com/umbrales-screener/)**. En el código están en `CRITERIOS`, `BUY_GATE` y `CRITERIOS_REIT` (Motor), `CRITERIOS` (Base) y `FILTRO_REIT` (Impulsor), y en las funciones `score_*` y `s_*`.

## Reglas de limpieza de datos

Son cuatro reglas que el screener aplica a los datos de Yahoo antes de calcular nada.

1. **Aumento real del dividendo.** Un año cuenta como aumento solo si el dividendo anual supera al del año anterior en **más de 0,5%**. Un dividendo plano no alarga la racha de años consecutivos. Aplica a la capa Motor (`cagr_anual_y_racha`).
2. **Pagos especiales.** Un pago que supera **2 veces la mediana de los 8 pagos vecinos** (4 antes y 4 después) se considera extraordinario y no entra en D0 ni en el crecimiento (`marcar_especiales`).
   - En el historial se compara el monto anualizado, es decir, el pago multiplicado por el número de pagos de su año.
   - Así no se borran los dividendos de una empresa que pasó de pagar una vez al año a pagar cada trimestre.
   - Aplica a la capa Motor. Base e Impulsor trabajan con las distribuciones tal como las entrega Yahoo.
3. **Ventana de 12 meses.** Los últimos 12 meses se miden en una ventana de **345 días** que termina en el último pago, no en el día de la corrida.
   - Si la empresa paga cada trimestre, D0 son siempre sus 4 últimos pagos.
   - Si el número de pagos en la ventana no es 1, 2, 4, 12, 13 o 52, el screener lo marca para revisarlo.
   - La regla es la misma en las tres capas.
4. **Crecimiento creíble.** Un CAGR anual de dividendos por encima de **±50%**, o calculado con menos de 2 años completos, se marca como no confiable y no se puntúa. Suele venir de un error en los datos o de un pago especial que no se detectó. Aplica a las tres capas.

## Limitaciones

- **Datos con retraso y sin garantía.** Yahoo Finance y la SEC pueden traer datos atrasados, incompletos o con errores. `yfinance` no es una API oficial y puede dejar de funcionar si Yahoo cambia su sitio. Verifica cada cifra en el informe de la empresa antes de usarla.
- **D0 por fecha ex-dividendo.** El screener toma los dividendos solo de `yfinance`, que fecha cada pago por su fecha ex-dividendo y no por la fecha en que se cobra. Cerca de un pago, D0 puede incluir un dividendo que todavía no se ha cobrado.
- **Aproximaciones en REITs y BDCs.** En la capa Motor, el payout de REITs y BDCs se aproxima con el payout sobre EPS, porque Yahoo no publica AFFO ni NII. La capa Impulsor usa el AFFO de la ficha manual.
- **El foso es un indicador, no un juicio.** La columna «calidad (proxy)» resume ROIC, margen bruto, ROA y sector en un momento dado. No confirma una ventaja competitiva duradera.
- **Años de aumento del dividendo:** se cuentan solo con el historial que entrega Yahoo y pueden subestimar rachas largas de empresas con décadas de aumentos.
- **Las fichas manuales envejecen.** Los datos de REIT_REF se actualizan cada trimestre. Los de este repositorio son del segundo y tercer trimestre de 2026.
- **Puntaje no es recomendación.** Un puntaje alto dice que el activo merece análisis, no que haya que comprarlo.

## Autora

Martha Campo · [sentidoinversor.com](https://sentidoinversor.com) · contacto@sentidoinversor.com

© 2026 Martha Campo. Todos los derechos reservados.
