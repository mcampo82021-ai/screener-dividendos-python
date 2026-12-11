#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Screener del Taladro de Dividendos — capa Motor (acciones con dividendo creciente)
══════════════════════════════════════════════════════════════════════════════════
Nivel 1 : filtro de descubrimiento (red amplia) + filtro mínimo de compra (BUY_GATE)
Nivel 2 : precio máximo por descuento de dividendos (DDRM):
          D0 = dividendos regulares de los últimos 12 meses,
          g  = el menor entre el CAGR del dividendo a 5 años y ROE x (1 - payout), con tope de 7%,
          r  = 9%, Precio máximo = D0 x (1 + g) / (r - g).
          Semáforo, prueba de sensibilidad y puntaje /100.

Uso:
  python taladro_screener.py                 # lista corta de ejemplo (TICKERS_EJEMPLO)
  python taladro_screener.py JNJ PG KO       # tickers indicados
  python taladro_screener.py --sp500         # S&P 500 desde Wikipedia (tarda varios minutos)

Fuentes: Yahoo Finance (yfinance) para precios, dividendos y fundamentales; SEC EDGAR
(companyfacts) para el ROE cuando Yahoo no lo entrega. La SEC exige un User-Agent con
contacto: defínelo en la variable de entorno SEC_USER_AGENT.

Proyecto educativo. No es asesoría financiera ni recomendación de compra o venta.
"""

import yfinance as yf
import pandas as pd
import numpy as np
import json
import time
import os
import math
import sys
import requests
import warnings
from datetime import datetime, date
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

warnings.filterwarnings("ignore")

# ── Rutas ─────────────────────────────────────────────────────────────────────
BASE_DIR   = Path(__file__).parent
CACHE_DIR  = Path(os.environ.get("TALADRO_CACHE_DIR", BASE_DIR / "cache"))
FECHA      = datetime.now().strftime("%Y%m%d")
FECHA_CORTE = datetime.now().strftime("%Y-%m-%d")    # pagos con fecha de pago <= corte
OUTPUT_DIR = Path(os.environ.get("TALADRO_OUTPUT_DIR", BASE_DIR / "output" / f"motor_{FECHA}"))   # no sobreescribe corridas anteriores
CACHE_DIR.mkdir(parents=True, exist_ok=True)
# OUTPUT_DIR se crea en main(), no al importar el módulo

# ── Criterios Nivel 1 — DESCUBRIMIENTO (red amplia para no excluir candidatos) ─
# Capturan candidatos para análisis.
# No son condiciones de compra. Ver BUY_GATE más abajo.
CRITERIOS = {
    "yield_min":         0.018,   # ≥ 1.8% — red amplia (Peters: 3% es "meaningful")
    "yield_max":         0.12,    # < 12%  — trampa de rendimiento
    "anos_crecimiento":  4,       # ≥ 4 años consecutivos de aumento real
    "cagr_div_5y_min":   0.03,    # CAGR dividendo 5Y ≥ 3%
    "payout_max":        0.85,    # Payout EPS ≤ 85% — filtro inicial
    "fcf_payout_max":    1.00,    # ≤ 100% FCF payout — umbral de descubrimiento
    "roe_min":           0.08,    # ROE ≥ 8% — red amplia
    "deuda_ebitda_max":  5.0,     # Deuda NETA/EBITDA ≤ 5x — filtro inicial
    "market_cap_min":    1e9,     # Market cap ≥ $1B
    "fcf_positivo":      True,    # FCF > 0 obligatorio
}

# ── BUY_GATE — Condiciones mínimas de compra ──────────────────────────────────
# Una candidata del Nivel 1 que NO cumple BUY_GATE necesita análisis cualitativo
# explícito antes de comprar. Se reportan en columna "cumple_buy_gate".
BUY_GATE = {
    "yield_min":         0.030,   # ≥ 3% yield "meaningful" (Peters cap.5)
    "payout_eps_max":    0.70,    # Payout EPS < 70% = seguro (< 85% = monitorear)
    "fcf_payout_max":    0.75,    # FCF payout < 75% (Peters: seguro; >80% = monitorear)
    "roe_min":           0.15,    # ROE ≥ 15% sostenido (Peters ch07: umbral moat)
    "deuda_neta_max":    2.5,     # Deuda NETA/EBITDA ≤ 2.5×
    "deuda_neta_max_utility_regulada": 3.0,  # ≤ 3× en utilities reguladas
    "anos_crec_min":     10,      # ≥ 10 años consecutivos de aumentos reales
    "fcf_positivo":      True,    # FCF > 0
}
# Excepciones sectoriales documentadas:
# - Utilities reguladas: deuda neta/EBITDA hasta 3×. Se identifican por la industria
#   de Yahoo Finance: "Utilities - Regulated Electric / Gas / Water". Las demás utilities
#   (Diversified, Independent Power Producers, Renewable) siguen con 2.5×.
# - REITs: no aplica ROE ni FCF payout; usar AFFO payout < 85% (no EPS proxy)
# - BDCs: usar NII payout, no EPS; requiere análisis regulatorio separado

# Sectores excluidos por defecto (cambiar a [] para incluir todos)
SECTORES_EXCLUIDOS = []  # ej: ["Energy", "Materials"]

# ── Universo de acciones ───────────────────────────────────────────────────────

# Lista corta de ejemplo. Pasa tus propios tickers por la línea de comandos o usa --sp500.
TICKERS_EJEMPLO = ["JNJ", "PG", "KO", "PEP", "TXN"]

def obtener_sp500():
    """Descarga la lista del S&P 500 desde Wikipedia. Devuelve (tickers, fuente) o ([], motivo)."""
    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; research/1.0)"}
        r = requests.get(
            "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
            headers=headers, timeout=15)
        r.raise_for_status()
        import io
        tablas = pd.read_html(io.StringIO(r.text))   # pandas >= 2.1 exige StringIO
        tickers = tablas[0]["Symbol"].tolist()
        tickers = [t.replace(".", "-") for t in tickers]
        print(f"  S&P 500: {len(tickers)} tickers cargados desde Wikipedia")
        return tickers, "Wikipedia_SP500"
    except Exception as exc:
        print(f"  ⚠ Wikipedia no disponible ({type(exc).__name__}).")
        return [], "Wikipedia_no_disponible"

# ── Cache por ticker ───────────────────────────────────────────────────────────
def cache_path(ticker):
    return CACHE_DIR / f"{ticker}_{FECHA}.json"

def cargar_cache(ticker):
    p = cache_path(ticker)
    if p.exists():
        with open(p) as f:
            return json.load(f)
    return None

def guardar_cache(ticker, data):
    with open(cache_path(ticker), "w") as f:
        json.dump(data, f, default=str)

# ── Método de cálculo ─────────────────────────────────────────────────────────
#   D0 = suma de los dividendos regulares de los últimos 12 meses según yfinance, que
#        fecha cada pago por su FECHA EX-DIVIDENDO (no por la fecha de pago);
#        ventana de 345 días anclada en el último pago, sin dividendos especiales.
#   payout = D0 / EPS de 12 meses (mismo período).
#   g = el menor entre el CAGR 5 años punto a punto, el CAGR 5 años por años
#       completos y ROE x (1 - payout), con tope de 7%.
#   Precio máximo = D0 x (1 + g) / (r - g), con r = 9%.
VENTANA_TTM_DIAS  = 345                     # misma regla que Base e Impulsor (pagos_ventana_ttm)
PAGOS_ESPERADOS   = {1, 2, 4, 12, 13, 52}
FACTOR_ESPECIAL   = 2.0                     # pago > 2 x mediana de los 8 pagos vecinos = especial
G_TOPE            = 0.07                    # tope de g
R_REQUERIDA       = 0.09                    # r para todo el semáforo
CAIDA_FRAGIL      = 0.33                    # prueba de sensibilidad: caída > 33% = supuesto frágil
ALERTA_RETORNO    = 10.0                    # yield + g > 10% = alerta para revisar
CAGR_MAX_CREIBLE  = 0.50                    # CAGR anual > ±50% = no confiable
# La SEC pide un User-Agent con nombre y correo de contacto. Sin valor por defecto:
# si SEC_USER_AGENT no está definido, el ROE de la SEC no se consulta y queda N/D.
UA_SEC = os.environ.get("SEC_USER_AGENT", "").strip()


def _iso(d):
    return pd.Timestamp(d).strftime("%Y-%m-%d")


def marcar_especiales(montos):
    """True en cada pago mayor que FACTOR_ESPECIAL x la mediana de los 8 pagos vecinos
    (4 antes y 4 después)."""
    m = list(montos)
    out = []
    for i, v in enumerate(m):
        vec = m[max(0, i - 4):i] + m[i + 1:i + 5]
        med = float(np.median(vec)) if vec else v
        out.append(med > 0 and v > FACTOR_ESPECIAL * med)
    return out


def d0_pagado(pagos, fecha_corte):
    """D0: pagos ordinarios de los últimos 12 meses. Cuatro si la frecuencia es trimestral.
    pagos: lista [(ex_iso, monto, pago_iso)]. Devuelve dict o None."""
    cobrados = sorted([p for p in pagos if p[2] <= fecha_corte and p[1] > 0], key=lambda p: p[2])
    if not cobrados:
        return None
    esp = marcar_especiales([p[1] for p in cobrados])
    regulares  = [p for p, e in zip(cobrados, esp) if not e]
    especiales = [p for p, e in zip(cobrados, esp) if e]
    if not regulares:
        return None
    ultimo = regulares[-1]
    corte = (pd.Timestamp(ultimo[2]) - pd.Timedelta(days=VENTANA_TTM_DIAS)).strftime("%Y-%m-%d")
    historico = regulares[-13:]
    intervalos = [(date.fromisoformat(b[2]) - date.fromisoformat(a[2])).days
                  for a, b in zip(historico, historico[1:])]
    trimestral = len(intervalos) >= 2 and 60 <= np.median(intervalos) <= 120
    ventana = [p for p in regulares if p[2] > corte]
    if trimestral:
        if len(regulares) < 4:
            return None
        ventana = regulares[-4:]
    esp_vent = [p for p in especiales if p[2] > corte]
    return {
        "d0":            round(sum(p[1] for p in ventana), 4),
        "pagos":         ventana,
        "n_pagos":       len(ventana),
        "fecha_ultimo":  ultimo[2],
        "ex_ultimo":     ultimo[0],
        "monto_ultimo":  ultimo[1],
        "especiales":    esp_vent,
        "pagos_raros":   sum(p[2] > corte for p in regulares) not in PAGOS_ESPERADOS,
    }


def dividendos_regulares_yf(divs, fecha_corte):
    """Serie de dividendos de yfinance (por fecha ex-dividendo) hasta el corte, sin especiales."""
    vacia = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    if divs is None or len(divs) == 0:
        return vacia
    d = divs.copy()
    d.index = pd.to_datetime(d.index)
    if d.index.tz is not None:
        d.index = d.index.tz_localize(None)
    d = d[(d > 0) & (d.index <= pd.Timestamp(fecha_corte))].sort_index()
    if len(d) == 0:
        return vacia
    # En el historial, el especial se mide con el monto ANUALIZADO (pago x número de pagos de
    # su año) frente al de los 8 pagos vecinos. Así no se borran los dividendos anuales de una
    # empresa que después pasó a pagar cada trimestre (MCD 2006-07, SYK hasta 2011), y sí se
    # quitan los especiales pagados junto con el trimestral (BBY 2015-16) o como pago extra.
    n_ano = pd.Series(d.index.year).map(pd.Series(d.index.year).value_counts()).values
    esp = marcar_especiales(d.values * n_ano)
    return d[[not e for e in esp]]


def dividendos_anuales_limpios(divs_reg, ano_actual):
    """Suma por año completo corregida (igual que Base e Impulsor).
    - Descarta el primer año si tiene menos pagos que el siguiente (año incompleto).
    - Si un año tiene un pago de más y el vecino uno de menos, el pago cruzó el cambio
      de año y se mueve al año que le corresponde.
    Devuelve (serie por año, descarto_primer_ano)."""
    if len(divs_reg) == 0 or not isinstance(divs_reg.index, pd.DatetimeIndex):
        return pd.Series(dtype=float), False
    divs = divs_reg[divs_reg.index.year < ano_actual]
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
            ano.loc[ano[ano == a].index.max()] = b
        elif na == normal - 1 and nb == normal + 1:
            ano.loc[ano[ano == b].index.min()] = a
    suma = divs.loc[ano.index].groupby(ano.values).sum()
    return suma, descarto


def cagr_anual_y_racha(divs_reg, ano_actual, anos=5):
    """CAGR a 5 años con dividendos anuales completos y años consecutivos de aumento
    real (> 0,5%). Devuelve (cagr | None, racha, no_confiable)."""
    por_ano, _ = dividendos_anuales_limpios(divs_reg, ano_actual)
    por_ano = por_ano[por_ano > 0]
    if len(por_ano) < 2:
        return None, 0, False
    valores = por_ano.values
    racha = 0
    for i in range(len(valores) - 1, 0, -1):
        if valores[i] > valores[i - 1] * 1.005:
            racha += 1
        else:
            break
    if len(por_ano) >= anos + 1:
        v0, v1, n = float(por_ano.iloc[-(anos + 1)]), float(por_ano.iloc[-1]), anos
    else:
        v0, v1, n = float(por_ano.iloc[0]), float(por_ano.iloc[-1]), len(por_ano) - 1
    if v0 <= 0 or v1 <= 0 or n < 1:
        return None, racha, False
    cagr = (v1 / v0) ** (1 / n) - 1
    if n < 2 or abs(cagr) > CAGR_MAX_CREIBLE:
        return None, racha, True
    return cagr, racha, False


def cagr_punto_a_punto(divs_reg, ex_ultimo, monto_ultimo, anos=5):
    """CAGR a 5 años como lo calcula el lector: (último pago / pago de hace 5 años)^(1/5) - 1.
    Busca el pago regular con fecha ex más cercana a ex_ultimo - 5 años (± 45 días).
    Devuelve (cagr | None, fecha_ex_antigua, monto_antiguo)."""
    if len(divs_reg) == 0 or not monto_ultimo:
        return None, None, None
    objetivo = pd.Timestamp(ex_ultimo) - pd.DateOffset(years=anos)
    dif = (divs_reg.index - objetivo).days
    cerca = [i for i, d in enumerate(dif) if abs(d) <= 45]
    if not cerca:
        return None, None, None
    i = min(cerca, key=lambda k: abs(dif[k]))
    m0 = float(divs_reg.iloc[i])
    if m0 <= 0:
        return None, None, None
    return (monto_ultimo / m0) ** (1 / anos) - 1, _iso(divs_reg.index[i]), m0


_SEC_CIK = None


def roe_sec(ticker, fecha_corte):
    """ROE desde la SEC (XBRL): utilidad neta de los 4 últimos trimestres presentados hasta
    el corte / patrimonio promedio (cierre del último trimestre y de un año antes).
    Devuelve (roe decimal | None, detalle)."""
    global _SEC_CIK
    if not UA_SEC:
        return None, "sin SEC_USER_AGENT"
    try:
        if _SEC_CIK is None:
            pc = CACHE_DIR / "sec_company_tickers.json"
            if not pc.exists():
                r = requests.get("https://www.sec.gov/files/company_tickers.json",
                                 headers={"User-Agent": UA_SEC}, timeout=20)
                pc.write_text(r.text)
            _SEC_CIK = {v["ticker"]: v["cik_str"] for v in json.loads(pc.read_text()).values()}
        cik = _SEC_CIK.get(ticker.replace("-", "."), _SEC_CIK.get(ticker))
        if cik is None:
            return None, "sin CIK"
        pf = CACHE_DIR / f"sec_{ticker}_{FECHA}.json"
        if not pf.exists():
            r = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json",
                             headers={"User-Agent": UA_SEC}, timeout=30)
            if r.status_code != 200:
                return None, f"SEC {r.status_code}"
            pf.write_text(r.text)
            time.sleep(0.15)
        g = json.loads(pf.read_text())["facts"].get("us-gaap", {})
        if "NetIncomeLoss" not in g or "StockholdersEquity" not in g:
            return None, "sin NetIncomeLoss/StockholdersEquity"
        ni = [x for x in g["NetIncomeLoss"]["units"]["USD"] if x["filed"] <= fecha_corte and x.get("start")]
        dur = lambda x: (pd.Timestamp(x["end"]) - pd.Timestamp(x["start"])).days
        q = {}
        for x in ni:
            if 80 <= dur(x) <= 100:
                k = (x["start"], x["end"])
                if k not in q or x["filed"] > q[k][1]:
                    q[k] = (x["val"], x["filed"])
        for x in ni:
            if 350 <= dur(x) <= 380:
                dentro = [(k, v) for k, (v, _) in q.items() if k[0] >= x["start"] and k[1] <= x["end"]]
                if len(dentro) == 3 and not any(k[1] == x["end"] for k, _ in dentro):
                    q[(max(k[1] for k, _ in dentro), x["end"])] = (x["val"] - sum(v for _, v in dentro), x["filed"])
        porfin = {}
        for (s, e), (v, f) in q.items():
            porfin[e] = v
        fines = sorted(porfin)[-4:]
        if len(fines) < 4:
            return None, "menos de 4 trimestres"
        ni_ttm = sum(porfin[e] for e in fines)
        eq = {x["end"]: x["val"] for x in g["StockholdersEquity"]["units"]["USD"]
              if x["filed"] <= fecha_corte and not x.get("start")}
        e1 = eq.get(fines[-1])
        ant = [e for e in eq if abs((pd.Timestamp(e) - (pd.Timestamp(fines[-1]) - pd.DateOffset(years=1))).days) <= 20]
        e0 = eq.get(ant[0]) if ant else None
        if not e1 or e1 <= 0:
            return None, "patrimonio <= 0"
        prom = (e1 + e0) / 2 if (e0 and e0 > 0) else e1
        return ni_ttm / prom, f"SEC: utilidad 12m al {fines[-1]} / patrimonio promedio"
    except Exception as ex:
        return None, f"error SEC: {type(ex).__name__}"


def eps_trimestral_coincide(eps_ttm, eps_trimestres):
    """True/False si eps_ttm coincide (±3%) con la suma de los 4 últimos trimestres; None si
    no hay 4 trimestres."""
    v = [x for x in eps_trimestres if x is not None and x == x][:4]
    if len(v) < 4 or not eps_ttm:
        return None
    s = sum(v)
    return bool(abs(eps_ttm - s) <= 0.03 * max(abs(s), 1e-9))


def campos_dividendo(ticker, divs_yf, fecha_corte):
    """Todos los campos de dividendo, sin acceso a la red (los datos se pasan).
    D0 sale solo de yfinance, fechado por la fecha ex-dividendo.
    fecha_corte en formato 'AAAA-MM-DD'."""
    flags = []
    reg = dividendos_regulares_yf(divs_yf, fecha_corte)
    info, fuente = None, None
    if len(reg) > 0:
        pseudo = [(_iso(i), float(v), _iso(i)) for i, v in reg.items()]
        info = d0_pagado(pseudo, fecha_corte)
        fuente = "yfinance (fecha ex-dividendo)"
    if info is None:
        return {"d0_pagado": None, "flags": ["D0=N/D"]}
    if info["especiales"]:
        flags.append(f"especiales_excluidos={len(info['especiales'])}")
    if info["pagos_raros"]:
        flags.append(f"frecuencia_irregular; pagos_D0={info['n_pagos']}")
    ano = int(fecha_corte[:4])
    cagr_a, racha, no_conf = cagr_anual_y_racha(reg, ano)
    if no_conf:
        flags.append("cagr_anual_no_confiable")
    cagr_p, ex_ant, m_ant = cagr_punto_a_punto(reg, info["ex_ultimo"], info["monto_ultimo"])
    if cagr_p is None:
        flags.append("cagr_punto_a_punto=N/D")
    return {
        "d0_pagado":     info["d0"],
        "pagos_usados":  " + ".join(f"{p[1]:g} ({p[2]})" for p in info["pagos"]),
        "n_pagos":       info["n_pagos"],
        "fecha_ultimo":  info["fecha_ultimo"],
        "fuente_d0":     fuente,
        "cagr_anual":    cagr_a,
        "racha":         racha,
        "cagr_puntual":  cagr_p,
        "pago_antiguo":  f"{m_ant:g} (ex {ex_ant})" if m_ant else None,
        "flags":         flags,
    }


def precio_maximo_ddrm(D0, g, r=R_REQUERIDA):
    """Precio máximo: D0 x (1 + g) / (r - g). None si r <= g."""
    if D0 is None or g is None or r <= g:
        return None
    return D0 * (1 + g) / (r - g)


def g_metodo(cagr_puntual, cagr_anual, roe, payout):
    """g: el menor entre los CAGR a 5 años disponibles y ROE x (1 - payout), con
    tope de 7%. ROE o payout ausentes -> (None, motivo). Valores en decimal."""
    if roe is None or payout is None:
        return None, None, "roe_o_payout_N/D"
    g_sost = roe * (1 - payout)
    hist = [x for x in (cagr_puntual, cagr_anual) if x is not None]
    if not hist:
        return None, g_sost, "cagr_N/D"
    g = min(min(hist), g_sost, G_TOPE)
    motivo = ""
    if g < 0:
        motivo = "g_negativo"
    return g, g_sost, motivo


def obtener_datos_ticker(ticker):
    """Extrae todos los datos relevantes de un ticker vía yfinance."""
    cached = cargar_cache(ticker)
    if cached:
        if not cached.get("precio"):
            return {"ticker": ticker, "ok": False, "error": "Sin cotización de Yahoo"}
        return cached

    try:
        t = yf.Ticker(ticker)
        info = t.info or {}

        # Datos base
        precio       = info.get("regularMarketPrice") or info.get("currentPrice") or 0
        if precio <= 0:
            return {"ticker": ticker, "ok": False, "error": "Sin cotización de Yahoo"}
        _yield_raw   = info.get("dividendYield") or 0
        # yfinance casi siempre devuelve decimal (0.0207 = 2.07%).
        # Solo dividimos por 100 si el valor supera 1.0 (>100% yield es imposible en decimal).
        div_yield_raw = (_yield_raw / 100) if _yield_raw > 1.0 else _yield_raw
        # D0 = dividendos regulares de los últimos 12 meses (no el dividendRate de Yahoo)
        div_indicado = info.get("dividendRate") or 0          # informativo: último anunciado x frecuencia
        try:
            divs_yf = t.dividends
        except Exception:
            divs_yf = None
        lib = campos_dividendo(ticker, divs_yf, FECHA_CORTE)
        div_rate = lib.get("d0_pagado") or 0
        if precio > 0 and div_rate > 0:
            div_yield, yield_source = div_rate / precio, "D0 / precio"
        else:
            div_yield, yield_source = div_yield_raw, "Yahoo"

        payout       = info.get("payoutRatio")               # puede ser None
        roe_raw      = info.get("returnOnEquity")            # puede ser None
        roe          = roe_raw if roe_raw is not None else 0
        fcf          = info.get("freeCashflow") or 0
        market_cap   = info.get("marketCap") or 0
        sector       = info.get("sector") or "N/D"
        industria    = info.get("industry") or "N/D"
        nombre       = info.get("shortName") or ticker
        acciones     = info.get("sharesOutstanding") or 0
        ebitda       = info.get("ebitda") or 0
        deuda_total  = info.get("totalDebt") or 0
        # Deuda NETA = deuda total - caja
        # yfinance devuelve "totalCash" en versiones recientes, no "cash" ni "cashAndCashEquivalents"
        cash         = (info.get("totalCash") or info.get("cash")
                        or info.get("cashAndCashEquivalents") or 0)
        deuda_neta   = max(deuda_total - cash, 0)   # nunca negativa en el ratio
        eps_ttm      = info.get("trailingEps") or 0
        eps_fwd      = info.get("forwardEps") or 0
        beta         = info.get("beta") or 0

        # Datos para foso económico (Dorsey)
        roa          = info.get("returnOnAssets")
        gross_margin = info.get("grossMargins")
        # FIX v2.2: info.get("operatingIncome"), "totalAssets", "currentLiabilities"
        # devuelven None en yfinance actual. El "or 0" los convierte silenciosamente
        # en 0, haciendo que roic_est = 0 para todos los tickers.
        # Solución: leer desde t.financials (EBIT) y t.balance_sheet directamente.
        op_income    = None   # se rellena desde t.financials abajo
        total_assets = None   # se rellena desde t.balance_sheet abajo
        curr_liab    = None   # se rellena desde t.balance_sheet abajo
        try:
            fin = t.financials
            if fin is not None and not fin.empty:
                for lbl in ["EBIT", "Total Operating Income As Reported",
                            "Operating Income", "Operating Profit"]:
                    if lbl in fin.index:
                        val = fin.loc[lbl].dropna()
                        if len(val) > 0:
                            op_income = float(val.iloc[0])
                            break
        except Exception:
            pass
        try:
            bs = t.balance_sheet
            if bs is not None and not bs.empty:
                for lbl in ["Total Assets", "TotalAssets"]:
                    if lbl in bs.index:
                        val = bs.loc[lbl].dropna()
                        if len(val) > 0:
                            total_assets = float(val.iloc[0])
                            break
                for lbl in ["Current Liabilities", "Total Current Liabilities",
                            "CurrentLiabilities"]:
                    if lbl in bs.index:
                        val = bs.loc[lbl].dropna()
                        if len(val) > 0:
                            curr_liab = float(val.iloc[0])
                            break
        except Exception:
            pass

        # Deuda NETA / EBITDA (corrige bug anterior que usaba deuda bruta)
        deuda_ebitda = (deuda_neta / ebitda) if ebitda > 0 else 99.0

        # FCF payout con D0 (dividendos pagados x acciones / FCF)
        div_rate_estimado = False
        div_total_pagado = div_rate * acciones if acciones > 0 else 0
        if fcf > 0 and div_total_pagado > 0:
            fcf_payout = div_total_pagado / fcf
        elif fcf < 0 and div_total_pagado > 0:
            fcf_payout = 99.0  # FCF negativo y dividendo conocido — señal de riesgo
        else:
            fcf_payout = None

        # payout = D0 / EPS de 12 meses (mismo período)
        payout_yahoo = payout
        payout_eps = (div_rate / eps_ttm) if (eps_ttm > 0 and div_rate > 0) else None

        # ¿eps_ttm coincide con los 4 últimos trimestres reportados?
        eps_ok = None
        try:
            qis = t.quarterly_income_stmt
            if qis is not None and "Diluted EPS" in qis.index:
                serie = qis.loc["Diluted EPS"]
                serie = serie[[pd.Timestamp(c) <= pd.Timestamp(FECHA_CORTE) for c in serie.index]]
                eps_ok = eps_trimestral_coincide(eps_ttm, list(serie.values))
        except Exception:
            pass

        # ROE ausente en Yahoo -> SEC (utilidad neta 12 meses / patrimonio promedio)
        roe_fuente = "Yahoo"
        if roe_raw is None:
            _roe_s, _det = roe_sec(ticker, FECHA_CORTE)
            if _roe_s is not None:
                roe_raw, roe, roe_fuente = _roe_s, _roe_s, _det
            else:
                roe_fuente = f"N/D ({_det})"

        # CAGR dividendo y años consecutivos
        # CAGR por años completos, racha limpia y CAGR punto a punto
        cagr_div_5y  = lib.get("cagr_anual")
        anos_crec    = lib.get("racha", 0) or 0
        cagr_puntual = lib.get("cagr_puntual")

        # EPS CAGR 5Y (usando historial de earnings si disponible)
        eps_cagr = 0.0
        try:
            earnings = t.earnings_history
            if earnings is not None and not earnings.empty and len(earnings) >= 5:
                eps_vals = earnings["epsActual"].dropna()
                if len(eps_vals) >= 5:
                    e0 = float(eps_vals.iloc[-5])
                    e5 = float(eps_vals.iloc[-1])
                    if e0 > 0 and e5 > 0:
                        eps_cagr = (e5 / e0) ** (1 / 5) - 1
        except Exception:
            pass

        # FCF growth (comparamos FCF con trailing FCF si disponible)
        fcf_growth = 0.0
        try:
            cf = t.cashflow
            if cf is not None and not cf.empty:
                filas_fcf = [r for r in cf.index if "Free Cash Flow" in str(r)
                             or ("Operating" in str(r) and "Capital" in str(r))]
                if "Free Cash Flow" in cf.index:
                    fcf_hist = cf.loc["Free Cash Flow"].dropna()
                    if len(fcf_hist) >= 2:
                        fcf_old = float(fcf_hist.iloc[-1])
                        fcf_new = float(fcf_hist.iloc[0])
                        if fcf_old > 0 and fcf_new > 0:
                            fcf_growth = (fcf_new / fcf_old) ** (1 / max(len(fcf_hist) - 1, 1)) - 1
        except Exception:
            pass


        # Flags de calidad de datos — None = dato ausente, no cero
        data_flags = []
        if div_rate_estimado:      data_flags.append("div_rate=0→D0_est_por_yield")
        if payout_eps is None:     data_flags.append("payout_eps=N/A")
        if fcf_payout is None:     data_flags.append("fcf_payout=N/A")
        if roe_raw is None:        data_flags.append("roe=N/A")
        if ebitda == 0:            data_flags.append("ebitda=N/A→D/EBITDA=99")
        if eps_cagr == 0.0:        data_flags.append("eps_cagr=N/A")
        if yield_source == "DPS/precio": data_flags.append("yield_corregido_a_DPS/P")
        # anos_crec_div=0 cuando yfinance no devuelve historial → marcar como no verificable
        if anos_crec == 0 and cagr_div_5y is None:
            data_flags.append("anos_div=no_verificable")
        data_flags.extend(lib.get("flags", []))
        if eps_ok is False:
            data_flags.append("eps_ttm≠4_últimos_trimestres")
        if roe_fuente != "Yahoo":
            data_flags.append(f"roe={'SEC' if roe_fuente.startswith('SEC') else 'N/D'}")
        # FIX v2.2: marcar ROIC como no calculable cuando algún componente es None
        if op_income is None:      data_flags.append("op_income=N/A→roic_est=N/A")
        if total_assets is None:   data_flags.append("total_assets=N/A→roic_est=N/A")
        if curr_liab is None:      data_flags.append("curr_liab=N/A→roic_est=N/A")

        datos = {
            "ticker":        ticker,
            "nombre":        nombre,
            "sector":        sector,
            "industria":     industria,
            "precio":        round(precio, 2),
            "market_cap_M":  round(market_cap / 1e6, 0),
            "div_yield":     round(div_yield * 100, 2),       # en %
            "div_rate_D0":   round(div_rate, 4),
            "D0 ($)":        round(div_rate, 4) if div_rate else None,
            "Pagos usados":  lib.get("pagos_usados"),
            "Fecha ex del último pago": lib.get("fecha_ultimo"),
            "Dividendo indicado ($)": round(div_indicado, 4) if div_indicado else None,
            "fuente_D0":     lib.get("fuente_d0"),
            "yield_yahoo":   round(div_yield_raw * 100, 2),
            "yield_source":  yield_source,
            "anos_crec_div": anos_crec,
            "cagr_div_5y":   round(cagr_div_5y * 100, 2) if cagr_div_5y is not None else None,  # años completos
            "cagr_puntual_5y": round(cagr_puntual * 100, 2) if cagr_puntual is not None else None,
            "pago_hace_5_anos": lib.get("pago_antiguo"),
            "eps_cagr_5y":   round(eps_cagr * 100, 2) if eps_cagr != 0.0 else None,
            "payout_eps":    round(payout_eps * 100, 2) if payout_eps is not None else None,  # D0 / EPS
            "payout_yahoo":  round(payout_yahoo * 100, 2) if payout_yahoo is not None else None,
            "fcf_payout":    round(fcf_payout * 100, 2) if fcf_payout is not None else None,
            "roe":           round(roe * 100, 2) if roe_raw is not None else None,
            "roe_fuente":    roe_fuente,
            "eps_coincide_trimestres": eps_ok,
            "deuda_ebitda":  round(deuda_ebitda, 2),   # deuda NETA/EBITDA
            "deuda_neta_M":  round(deuda_neta / 1e6, 1),
            "cash_M":        round(cash / 1e6, 1),
            "fcf_M":         round(fcf / 1e6, 1),
            "fcf_growth":    round(fcf_growth * 100, 2),
            "eps_ttm":       round(eps_ttm, 3),
            "eps_fwd":       round(eps_fwd, 3),
            "beta":          round(beta, 2),
            # Foso económico
            "roa":           round(roa * 100, 2) if roa is not None else None,
            "gross_margin":  round(gross_margin * 100, 2) if gross_margin is not None else None,
            "op_income_M":   round(op_income / 1e6, 1) if op_income is not None else None,
            "total_assets_M":round(total_assets / 1e6, 1) if total_assets is not None else None,
            "curr_liab_M":   round(curr_liab / 1e6, 1) if curr_liab is not None else None,
            # Trazabilidad
            "data_flags":    "; ".join(data_flags) if data_flags else "",
            "datos_as_of":   FECHA,
            "ok":            True,
        }

        guardar_cache(ticker, datos)
        return datos

    except Exception as e:
        return {"ticker": ticker, "ok": False, "error": str(e)}

# Sectores que yfinance clasifica como Real Estate (REITs)
SECTORES_REIT = {"Real Estate"}

# ── Scoring Foso Económico — Pat Dorsey ───────────────────────────────────────
# Densidad de fosos por sector (ch09 Dorsey: % empresas con moat narrow+wide)
def numero_finito(value):
    return value is not None and math.isfinite(value)


SECTOR_MOAT_PTS = {
    "Technology":               3,
    "Communication Services":   3,
    "Financial Services":       3,
    "Healthcare":               2,
    "Health Care":              2,
    "Consumer Defensive":       2,
    "Industrials":              2,
    "Consumer Cyclical":        1,
    "Energy":                   1,
    "Real Estate":              1,
    "Utilities":                0,
    "Basic Materials":          0,
}

def score_foso_economico(row: dict) -> dict:
    """
    Score /20 basado en proxies cuantitativos del marco Dorsey (ch09, ch11).
    1. ROIC estimado       → 8 pts  (NOPAT / capital invertido; op_income_M = operatingIncome)
    2. Margen bruto        → 4 pts  (proxy intangibles / pricing power)
    3. ROA sostenido       → 4 pts  (Dorsey: ROA ≥ 7% = ventaja probable)
    4. Densidad sector     → 3 pts  (tabla Morningstar ch09)

    LIMITACIÓN IMPORTANTE: este score es un proxy cuantitativo puntual.
    Dorsey exige además (a) historial sostenido de ROIC (5–10 años) y
    (b) identificación de la fuente estructural del moat (intangibles,
    switching costs, network effects, cost advantage) y evaluación de erosión.
    El campo moat_proxy NO equivale a un moat confirmado.
    """
    # ── ROIC estimado: NOPAT / Capital Invertido ──
    # FIX v2.2: si op_income_M/total_assets_M/curr_liab_M son None, no calcular ROIC.
    # Antes "or 0" convertía None → 0 → roic_est = 0 para todos los tickers.
    op_income_M_raw = row.get("op_income_M")
    total_assets_raw = row.get("total_assets_M")
    curr_liab_raw   = row.get("curr_liab_M")
    roic_disponible = all(numero_finito(v) for v in (op_income_M_raw, total_assets_raw, curr_liab_raw))
    roic_disponible = roic_disponible and total_assets_raw > curr_liab_raw
    if roic_disponible:
        op_income   = op_income_M_raw * 1e6
        tax_rate    = 0.25
        assets      = total_assets_raw * 1e6
        curr_liab_v = curr_liab_raw * 1e6
        inv_capital = assets - curr_liab_v
        roic        = (op_income * (1 - tax_rate)) / inv_capital * 100
    else:
        roic        = None   # dato ausente — no se presenta como 0

    pts_roic = 0 if roic is None else (8 if roic >= 20 else (6 if roic >= 15 else (3 if roic >= 10 else 0)))

    # ── Margen bruto ──
    gm_raw = row.get("gross_margin")
    gm = gm_raw if numero_finito(gm_raw) else 0
    pts_gm = 4 if gm >= 50 else (2 if gm >= 35 else (1 if gm >= 20 else 0))

    # ── ROA ──
    roa_raw = row.get("roa")
    roa = roa_raw if numero_finito(roa_raw) else 0
    pts_roa = 4 if roa >= 10 else (2 if roa >= 7 else (1 if roa >= 5 else 0))

    # ── Densidad sector ──
    sector    = row.get("sector") or ""
    pts_sec   = SECTOR_MOAT_PTS.get(sector, 0 if sector in {"", "N/D"} else 1)

    # La escala previa alcanzaba 19. Normalizar mantiene los umbrales y el orden.
    total_pts = round((pts_roic + pts_gm + pts_roa + pts_sec) * 20 / 19)
    faltantes = [nombre for nombre, disponible in (
        ("ROIC", roic is not None), ("Margen bruto", numero_finito(gm_raw)),
        ("ROA", numero_finito(roa_raw)), ("Sector", sector not in {"", "N/D"}),
    ) if not disponible]

    # Proxy cuantitativo de calidad (NO es clasificación de moat Dorsey confirmada).
    # Renombrado de moat_flag a moat_proxy para evitar confusión.
    # Requiere verificación cualitativa: fuente estructural + historial ROIC 5-10Y.
    moat_score = (
        (2 if (roic is not None and roic >= 15) else (1 if (roic is not None and roic >= 10) else 0)) +
        (1 if gm   >= 35 else 0) +
        (1 if roa  >= 7  else 0)
    )
    moat_proxy = (
        "Alta calidad (proxy)" if moat_score >= 4 else
        ("Media calidad (proxy)" if moat_score >= 2 else "Débil calidad (proxy)")
    )
    if roic is None:
        moat_proxy = "Calidad (proxy) N/A — ROIC no calculable"

    return {
        "pts_foso":    total_pts,
        "foso_datos_faltantes": "; ".join(faltantes),
        "roic_est":    round(roic, 1) if roic is not None else None,
        "moat_proxy":  moat_proxy,   # antes: moat_flag (renombrado en v2.0)
    }


def calcular_score_motor(row: dict) -> int:
    """
    Score /100 para capa MOTOR. 6 dimensiones basadas en Josh Peters + Pat Dorsey.

    Dimensión                 Pts
    ─────────────────────────────
    Seguridad dividendo        25  (FCF payout + EPS payout + Deuda/EBITDA)
    Crecimiento dividendo      20  (CAGR 5Y + años consecutivos + g sostenible)
    Foso económico             20  (ROIC + margen bruto + ROA + sector density)
    Retorno total Y+G          15  (Yield + g ≥ 9%)
    Calidad del negocio        10  (ROE + FCF growth)
    Valoración DDRM            10  (margen seguridad con r=9%)
    """
    score = 0

    # ── 1. Seguridad dividendo (25 pts) ──
    # Usar None explícito para datos ausentes — no asumir 0% (aparentemente excelente)
    fcf_pay_raw = row.get("fcf_payout")
    eps_pay_raw = row.get("payout_eps")
    fcf_pay = fcf_pay_raw if fcf_pay_raw is not None else 99   # ausente = máximo riesgo
    eps_pay = eps_pay_raw if eps_pay_raw is not None else 99
    de_raw  = row.get("deuda_ebitda")
    de      = de_raw if numero_finito(de_raw) else 99

    pts_fcf = 10 if fcf_pay <= 50 else (7 if fcf_pay <= 70 else (4 if fcf_pay <= 85 else 0))
    pts_eps = 10 if eps_pay <= 50 else (7 if eps_pay <= 65 else (4 if eps_pay <= 80 else 0))
    pts_de  = 5  if de <= 1.5     else (3 if de <= 2.5     else (1 if de <= 4.0    else 0))
    score  += min(pts_fcf + pts_eps + pts_de, 25)

    # ── 2. Crecimiento dividendo (20 pts) ──
    cagr   = row.get("cagr_div_5y") or 0
    anos   = row.get("anos_crec_div") or 0
    g_sost = row.get("g_sostenible") or 0

    pts_cagr  = 8 if cagr >= 10  else (6 if cagr >= 7   else (3 if cagr >= 3   else 0))
    pts_anos  = 7 if anos >= 15  else (5 if anos >= 10  else (3 if anos >= 5   else (1 if anos >= 3 else 0)))
    pts_gsost = 5 if g_sost >= 8 else (3 if g_sost >= 5 else (1 if g_sost >= 2 else 0))
    score    += min(pts_cagr + pts_anos + pts_gsost, 20)

    # ── 3. Foso económico (20 pts) — Dorsey ──
    foso = score_foso_economico(row)
    score += foso["pts_foso"]

    # ── 4. Retorno total Y+G (15 pts) ──
    # g_usado, con tope de 7%. Sin g (DDRM = N/D) = dato ausente = 0 pts.
    yld   = row.get("div_yield") or 0
    g_b   = row.get("g_usado")
    yg    = (yld + g_b) if (g_b is not None and g_b == g_b) else None

    if yg is None:
        pts_yg = 0
    else:
        pts_yg = 15 if yg >= 12 else (12 if yg >= 10 else (8 if yg >= 9 else (3 if yg >= 7 else 0)))
    score += pts_yg

    # ── 5. Calidad del negocio (10 pts) ──
    roe      = row.get("roe") or 0
    fcf_grw  = row.get("fcf_growth") or 0

    pts_roe      = 6 if roe >= 20    else (4 if roe >= 15    else (2 if roe >= 10 else 0))
    pts_fcfgrw   = 4 if fcf_grw >= 8 else (2 if fcf_grw >= 3 else 0)
    score       += min(pts_roe + pts_fcfgrw, 10)

    # ── 6. Valoración DDRM (10 pts) ──
    mg = row.get("margen_seg_%")
    if mg is not None:
        pts_mg = 10 if mg >= 25 else (7 if mg >= 15 else (4 if mg >= 5 else (1 if mg >= 0 else 0)))
    else:
        pts_mg = 0
    score += pts_mg

    return min(score, 100)

# Criterios específicos para REITs en el universo Motor (nivel 1)
# - AFFO Payout: usamos payout_eps como proxy FFO (< 90%)
# - ROE: no aplica (la depreciación distorsiona el patrimonio)
# - FCF payout: no aplica (los REITs distribuyen por ley ≥ 90% de ingresos imponibles)
# - Deuda/EBITDA: hasta 6x es normal estructuralmente para REITs
CRITERIOS_REIT = {
    "yield_min":         0.04,    # ≥ 4% — los REITs deben ofrecer yield real
    "yield_max":         0.12,    # < 12% — trampa de rendimiento
    "anos_crecimiento":  3,       # ≥ 3 años (los REITs son más sensibles a ciclos)
    "cagr_div_5y_min":   0.02,    # CAGR ≥ 2% (crecimiento modesto pero estable)
    "affo_payout_max":   90.0,    # Proxy FFO payout ≤ 90% (payout_eps en %)
    "deuda_ebitda_max":  6.0,     # D/EBITDA ≤ 6x — normal para REITs
    "market_cap_min":    1e9,     # ≥ $1B
}

# ── Nivel 1 — Filtros cuantitativos ───────────────────────────────────────────
def aplicar_filtros_nivel1(df):
    """Aplica los criterios diferenciando REITs del resto."""
    c  = CRITERIOS
    cr = CRITERIOS_REIT

    es_reit = df["sector"].isin(SECTORES_REIT)

    # Columnas None-safe para la máscara de DESCUBRIMIENTO (red amplia).
    # Filosofía: dato ausente NO excluye automáticamente en el filtro de descubrimiento.
    # El data_flags ya registra la ausencia. El BUY_GATE usará fill=999 (estricto).
    # payout_eps=None → fill=0 (permisivo): la candidata pasa, el analista verifica.
    # fcf_payout=None → fill=0: ídem (yfinance frecuentemente devuelve dividendRate=0).
    # roe=None → fill=-999: si no hay ROE no puede pasar el umbral de 8%.
    # anos_crec_div: fill=-1 → "no verificable" NO pasa el filtro de años (correcto).
    payout_eps_fill  = df["payout_eps"].fillna(0)    # None = dato ausente → pasa filtro descubrimiento
    fcf_payout_fill  = df["fcf_payout"].fillna(0)    # None = dato ausente → pasa filtro descubrimiento
    roe_fill         = df["roe"].fillna(-999)         # None = dato ausente → NO pasa (ROE es obligatorio)
    anos_crec_fill   = df["anos_crec_div"].fillna(-1) # None = no verificable → NO pasa el umbral de años

    # ── Filtro para empresas normales ──
    mask_normal = (
        ~es_reit &
        (df["div_yield"]     >= c["yield_min"] * 100) &
        (df["div_yield"]     <  c["yield_max"] * 100) &
        (anos_crec_fill      >= c["anos_crecimiento"]) &
        (df["cagr_div_5y"]   >= c["cagr_div_5y_min"] * 100) &
        (payout_eps_fill     <= c["payout_max"] * 100) &
        (fcf_payout_fill     <= c["fcf_payout_max"] * 100) &
        (roe_fill            >= c["roe_min"] * 100) &
        (df["deuda_ebitda"]  <= c["deuda_ebitda_max"]) &
        (df["market_cap_M"]  >= c["market_cap_min"] / 1e6) &
        (df["fcf_M"]         >  0)
    )

    # ── Filtro REIT (AFFO aproximado con payout EPS, sin ROE, sin FCF payout) ──
    mask_reit = (
        es_reit &
        (df["div_yield"]     >= cr["yield_min"] * 100) &
        (df["div_yield"]     <  cr["yield_max"] * 100) &
        (anos_crec_fill      >= cr["anos_crecimiento"]) &
        (df["cagr_div_5y"]   >= cr["cagr_div_5y_min"] * 100) &
        (payout_eps_fill     <= cr["affo_payout_max"]) &   # proxy FFO payout
        (df["deuda_ebitda"]  <= cr["deuda_ebitda_max"]) &
        (df["market_cap_M"]  >= cr["market_cap_min"] / 1e6)
    )

    df["pasa_n1"]   = mask_normal | mask_reit
    df["tipo"]      = np.where(es_reit, "REIT", "Acción")
    df["criterios"] = np.where(es_reit, "REIT (AFFO/D/EBITDA≤6x)", "Estándar")

    # ── BUY_GATE por tipo de activo ──────────────────────────────────────────────
    # No es un filtro: todas las candidatas del Nivel 1 siguen adelante.
    # BUY_GATE es estricto: datos ausentes NO cumplen (fill=999 = peor caso).
    # La regla se aplica de forma diferente según tipo de activo:
    #   - Acciones: payout EPS, FCF payout, ROE ≥ 15%, D/EBITDA ≤ 2.5× (≤ 3× utilities reguladas)
    #   - REITs:    NO aplica ROE (equity distorsionado por depreciación);
    #               NO aplica FCF payout (obligados a distribuir ≥ 90%);
    #               usa payout_eps como PROXY de AFFO payout ≤ 85%;
    #               D/EBITDA ≤ 4× (estructuralmente mayor que acciones).
    #               LIMITACIÓN: el AFFO real hay que leerlo en el informe de la empresa.
    #   - BDCs:     usa payout sobre NII; aquí aproximamos con payout_eps.
    #               D/EBITDA ≤ 3× (regulación 1940 Act).
    #               LIMITACIÓN: NII real no está en yfinance; resultado es proxy.
    bg = BUY_GATE
    payout_eps_gate = df["payout_eps"].fillna(999)
    fcf_payout_gate = df["fcf_payout"].fillna(999)

    # Identificar tipo de activo
    es_reit_gate = df["sector"].isin(SECTORES_REIT)
    es_utility_regulada = df["industria"].fillna("").str.startswith("Utilities - Regulated")
    deuda_max_accion = np.where(es_utility_regulada, bg["deuda_neta_max_utility_regulada"], bg["deuda_neta_max"])
    # BDCs: yfinance no tiene campo específico. Lista de BDCs conocidas; amplíala si hace falta
    BDC_TICKERS = {"MAIN","ARCC","HTGC","GBDC","TPVG","BXSL","FS","OBDC"}
    es_bdc = df["ticker"].isin(BDC_TICKERS)

    # Gate para acciones normales
    gate_accion = (
        ~es_reit_gate & ~es_bdc &
        (df["div_yield"]     >= bg["yield_min"] * 100) &
        (payout_eps_gate.between(0, bg["payout_eps_max"] * 100)) &
        (fcf_payout_gate.between(0, bg["fcf_payout_max"] * 100)) &
        (roe_fill            >= bg["roe_min"] * 100) &
        (df["deuda_ebitda"]  <= deuda_max_accion) &
        (anos_crec_fill      >= bg["anos_crec_min"]) &
        (df["fcf_M"]         >  0)
    )
    # Gate para REITs: sin ROE, sin FCF payout; payout_eps = proxy AFFO ≤ 85%;
    # D/EBITDA ≤ 4×; FCF no aplica (REITs pagan por ley). Datos ausentes = N/A = no cumple.
    gate_reit = (
        es_reit_gate & ~es_bdc &
        (df["div_yield"]     >= bg["yield_min"] * 100) &
        (payout_eps_gate     <= 85) &   # proxy AFFO: ausente → 999 → no cumple
        (df["deuda_ebitda"]  <= 4.0) &
        (anos_crec_fill      >= bg["anos_crec_min"])
        # ROE y FCF payout NO aplican para REITs
    )
    # Gate para BDCs: payout sobre NII aproximado con payout_eps; D/EBITDA ≤ 3×
    gate_bdc = (
        es_bdc &
        (df["div_yield"]     >= bg["yield_min"] * 100) &
        (payout_eps_gate     <= 90) &   # NII payout proxy: ≤ 90%
        (df["deuda_ebitda"]  <= 3.0) &
        (anos_crec_fill      >= bg["anos_crec_min"])
    )
    cumple_gate = gate_accion | gate_reit | gate_bdc

    # Registrar qué tipo de gate se aplicó (trazabilidad)
    df["buy_gate_tipo"] = np.where(es_bdc, "BDC(proxy_NII)",
                          np.where(es_reit_gate, "REIT(proxy_AFFO)", "Acción"))

    # FIX v2.2: BUY_GATE de tres estados: True / False / "INCOMPLETO"
    # "INCOMPLETO" cuando el gate depende de datos esenciales ausentes.
    # Para acciones: roe es esencial (sin él no se puede verificar calidad del negocio).
    # Para REITs/BDCs: payout_eps ausente impide verificar sostenibilidad del dividendo.
    # Si el dato es None (no 0) y es obligatorio para ese tipo de gate → "INCOMPLETO".
    roe_ausente         = df["roe"].isna()
    payout_ausente      = df["payout_eps"].isna()
    incompleto_accion   = (~es_reit_gate & ~es_bdc & roe_ausente)
    incompleto_reit_bdc = ((es_reit_gate | es_bdc) & payout_ausente)
    incompleto          = incompleto_accion | incompleto_reit_bdc

    df["cumple_buy_gate"] = np.where(
        incompleto,
        "INCOMPLETO",
        np.where(cumple_gate, "True", "False")
    )

    if SECTORES_EXCLUIDOS:
        df["pasa_n1"] = df["pasa_n1"] & (~df["sector"].isin(SECTORES_EXCLUIDOS))

    return df

# ── Nivel 2 — DDRM ─────────────────────────────────────────────────────────────
def nivel2_ddrm(df_n1):
    """g = el menor entre CAGR 5 años punto a punto, CAGR 5 años por años completos y
    ROE x (1 - payout), con tope de 7%. Precio máximo = D0 x (1 + g) / (r - g), r = 9%.
    Semáforo con r = 9%: Descuento (precio <= 80% del precio máximo), Margen estrecho
    (precio <= precio máximo), Caro (lo supera), Sin datos (DDRM = N/D)."""
    filas = []
    for _, row in df_n1.iterrows():
        precio = row["precio"]
        D0     = row.get("div_rate_D0")
        D0     = D0 if (D0 is not None and D0 == D0 and D0 > 0) else None
        roe_p  = row.get("roe")
        pay_p  = row.get("payout_eps")
        roe    = roe_p / 100 if (roe_p is not None and roe_p == roe_p) else None
        payout = pay_p / 100 if (pay_p is not None and pay_p == pay_p) else None
        cp     = row.get("cagr_puntual_5y")
        ca     = row.get("cagr_div_5y")
        cp     = cp / 100 if (cp is not None and cp == cp) else None
        ca     = ca / 100 if (ca is not None and ca == ca) else None

        g, g_sost, motivo = g_metodo(cp, ca, roe, payout)
        if D0 is None:
            g, motivo = None, "D0=N/D"

        p9 = precio_maximo_ddrm(D0, g, R_REQUERIDA) if g is not None else None

        if p9:
            mg_seg = (p9 - precio) / p9 * 100
            if precio <= p9 * 0.80:
                semaforo = "🟢 Descuento"
            elif precio <= p9:
                semaforo = "🟡 Margen estrecho"
            else:
                semaforo = "🔴 Caro"
            p9_sens = precio_maximo_ddrm(D0, g - 0.01, R_REQUERIDA)
            caida   = (1 - p9_sens / p9) if p9_sens else None
            fragil  = "Sí" if (caida is not None and caida > CAIDA_FRAGIL) else "No"
        else:
            mg_seg, semaforo, p9_sens, caida, fragil = None, "⚪ Sin datos", None, None, None

        yld     = row["div_yield"]
        yield_g = (yld + g * 100) if g is not None else None
        alerta  = ("Sí" if yield_g > ALERTA_RETORNO else "No") if yield_g is not None else None

        if g is not None:
            supuestos_str = (f"r=9%; g={round(g*100,2)}% = min(CAGR punto a punto "
                             f"{'N/D' if cp is None else round(cp*100,2)}%, CAGR años completos "
                             f"{'N/D' if ca is None else round(ca*100,2)}%, ROE x (1-payout) "
                             f"{round(g_sost*100,2)}%, tope 7%)" + (f"; {motivo}" if motivo else ""))
        else:
            supuestos_str = f"DDRM=N/D ({motivo})"

        fila_base = {
            **row.to_dict(),
            "g_sostenible":   round(g_sost * 100, 2) if g_sost is not None else None,
            "g_usado":        round(g * 100, 2) if g is not None else None,
            "precio_maximo":  round(p9, 2) if p9 else None,
            "margen_seg_%":   round(mg_seg, 1) if mg_seg is not None else None,
            "yield_g":        round(yield_g, 2) if yield_g is not None else None,
            "semaforo":       semaforo,
            "Precio máximo con g - 1 punto": round(p9_sens, 2) if p9_sens else None,
            "Caída (%)":      round(caida * 100, 1) if caida is not None else None,
            "Supuesto frágil": fragil,
            "Alerta retorno > 10%": alerta,
            "ddrm_supuestos": supuestos_str,
        }

        foso     = score_foso_economico(fila_base)
        score100 = calcular_score_motor(fila_base)
        fila_base.update({
            "roic_est":   foso["roic_est"],
            "moat_proxy": foso["moat_proxy"],
            "pts_foso":   foso["pts_foso"],
            "foso_datos_faltantes": foso["foso_datos_faltantes"],
            "score_100":  score100,
        })
        filas.append(fila_base)

    df = pd.DataFrame(filas)
    if "score_100" in df.columns:
        df = df.sort_values(["score_100", "margen_seg_%"], ascending=[False, False],
                            na_position="last")
    return df

# Columnas del CSV de resultados, en orden de lectura
COLUMNAS_SALIDA = [
    "score_100", "semaforo", "cumple_buy_gate", "moat_proxy", "tipo", "ticker", "nombre", "sector", "industria",
    "precio", "market_cap_M",
    "div_yield", "D0 ($)", "Pagos usados", "Fecha ex del último pago", "Dividendo indicado ($)", "fuente_D0",
    "anos_crec_div", "cagr_div_5y", "cagr_puntual_5y", "pago_hace_5_anos", "eps_cagr_5y",
    "payout_eps", "payout_yahoo", "fcf_payout", "roe", "roe_fuente", "roa", "gross_margin", "roic_est",
    "deuda_ebitda", "deuda_neta_M", "cash_M", "fcf_M", "fcf_growth", "beta",
    "g_sostenible", "g_usado", "buy_gate_tipo",
    "precio_maximo", "margen_seg_%", "Precio máximo con g - 1 punto", "Caída (%)", "Supuesto frágil",
    "yield_g", "Alerta retorno > 10%", "pts_foso", "ddrm_supuestos", "eps_coincide_trimestres", "data_flags",
]

# ── Main ───────────────────────────────────────────────────────────────────────
def armar_universo(args):
    """Devuelve (tickers, fuente) según los argumentos de la línea de comandos."""
    if "--sp500" in args:
        tickers, fuente = obtener_sp500()
        if tickers:
            return sorted(set(tickers)), fuente
        print("  Se usa la lista de ejemplo.")
        return list(TICKERS_EJEMPLO), "TICKERS_EJEMPLO"
    propios = [a.upper() for a in args if not a.startswith("-")]
    if propios:
        return sorted(set(propios)), "linea_de_comandos"
    return list(TICKERS_EJEMPLO), "TICKERS_EJEMPLO"


def main(args=None):
    args = sys.argv[1:] if args is None else args
    print("\n" + "═" * 60)
    print("  Screener del Taladro de Dividendos — capa Motor")
    print("  " + datetime.now().strftime("%d/%m/%Y %H:%M"))
    print("═" * 60)
    if not UA_SEC:
        print("  ⚠ SEC_USER_AGENT no definido: el ROE de respaldo de la SEC queda N/D.")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print("\n📋 Cargando universo de acciones...")
    universo, fuente = armar_universo(args)
    print(f"  Fuente: {fuente} · Total: {len(universo)} tickers")

    manifiesto = {"fecha_run": FECHA, "fuente": fuente, "n_total": len(universo), "tickers": universo}
    ruta_manifiesto = OUTPUT_DIR / f"manifiesto_universo_{FECHA}.json"
    ruta_manifiesto.write_text(json.dumps(manifiesto, indent=2), encoding="utf-8")

    # ── Nivel 1: Extracción y filtrado ──
    print(f"\n⚙  Nivel 1 — Descargando datos ({len(universo)} tickers)...")
    print("  Los resultados se guardan en caché por día.\n")

    registros = []
    errores   = 0
    def descargar(ticker):
        try:
            return obtener_datos_ticker(ticker)
        except Exception as exc:
            return {"ticker": ticker, "ok": False, "error": str(exc)}
        finally:
            time.sleep(0.25)

    trabajadores = int(os.environ.get("TALADRO_WORKERS", "1"))
    fallos_descarga = []
    with ThreadPoolExecutor(max_workers=trabajadores) as ejecutor:
        for i, datos in enumerate(ejecutor.map(descargar, universo), 1):
            if datos.get("ok"):
                registros.append(datos)
            else:
                errores += 1
                fallos_descarga.append(datos)
            if i % 25 == 0 or i == len(universo):
                print(f"  [{i:>4}/{len(universo)}] OK: {len(registros)}  Errores: {errores}", end="\r")
    (OUTPUT_DIR / f"fallos_descarga_{FECHA}.json").write_text(
        json.dumps(fallos_descarga, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"\n  ✅ Datos obtenidos: {len(registros)}  |  Errores: {errores}")
    if not registros:
        print("\n⚠  Sin datos. Revisa la conexión o los tickers.")
        return

    df_all = pd.DataFrame(registros)
    ruta_universo = OUTPUT_DIR / f"universo_completo_{FECHA}.csv"
    df_all.to_csv(ruta_universo, index=False)
    print(f"  💾 Universo guardado: {ruta_universo.name}")

    df_all = aplicar_filtros_nivel1(df_all)
    df_n1  = df_all[df_all["pasa_n1"]].copy().reset_index(drop=True)

    print(f"\n📊 Nivel 1 — Resultados:")
    print(f"  Universo total  : {len(df_all):>4}")
    print(f"  Pasan filtros   : {len(df_n1):>4}")
    print(f"  Descartadas     : {len(df_all) - len(df_n1):>4}")

    print(f"\n  Criterios aplicados:")
    c = CRITERIOS
    print(f"    Yield             {c['yield_min']*100:.1f}% – {c['yield_max']*100:.0f}%")
    print(f"    Años crec. div.   ≥ {c['anos_crecimiento']}")
    print(f"    CAGR dividendo 5Y ≥ {c['cagr_div_5y_min']*100:.0f}%")
    print(f"    Payout EPS        ≤ {c['payout_max']*100:.0f}%")
    print(f"    FCF payout        ≤ {c['fcf_payout_max']*100:.0f}%")
    print(f"    ROE               ≥ {c['roe_min']*100:.0f}%")
    print(f"    Deuda/EBITDA      ≤ {c['deuda_ebitda_max']}x")
    print(f"    Market cap        ≥ ${c['market_cap_min']/1e9:.0f}B")

    if df_n1.empty:
        print("\n⚠  Sin candidatas con los criterios actuales. Relaja los filtros en CRITERIOS.")
        return

    ruta_n1 = OUTPUT_DIR / f"nivel1_candidatas_{FECHA}.csv"
    df_n1.to_csv(ruta_n1, index=False)
    print(f"\n  💾 Nivel 1 guardado: {ruta_n1.name}")

    # ── Nivel 2: DDRM ──
    print(f"\n📐 Nivel 2 — Calculando DDRM para {len(df_n1)} candidatas...")
    df_n2 = nivel2_ddrm(df_n1)
    cols = [c for c in COLUMNAS_SALIDA if c in df_n2.columns]
    ruta_n2 = OUTPUT_DIR / f"nivel2_ddrm_{FECHA}.csv"
    df_n2[cols].to_csv(ruta_n2, index=False)
    print(f"\n  💾 Nivel 2 guardado: {ruta_n2.name}")

    try:
        ruta_xlsx = OUTPUT_DIR / f"motor_{FECHA}.xlsx"
        with pd.ExcelWriter(ruta_xlsx, engine="openpyxl") as writer:
            df_n2[cols].to_excel(writer, sheet_name="Candidatas", index=False)
            df_all.to_excel(writer, sheet_name="Universo", index=False)
        print(f"  💾 Excel guardado:  {ruta_xlsx.name}")
    except Exception as e:
        print(f"  ⚠ Excel no generado: {e}")

    print(f"\n  Top 15 candidatas por Score /100:")
    print(f"\n  {'#':<3} {'Tick':<6} {'Score':>6} {'Calidad (proxy)':<22} {'Yield':>6} {'CAGR5Y':>7} "
          f"{'P. máx.':>8} {'Margen':>7} {'Semáforo':<18} {'Sector'}")
    print("  " + "─" * 115)
    for i, (_, r) in enumerate(df_n2.head(15).iterrows(), 1):
        pmax = f"${r['precio_maximo']:.2f}" if r.get('precio_maximo') else "  N/D"
        mg   = f"{r['margen_seg_%']:.1f}%" if r.get('margen_seg_%') is not None and r['margen_seg_%'] == r['margen_seg_%'] else "  N/D"
        sc   = int(r.get('score_100') or 0)
        mf   = r.get('moat_proxy') or '—'
        cagr = r['cagr_div_5y'] if (r['cagr_div_5y'] is not None and r['cagr_div_5y'] == r['cagr_div_5y']) else float('nan')
        print(f"  {i:<3} {r['ticker']:<6} {sc:>5}/100 {str(mf)[:22]:<22} {r['div_yield']:>5.2f}%  "
              f"{cagr:>6.2f}%  {pmax:>8}  {mg:>7}  {r['semaforo']:<18} {r['sector']}")

    print(f"\n{'═'*60}")
    print(f"  ✅ Screener completado: {datetime.now().strftime('%H:%M:%S')}")
    print(f"  📁 Archivos en: {OUTPUT_DIR}")
    print(f"  Candidatas Nivel 1: {len(df_n1)}")
    if "cumple_buy_gate" in df_n2.columns and len(df_n2) > 0:
        gate_ok = df_n2[df_n2["cumple_buy_gate"].astype(str) == "True"][["ticker","score_100","semaforo","moat_proxy"]].head(10)
        if len(gate_ok) > 0:
            print(f"\n  🎯 Candidatas que cumplen BUY_GATE:")
            print(gate_ok.to_string(index=False))
        else:
            print(f"\n  ⚠ Ninguna candidata cumple todos los criterios del BUY_GATE.")
    print(f"{'═'*60}\n")


if __name__ == "__main__":
    main()
