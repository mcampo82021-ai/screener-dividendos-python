"""
Screener del Taladro de Dividendos — capa Impulsor (REITs y ETFs de renta)
═══════════════════════════════════════════════════════════════════════════
La pregunta de esta capa es:
  "¿Cuánta renta genera este activo y qué riesgo asumo para obtenerla?"
No es un análisis de crecimiento del dividendo como el de la capa Base.

Precios y distribuciones salen de yfinance. Los datos que yfinance no entrega (AFFO,
ocupación, deuda a tasa fija, vencimientos, calificación crediticia, estrategia de
opciones) se cargan a mano en una ficha por ticker: REIT_REF y ETF_RENTA_REF.
Este repositorio trae 2 fichas de REIT de ejemplo con su fuente; los ETFs de renta
traen solo la plantilla vacía (PLANTILLA_ETF_RENTA). Un ticker sin ficha no se puntúa.

Proyecto educativo. No es asesoría financiera ni recomendación de compra o venta.
"""

import yfinance as yf
import sys, os
import re
import pandas as pd
import numpy as np
from datetime import date, datetime
import warnings
import os

warnings.filterwarnings("ignore")

OUTPUT_DIR = os.environ.get("TALADRO_OUTPUT_DIR", os.path.join(os.path.dirname(__file__), "output", "impulsor"))
os.makedirs(OUTPUT_DIR, exist_ok=True)
HOY        = date.today().strftime("%Y%m%d")
ANO_ACTUAL = date.today().year

# ─────────────────────────────────────────────────────────────
# UNIVERSO
# ─────────────────────────────────────────────────────────────
REITS = ["O", "NNN"]      # ejemplo: un ticker solo se puntúa si tiene ficha en REIT_REF
ETF_RENTA = []            # agrega tickers aquí después de completar su ficha en ETF_RENTA_REF

# ─────────────────────────────────────────────────────────────
# DATOS DE REFERENCIA — no disponibles en yfinance (2 fichas de ejemplo)
# Fuentes: comunicados de resultados y suplementos trimestrales de cada empresa
# (8-K en SEC EDGAR y sitio de relación con inversionistas), 2T26 y 3T26; la fuente
# de cada dato va en su comentario. Los campos de texto (barreras, pricing power,
# gestión, calidad de inquilinos) son una estimación cualitativa del autor.
# Los datos cambian cada trimestre: verifícalos antes de usarlos.
# ─────────────────────────────────────────────────────────────
REIT_REF = {
    "O": {
        "nombre": "Realty Income Corporation",
        "tipo": "Net Lease Retail",
        "sub_sector": "Triple-net lease diversificado",
        "pais": "EE.UU. + Europa",
        "num_propiedades": 15588,   # 8-K 2T26: 15,588 propiedades [27/28-oct-2026]
        "ocupacion_pct": 98.8,
        "wale_anos": 8.6,   # 8-K 2T26: plazo remanente promedio ~8.6 años [27/28-oct-2026]
        "concentracion_top_inquilino_pct": 3.6,   # 7-Eleven
        "top_inquilinos": "7-Eleven, Dollar General, Walgreens, Dollar Tree, FedEx",
        "calidad_inquilinos": "Investment grade >38% — contratos triple-net 10-20 años",
        # FFO / AFFO por acción. ffo_ps sin verificar (dato anterior).
        # Corregido 27-oct-2026: affo_ps antes era 3.24 (el dividendo anualizado, no el AFFO).
        # Fuente: 8-K del 2T26 (o-991q22026.htm) y 8-K del 4T25 (o-991q42025.htm), SEC.
        # AFFO TTM al 30-jun-2026 = 4.28 (año 2025) - 2.11 (1S25) + 2.22 (1S26) = 4.39.
        # Dividendo anualizado al 30-jun-2026: $3.252. Payout 2T26 según la empresa: 74.5%.
        # P/AFFO se recalcula en el screener con el precio del día (price_affo_ttm = None).
        "ffo_ps": 3.88,
        "affo_ps": 4.39,
        "dividendo_anual": 3.252,
        "affo_payout_pct": 74.1,    # 3.252 / 4.39
        "affo_payout_nota": "Payout sobre AFFO TTM (8-K 2T26); la empresa informa 74.5% en el 2T26",
        # Deuda
        "net_debt_ebitda": 5.4,   # Net Debt to Annualized Pro Forma Adjusted EBITDAre, 8-K 2T26 (30-jun-2026) [27/28-oct-2026]
        "interest_coverage": 3.8,
        "deuda_fija_pct": 92,
        "vencimiento_prom_anos": 6.4,
        "rating_credito": "A- (S&P)",
        # Crecimiento
        "affo_cagr_5y_pct": 4.2,
        "same_store_noi_pct": 1.8,
        "anos_div_consecutivos": 32,   # aumentos: suplemento 3T26 p. 4 y 8-K 3T26 "over 32 consecutive years" (piso) [10-nov-2026]
        "anos_crecimiento_div": 32,   # suplemento 3T26 p. 4 "over 32 consecutive years" (piso) [10-nov-2026]
        "recorte_div": False,
        # Valoración
        "price_affo_ttm": None,    # calcular con precio actual
        # Calidad
        "barriers_entrada": "Alta — escala, acceso capital, relaciones inquilinos",
        "pricing_power": "Escaladores CPI integrados en contratos",
        "gestion": "Alta — track record 50+ años, management experimentado",
        "lanzamiento": 1994,
    },
    "NNN": {
        "nombre": "NNN REIT (National Retail Properties)",
        "tipo": "Net Lease Retail",
        "sub_sector": "Triple-net retail freestanding — EE.UU.",
        "pais": "EE.UU.",
        "num_propiedades": 3550,
        "ocupacion_pct": 99.4,
        "wale_anos": 10.1,
        "concentracion_top_inquilino_pct": 5.0,  # 7-Eleven
        "top_inquilinos": "7-Eleven (5%), Sunoco (4%), Mister Car Wash (3%), BJ's Wholesale (3%)",
        "calidad_inquilinos": "Mayoría investment grade o con garantías corporativas",
        "ffo_ps": 3.28,
        "affo_ps": 3.49,   # AFFO TTM 30-jun-2026 = 3.44 (2025) - 1.72 (1S25) + 1.77 (1S26); 8-K 3T25 y 2T26 [27/28-oct-2026]
        "dividendo_anual": 2.48,   # $0.62 trimestral (8-K 2T26) [27/28-oct-2026]
        "affo_payout_pct": 71.1,   # 2.48 / 3.49 [27/28-oct-2026]
        "affo_payout_nota": "Bien cubierto — uno de los mejores del sector net lease",
        "net_debt_ebitda": 5.6,   # Net Debt to annualized EBITDAre al 30-sep-2026, comunicado 3T26 p. 3 (antes 5.7, 2T26) [10-nov-2026]
        "interest_coverage": 4.1,
        "deuda_fija_pct": 95,
        "vencimiento_prom_anos": 12.0,  # estructura de deuda más larga del sector
        "rating_credito": "BBB+ (S&P)",
        "affo_cagr_5y_pct": 2.8,
        "same_store_noi_pct": 1.6,
        "anos_div_consecutivos": 37,   # aumentos: 8-K 2T26 "37th consecutive annual dividend increase" [27/28-oct-2026]
        "anos_crecimiento_div": 37,   # 8-K 2T26 [27/28-oct-2026]
        "recorte_div": False,
        "price_affo_ttm": None,
        "barriers_entrada": "Alta — escala, relaciones inquilinos, acceso capital",
        "pricing_power": "Escaladores CPI en contratos; poder de negociación fuerte",
        "gestion": "Alta — conservadora y disciplinada",
        "lanzamiento": 1984,
    },
}


# Ficha de un ETF de renta. Completa cada campo con el prospecto o la hoja del fondo
# (anota la fuente) y agrega la ficha a ETF_RENTA_REF con su ticker como clave.
PLANTILLA_ETF_RENTA = {
    "nombre": None,
    "proveedor": None,
    "estrategia": None,
    "descripcion": None,
    "pct_opciones": None,               # % de la cartera expuesto a la venta de opciones
    "fuente_distribucion": None,
    "variabilidad_dist": None,
    "expense_ratio": None,              # decimal: 0.0035 = 0,35%
    "tipo_distribucion": None,          # Mensual, Trimestral...
    "participacion_alcista_pct": None,  # % de las subidas del mercado que captura el fondo
    "erosion_capital": None,            # "Baja", "Media", "Alta" o "Muy alta"
    "aum_b": None,                      # activos del fondo en miles de millones de USD
    "lanzamiento": None,
    "roc_pct": None,                    # % de la distribución que es devolución de capital
    "fuente": None,
}

ETF_RENTA_REF = {}

# ─────────────────────────────────────────────────────────────
# FUNCIONES yfinance
# ─────────────────────────────────────────────────────────────

def get_hist(ticker):
    t = yf.Ticker(ticker)
    h = t.history(period="max", auto_adjust=True)
    info = t.info or {}
    return h, info


def precio_actual(hist, info):
    p = info.get("regularMarketPrice") or info.get("previousClose") or info.get("navPrice")
    if not p and len(hist) > 0:
        p = float(hist["Close"].iloc[-1])
    return p or 0


VENTANA_TTM_DIAS = 345                      # ventana de 12 meses anclada en el último pago
PAGOS_ESPERADOS  = {1, 2, 4, 12, 13, 52}    # anual, semestral, trimestral, mensual (+1 extra), semanal


def pagos_ventana_ttm(hist):
    """Pagos de los últimos 12 meses: ventana estricta de 345 días hacia atrás
    desde el último pago. Con '>= último - 1 año' entraba el pago equivalente del
    año anterior (5 trimestrales o 13 mensuales). 345 y no 365 porque la fecha
    ex-dividendo se mueve unos días entre años (SCHD: 24-sep-2025 y 23-sep-2026)."""
    if len(hist) == 0:
        return pd.Series(dtype=float)
    divs = hist["Dividends"]
    divs = divs[divs > 0].copy()
    if len(divs) == 0:
        return divs
    divs.index = pd.to_datetime(divs.index)
    corte = divs.index.max() - pd.Timedelta(days=VENTANA_TTM_DIAS)
    return divs[divs.index > corte]


def div_yield_real(hist, precio):
    """Yield real: suma distribuciones últimos 12 meses / precio actual."""
    if len(hist) == 0 or precio == 0:
        return 0
    return pagos_ventana_ttm(hist).sum() / precio


CAGR_MAX_CREIBLE = 0.50   # CAGR anual de distribuciones por encima de ±50% = dato no confiable


def dividendos_anuales_limpios(hist):
    """Suma de dividendos por año completo, corregida por fechas que cruzan el cambio de año.
    Devuelve (por_ano, descarto_primer_ano).
    - Primer año con menos pagos que el siguiente (año de lanzamiento): se descarta.
    - Frecuencia normal = número de pagos más común en los últimos 6 años completos
      (empate → el mayor).
    - Un año con un pago de más junto a un año con un pago de menos (13 y 11 mensuales,
      5 y 3 trimestrales) significa que una fecha ex-dividendo cruzó el cambio de año:
      ese pago se mueve al año que le corresponde. Un pago de más sin un año vecino que
      lo compense es una distribución extra real y se deja donde está."""
    divs = hist["Dividends"].copy()
    divs.index = pd.to_datetime(divs.index)
    divs = divs[divs > 0]
    divs = divs[divs.index.year < ANO_ACTUAL]
    if len(divs) == 0:
        return pd.Series(dtype=float), False
    ano   = pd.Series(divs.index.year, index=divs.index)
    pagos = ano.value_counts().sort_index()
    descarto = False
    if len(pagos) >= 2 and pagos.iloc[0] < pagos.iloc[1]:
        ano = ano[ano != pagos.index[0]]
        pagos = pagos.iloc[1:]
        descarto = True
    conteo = pagos.iloc[-6:].value_counts()
    normal = int(conteo[conteo == conteo.max()].index.max())
    anos = list(pagos.index)
    for a, b in zip(anos, anos[1:]):
        if b != a + 1:
            continue
        na, nb = int((ano == a).sum()), int((ano == b).sum())
        if na == normal + 1 and nb == normal - 1:
            ano.loc[ano[ano == a].index.max()] = b     # último pago de a pertenece a b
        elif na == normal - 1 and nb == normal + 1:
            ano.loc[ano[ano == b].index.min()] = a     # primer pago de b pertenece a a
    suma = divs.loc[ano.index].groupby(ano.values).sum()
    return suma, descarto


def cagr_div(hist, anos):
    """Retorna (cagr, anos_reales, es_parcial, no_confiable). cagr puede ser None.
    Usa años completos corregidos (dividendos_anuales_limpios). Si el CAGR se apoya
    en menos de 2 años o supera ±50% anual, se marca no confiable y cagr = None."""
    por_ano, _ = dividendos_anuales_limpios(hist)
    por_ano = por_ano[por_ano > 0]
    if len(por_ano) < 2:
        return (None, 0, False, False)
    ano_ini_pedido = ANO_ACTUAL - 1 - anos
    ano_ini = ano_ini_pedido
    if ano_ini < por_ano.index.min():
        ano_ini = por_ano.index.min()
    ano_fin = por_ano.index.max()
    if ano_fin == ano_ini:
        return (None, 0, False, False)
    vi, vf = por_ano.get(ano_ini), por_ano.get(ano_fin)
    if not vi or not vf or vi == 0:
        return (None, 0, False, False)
    n = ano_fin - ano_ini
    es_parcial = (ano_ini > ano_ini_pedido)
    cagr = (vf / vi) ** (1 / n) - 1
    if n < 2 or abs(cagr) > CAGR_MAX_CREIBLE:
        return (None, n, es_parcial, True)
    return (cagr, n, es_parcial, False)


def total_return_cagr(hist, anos):
    if len(hist) < 50:
        return None
    fin = hist.index.max()
    ini = fin - pd.DateOffset(years=anos)
    sub = hist[hist.index >= ini]["Close"]
    if len(sub) < 20 or sub.iloc[0] == 0:
        return None
    n = (sub.index[-1] - sub.index[0]).days / 365.25
    return (sub.iloc[-1] / sub.iloc[0]) ** (1 / n) - 1 if n > 0.5 else None


def max_drawdown(hist):
    if len(hist) < 30:
        return None
    p = hist["Close"]
    peak = p.expanding().max()
    return ((p - peak) / peak).min()


def drawdown_periodo(hist, y1, y2):
    sub = hist[(hist.index.year >= y1) & (hist.index.year <= y2)]["Close"]
    if len(sub) < 10:
        return None
    peak = sub.expanding().max()
    return ((sub - peak) / peak).min()


def price_cagr(hist, anos):
    """CAGR del precio usando history(auto_adjust=True).
    NOTA: con auto_adjust=True, 'Close' ya incorpora ajuste por dividendos y splits.
    Este valor NO representa apreciación limpia del precio; incluye el efecto
    de los dividendos reinvertidos en el ajuste. Usar como proxy de tendencia,
    no como indicador de erosión de capital puro."""
    if len(hist) < 50:
        return None
    h_close = hist["Close"].copy()
    fin = h_close.index.max()
    ini = fin - pd.DateOffset(years=anos)
    sub = h_close[h_close.index >= ini]
    if len(sub) < 20 or sub.iloc[0] == 0:
        return None
    n = (sub.index[-1] - sub.index[0]).days / 365.25
    return (sub.iloc[-1] / sub.iloc[0]) ** (1 / n) - 1 if n > 0.5 else None


def _clase_frecuencia(dias):
    """Pagos por año que corresponden a un intervalo entre pagos (en días)."""
    if dias <= 10:  return 52
    if dias <= 45:  return 12
    if dias <= 135: return 4
    if dias <= 270: return 2
    return 1


def distribucion_mensual_variabilidad(hist):
    """Coeficiente de variación de las distribuciones, pago a pago — mide estabilidad.
    Antes agrupaba por mes calendario: dos pagos en el mismo mes (1-dic y 31-dic)
    se sumaban y el CV se inflaba. Ahora usa cada pago, solo dentro de la frecuencia
    actual: si el fondo pasó de mensual a semanal, no mezcla ambos tamaños de pago."""
    divs = hist["Dividends"].copy()
    divs.index = pd.to_datetime(divs.index)
    divs = divs[divs > 0]
    if len(divs) < 12:
        return None
    gaps   = divs.index.to_series().diff().dt.days.dropna()
    actual = _clase_frecuencia(gaps.iloc[-6:].median())
    clases = [_clase_frecuencia(g) for g in gaps]
    # Retroceder hasta dos intervalos seguidos de otra frecuencia. Un intervalo
    # suelto (una distribución extra de diciembre) no corta la frecuencia actual.
    inicio = 0
    for i in range(len(clases) - 1, 0, -1):
        if clases[i] != actual and clases[i - 1] != actual:
            inicio = i + 1
            break
    pagos = divs.iloc[inicio:]
    if len(pagos) < 6:
        return None
    return pagos.std() / pagos.mean()   # CV — menor es más estable


# ─────────────────────────────────────────────────────────────
# SCORING REITs
# ─────────────────────────────────────────────────────────────

def _rg(ref, key, default):
    """ref.get que también usa el valor por defecto si la clave existe con None.
    Evita el TypeError ('>=' entre None e int) de una ficha con campos pendientes
    en None. Dato ausente = el mismo valor por defecto (0 puntos)."""
    v = ref.get(key)
    return default if v is None else v


def score_seguridad_renta_reit(ref, div_yield):
    """25 pts — seguridad de la renta: AFFO payout, cobertura, deuda, historial."""
    pts = 0
    # AFFO Payout (10 pts) — métrica principal para REITs
    ap = _rg(ref, "affo_payout_pct", 100)
    nota = _rg(ref, "affo_payout_nota", "")
    es_net_lease = "net lease" in _rg(ref, "tipo", "").lower()
    ic = _rg(ref, "interest_coverage", 0)
    affo_cagr = _rg(ref, "affo_cagr_5y_pct", 0)
    # Net lease: payout 95-105% es estructuralmente normal por contratos triple-net,
    # pero solo se acepta si el REIT también tiene cobertura adecuada y AFFO creciente.
    net_lease_excepcion = (es_net_lease and ap <= 105 and ic >= 2.5 and affo_cagr >= 1)
    if net_lease_excepcion:
        pts += 9
    elif ap < 65:
        pts += 10
    elif ap < 75:
        pts += 9
    elif ap < 80:
        pts += 7
    elif ap < 90:
        pts += 5
    elif ap < 100:
        pts += 3
    else:
        pts += 1

    # Interest Coverage (5 pts)
    ic = _rg(ref, "interest_coverage", 0)
    if ic >= 8:
        pts += 5
    elif ic >= 5:
        pts += 4
    elif ic >= 3.5:
        pts += 3
    elif ic >= 2.5:
        pts += 2
    else:
        pts += 0

    # Net Debt/EBITDA (5 pts)
    nde = _rg(ref, "net_debt_ebitda", 99)
    if nde <= 3.5:
        pts += 5
    elif nde <= 5.0:
        pts += 4
    elif nde <= 6.0:
        pts += 3
    elif nde <= 7.5:
        pts += 2
    else:
        pts += 0

    # Historial dividendo (5 pts)
    anos_consec = _rg(ref, "anos_div_consecutivos", 0)
    recorte = _rg(ref, "recorte_div", False)
    if anos_consec >= 25 and not recorte:
        pts += 5
    elif anos_consec >= 15 and not recorte:
        pts += 4
    elif anos_consec >= 10 and not recorte:
        pts += 3
    elif recorte:
        pts += 1
    else:
        pts += 2

    return min(pts, 25)


def score_yield_reit(div_yield):
    """20 pts — yield actual para el Impulsor (objetivo: generar renta).
    Yields > 7% activan alerta de sucker yield (Peters): el mercado puede estar
    descontando un recorte inminente. Se limitan a 15 pts máx para forzar
    verificación de seguridad antes de valorar alto el yield."""
    y = div_yield * 100
    if y > 10.0:
        return 10   # alerta sucker yield extremo — ver flag en output
    elif y > 7.0:
        return 15   # alerta sucker yield — requiere verificación adicional
    elif y >= 6.0:
        return 20
    elif y >= 5.0:
        return 17
    elif y >= 4.0:
        return 14
    elif y >= 3.0:
        return 10
    elif y >= 2.0:
        return 6
    else:
        return 2


def sucker_yield_flag_reit(div_yield):
    """Retorna string de alerta si el yield supera umbrales de riesgo (Peters)."""
    y = div_yield * 100
    if y > 10.0:
        return f"⚠ SUCKER YIELD EXTREMO ({y:.1f}%): yield > 10% casi siempre precede recorte"
    elif y > 7.0:
        return f"⚠ SUCKER YIELD ({y:.1f}%): verificar payout, EPS trend y precio vs 52W"
    return ""


def score_sostenibilidad_reit(ref):
    """20 pts — sostenibilidad: AFFO creciente, deuda fija, vencimientos."""
    pts = 0
    # AFFO CAGR 5Y
    cagr = _rg(ref, "affo_cagr_5y_pct", 0)
    if cagr >= 8:
        pts += 8
    elif cagr >= 5:
        pts += 6
    elif cagr >= 3:
        pts += 4
    elif cagr >= 1:
        pts += 2
    else:
        pts += 0

    # % deuda fija
    fija = _rg(ref, "deuda_fija_pct", 0)
    if fija >= 90:
        pts += 5
    elif fija >= 80:
        pts += 4
    elif fija >= 70:
        pts += 2
    else:
        pts += 0

    # Vencimiento promedio deuda
    venc = _rg(ref, "vencimiento_prom_anos", 0)
    if venc >= 10:
        pts += 5
    elif venc >= 7:
        pts += 4
    elif venc >= 5:
        pts += 3
    elif venc >= 3:
        pts += 1
    else:
        pts += 0

    # Same-store NOI
    ssnoi = _rg(ref, "same_store_noi_pct", 0)
    if ssnoi >= 6:
        pts += 2
    elif ssnoi >= 3:
        pts += 1

    return min(pts, 20)


def score_calidad_reit(ref):
    """15 pts — calidad inmuebles, diversificación inquilinos, poder de fijación."""
    pts = 0
    ocupacion = _rg(ref, "ocupacion_pct", 0)
    if ocupacion >= 98:
        pts += 4
    elif ocupacion >= 95:
        pts += 3
    elif ocupacion >= 90:
        pts += 2
    else:
        pts += 0

    wale = _rg(ref, "wale_anos", 0)
    if wale >= 12:
        pts += 4
    elif wale >= 7:
        pts += 3
    elif wale >= 4:
        pts += 2
    else:
        pts += 1

    conc_top = _rg(ref, "concentracion_top_inquilino_pct", 100)
    if conc_top == 0:      # millones de clientes (self-storage)
        pts += 4
    elif conc_top <= 5:
        pts += 4
    elif conc_top <= 10:
        pts += 3
    elif conc_top <= 20:
        pts += 2
    elif conc_top <= 40:
        pts += 1
    else:
        pts += 0

    # barriers_entrada proviene de texto descriptivo en REIT_REF — es una hipótesis
    # cualitativa, no validación estructural (Dorsey: moat debe ser estructural).
    # Se puntúa como indicación, no como hecho verificado.
    barriers = _rg(ref, "barriers_entrada", "")
    barriers_lower = barriers.lower()
    if "extrema" in barriers_lower:
        pts += 3   # hipótesis: barreras muy altas (sin verificación estructural)
    elif "muy alta" in barriers_lower:
        pts += 3   # hipótesis
    elif "alta" in barriers_lower:
        pts += 2   # hipótesis
    else:
        pts += 1

    return min(pts, 15)


def score_diversificacion_reit(ref):
    """10 pts — diversificación propiedades, inquilinos, geografía."""
    pts = 0
    num_prop = _rg(ref, "num_propiedades", 0)
    if num_prop >= 1000:
        pts += 4
    elif num_prop >= 200:
        pts += 3
    elif num_prop >= 50:
        pts += 2
    else:
        pts += 1

    pais = _rg(ref, "pais", "EE.UU.")
    if "+" in pais and len(pais.split("+")) >= 3:
        pts += 3
    elif "+" in pais:
        pts += 2
    else:
        pts += 1

    conc_top = _rg(ref, "concentracion_top_inquilino_pct", 100)
    if conc_top == 0:
        pts += 3
    elif conc_top <= 5:
        pts += 3
    elif conc_top <= 15:
        pts += 2
    elif conc_top <= 30:
        pts += 1
    else:
        pts += 0

    return min(pts, 10)


def score_valoracion_reit(precio, ref):
    """10 pts — Price/AFFO y rating crediticio."""
    pts = 0
    affo_ps = _rg(ref, "affo_ps", 0)
    if affo_ps > 0 and precio > 0:
        p_affo = precio / affo_ps
        if p_affo <= 12:
            pts += 7
        elif p_affo <= 16:
            pts += 5
        elif p_affo <= 20:
            pts += 3
        elif p_affo <= 25:
            pts += 2
        else:
            pts += 0
    else:
        pts += 3

    rating = _rg(ref, "rating_credito", "")
    if rating.startswith("A"):
        pts += 3
    elif rating.startswith("BBB+"):
        pts += 2
    elif rating.startswith("BBB"):
        pts += 1
    else:
        pts += 0

    return min(pts, 10)


# ─────────────────────────────────────────────────────────────
# SCORING ETF RENTA
# ─────────────────────────────────────────────────────────────

def score_seguridad_renta_etf(ref, cv_dist, mdd, tr5):
    """25 pts — seguridad de la renta: variabilidad, drawdown, gestora."""
    pts = 0
    # Variabilidad de la distribución (10 pts)
    if cv_dist is not None:
        if cv_dist < 0.08:
            pts += 10
        elif cv_dist < 0.15:
            pts += 8
        elif cv_dist < 0.25:
            pts += 6
        elif cv_dist < 0.40:
            pts += 4
        else:
            pts += 2
    else:
        pts += 5

    # Drawdown (8 pts)
    if mdd is not None:
        if mdd > -0.15:
            pts += 8
        elif mdd > -0.25:
            pts += 6
        elif mdd > -0.35:
            pts += 4
        elif mdd > -0.45:
            pts += 2
        else:
            pts += 0
    else:
        pts += 3

    # Erosión de capital (7 pts)
    erosion = _rg(ref, "erosion_capital", "")
    if "baja" in erosion.lower():
        pts += 7
    elif "media" in erosion.lower() and "alta" not in erosion.lower():
        pts += 5
    elif "alta" in erosion.lower() and "muy" not in erosion.lower():
        pts += 3
    else:
        pts += 1

    return min(pts, 25)


def score_yield_etf(div_yield):
    """20 pts — yield para ETF de renta (umbrales diferentes a la Base).
    Yields > 12% activan alerta sucker yield para ETFs de renta/covered calls."""
    y = div_yield * 100
    if y > 12.0:
        return 12   # alerta sucker yield ETF — posible erosión de capital
    elif y >= 9.0:
        return 20
    elif y >= 7.0:
        return 17
    elif y >= 5.0:
        return 13
    elif y >= 4.0:
        return 9
    elif y >= 3.0:
        return 5
    else:
        return 2


def sucker_yield_flag_etf(div_yield):
    """Retorna string de alerta si el yield ETF supera umbral de riesgo."""
    y = div_yield * 100
    if y > 12.0:
        return f"⚠ SUCKER YIELD ETF ({y:.1f}%): yield > 12% puede indicar erosión de capital vía ROC"
    return ""


def score_sostenibilidad_etf(ref, price_cagr_5y, roc_pct):
    """20 pts — sostenibilidad de la distribución (fuente, ROC, price trend)."""
    pts = 0
    # Fuente de la distribución
    pct_op = _rg(ref, "pct_opciones", 0)
    if pct_op <= 25:    # baja dependencia opciones → más estable
        pts += 8
    elif pct_op <= 50:
        pts += 6
    elif pct_op <= 75:
        pts += 4
    else:               # 100% opciones → muy variable
        pts += 2

    # ROC (Return of Capital) — si >15% señal de riesgo de capital
    roc = roc_pct or 0
    if roc == 0:
        pts += 6
    elif roc <= 10:
        pts += 4
    elif roc <= 20:
        pts += 2
    else:
        pts += 0

    # Price CAGR 5Y (tendencia del precio — no incluye dividendos)
    if price_cagr_5y is not None:
        if price_cagr_5y >= 0.03:
            pts += 6
        elif price_cagr_5y >= 0:
            pts += 4
        elif price_cagr_5y >= -0.03:
            pts += 2
        else:
            pts += 0   # precio cayendo significa erosión de capital
    else:
        pts += 3

    return min(pts, 20)


def score_calidad_etf(ref, tr5):
    """15 pts — calidad del activo: participación alcista, upside/downside."""
    pts = 0
    part = _rg(ref, "participacion_alcista_pct", 0)
    if part >= 70:
        pts += 8
    elif part >= 55:
        pts += 6
    elif part >= 35:
        pts += 4
    elif part >= 15:
        pts += 2
    else:
        pts += 0

    # Total Return 5Y vs yield
    if tr5 is not None:
        if tr5 >= 0.09:
            pts += 7
        elif tr5 >= 0.06:
            pts += 5
        elif tr5 >= 0.03:
            pts += 3
        elif tr5 >= 0:
            pts += 1
        else:
            pts += 0
    else:
        pts += 3

    return min(pts, 15)


def score_diversificacion_etf(ref):
    """10 pts — diversificación interna del ETF de renta."""
    pts = 0
    aum = _rg(ref, "aum_b", 0)
    if aum >= 15:
        pts += 4
    elif aum >= 5:
        pts += 3
    elif aum >= 1:
        pts += 2
    else:
        pts += 1

    # Diversificación de la estrategia
    pct_op = _rg(ref, "pct_opciones", 100)
    if pct_op <= 25:    # balance entre acciones y opciones
        pts += 4
    elif pct_op <= 60:
        pts += 3
    elif pct_op <= 90:
        pts += 2
    else:
        pts += 1

    er = _rg(ref, "expense_ratio", 1)
    if er <= 0.004:
        pts += 2
    elif er <= 0.006:
        pts += 1

    return min(pts, 10)


def score_valoracion_etf(ref, div_yield, tr5):
    """10 pts — valoración: yield vs ER, participación upside, total return real."""
    pts = 0
    er = _rg(ref, "expense_ratio", 1)
    y = div_yield * 100
    # Yield neto (yield - ER)
    yn = y - er * 100
    if yn >= 8:
        pts += 5
    elif yn >= 5:
        pts += 4
    elif yn >= 3:
        pts += 2
    else:
        pts += 0

    if tr5 is not None and tr5 >= 0.06:
        pts += 3
    elif tr5 is not None and tr5 >= 0.03:
        pts += 2
    elif tr5 is not None:
        pts += 0

    pts += 2  # base

    return min(pts, 10)


def clasificar_score(score):
    if score >= 85:
        return "CANDIDATO DESTACADO 🏆"
    elif score >= 75:
        return "CANDIDATO 🟢"
    elif score >= 65:
        return "CANDIDATO CON RESERVAS 🟡"
    elif score >= 55:
        return "VIGILAR 🟠"
    else:
        return "NO PASA FILTRO 🔴"


# ─────────────────────────────────────────────────────────────
# FILTRO MÍNIMO DE COMPRA — REITs (filas 1 a 4 de /umbrales-screener/)
# Criterio de deuda vigente desde el 10-nov-2026.
#   Deuda neta/EBITDA ≤ 4,0x: pasa.
#   > 4,0x y ≤ 6,0x: pasa solo con las 4 condiciones (grado de inversión BBB-/Baa3 o
#   mejor en S&P, Moody's o Fitch; deuda a tasa fija ≥ 80%; vencimiento promedio
#   ponderado ≥ 5 años; cobertura de intereses ≥ 3,0x).
#   > 6,0x, o > 4,0x sin las 4 condiciones: no pasa.
# ─────────────────────────────────────────────────────────────
FILTRO_REIT = {
    "yield_min": 0.03,
    "affo_payout_max": 85,
    "deuda_directa_max": 4.0,
    "deuda_condicional_max": 6.0,
    "deuda_fija_min": 80,
    "vencimiento_min": 5.0,
    "cobertura_min": 3.0,
    "anos_aumento_min": 10,
}

# Datos de deuda con fuente. Cada entrada es {campo: dato}; el dato puede ser:
#   - un texto: la fuente del valor que ya está en REIT_REF;
#   - un dict con "valor", "fuente", "url", "pagina", "datos_al", "leido" y,
#     opcional, "verificado": False + "nota" cuando la fuente no permite confirmar el umbral.
# El filtro usa el "valor" de aquí antes que el de REIT_REF. Un campo que no figura aquí,
# o que tiene "verificado": False, cuenta como NO VERIFICADO y no se da por cumplido.
# "Cobertura" (interest_coverage) acepta la cobertura de cargos fijos que publica la empresa:
# incluye más cargos que los intereses, así que es igual o más exigente.
_O_SUPL = "https://www.realtyincome.com/sites/realty-income/files/2026-11/realty-income-earnings-release-and-supplemental-information-q3-2026-v2.pdf"
_NNN_REL = "https://www.nnnreit.com/wp-content/uploads/2026/11/NNN-REIT-Announces-Third-Quarter-2026-Results.pdf"
_NNN_PRES = "https://www.nnnreit.com/wp-content/uploads/2026/11/NNN-Investor-Presentation-Q3-2026_Final-1.pdf"


def _d(valor, fuente, url, pagina, **extra):
    return dict(valor=valor, fuente=fuente, url=url, pagina=pagina,
                datos_al="30-sep-2026", leido="10-nov-2026", **extra)


FUENTES_DEUDA_REIT = {
    "O": {
        "net_debt_ebitda": _d(5.4, "Suplemento 3T26, Net Debt to Annualized Pro Forma Adjusted EBITDAre", _O_SUPL, "p. 7 (PDF 25) y p. 30"),
        "rating_credito": _d("A- (S&P) / A3 (Moody's) / A (Fitch), todas estables", "Suplemento 3T26, Credit Ratings", _O_SUPL, "p. 4 (PDF 22)"),
        "deuda_fija_pct": _d(93.3, "Suplemento 3T26, Debt Summary: Total Fixed Rate Debt Percentage (consolidado; 94.4% pro rata)", _O_SUPL, "p. 33 (PDF 51)"),
        "vencimiento_prom_anos": _d(5.1, "Suplemento 3T26, Debt Summary: Total Debt Principal, Weighted Average Years To Maturity (5.6 solo notes and bonds)", _O_SUPL, "p. 33 (PDF 51)"),
        "interest_coverage": _d(4.6, "Suplemento 3T26, Debt service and fixed charge coverage (TTM, covenant)", _O_SUPL, "p. 7 (PDF 25) y p. 35"),
    },
    "NNN": {
        "net_debt_ebitda": _d(5.6, "Comunicado 3T26, Net Debt to annualized EBITDAre (pro forma 5.3x)", _NNN_REL, "p. 3"),
        "rating_credito": _d("BBB+ (S&P) / Baa1 (Moody's)", "Presentación a inversionistas 3T26", _NNN_PRES, "slides 3 y 35"),
        "deuda_fija_pct": _d(97.7, "Comunicado 3T26: 2.3% de deuda a tasa variable (97.7% = 100 - 2.3, derivado)", _NNN_REL, "p. 1; presentación slide 35"),
        "vencimiento_prom_anos": _d(9.8, "Comunicado 3T26, weighted average debt maturity", _NNN_REL, "pp. 1 y 3"),
        "interest_coverage": _d(4.1, "Comunicado 3T26, fixed charge coverage", _NNN_REL, "p. 3"),
    },
}


def dato_deuda_reit(ticker, ref, campo):
    """(valor, verificado, nota) de un dato de deuda: el valor con fuente de
    FUENTES_DEUDA_REIT si existe; si no, el de REIT_REF, sin verificar."""
    e = FUENTES_DEUDA_REIT.get(ticker, {}).get(campo)
    if e is None:
        return ref.get(campo), False, ""
    if isinstance(e, str):
        return ref.get(campo), True, ""
    return e.get("valor", ref.get(campo)), e.get("verificado", True), e.get("nota", "")


_RATING_IG = {
    # S&P y Fitch
    "AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-",
    # Moody's
    "Aaa", "Aa1", "Aa2", "Aa3", "A1", "A2", "A3", "Baa1", "Baa2", "Baa3",
}
_RATING_RE = re.compile(
    r"(?<![A-Za-z0-9])(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|CCC[+-]?|CC|C|D"
    r"|Aaa|Aa[1-3]|A[1-3]|Baa[1-3]|Ba[1-3]|B[1-3]|Caa[1-3]|Ca)(?![A-Za-z0-9+-])")


def es_grado_inversion(rating):
    """True si alguna calificación del texto es BBB-/Baa3 o mejor; False si hay
    calificaciones y ninguna lo es; None si no hay calificación."""
    if not rating:
        return None
    notas = _RATING_RE.findall(rating)
    if not notas:
        return None
    return any(n in _RATING_IG for n in notas)


def filtro_deuda_reit(ticker, ref):
    """Aplica el criterio de deuda (opción B, 10-nov-2026).
    Devuelve un dict con:
      estado:  "PASA" | "NO PASA" | "NO VERIFICADO"  (solo "PASA" cuenta para el filtro)
      segun_valores: True/False/None, lo que da el criterio con los valores de REIT_REF
                     aunque no tengan fuente (None = falta algún dato)
      motivo:  texto corto
      condiciones: detalle de las 4 condiciones (solo si la deuda está entre 4,0x y 6,0x)"""
    F = FILTRO_REIT
    nde, nde_ok, _ = dato_deuda_reit(ticker, ref, "net_debt_ebitda")
    vals = {c: dato_deuda_reit(ticker, ref, c) for c in
            ("rating_credito", "deuda_fija_pct", "vencimiento_prom_anos", "interest_coverage")}

    def cond(campo, valor, cumple, umbral):
        return {"campo": campo, "valor": valor, "umbral": umbral,
                "cumple": cumple, "verificado": vals[campo][1], "nota": vals[campo][2]}

    rating = vals["rating_credito"][0]
    ig = es_grado_inversion(rating)
    fija, venc, ic = (vals["deuda_fija_pct"][0], vals["vencimiento_prom_anos"][0],
                      vals["interest_coverage"][0])
    condiciones = [
        cond("rating_credito", rating, ig, "BBB-/Baa3 o mejor"),
        cond("deuda_fija_pct", fija, None if fija is None else fija >= F["deuda_fija_min"], f"≥ {F['deuda_fija_min']}%"),
        cond("vencimiento_prom_anos", venc, None if venc is None else venc >= F["vencimiento_min"], f"≥ {F['vencimiento_min']:.0f} años"),
        cond("interest_coverage", ic, None if ic is None else ic >= F["cobertura_min"], f"≥ {F['cobertura_min']:.1f}x"),
    ]

    if nde is None:
        return {"estado": "NO VERIFICADO", "segun_valores": None,
                "motivo": "sin dato de deuda neta/EBITDA", "condiciones": []}
    txt_nde = f"{nde}x" + ("" if nde_ok else " (sin fuente)")
    if nde <= F["deuda_directa_max"]:
        return {"estado": "PASA" if nde_ok else "NO VERIFICADO", "segun_valores": True,
                "motivo": f"deuda {txt_nde} ≤ {F['deuda_directa_max']}x", "condiciones": []}
    if nde > F["deuda_condicional_max"]:
        return {"estado": "NO PASA" if nde_ok else "NO VERIFICADO", "segun_valores": False,
                "motivo": f"deuda {txt_nde} > {F['deuda_condicional_max']}x", "condiciones": []}

    # Tramo condicional: > 4,0x y ≤ 6,0x
    fallan = [c["campo"] for c in condiciones if c["cumple"] is False]
    faltan = [c["campo"] for c in condiciones if c["cumple"] is None]
    sin_fuente = [c["campo"] for c in condiciones if not c["verificado"]]
    segun = False if fallan else (None if faltan else True)
    if not nde_ok:
        estado = "NO VERIFICADO"
    elif any(c["cumple"] is False and c["verificado"] for c in condiciones):
        estado = "NO PASA"
    elif segun is True and not sin_fuente:
        estado = "PASA"
    else:
        estado = "NO VERIFICADO"
    partes = [f"deuda {txt_nde} entre {F['deuda_directa_max']}x y {F['deuda_condicional_max']}x"]
    if fallan:
        partes.append("no cumple: " + ", ".join(fallan))
    if faltan:
        partes.append("sin dato: " + ", ".join(faltan))
    if sin_fuente:
        partes.append("sin verificar: " + ", ".join(sin_fuente))
    return {"estado": estado, "segun_valores": segun,
            "motivo": "; ".join(partes), "condiciones": condiciones}


def filtro_minimo_reit(ticker, ref, y_real):
    """Filas 1 a 4 del filtro mínimo para REITs. Devuelve (pasa, deuda, fallas):
    pasa es True solo si las cuatro filas cumplen y la deuda da "PASA"."""
    F = FILTRO_REIT
    deuda = filtro_deuda_reit(ticker, ref)
    ap = ref.get("affo_payout_pct")
    anos = ref.get("anos_crecimiento_div")
    fallas = []
    if not y_real or y_real < F["yield_min"]:
        fallas.append(f"yield < {F['yield_min']*100:.0f}%")
    if ap is None:
        fallas.append("payout AFFO sin dato")
    elif ap < 0:
        fallas.append("payout AFFO negativo")
    elif ap > F["affo_payout_max"]:
        triple_net = "net lease" in (ref.get("tipo") or "").lower()
        affo_crece = (ref.get("affo_cagr_5y_pct") or 0) > 0
        ic, verificada, _ = dato_deuda_reit(ticker, ref, "interest_coverage")
        cobertura = verificada and ic is not None and ic >= 2.5
        if not (triple_net and affo_crece and cobertura):
            fallas.append(f"payout AFFO > {F['affo_payout_max']}% sin excepción triple net")
    if deuda["estado"] != "PASA":
        fallas.append(f"deuda: {deuda['estado']}")
    if anos is None:
        fallas.append("años de aumento sin dato")
    elif anos < F["anos_aumento_min"]:
        fallas.append(f"años de aumento < {F['anos_aumento_min']}")
    return (not fallas), deuda, fallas


def semaforo_payout(ap, es_net_lease=False, interest_coverage=0, affo_cagr=0):
    # Net lease: payout 95-105% solo es semáforo verde si además hay cobertura ≥2.5x
    # y AFFO creciente ≥1%. Sin esas condiciones, aplica el semáforo estándar.
    if es_net_lease and ap <= 105 and interest_coverage >= 2.5 and affo_cagr >= 1:
        return "🟢 NORMAL (net lease, IC≥2.5x, AFFO creciente)"
    elif es_net_lease and ap <= 105:
        return "🟠 NET LEASE ALTO — verificar cobertura y crecimiento AFFO"
    if ap < 75:
        return "🟢 MUY BUENO"
    elif ap < 80:
        return "🟡 BUENO"
    elif ap < 90:
        return "🟠 PRECAUCIÓN"
    else:
        return "🔴 ALTO RIESGO"


# ─────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────

def main():
    print()
    print("═" * 72)
    print("  Screener del Taladro de Dividendos — capa Impulsor")
    print(f"  {datetime.now().strftime('%d/%m/%Y %H:%M')}")
    print("═" * 72)
    print()
    print("  Pregunta clave: ¿Cuánta renta genera este activo y qué riesgo asumo?")
    print()

    resultados_reit = []
    resultados_etf  = []
    alertas_pagos   = []   # tickers con un número de pagos en la ventana fuera de PAGOS_ESPERADOS

    # ── REITs ────────────────────────────────────────────────
    print("  ── REITs ──────────────────────────────────────────────────────")
    for ticker in REITS:
        ref = REIT_REF.get(ticker)
        if not ref:
            print(f"  ⚠ {ticker}: sin ficha en REIT_REF, no se puntúa")
            continue
        print(f"  📊 {ticker}...", end="", flush=True)
        try:
            hist, info = get_hist(ticker)
            precio = precio_actual(hist, info)
            y_real  = div_yield_real(hist, precio)
            if y_real == 0:
                yr = info.get("dividendYield") or 0
                y_real = (yr / 100) if yr > 0.5 else yr
            pagos       = pagos_ventana_ttm(hist)
            n_pagos     = len(pagos)
            div_ventana = float(pagos.sum())
            if n_pagos not in PAGOS_ESPERADOS:
                alertas_pagos.append((ticker, n_pagos))

            c3_t = cagr_div(hist, 3)   # (cagr, anos_reales, es_parcial)
            c5_t = cagr_div(hist, 5)
            c3   = c3_t[0]
            c5   = c5_t[0]
            tr5 = total_return_cagr(hist, 5)
            mdd = max_drawdown(hist)
            dd20 = drawdown_periodo(hist, 2020, 2020)
            dd22 = drawdown_periodo(hist, 2022, 2022)

            affo_ps    = _rg(ref, "affo_ps", 0)
            p_affo     = round(precio / affo_ps, 1) if affo_ps > 0 and precio > 0 else None
            es_nl      = "net lease" in _rg(ref, "tipo", "").lower()
            ap         = _rg(ref, "affo_payout_pct", 0)
            ic         = _rg(ref, "interest_coverage", 0)
            affo_cagr  = _rg(ref, "affo_cagr_5y_pct", 0)

            s_seg  = score_seguridad_renta_reit(ref, y_real)
            s_y    = score_yield_reit(y_real)
            s_sost = score_sostenibilidad_reit(ref)
            s_cal  = score_calidad_reit(ref)
            s_div  = score_diversificacion_reit(ref)
            s_val  = score_valoracion_reit(precio, ref)
            score  = s_seg + s_y + s_sost + s_cal + s_div + s_val

            flags = []
            if c3_t[2]:
                flags.append(f"CAGR div 3Y parcial: {c3_t[1]}Y reales")
            if c5_t[2]:
                flags.append(f"CAGR div 5Y parcial: {c5_t[1]}Y reales")
            if c3_t[3]:
                flags.append("CAGR div 3Y no confiable (menos de 2 años completos o > ±50%): no se usa")
            if c5_t[3]:
                flags.append("CAGR div 5Y no confiable (menos de 2 años completos o > ±50%): no se usa")
            sy_flag = sucker_yield_flag_reit(y_real)
            if sy_flag:
                flags.append(sy_flag)
            if n_pagos not in PAGOS_ESPERADOS:
                flags.append(f"Pagos en ventana TTM: {n_pagos} (esperado 1, 2, 4, 12, 13 o 52)")

            fm_pasa, fm_deuda, fm_fallas = filtro_minimo_reit(ticker, ref, y_real)

            resultados_reit.append({
                "ticker": ticker, "tipo": "REIT",
                "nombre": _rg(ref, "nombre", ticker),
                "sub_sector": _rg(ref, "sub_sector", ""),
                "precio": precio,
                "yield_real": y_real,
                "div_ventana": div_ventana, "n_pagos": n_pagos,
                "cagr_div_3y": c3, "cagr_div_3y_anos": c3_t[1], "cagr_div_3y_parcial": c3_t[2],
                "cagr_div_5y": c5, "cagr_div_5y_anos": c5_t[1], "cagr_div_5y_parcial": c5_t[2],
                "affo_ps": affo_ps,
                "affo_payout": ap,
                "affo_payout_sem": semaforo_payout(ap, es_nl, ic, affo_cagr),
                "net_debt_ebitda": ref.get("net_debt_ebitda"),
                "interest_cov": ic,
                "p_affo": p_affo,
                "affo_cagr_5y": affo_cagr,
                "deuda_fija_pct": ref.get("deuda_fija_pct"),
                "venc_prom": ref.get("vencimiento_prom_anos"),
                "rating": ref.get("rating_credito"),
                "ocupacion": ref.get("ocupacion_pct"),
                "wale": ref.get("wale_anos"),
                "anos_div_consec": ref.get("anos_div_consecutivos"),
                "recorte": ref.get("recorte_div"),
                "tr5": tr5,
                "mdd": mdd,
                "dd20": dd20, "dd22": dd22,
                "s_seg": s_seg, "s_y": s_y, "s_sost": s_sost,
                "s_cal": s_cal, "s_div": s_div, "s_val": s_val,
                "score": score,
                "clasificacion": clasificar_score(score),
                "filtro_deuda": fm_deuda["estado"],
                "filtro_deuda_motivo": fm_deuda["motivo"],
                "filtro_minimo": "Sí" if fm_pasa else "No",
                "filtro_minimo_fallas": "; ".join(fm_fallas),
                "flags_datos": "; ".join(flags) if flags else "",
                "ref": ref,
            })
            flag_txt = f"  ⚠ {sy_flag}" if sy_flag else ""
            print(f" ✅ Yield={y_real*100:.2f}% P/AFFO={p_affo}x Score={score}/100{flag_txt}")
        except Exception as e:
            print(f" ❌ {e}")

    # ── ETFs de Renta ────────────────────────────────────────
    print()
    print("  ── ETFs de Renta / Opciones Cubiertas ────────────────────────")
    if not ETF_RENTA:
        print("  (sin ETFs de renta: completa PLANTILLA_ETF_RENTA y agrégalos a ETF_RENTA)")
    for ticker in ETF_RENTA:
        ref = ETF_RENTA_REF.get(ticker)
        if not ref:
            print(f"  ⚠ {ticker}: sin ficha en ETF_RENTA_REF, no se puntúa")
            continue
        print(f"  📊 {ticker}...", end="", flush=True)
        try:
            hist, info = get_hist(ticker)
            precio = precio_actual(hist, info)
            y_real  = div_yield_real(hist, precio)
            if y_real == 0:
                yr = info.get("yield") or info.get("dividendYield") or 0
                y_real = (yr / 100) if yr > 0.5 else yr
            pagos       = pagos_ventana_ttm(hist)
            n_pagos     = len(pagos)
            div_ventana = float(pagos.sum())
            if n_pagos not in PAGOS_ESPERADOS:
                alertas_pagos.append((ticker, n_pagos))

            tr5   = total_return_cagr(hist, 5)
            pc5   = price_cagr(hist, 5)
            mdd   = max_drawdown(hist)
            cv    = distribucion_mensual_variabilidad(hist)
            dd20  = drawdown_periodo(hist, 2020, 2020)
            dd22  = drawdown_periodo(hist, 2022, 2022)
            roc   = _rg(ref, "roc_pct", 0)

            s_seg  = score_seguridad_renta_etf(ref, cv, mdd, tr5)
            s_y    = score_yield_etf(y_real)
            s_sost = score_sostenibilidad_etf(ref, pc5, roc)
            s_cal  = score_calidad_etf(ref, tr5)
            s_div  = score_diversificacion_etf(ref)
            s_val  = score_valoracion_etf(ref, y_real, tr5)
            score  = s_seg + s_y + s_sost + s_cal + s_div + s_val

            etf_flags = []
            sy_flag_etf = sucker_yield_flag_etf(y_real)
            if sy_flag_etf:
                etf_flags.append(sy_flag_etf)
            if n_pagos not in PAGOS_ESPERADOS:
                etf_flags.append(f"Pagos en ventana TTM: {n_pagos} (esperado 1, 2, 4, 12, 13 o 52)")
            if tr5 is None:
                etf_flags.append("TR5Y: no verificable")

            resultados_etf.append({
                "ticker": ticker, "tipo": "ETF Renta",
                "nombre": _rg(ref, "nombre", ticker),
                "estrategia": _rg(ref, "estrategia", ""),
                "precio": precio,
                "yield_real": y_real,
                "div_ventana": div_ventana, "n_pagos": n_pagos,
                "pct_opciones": ref.get("pct_opciones"),
                "fuente_dist": ref.get("fuente_distribucion"),
                "variabilidad": ref.get("variabilidad_dist"),
                "roc_pct": roc,
                "expense_ratio": ref.get("expense_ratio"),
                "tipo_dist": ref.get("tipo_distribucion"),
                "part_alcista": ref.get("participacion_alcista_pct"),
                "erosion": ref.get("erosion_capital"),
                "aum_b": ref.get("aum_b"),
                "cv_dist": cv,
                "tr5": tr5,
                "pc5": pc5,
                "mdd": mdd,
                "dd20": dd20, "dd22": dd22,
                "s_seg": s_seg, "s_y": s_y, "s_sost": s_sost,
                "s_cal": s_cal, "s_div": s_div, "s_val": s_val,
                "score": score,
                "clasificacion": clasificar_score(score),
                "flags_datos": "; ".join(etf_flags) if etf_flags else "",
                "ref": ref,
            })
            cv_txt  = f"CV={cv:.2f}" if cv else "CV=N/A"
            tr5_txt = f"TR5={tr5*100:.1f}%" if tr5 else "TR5=N/A"
            flag_txt = f"  ⚠ {sy_flag_etf}" if sy_flag_etf else ""
            print(f" ✅ Yield={y_real*100:.2f}% {tr5_txt} {cv_txt} Score={score}/100{flag_txt}")
        except Exception as e:
            print(f" ❌ {e}")

    # ── RESULTADOS ───────────────────────────────────────────
    resultados_reit.sort(key=lambda x: x["score"], reverse=True)
    resultados_etf.sort(key=lambda x: x["score"], reverse=True)

    print()
    print("═" * 72)
    print("  FASE 10 — TABLA COMPARATIVA REITs")
    print("═" * 72)
    print(f"{'#':<3} {'Tick':<5} {'Yield':>6}  {'C5Y':>5}  {'AFFO PS':>7}  {'P/AFFO':>6}  {'Payout%':>7}  {'ND/EB':>6}  {'TR5':>6}  {'MDD':>7}  {'Score':>5}")
    print("─" * 80)
    for i, r in enumerate(resultados_reit, 1):
        c5  = f"{r['cagr_div_5y']*100:.1f}%" if r['cagr_div_5y'] else "  N/A"
        tr5 = f"{r['tr5']*100:.1f}%" if r['tr5'] else "  N/A"
        mdd = f"{r['mdd']*100:.1f}%" if r['mdd'] else "  N/A"
        yld = f"{r['yield_real']*100:.2f}%"
        pa  = f"{r['p_affo']}x" if r['p_affo'] else "  N/A"
        ap  = f"{r['affo_payout']}%"
        nd  = f"{r['net_debt_ebitda']}x"
        af  = f"${r['affo_ps']:.2f}"
        print(f"{i:<3} {r['ticker']:<5} {yld:>6}  {c5:>5}  {af:>7}  {pa:>6}  {ap:>7}  {nd:>6}  {tr5:>6}  {mdd:>7}  {r['score']:>4}/100")

    print()
    print("  Semáforo AFFO Payout:")
    for r in resultados_reit:
        rec = "⚠️  recortó en el pasado" if r['recorte'] else ""
        print(f"    {r['ticker']:<5} {r['affo_payout']}% → {r['affo_payout_sem']}  {rec}")

    print()
    print("═" * 72)
    print("  FASE 10 — TABLA COMPARATIVA ETFs DE RENTA")
    print("═" * 72)
    print(f"{'#':<3} {'Tick':<5} {'Yield':>6}  {'TR5':>6}  {'Price5Y':>7}  {'%Opc':>5}  {'CV':>5}  {'UpS%':>5}  {'MDD':>7}  {'ER':>5}  {'Score':>5}")
    print("─" * 80)
    for i, r in enumerate(resultados_etf, 1):
        yld = f"{r['yield_real']*100:.2f}%"
        tr5 = f"{r['tr5']*100:.1f}%" if r['tr5'] else "  N/A"
        pc5 = f"{r['pc5']*100:.1f}%" if r['pc5'] else "  N/A"
        mdd = f"{r['mdd']*100:.1f}%" if r['mdd'] else "  N/A"
        cv  = f"{r['cv_dist']:.2f}" if r['cv_dist'] else "N/A"
        er  = f"{r['expense_ratio']*100:.2f}%"
        po  = f"{r['pct_opciones']}%"
        us  = f"{r['part_alcista']}%"
        print(f"{i:<3} {r['ticker']:<5} {yld:>6}  {tr5:>6}  {pc5:>7}  {po:>5}  {cv:>5}  {us:>5}  {mdd:>7}  {er:>5}  {r['score']:>4}/100")

    print()
    print("═" * 72)
    print("  FASE 8 — SCORE DETALLADO /100")
    print("═" * 72)
    print(f"{'Ticker':<6} {'Seg.Renta':>10} {'Yield':>6} {'Sost.':>6} {'Calidad':>8} {'Divers.':>8} {'Valor.':>7} {'TOTAL':>6}  Clasificación")
    print(f"{'':6} {'(/25)':>10} {'(/20)':>6} {'(/20)':>6} {'(/15)':>8} {'(/10)':>8} {'(/10)':>7} {'(/100)':>6}")
    print("─" * 85)
    todos = sorted(resultados_reit + resultados_etf, key=lambda x: x["score"], reverse=True)
    for r in todos:
        print(f"{r['ticker']:<6} {r['s_seg']:>10} {r['s_y']:>6} {r['s_sost']:>6} {r['s_cal']:>8} {r['s_div']:>8} {r['s_val']:>7} {r['score']:>6}  {r['clasificacion']}")

    print()
    print("═" * 72)
    print("  FASE 5 — COMPORTAMIENTO EN CRISIS")
    print("═" * 72)
    print(f"{'Ticker':<6} {'Tipo':<10} {'Lanz.':>6}  {'COVID-2020':>12}  {'Bear 2022':>12}  {'Max DD':>8}")
    print("─" * 62)
    for r in todos:
        lanz = r["ref"].get("lanzamiento", "?")
        d20 = f"{r['dd20']*100:.1f}%" if r['dd20'] else "  N/A"
        d22 = f"{r['dd22']*100:.1f}%" if r['dd22'] else "  N/A"
        mdd = f"{r['mdd']*100:.1f}%" if r['mdd'] else "  N/A"
        tipo = r['tipo'][:10]
        print(f"{r['ticker']:<6} {tipo:<10} {str(lanz):>6}  {d20:>12}  {d22:>12}  {mdd:>8}")

    print()
    print("═" * 72)
    print("  FASE 11 — DECISIÓN")
    print("═" * 72)

    # REIT mayor yield ajustado por riesgo: score más alto entre los de yield > mediana
    print(f"\n  Candidatos por tipo (requieren análisis adicional antes de operar):")
    if resultados_reit:
        yields_reit = sorted([r["yield_real"] for r in resultados_reit])
        mediana_yield = yields_reit[len(yields_reit)//2] if yields_reit else 0
        reit_alto_yield = [r for r in resultados_reit if r["yield_real"] >= mediana_yield]
        mejor_renta = max(reit_alto_yield or resultados_reit, key=lambda x: x["score"])
        # Renta+crecimiento: entre REITs con score ≥ 65, el de mayor AFFO CAGR 5Y
        candidatos_rc = [r for r in resultados_reit if r["score"] >= 65]
        mejor_rc      = max(candidatos_rc or resultados_reit, key=lambda x: x["affo_cagr_5y"] or 0)
        print(f"\n  REIT mayor score con yield alto: {mejor_renta['ticker']:5} — "
              f"Yield {mejor_renta['yield_real']*100:.2f}%  Score {mejor_renta['score']}/100  {mejor_renta['clasificacion']}")
        if mejor_renta['flags_datos']:
            print(f"    ⚠ {mejor_renta['flags_datos']}")
        print(f"  REIT renta+crecimiento:          {mejor_rc['ticker']:5} — "
              f"Yield {mejor_rc['yield_real']*100:.2f}%  AFFO CAGR {mejor_rc['affo_cagr_5y']}%  "
              f"Score {mejor_rc['score']}/100  {mejor_rc['clasificacion']}")
    if resultados_etf:
        mejor_etf = max(resultados_etf, key=lambda x: x["score"])
        print(f"  ETF de renta mayor score:        {mejor_etf['ticker']:5} — "
              f"Yield {mejor_etf['yield_real']*100:.2f}%  Score {mejor_etf['score']}/100  {mejor_etf['clasificacion']}")
        if mejor_etf['flags_datos']:
            print(f"    ⚠ {mejor_etf['flags_datos']}")
    if todos:
        mas_conservador = min(todos, key=lambda x: abs((x.get("mdd") or -1)))
        print(f"  Opción más conservadora (MDD):   {mas_conservador['ticker']:5} — "
              f"MDD {(mas_conservador['mdd'] or 0)*100:.1f}%")

    # Alertas de número de pagos en la ventana TTM
    print()
    if alertas_pagos:
        print("  ⚠ ALERTAS PAGOS EN VENTANA TTM (esperado 1, 2, 4, 12, 13 o 52):")
        for tk, n in alertas_pagos:
            print(f"    {tk}: {n} pagos — revisar historial de dividendos")

    # Sucker yield warnings globales
    print()
    sucker_warns = [(r['ticker'], r['flags_datos']) for r in todos if '⚠ SUCKER' in r.get('flags_datos', '')]
    if sucker_warns:
        print("  ⚠ ALERTAS SUCKER YIELD:")
        for tk, fl in sucker_warns:
            print(f"    {tk}: {fl}")

    # Indicación de combinación REIT + ETF (informativa, no recomendación)
    print()
    if resultados_reit and resultados_etf:
        r_reit = resultados_reit[0]
        r_etf  = resultados_etf[0]
        yield_combo = r_reit["yield_real"] * 0.6 + r_etf["yield_real"] * 0.4
        print(f"  Ejemplo de combinación (60/40, solo indicativo):")
        print(f"    60% {r_reit['ticker']} (Yield {r_reit['yield_real']*100:.2f}%) + "
              f"40% {r_etf['ticker']} (Yield {r_etf['yield_real']*100:.2f}%)")
        print(f"    Yield blended: {yield_combo*100:.2f}%")
        print(f"    NOTA: Esta herramienta produce output cuantitativo. "
              f"La asignación real requiere análisis propio.")
    print()

    # ── EXPORTAR EXCEL ───────────────────────────────────────
    rows = []
    for r in todos:
        if r["tipo"] == "REIT":
            rows.append({
                "Ticker": r["ticker"], "Tipo": r["tipo"],
                "Nombre": r["nombre"],
                "Sub-sector": r.get("sub_sector", ""),
                "Yield (%)": round(r["yield_real"]*100, 2),
                "Precio usado ($)": round(r["precio"], 2),
                "Dividendos en ventana ($)": round(r["div_ventana"], 4),
                "Pagos en ventana": r["n_pagos"],
                "CAGR Div 5Y (%)": round(r["cagr_div_5y"]*100, 2) if r["cagr_div_5y"] else None,
                "AFFO PS ($)": r["affo_ps"],
                "AFFO Payout (%)": r["affo_payout"],
                "P/AFFO": r["p_affo"],
                "AFFO CAGR 5Y (%)": r["affo_cagr_5y"],
                "Net Debt/EBITDA": r["net_debt_ebitda"],
                "Interest Coverage": r["interest_cov"],
                "Deuda Fija (%)": r["deuda_fija_pct"],
                "Vencim. Prom. (años)": r["venc_prom"],
                "Rating": r["rating"],
                "Ocupación (%)": r["ocupacion"],
                "WALE (años)": r["wale"],
                "Años Div Consec.": r["anos_div_consec"],
                "Recortó": "Sí" if r["recorte"] else "No",
                "Total Return 5Y (%)": round(r["tr5"]*100, 2) if r["tr5"] else None,
                "Max Drawdown (%)": round(r["mdd"]*100, 2) if r["mdd"] else None,
                "COVID-2020 (%)": round(r["dd20"]*100, 2) if r["dd20"] else None,
                "Bear 2022 (%)": round(r["dd22"]*100, 2) if r["dd22"] else None,
                "Fuente Renta": "FFO/AFFO",
                "ER (%)": "N/A",
                "Score Seg. Renta": r["s_seg"],
                "Score Yield": r["s_y"],
                "Score Sostenib.": r["s_sost"],
                "Score Calidad": r["s_cal"],
                "Score Divers.": r["s_div"],
                "Score Valorac.": r["s_val"],
                "SCORE TOTAL": r["score"],
                "Clasificación": r["clasificacion"],
                "Filtro deuda REIT": r["filtro_deuda"],
                "Filtro deuda (motivo)": r["filtro_deuda_motivo"],
                "Filtro mínimo REIT": r["filtro_minimo"],
                "Filtro mínimo (fallas)": r["filtro_minimo_fallas"],
                "Alertas de datos": r.get("flags_datos", ""),
            })
        else:
            rows.append({
                "Ticker": r["ticker"], "Tipo": r["tipo"],
                "Nombre": r["nombre"],
                "Sub-sector": r.get("estrategia", "")[:60],
                "Yield (%)": round(r["yield_real"]*100, 2),
                "Precio usado ($)": round(r["precio"], 2),
                "Dividendos en ventana ($)": round(r["div_ventana"], 4),
                "Pagos en ventana": r["n_pagos"],
                "CAGR Div 5Y (%)": None,
                "AFFO PS ($)": None,
                "AFFO Payout (%)": None,
                "P/AFFO": None,
                "AFFO CAGR 5Y (%)": None,
                "Net Debt/EBITDA": None,
                "Interest Coverage": None,
                "Deuda Fija (%)": None,
                "Vencim. Prom. (años)": None,
                "Rating": None,
                "Ocupación (%)": None,
                "WALE (años)": None,
                "Años Div Consec.": None,
                "Recortó": None,
                "Total Return 5Y (%)": round(r["tr5"]*100, 2) if r["tr5"] else None,
                "Max Drawdown (%)": round(r["mdd"]*100, 2) if r["mdd"] else None,
                "COVID-2020 (%)": round(r["dd20"]*100, 2) if r["dd20"] else None,
                "Bear 2022 (%)": round(r["dd22"]*100, 2) if r["dd22"] else None,
                "Fuente Renta": r.get("fuente_dist", ""),
                "ER (%)": round(r["expense_ratio"]*100, 3) if r.get("expense_ratio") else None,
                "Score Seg. Renta": r["s_seg"],
                "Score Yield": r["s_y"],
                "Score Sostenib.": r["s_sost"],
                "Score Calidad": r["s_cal"],
                "Score Divers.": r["s_div"],
                "Score Valorac.": r["s_val"],
                "SCORE TOTAL": r["score"],
                "Clasificación": r["clasificacion"],
                "Filtro deuda REIT": None,
                "Filtro deuda (motivo)": None,
                "Filtro mínimo REIT": None,
                "Filtro mínimo (fallas)": None,
                "Alertas de datos": r.get("flags_datos", ""),
            })

    run_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    excel_path = os.path.join(OUTPUT_DIR, f"impulsor_screener_{HOY}.xlsx")
    with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
        pd.DataFrame(rows).to_excel(writer, index=False, sheet_name="Comparativa Impulsor")
        # Hoja REITs detalle
        reit_rows = [{
            "Ticker": r["ticker"],
            "Tipo Inmueble": r["sub_sector"],
            "País": r["ref"].get("pais", ""),
            "N Propiedades": r["ref"].get("num_propiedades", ""),
            "Ocupación (%)": r["ocupacion"],
            "WALE (años)": r["wale"],
            "Top Inquilino (%)": r["ref"].get("concentracion_top_inquilino_pct", ""),
            "Inquilinos Principales": r["ref"].get("top_inquilinos", ""),
            "Calidad Inquilinos": r["ref"].get("calidad_inquilinos", ""),
            "Barreras Entrada": r["ref"].get("barriers_entrada", ""),
            "Pricing Power": r["ref"].get("pricing_power", ""),
            "Gestión": r["ref"].get("gestion", ""),
            "Rating S&P": r["ref"].get("rating_credito", ""),
        } for r in resultados_reit]
        pd.DataFrame(reit_rows).to_excel(writer, index=False, sheet_name="REITs Detalle")
        # Hoja ETFs detalle
        etf_rows = [{
            "Ticker": r["ticker"],
            "Estrategia": r["ref"].get("descripcion", ""),
            "% Opciones": r["pct_opciones"],
            "Fuente Distribución": r["fuente_dist"],
            "Variabilidad": r["variabilidad"],
            "ROC (%)": r["roc_pct"],
            "Participación Alcista (%)": r["part_alcista"],
            "Erosión Capital": r["erosion"],
            "Distribución": r["tipo_dist"],
            "AUM ($B)": r["aum_b"],
            "CV Distribución": round(r["cv_dist"], 3) if r["cv_dist"] else None,
            "Price CAGR 5Y (%)": round(r["pc5"]*100, 2) if r["pc5"] else None,
            "Fiscalidad": r["ref"].get("fiscalidad_nota", ""),
        } for r in resultados_etf]
        pd.DataFrame(etf_rows).to_excel(writer, index=False, sheet_name="ETFs Renta Detalle")
        # Hoja Metadata
        meta_rows = [
            {"Campo": "Fecha de ejecución", "Valor": run_ts},
            {"Campo": "Fuente precios y distribuciones", "Valor": "yfinance (Yahoo Finance)"},
            {"Campo": "Fuente datos REIT (AFFO, payout, deuda, etc.)",
             "Valor": "REIT_REF — fichas manuales; ver fecha y fuente por campo"},
            {"Campo": "Nota price_cagr (ETFs)",
             "Valor": "Calculado con auto_adjust=True: Close incluye ajuste por dividendos. "
                      "No representa apreciación limpia del precio. Usar como proxy de tendencia."},
            {"Campo": "CAGR distribuciones parciales",
             "Valor": "Si el activo tiene menos historia que la ventana pedida, "
                      "se usa la historia disponible. Ver columnas 'Ventana CAGR Xy (años)'."},
            {"Campo": "Sucker yield REIT",
             "Valor": "Yield > 7%: puntuación yield cap a 15pts. Yield > 10%: cap a 10pts."},
            {"Campo": "Sucker yield ETF",
             "Valor": "Yield > 12%: puntuación yield cap a 12pts."},
            {"Campo": "Filtro mínimo REIT (filas 1 a 4)",
             "Valor": "Yield ≥ 3%, payout AFFO ≤ 85%, deuda (criterio opción B) y ≥ 10 años de aumentos."},
            {"Campo": "Criterio de deuda REIT (opción B, 10-nov-2026)",
             "Valor": "Deuda neta/EBITDA ≤ 4,0x pasa. De 4,0x a 6,0x pasa solo con grado de inversión "
                      "(BBB-/Baa3 o mejor en S&P, Moody's o Fitch), deuda a tasa fija ≥ 80%, vencimiento "
                      "promedio ≥ 5 años y cobertura de intereses ≥ 3,0x. Más de 6,0x no pasa. Un dato sin "
                      "fuente en FUENTES_DEUDA_REIT da NO VERIFICADO, que no cuenta como pasa."},
            {"Campo": "Net lease payout excepción",
             "Valor": "AFFO payout 95-105% se acepta como normal solo si IC ≥ 2.5x y AFFO CAGR ≥ 1%."},
            {"Campo": "barriers_entrada en score calidad",
             "Valor": "Puntuación basada en texto descriptivo de REIT_REF — hipótesis cualitativa, "
                      "no verificación estructural de moat."},
            {"Campo": "Clasificaciones",
             "Valor": "Output cuantitativo del modelo. No constituyen recomendación de compra/venta."},
            {"Campo": "Versión screener", "Valor": "impulsor_screener.py"},
        ]
        pd.DataFrame(meta_rows).to_excel(writer, index=False, sheet_name="Metadata")

    print(f"\n  💾 Excel: {excel_path}")
    print()
    print("═" * 72)
    print(f"  ✅ Screener Impulsor completado: {datetime.now().strftime('%H:%M:%S')}")
    print(f"  📁 Output: {OUTPUT_DIR}")
    print("═" * 72)
    print()


if __name__ == "__main__":
    main()
