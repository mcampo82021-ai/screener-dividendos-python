"""
Screener del Taladro de Dividendos — capa Base (ETFs de dividendo)
══════════════════════════════════════════════════════════════════
Puntaje 100% automático con yfinance. Solo el expense ratio, el índice y la
categoría se cargan a mano (ETF_META), porque yfinance no los entrega bien.

Metodología:
  Nivel 1 — Filtros de entrada (yield, historial, AUM, expense ratio)
  Nivel 2 — Puntaje cuantitativo /100 basado en comportamiento histórico
  Salida  — Ranking + exportación Excel

Uso:
  python etf_base_screener_v2.py               # lista corta de ejemplo (ETF_UNIVERSO)
  python etf_base_screener_v2.py SCHD VYM      # tickers indicados (sin ficha en ETF_META,
                                               # el filtro de expense ratio no se aplica)

Proyecto educativo. No es asesoría financiera ni recomendación de compra o venta.
"""

import yfinance as yf
import pandas as pd
import numpy as np
from datetime import date, datetime
import warnings
import os
import sys
import time

warnings.filterwarnings("ignore")

OUTPUT_DIR = os.environ.get("TALADRO_OUTPUT_DIR", os.path.join(os.path.dirname(__file__), "output", "etf_base_v2"))
os.makedirs(OUTPUT_DIR, exist_ok=True)
HOY        = date.today().strftime("%Y%m%d")
ANO_ACTUAL = date.today().year

# ─────────────────────────────────────────────────────────────
# UNIVERSO — lista corta de ejemplo
# ─────────────────────────────────────────────────────────────
ETF_UNIVERSO = ["SCHD", "VYM", "DGRO", "VIG", "HDV"]

# ─────────────────────────────────────────────────────────────
# METADATOS ESTÁTICOS MÍNIMOS (ejemplo)
# Solo expense ratio, índice y categoría: lo que yfinance no da bien.
# Fuente: página oficial de cada emisor (Schwab, Vanguard, iShares), consultada en
# agosto de 2026. Verifica y actualiza antes de usar: los costos cambian.
# ─────────────────────────────────────────────────────────────
ETF_META = {
    "SCHD":  {"er": 0.0006, "indice": "Dow Jones US Dividend 100", "categoria": "Core"},
    "VYM":   {"er": 0.0006, "indice": "FTSE High Dividend Yield", "categoria": "Core"},
    "DGRO":  {"er": 0.0008, "indice": "Morningstar US Dividend Growth", "categoria": "Core"},
    "VIG":   {"er": 0.0006, "indice": "S&P US Dividend Growers", "categoria": "Core"},
    "HDV":   {"er": 0.0008, "indice": "Morningstar Dividend Yield Focus", "categoria": "Alto Yield"},
}

# ─────────────────────────────────────────────────────────────
# CRITERIOS NIVEL 1 — Filtros de entrada
# ─────────────────────────────────────────────────────────────
CRITERIOS = {
    "yield_min":      0.015,          # ≥ 1.5% yield TTM real (VIG y calidad pura pueden ser bajos)
    "yield_max":      0.15,           # < 15% (trampa de rendimiento o ETF de opciones)
    "cagr_div_min":   0.01,           # CAGR distribuciones 3Y ≥ 1% (algunos bajan en crisis)
    "tr5_min":        0.02,           # Total return 5Y CAGR ≥ 2% (filtro mínimo de calidad)
    "anos_hist_min":  3,              # Mínimo 3 años de historial de distribuciones
    "er_max":         0.035,          # ER ≤ 3.5% (excluye ETFs carísimos sin justificación)
    "aum_min":        1_000_000_000,  # AUM > $1B — liquidez mínima, evita riesgo de cierre
}

# ─────────────────────────────────────────────────────────────
# FUNCIONES DE DATOS
# ─────────────────────────────────────────────────────────────

def get_hist(ticker):
    t = yf.Ticker(ticker)
    h = t.history(period="max", auto_adjust=True)
    info = t.info or {}
    return h, info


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


def yield_ttm(hist, precio):
    """Yield real TTM: suma distribuciones últimos 12 meses / precio."""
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


def cagr_distribuciones(hist, anos):
    """
    CAGR distribuciones anuales en N años, excluyendo año en curso.
    Devuelve (cagr_float, anos_reales_usados, es_parcial, no_confiable).
    es_parcial=True cuando el historial disponible es menor que `anos` pedidos.
    Usa años completos corregidos (dividendos_anuales_limpios). Si el CAGR se apoya
    en menos de 2 años o supera ±50% anual, no_confiable=True y cagr = None
    (dato ausente = 0 puntos).
    Devuelve (None, 0, False, False) si no hay datos suficientes.
    """
    por_ano, _ = dividendos_anuales_limpios(hist)
    por_ano = por_ano[por_ano > 0]
    if len(por_ano) < 2:
        return None, 0, False, False
    ano_fin = por_ano.index.max()
    ano_ini_pedido = ANO_ACTUAL - 1 - anos
    ano_ini = max(ano_ini_pedido, por_ano.index.min())
    if ano_fin == ano_ini:
        return None, 0, False, False
    v_ini = por_ano.get(ano_ini)
    v_fin = por_ano.get(ano_fin)
    if v_ini is None or v_fin is None or v_ini == 0:
        return None, 0, False, False
    n = ano_fin - ano_ini
    es_parcial = (ano_ini > ano_ini_pedido)
    cagr = (v_fin / v_ini) ** (1 / n) - 1
    if n < 2 or abs(cagr) > CAGR_MAX_CREIBLE:
        return None, n, es_parcial, True
    return cagr, n, es_parcial, False


def anos_historial_dist(hist):
    """Años de historial de distribuciones reales."""
    divs = hist["Dividends"]
    divs = divs[divs > 0]
    if len(divs) == 0:
        return 0
    divs.index = pd.to_datetime(divs.index)
    return ANO_ACTUAL - divs.index.min().year


def total_return_cagr(hist, anos):
    """CAGR total return (precio ajustado incluye dividendos en auto_adjust=True)."""
    if len(hist) < 50:
        return None
    h = hist["Close"].copy()
    h.index = pd.to_datetime(h.index)
    fin = h.index.max()
    ini = fin - pd.DateOffset(years=anos)
    sub = h[h.index >= ini]
    if len(sub) < 20 or sub.iloc[0] == 0:
        return None
    n = (sub.index[-1] - sub.index[0]).days / 365.25
    return (sub.iloc[-1] / sub.iloc[0]) ** (1 / n) - 1 if n > 0.5 else None


def volatilidad(hist, anos=3):
    """Volatilidad anualizada — desviación estándar retornos diarios."""
    if len(hist) < 30:
        return None
    h = hist["Close"].copy()
    h.index = pd.to_datetime(h.index)
    ini = h.index.max() - pd.DateOffset(years=anos)
    sub = h[h.index >= ini]
    ret = sub.pct_change().dropna()
    return ret.std() * np.sqrt(252)


def max_drawdown(hist):
    if len(hist) < 30:
        return None
    p = hist["Close"].copy()
    peak = p.expanding().max()
    return ((p - peak) / peak).min()


def drawdown_periodo(hist, y1, y2):
    h = hist.copy()
    h.index = pd.to_datetime(h.index)
    sub = h[(h.index.year >= y1) & (h.index.year <= y2)]["Close"]
    if len(sub) < 10:
        return None
    peak = sub.expanding().max()
    return ((sub - peak) / peak).min()


def consistencia_distribuciones(hist):
    """
    Coeficiente de variación (CV) de distribuciones anuales.
    Mide estabilidad: cuanto menor, más consistente.
    Usa distribuciones anuales (no mensuales) para evitar ruido de frecuencia.
    Usa años completos corregidos (dividendos_anuales_limpios): un pago que cruzó el
    cambio de año, o el año de lanzamiento, no inflan el CV.
    """
    por_ano, _ = dividendos_anuales_limpios(hist)
    por_ano = por_ano[por_ano > 0]
    if len(por_ano) < 3:
        return None
    return por_ano.std() / por_ano.mean()


def precio_actual(hist, info):
    p = info.get("regularMarketPrice") or info.get("previousClose") or info.get("navPrice")
    if not p and len(hist) > 0:
        p = float(hist["Close"].iloc[-1])
    return p or 0


def sharpe_ratio(hist, anos=5, rf=0.045):
    """Sharpe simplificado: (TR_anual - rf) / volatilidad."""
    tr = total_return_cagr(hist, anos)
    vol = volatilidad(hist, anos)
    if tr is None or vol is None or vol == 0:
        return None
    return (tr - rf) / vol


def ratio_recovery(hist, y1, y2):
    """
    Ratio de recuperación: cuánto tardó en recuperar el máximo tras la crisis.
    Compara el precio al final del período vs el máximo previo.
    1.0 = recuperación completa, <1.0 = aún por debajo.
    """
    h = hist["Close"].copy()
    h.index = pd.to_datetime(h.index)
    pre_crisis = h[h.index.year < y1]
    if len(pre_crisis) == 0:
        return None
    max_pre = pre_crisis.max()
    post = h[h.index.year > y2]
    if len(post) == 0:
        return None
    precio_post = post.iloc[min(252, len(post)-1)]   # ~1 año después
    return precio_post / max_pre if max_pre > 0 else None


# ─────────────────────────────────────────────────────────────
# SCORING /100 — 6 dimensiones
# 100% basado en comportamiento histórico real (yfinance)
# + expense ratio (único dato estático necesario)
# ─────────────────────────────────────────────────────────────

def s_rendimiento(tr5, tr10, sharpe5):
    """25 pts — rentabilidad real al inversor.
    Datos ausentes no suman puntos neutrales (hallazgo 2: sin dato = no verificable).
    """
    pts = 0
    # Total return 5Y (12 pts)
    if tr5 is not None:
        if tr5 >= 0.13:   pts += 12
        elif tr5 >= 0.10: pts += 10
        elif tr5 >= 0.08: pts += 8
        elif tr5 >= 0.06: pts += 5
        elif tr5 >= 0.03: pts += 2
        else:             pts += 0
    # si tr5 es None: 0 pts — no hay total return de 5 años verificable

    # Total return 10Y (8 pts)
    if tr10 is not None:
        if tr10 >= 0.12:  pts += 8
        elif tr10 >= 0.10: pts += 6
        elif tr10 >= 0.08: pts += 4
        elif tr10 >= 0.05: pts += 2
        else:              pts += 0
    # si tr10 es None: 0 pts — dato ausente no suma puntos

    # Sharpe 5Y (5 pts)
    if sharpe5 is not None:
        if sharpe5 >= 0.9:   pts += 5
        elif sharpe5 >= 0.7: pts += 4
        elif sharpe5 >= 0.5: pts += 3
        elif sharpe5 >= 0.3: pts += 1
        else:                 pts += 0
    # si sharpe5 es None: 0 pts

    return min(pts, 25)


def s_renta(yield_act, cagr3, cagr5, cagr10, cv):
    """25 pts — calidad y crecimiento de la renta distribuida.
    Datos ausentes no suman puntos neutrales (hallazgo 2).
    cagr3/cagr5/cagr10 son tuplas (valor, anos_reales, es_parcial).
    """
    pts = 0
    # Yield actual (8 pts) — no demasiado alto ni demasiado bajo
    y = (yield_act or 0) * 100
    if 3.5 <= y <= 5.5:   pts += 8   # zona óptima Taladro
    elif 2.5 <= y < 3.5:  pts += 6
    elif 5.5 < y <= 7.0:  pts += 6
    elif 2.0 <= y < 2.5:  pts += 4
    elif 7.0 < y <= 9.0:  pts += 4
    elif 1.5 <= y < 2.0:  pts += 2
    else:                  pts += 1

    # Desempaquetar tuplas de CAGR
    c5_val = cagr5[0] if cagr5 and cagr5[0] is not None else None
    c3_val = cagr3[0] if cagr3 and cagr3[0] is not None else None

    # CAGR distribuciones 5Y (9 pts) — 0 si parcial < 3 años reales
    if c5_val is not None and (not cagr5[2] or cagr5[1] >= 3):
        if c5_val >= 0.10:   pts += 9
        elif c5_val >= 0.08: pts += 7
        elif c5_val >= 0.06: pts += 5
        elif c5_val >= 0.04: pts += 3
        elif c5_val >= 0.02: pts += 1
        else:                 pts += 0
    # CAGR parcial con < 3 años: 0 pts (dato no representativo)

    # Consistencia (CV) (5 pts) — baja variabilidad = mejor
    if cv is not None:
        if cv < 0.05:        pts += 5
        elif cv < 0.10:      pts += 4
        elif cv < 0.15:      pts += 3
        elif cv < 0.25:      pts += 2
        else:                pts += 0
    # si cv es None: 0 pts (dato ausente no suma)

    # Aceleración crecimiento: cagr3 > cagr5 (3 pts) — solo si ambos son válidos
    if c3_val is not None and c5_val is not None:
        if c3_val >= c5_val * 1.1:   pts += 3   # acelerando
        elif abs(c3_val - c5_val) <= 0.02: pts += 2  # estable
        else:                         pts += 0   # desacelerando

    return min(pts, 25)


def s_riesgo(mdd, vol, dd20, dd22):
    """20 pts — control del riesgo y comportamiento en crisis.
    Datos ausentes no suman puntos neutrales (hallazgo 2).
    """
    pts = 0
    # Max Drawdown histórico (6 pts)
    if mdd is not None:
        if mdd > -0.25:   pts += 6
        elif mdd > -0.35: pts += 4
        elif mdd > -0.45: pts += 2
        else:              pts += 0

    # Volatilidad 3Y (4 pts)
    if vol is not None:
        if vol < 0.12:    pts += 4
        elif vol < 0.16:  pts += 3
        elif vol < 0.20:  pts += 2
        elif vol < 0.25:  pts += 1
        else:              pts += 0

    # 2022 subida tipos (6 pts) — riesgo estructural ETF dividendo
    if dd22 is not None:
        if dd22 > -0.08:   pts += 6
        elif dd22 > -0.12: pts += 5
        elif dd22 > -0.18: pts += 4
        elif dd22 > -0.25: pts += 2
        else:               pts += 0
    # si dd22 es None (ETF lanzado después de 2022): 0 pts — dato ausente

    # 2020 COVID (4 pts) — calidad FCF bajo presión
    if dd20 is not None:
        if dd20 > -0.20:   pts += 4
        elif dd20 > -0.28: pts += 3
        elif dd20 > -0.35: pts += 2
        elif dd20 > -0.45: pts += 1
        else:               pts += 0
    # si dd20 es None (ETF lanzado después de 2020): 0 pts — dato ausente

    return min(pts, 20)


def s_coste(er):
    """15 pts — expense ratio (el único dato estático del scoring)."""
    if er is None:
        return 0   # dato ausente = 0 pts (principio: ausente ≠ neutral)
    if er <= 0.0007:   return 15
    elif er <= 0.0010: return 13
    elif er <= 0.0020: return 11
    elif er <= 0.0030: return 9
    elif er <= 0.0050: return 6
    elif er <= 0.0100: return 3
    else:              return 0


def s_historial(anos_hist, cagr10, tr10):
    """10 pts — profundidad y fiabilidad del historial."""
    pts = 0
    if anos_hist >= 18:    pts += 5
    elif anos_hist >= 12:  pts += 4
    elif anos_hist >= 8:   pts += 3
    elif anos_hist >= 5:   pts += 2
    elif anos_hist >= 3:   pts += 1
    else:                   pts += 0

    if cagr10 is not None: pts += 3
    elif anos_hist >= 8:   pts += 1

    if tr10 is not None:   pts += 2

    return min(pts, 10)


def s_eficiencia(tr5, yield_act, er, sharpe5):
    """5 pts — eficiencia: yield neto de ER + retorno por unidad de riesgo."""
    pts = 0
    if yield_act and er is not None:
        yn = (yield_act * 100) - (er * 100)
        if yn >= 3.0:    pts += 3
        elif yn >= 2.0:  pts += 2
        elif yn >= 1.0:  pts += 1

    if sharpe5 is not None and sharpe5 >= 0.7:
        pts += 2
    elif sharpe5 is not None and sharpe5 >= 0.5:
        pts += 1

    return min(pts, 5)


def clasificar(score):
    """
    Etiquetas de clasificación para candidatos a análisis posterior.
    El score es una herramienta de selección, no una recomendación de compra.
    Hallazgo 9: labels anteriores ("EXCEPCIONAL", "MUY BUENO") sugerían
    calidad confirmada; se sustituyen por labels de candidatura.
    """
    if score >= 85:    return "CANDIDATO DESTACADO 🏆"
    elif score >= 75:  return "CANDIDATO 🟢"
    elif score >= 65:  return "CANDIDATO CON RESERVAS 🟡"
    elif score >= 55:  return "VIGILAR 🟠"
    else:              return "NO PASA FILTRO 🔴"


# ─────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────

def main(args=None):
    global ETF_UNIVERSO
    args = sys.argv[1:] if args is None else args
    propios = [a.upper() for a in args if not a.startswith("-")]
    if propios:
        ETF_UNIVERSO = propios
    print()
    print("═" * 72)
    print("  Screener del Taladro de Dividendos — capa Base (ETFs)")
    print(f"  {datetime.now().strftime('%d/%m/%Y %H:%M')}  |  Universo: {len(ETF_UNIVERSO)} ETFs")
    print("═" * 72)
    print()

    resultados = []
    descartados_n1 = []
    alertas_pagos  = []   # tickers con un número de pagos en la ventana fuera de PAGOS_ESPERADOS

    for i, ticker in enumerate(ETF_UNIVERSO, 1):
        print(f"  [{i:>2}/{len(ETF_UNIVERSO)}] {ticker:<6} ...", end="", flush=True)
        try:
            hist, info = get_hist(ticker)

            if len(hist) < 100:
                print(f" ⚠️  Sin historial suficiente")
                descartados_n1.append({"ticker": ticker, "razon": "Sin historial"})
                continue

            meta   = ETF_META.get(ticker, {})
            er     = meta.get("er")
            indice = meta.get("indice", "N/D")
            cat    = meta.get("categoria", "N/D")

            precio  = precio_actual(hist, info)
            y_ttm   = yield_ttm(hist, precio)
            pagos       = pagos_ventana_ttm(hist)
            n_pagos     = len(pagos)
            div_ventana = float(pagos.sum())
            if n_pagos not in PAGOS_ESPERADOS:
                alertas_pagos.append((ticker, n_pagos))
            anos_h  = anos_historial_dist(hist)
            cagr3_t = cagr_distribuciones(hist, 3)   # tupla (val, anos_reales, es_parcial)
            cagr5_t = cagr_distribuciones(hist, 5)
            cagr10_t= cagr_distribuciones(hist, 10)
            cagr3   = cagr3_t[0]
            cagr5   = cagr5_t[0]
            cagr10  = cagr10_t[0]
            tr5     = total_return_cagr(hist, 5)
            tr10    = total_return_cagr(hist, 10)
            vol     = volatilidad(hist, 3)
            mdd     = max_drawdown(hist)
            dd20    = drawdown_periodo(hist, 2020, 2020)
            dd22    = drawdown_periodo(hist, 2022, 2022)
            dd18    = drawdown_periodo(hist, 2018, 2018)
            dd08    = drawdown_periodo(hist, 2007, 2009)
            cv      = consistencia_distribuciones(hist)
            sh5     = sharpe_ratio(hist, 5)
            aum     = info.get("totalAssets") or 0

            # ── Nivel 1: filtros de entrada ──
            rechazos = []
            flags_datos = []   # alertas de datos ausentes o no verificables
            if n_pagos not in PAGOS_ESPERADOS:
                flags_datos.append(f"Pagos en ventana TTM: {n_pagos} (esperado 1, 2, 4, 12, 13 o 52)")
            c = CRITERIOS
            if aum == 0:
                flags_datos.append("AUM: no verificable (yfinance no devolvió dato)")
            elif aum < c["aum_min"]:
                rechazos.append(f"AUM ${aum/1e9:.2f}B < $1B")
            if y_ttm < c["yield_min"]:
                rechazos.append(f"Yield {y_ttm*100:.2f}% < {c['yield_min']*100:.1f}%")
            if y_ttm > c["yield_max"]:
                rechazos.append(f"Yield {y_ttm*100:.2f}% > {c['yield_max']*100:.0f}%")
            if cagr3 is not None and cagr3 < c["cagr_div_min"]:
                rechazos.append(f"CAGR div 3Y {cagr3*100:.1f}% < {c['cagr_div_min']*100:.0f}%")
            if tr5 is not None and tr5 < c["tr5_min"]:
                rechazos.append(f"TR5Y {tr5*100:.1f}% < {c['tr5_min']*100:.0f}%")
            if anos_h < c["anos_hist_min"]:
                rechazos.append(f"Historial {anos_h}Y < {c['anos_hist_min']}Y")
            if er is not None and er > c["er_max"]:
                rechazos.append(f"ER {er*100:.2f}% > {c['er_max']*100:.1f}%")

            # Alertas de ventanas parciales
            if cagr3_t[2]:
                flags_datos.append(f"CAGR dist 3Y parcial: solo {cagr3_t[1]}Y reales")
            if cagr5_t[2]:
                flags_datos.append(f"CAGR dist 5Y parcial: solo {cagr5_t[1]}Y reales")
            if cagr10_t[2]:
                flags_datos.append(f"CAGR dist 10Y parcial: solo {cagr10_t[1]}Y reales")
            for _lbl, _t in (("3Y", cagr3_t), ("5Y", cagr5_t), ("10Y", cagr10_t)):
                if _t[3]:
                    flags_datos.append(f"CAGR dist {_lbl} no confiable (menos de 2 años completos o > ±50%): no se puntúa")
            if tr5 is None:
                flags_datos.append("TR5Y: no verificable")
            if tr10 is None:
                flags_datos.append("TR10Y: no verificable")

            if rechazos:
                print(f" ❌ N1: {rechazos[0]}")
                descartados_n1.append({"ticker": ticker, "razon": rechazos[0],
                                        "aum_B": round(aum/1e9, 2) if aum else 0,
                                        "yield": round(y_ttm*100, 2),
                                        "precio": round(precio, 2),
                                        "div_ventana": round(div_ventana, 4),
                                        "pagos_ventana": n_pagos,
                                        "tr5": round(tr5*100, 2) if tr5 else None})
                continue

            # ── Nivel 2: scoring ──
            ss_rend  = s_rendimiento(tr5, tr10, sh5)
            ss_renta = s_renta(y_ttm, cagr3_t, cagr5_t, cagr10_t, cv)
            ss_riesg = s_riesgo(mdd, vol, dd20, dd22)
            ss_coste = s_coste(er)
            ss_hist  = s_historial(anos_h, cagr10, tr10)
            ss_efic  = s_eficiencia(tr5, y_ttm, er, sh5)
            score    = ss_rend + ss_renta + ss_riesg + ss_coste + ss_hist + ss_efic

            resultados.append({
                "ticker": ticker, "indice": indice, "categoria": cat,
                "er": er, "precio": precio,
                "yield_ttm": y_ttm,
                "div_ventana": div_ventana, "n_pagos": n_pagos,
                "cagr3": cagr3, "cagr3_anos": cagr3_t[1], "cagr3_parcial": cagr3_t[2],
                "cagr5": cagr5, "cagr5_anos": cagr5_t[1], "cagr5_parcial": cagr5_t[2],
                "cagr10": cagr10, "cagr10_anos": cagr10_t[1], "cagr10_parcial": cagr10_t[2],
                "tr5": tr5, "tr10": tr10,
                "vol": vol, "mdd": mdd,
                "dd20": dd20, "dd22": dd22, "dd18": dd18, "dd08": dd08,
                "cv": cv, "sharpe5": sh5, "anos_hist": anos_h,
                "aum_B": round(aum/1e9, 2) if aum else None,
                "flags_datos": "; ".join(flags_datos) if flags_datos else "",
                "ss_rend": ss_rend, "ss_renta": ss_renta, "ss_riesg": ss_riesg,
                "ss_coste": ss_coste, "ss_hist": ss_hist, "ss_efic": ss_efic,
                "score": score, "clasificacion": clasificar(score),
            })

            print(f" ✅ Yield={y_ttm*100:.2f}% TR5={tr5*100:.1f}% "
                  f"CAGR5={cagr5*100:.1f}% " if cagr5 else f" ✅ Yield={y_ttm*100:.2f}%  ",
                  end="")
            print(f"Score={score}/100")

        except Exception as e:
            print(f" ❌ Error: {e}")

        time.sleep(0.3)

    if not resultados:
        print("\n  Sin resultados. Revisa la conexión o relaja los filtros.")
        return

    resultados.sort(key=lambda x: x["score"], reverse=True)

    # ─────────────────────────────────────────────────────────
    # RESULTADOS
    # ─────────────────────────────────────────────────────────
    print()
    print("═" * 72)
    print(f"  NIVEL 1 — RESUMEN FILTROS")
    print("═" * 72)
    print(f"  Universo analizado : {len(ETF_UNIVERSO)}")
    print(f"  Pasan Nivel 1      : {len(resultados)}")
    print(f"  Descartados N1     : {len(descartados_n1)}")
    if descartados_n1:
        print()
        print(f"  {'Ticker':<7} {'Razón'}")
        print("  " + "─" * 50)
        for d in descartados_n1:
            print(f"  {d['ticker']:<7} {d['razon']}")

    if alertas_pagos:
        print()
        print("  ⚠ ALERTAS PAGOS EN VENTANA TTM (esperado 1, 2, 4, 12, 13 o 52):")
        for tk, n in alertas_pagos:
            print(f"    {tk}: {n} pagos — revisar historial de dividendos")

    print()
    print("═" * 72)
    print("  NIVEL 2 — TABLA COMPARATIVA (ordenado por Score)")
    print("═" * 72)
    hdr = (f"{'#':<3} {'Tick':<6} {'Cat':<14} {'Yield':>6} {'C3Y':>5} {'C5Y':>5} "
           f"{'TR5':>6} {'TR10':>6} {'MDD':>7} {'DD22':>6} {'Vol':>5} {'ER':>5} {'Score':>5}")
    print(hdr)
    print("─" * len(hdr))
    for i, r in enumerate(resultados, 1):
        yld   = f"{r['yield_ttm']*100:.2f}%"
        c3    = f"{r['cagr3']*100:.1f}%" if r['cagr3'] else " N/A"
        c5    = f"{r['cagr5']*100:.1f}%" if r['cagr5'] else " N/A"
        tr5   = f"{r['tr5']*100:.1f}%"   if r['tr5']   else " N/A"
        tr10  = f"{r['tr10']*100:.1f}%"  if r['tr10']  else " N/A"
        mdd   = f"{r['mdd']*100:.1f}%"   if r['mdd']   else " N/A"
        dd22  = f"{r['dd22']*100:.1f}%"  if r['dd22']  else " N/A"
        vol   = f"{r['vol']*100:.1f}%"   if r['vol']   else " N/A"
        er    = f"{r['er']*100:.2f}%"    if r['er']    else " N/A"
        cat   = r['categoria'][:13]
        mark  = "🏆" if i == 1 else ("🥈" if i == 2 else ("🥉" if i == 3 else f"{i:<2}"))
        print(f"{mark:<3} {r['ticker']:<6} {cat:<14} {yld:>6} {c3:>5} {c5:>5} "
              f"{tr5:>6} {tr10:>6} {mdd:>7} {dd22:>6} {vol:>5} {er:>5} {r['score']:>4}/100")

    print()
    print("═" * 72)
    print("  NIVEL 2 — SCORE DETALLADO /100")
    print("═" * 72)
    print(f"{'Ticker':<6} {'Rend':>5} {'Renta':>6} {'Riesgo':>7} {'Coste':>6} "
          f"{'Histor':>7} {'Efic':>5} {'TOTAL':>6}  Clasificación")
    print(f"{'':6} {'(/25)':>5} {'(/25)':>6} {'(/20)':>7} {'(/15)':>6} "
          f"{'(/10)':>7} {'(/5)':>5} {'(/100)':>6}")
    print("─" * 75)
    for r in resultados:
        print(f"{r['ticker']:<6} {r['ss_rend']:>5} {r['ss_renta']:>6} {r['ss_riesg']:>7} "
              f"{r['ss_coste']:>6} {r['ss_hist']:>7} {r['ss_efic']:>5} "
              f"{r['score']:>6}  {r['clasificacion']}")

    print()
    print("═" * 72)
    print("  CRISIS — COMPORTAMIENTO HISTÓRICO")
    print("═" * 72)
    print(f"{'Tick':<6} {'Años':>5} {'Sharpe5':>8} {'2008':>8} {'2018Q4':>8} "
          f"{'COVID20':>8} {'2022':>7} {'MDD':>8}")
    print("─" * 65)
    for r in resultados:
        sh    = f"{r['sharpe5']:.2f}"  if r['sharpe5'] else " N/A"
        d08   = f"{r['dd08']*100:.1f}%" if r['dd08']  else " N/A"
        d18   = f"{r['dd18']*100:.1f}%" if r['dd18']  else " N/A"
        d20   = f"{r['dd20']*100:.1f}%" if r['dd20']  else " N/A"
        d22   = f"{r['dd22']*100:.1f}%" if r['dd22']  else " N/A"
        mdd   = f"{r['mdd']*100:.1f}%"  if r['mdd']   else " N/A"
        print(f"{r['ticker']:<6} {r['anos_hist']:>5} {sh:>8} {d08:>8} {d18:>8} "
              f"{d20:>8} {d22:>7} {mdd:>8}")

    print()
    print("═" * 72)
    print("  RESUMEN DE CLASIFICACIÓN (requiere análisis adicional antes de operar)")
    print("═" * 72)
    viables = [r for r in resultados if r["score"] >= 65]

    print(f"\n  Candidatos (score ≥ 65): {len(viables)}")
    for i, r in enumerate(viables, 1):
        tr5_str = f"{r['tr5']*100:.1f}%" if r['tr5'] else "N/A"
        flags   = f"  ⚠ {r['flags_datos']}" if r['flags_datos'] else ""
        print(f"    {i}. {r['ticker']:<6} {r['score']:>3}/100  "
              f"Yield {r['yield_ttm']*100:.2f}%  TR5 {tr5_str}  "
              f"{r['clasificacion']}{flags}")

    print(f"\n  Con reservas / vigilar (score 55-64):")
    for r in resultados:
        if 55 <= r["score"] < 65:
            tr5_str = f"{r['tr5']*100:.1f}%" if r['tr5'] else "N/A"
            flags   = f"  ⚠ {r['flags_datos']}" if r['flags_datos'] else ""
            print(f"    {r['ticker']:<6} {r['score']:>3}/100  "
                  f"Yield {r['yield_ttm']*100:.2f}%  TR5 {tr5_str}  "
                  f"{r['clasificacion']}{flags}")

    print(f"\n  No pasan filtro (score < 55):")
    for r in resultados:
        if r["score"] < 55:
            print(f"    ❌ {r['ticker']:<6} Score {r['score']}/100  "
                  f"Yield {r['yield_ttm']*100:.2f}%  {r['clasificacion']}")

    print(f"\n  NOTA: Esta herramienta produce un ranking cuantitativo. "
          f"La decisión de operar requiere análisis fundamental propio.")

    # ─────────────────────────────────────────────────────────
    # EXPORTAR EXCEL
    # ─────────────────────────────────────────────────────────
    rows = []
    for r in resultados:
        rows.append({
            "Ticker": r["ticker"],
            "Categoría": r["categoria"],
            "Índice": r["indice"],
            "AUM (B$)": r.get("aum_B"),
            "ER (%)": round(r["er"]*100, 3) if r["er"] else None,
            "Precio ($)": round(r["precio"], 2),
            "Yield TTM (%)": round(r["yield_ttm"]*100, 2),
            "Dividendos en ventana ($)": round(r["div_ventana"], 4),
            "Pagos en ventana": r["n_pagos"],
            "CAGR Dist 3Y (%)": round(r["cagr3"]*100, 2) if r["cagr3"] else None,
            "Ventana CAGR 3Y (años)": r["cagr3_anos"],
            "CAGR 3Y parcial": "Sí" if r["cagr3_parcial"] else "No",
            "CAGR Dist 5Y (%)": round(r["cagr5"]*100, 2) if r["cagr5"] else None,
            "Ventana CAGR 5Y (años)": r["cagr5_anos"],
            "CAGR 5Y parcial": "Sí" if r["cagr5_parcial"] else "No",
            "CAGR Dist 10Y (%)": round(r["cagr10"]*100, 2) if r["cagr10"] else None,
            "Ventana CAGR 10Y (años)": r["cagr10_anos"],
            "CAGR 10Y parcial": "Sí" if r["cagr10_parcial"] else "No",
            "Total Return 5Y (%)": round(r["tr5"]*100, 2) if r["tr5"] else None,
            "Total Return 10Y (%)": round(r["tr10"]*100, 2) if r["tr10"] else None,
            "Volatilidad 3Y (%)": round(r["vol"]*100, 2) if r["vol"] else None,
            "Sharpe 5Y": round(r["sharpe5"], 3) if r["sharpe5"] else None,
            "Max Drawdown (%)": round(r["mdd"]*100, 2) if r["mdd"] else None,
            "2008 GFC (%)": round(r["dd08"]*100, 2) if r["dd08"] else None,
            "2018 Q4 (%)": round(r["dd18"]*100, 2) if r["dd18"] else None,
            "2020 COVID (%)": round(r["dd20"]*100, 2) if r["dd20"] else None,
            "2022 Tipos (%)": round(r["dd22"]*100, 2) if r["dd22"] else None,
            "CV Distribuciones": round(r["cv"], 4) if r["cv"] else None,
            "Años Historial": r["anos_hist"],
            "Score Rendimiento": r["ss_rend"],
            "Score Renta": r["ss_renta"],
            "Score Riesgo": r["ss_riesg"],
            "Score Coste": r["ss_coste"],
            "Score Historial": r["ss_hist"],
            "Score Eficiencia": r["ss_efic"],
            "SCORE TOTAL": r["score"],
            "Clasificación": r["clasificacion"],
            "Alertas de datos": r["flags_datos"],
        })

    df = pd.DataFrame(rows)
    run_ts  = datetime.now().strftime("%Y-%m-%d %H:%M")
    excel_path = os.path.join(OUTPUT_DIR, f"etf_base_v2_{HOY}.xlsx")
    with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Ranking ETFs Base")
        # Hoja descartados N1
        if descartados_n1:
            pd.DataFrame(descartados_n1).to_excel(
                writer, index=False, sheet_name="Descartados N1")
        # Hoja Metadata
        meta_rows = [
            {"Campo": "Fecha de ejecución", "Valor": run_ts},
            {"Campo": "Fuente precios y distribuciones", "Valor": "yfinance (Yahoo Finance)"},
            {"Campo": "Nota precios ajustados",
             "Valor": "history(auto_adjust=True): Close incluye ajuste por dividendos. "
                      "Total Return CAGR refleja precio ajustado, no precio limpio."},
            {"Campo": "CAGR distribuciones", "Valor": "Calculado sobre suma anual de distribuciones vs año anterior"},
            {"Campo": "Ventana parcial",
             "Valor": "Si el ETF tiene menos historia que la ventana pedida, se usa la historia disponible. "
                      "Ver columnas 'Ventana CAGR Xy (años)' y 'CAGR Xy parcial'."},
            {"Campo": "Datos ausentes",
             "Valor": "Dato no disponible = 0 puntos en scoring. No se asignan puntos neutrales."},
            {"Campo": "Clasificaciones",
             "Valor": "Son output cuantitativo del modelo. No constituyen recomendación de compra/venta."},
            {"Campo": "Universo ETF",
             "Valor": f"{len(ETF_UNIVERSO)} tickers definidos en ETF_UNIVERSO"},
            {"Campo": "Criterios N1 (AUM)",  "Valor": f"≥ {CRITERIOS['aum_min']/1e9:.1f}B USD"},
            {"Campo": "Criterios N1 (Yield)", "Valor": f"{CRITERIOS['yield_min']*100:.1f}% – {CRITERIOS['yield_max']*100:.0f}%"},
            {"Campo": "Criterios N1 (CAGR3Y)", "Valor": f"≥ {CRITERIOS['cagr_div_min']*100:.0f}%"},
            {"Campo": "Versión screener", "Valor": "etf_base_screener_v2.py"},
        ]
        pd.DataFrame(meta_rows).to_excel(writer, index=False, sheet_name="Metadata")

    print(f"\n  💾 Excel: {excel_path}")
    print()
    print("═" * 72)
    print(f"  ✅ Screener completado: {datetime.now().strftime('%H:%M:%S')}")
    print(f"  Pasan N1: {len(resultados)} | Descartados: {len(descartados_n1)}")
    print("═" * 72)
    print()


if __name__ == "__main__":
    main()

