"""Prueba unitaria: las funciones de puntaje de REITs del Impulsor no fallan con una
ficha cuyos campos pendientes están en None. No descarga precios ni corre el
screener. Uso: python3 test_ficha_incompleta_impulsor.py [modulo]"""
import sys, importlib, inspect
mod = importlib.import_module(sys.argv[1] if len(sys.argv) > 1 else 'impulsor_screener')
# Ficha de ejemplo con los campos que suelen quedar pendientes en None
PENDIENTES = ['affo_payout_pct', 'interest_coverage', 'net_debt_ebitda', 'affo_cagr_5y_pct',
              'deuda_fija_pct', 'vencimiento_prom_anos', 'ocupacion_pct', 'wale_anos',
              'concentracion_top_inquilino_pct', 'num_propiedades', 'rating_credito', 'affo_ps']
ref = dict(mod.REIT_REF['O'], **{k: None for k in PENDIENTES})
precio, y = 70.0, 4.0  # valores ficticios: solo se prueba que no falle
fns = ['score_seguridad_renta_reit', 'score_yield_reit', 'score_sostenibilidad_reit',
       'score_calidad_reit', 'score_diversificacion_reit', 'score_valoracion_reit']
total, errores = 0, []
for name in fns:
    f = getattr(mod, name)
    params = list(inspect.signature(f).parameters)
    args = {'ref': ref, 'div_yield': y, 'precio': precio}
    try:
        r = f(*[args[p] for p in params]) if all(p in args for p in params) else f(ref)
        print(f'{name}: {r}'); total += r
    except Exception as e:
        errores.append(f'{name}: {type(e).__name__}: {e}'); print('ERROR', errores[-1])
if hasattr(mod, 'semaforo_payout'):
    try:
        g = mod._rg if hasattr(mod, '_rg') else (lambda r, k, d: r.get(k, d))  # igual que el bucle principal
        print('semaforo_payout:', mod.semaforo_payout(g(ref, 'affo_payout_pct', 0), False, g(ref, 'interest_coverage', 0), g(ref, 'affo_cagr_5y_pct', 0)))
    except Exception as e:
        errores.append(f'semaforo_payout: {type(e).__name__}: {e}'); print('ERROR', errores[-1])
print('TOTAL' if not errores else 'FALLA', total, errores)
sys.exit(1 if errores else 0)
