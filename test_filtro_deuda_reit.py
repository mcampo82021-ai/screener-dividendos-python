"""Pruebas del criterio de deuda REIT (opción B, 10-nov-2026). Sin red.
Uso: python3 test_filtro_deuda_reit.py"""
import importlib.util, os
spec = importlib.util.spec_from_file_location("imp", os.path.join(os.path.dirname(os.path.abspath(__file__)), "impulsor_screener.py"))
imp = importlib.util.module_from_spec(spec); spec.loader.exec_module(imp)

TODAS = {k: "fuente de prueba" for k in ["net_debt_ebitda", "rating_credito", "deuda_fija_pct",
                                         "vencimiento_prom_anos", "interest_coverage"]}
BUENO = {"rating_credito": "BBB- (S&P)", "deuda_fija_pct": 80, "vencimiento_prom_anos": 5.0, "interest_coverage": 3.0}

def caso(nde, fuentes=TODAS, **cambios):
    imp.FUENTES_DEUDA_REIT["ZZZ"] = fuentes
    ref = dict(BUENO, net_debt_ebitda=nde, **cambios)
    return imp.filtro_deuda_reit("ZZZ", ref)

fallos = 0
def ok(cond, txt):
    global fallos
    print(("  OK   " if cond else "  MAL  ") + txt); fallos += 0 if cond else 1

# Tramos de deuda
ok(caso(4.0)["estado"] == "PASA", "4,0x exacto pasa directo")
ok(caso(4.01)["estado"] == "PASA", "4,01x con las 4 condiciones en el borde pasa")
ok(caso(6.0)["estado"] == "PASA", "6,0x exacto con las 4 condiciones pasa")
ok(caso(6.01)["estado"] == "NO PASA", "6,01x no pasa")
ok(caso(5.0, deuda_fija_pct=79.9)["estado"] == "NO PASA", "tasa fija 79,9% no pasa")
ok(caso(5.0, vencimiento_prom_anos=4.9)["estado"] == "NO PASA", "vencimiento 4,9 años no pasa")
ok(caso(5.0, interest_coverage=2.99)["estado"] == "NO PASA", "cobertura 2,99x no pasa")
ok(caso(5.0, rating_credito="BB+ (S&P) / Ba1 (Moody's)")["estado"] == "NO PASA", "BB+/Ba1 no pasa")
ok(caso(5.0, rating_credito="BB+ (S&P) / Baa3 (Moody's)")["estado"] == "PASA", "basta una agencia con grado de inversión")
ok(caso(5.0, rating_credito=None)["estado"] == "NO VERIFICADO", "sin calificación = NO VERIFICADO")
ok(caso(None)["estado"] == "NO VERIFICADO", "sin deuda = NO VERIFICADO")
# Fuentes
solo_deuda = {"net_debt_ebitda": "x"}
ok(caso(3.0, fuentes={})["estado"] == "NO VERIFICADO", "≤ 4x sin fuente = NO VERIFICADO")
ok(caso(3.0, fuentes={})["segun_valores"] is True, "≤ 4x sin fuente: según valores pasa")
ok(caso(5.0, fuentes=solo_deuda)["estado"] == "NO VERIFICADO", "4–6x con condiciones sin fuente = NO VERIFICADO")
ok(caso(5.0, fuentes=solo_deuda)["segun_valores"] is True, "4–6x sin fuente: según valores pasa")
ok(caso(7.0, fuentes={})["estado"] == "NO VERIFICADO", "> 6x sin fuente = NO VERIFICADO")
ok(caso(7.0, fuentes={})["segun_valores"] is False, "> 6x sin fuente: según valores no pasa")
f = dict(solo_deuda, interest_coverage="x")
ok(caso(5.0, fuentes=f, interest_coverage=2.0)["estado"] == "NO PASA", "condición verificada que falla = NO PASA")
# Datos con valor propio en FUENTES_DEUDA_REIT (formato dict)
D = lambda v, **k: dict(valor=v, fuente="prueba", **k)
f = {"net_debt_ebitda": D(5.0), "rating_credito": D("BBB (S&P)"), "deuda_fija_pct": D(85),
     "vencimiento_prom_anos": D(6.0), "interest_coverage": D(4.0)}
ok(caso(9.9, fuentes=f, deuda_fija_pct=10)["estado"] == "PASA", "el valor verificado manda sobre REIT_REF")
f2 = dict(f, vencimiento_prom_anos=D(5.0, verificado=False, nota="aprox."))
ok(caso(5.0, fuentes=f2)["estado"] == "NO VERIFICADO", "dato con verificado=False no cuenta")
f3 = dict(f, deuda_fija_pct=D(79.3))
ok(caso(5.0, fuentes=f3)["estado"] == "NO PASA", "tasa fija verificada 79,3% = NO PASA")
# Calificaciones
for txt, esp in [("A- (S&P)", True), ("BBB / Baa2", True), ("BBB- (S&P/Fitch) / Ba1 (Moody's — split rating)", True),
                 ("BB- (S&P) / Ba3 (Moody's)", False), ("BBB (S&P/Fitch, perspectiva estable)", True),
                 ("BBB+ (S&P) / Baa1 (Moody's)", True), ("", None), (None, None), ("pendiente", None)]:
    ok(imp.es_grado_inversion(txt) is esp, f"grado de inversión {txt!r} → {esp}")
# Filtro mínimo
imp.FUENTES_DEUDA_REIT["ZZZ"] = TODAS
ref = dict(BUENO, net_debt_ebitda=3.0, affo_payout_pct=85, anos_crecimiento_div=10)
ok(imp.filtro_minimo_reit("ZZZ", ref, 0.03)[0] is True, "filtro mínimo en todos los bordes pasa")
ok(imp.filtro_minimo_reit("ZZZ", ref, 0.0299)[0] is False, "yield 2,99% no pasa")
ok(imp.filtro_minimo_reit("ZZZ", dict(ref, affo_payout_pct=85.1), 0.05)[0] is False, "payout 85,1% no pasa")
ok(imp.filtro_minimo_reit("ZZZ", dict(ref, anos_crecimiento_div=9), 0.05)[0] is False, "9 años no pasa")
excepcion = dict(ref, tipo="Net Lease Retail", affo_payout_pct=85.1,
                  affo_cagr_5y_pct=0.1, interest_coverage=2.5)
ok(imp.filtro_minimo_reit("ZZZ", excepcion, .04)[0],
   "payout >85% se admite si triple net, AFFO creciente y cobertura 2,5x verificada")
ok(not imp.filtro_minimo_reit("ZZZ", dict(excepcion, affo_cagr_5y_pct=0), .04)[0],
   "AFFO plano no admite la excepción")
ok(not imp.filtro_minimo_reit("ZZZ", dict(excepcion, interest_coverage=2.49), .04)[0],
   "2,49x no admite la excepción")
imp.FUENTES_DEUDA_REIT["ZZZ"] = solo_deuda
ok(not imp.filtro_minimo_reit("ZZZ", excepcion, .04)[0],
   "cobertura sin fuente no admite la excepción")
del imp.FUENTES_DEUDA_REIT["ZZZ"]
print("RESULTADO:", "todo OK" if not fallos else f"{fallos} fallo(s)")
raise SystemExit(1 if fallos else 0)
