"""Puntuacion de riesgo de Nexora Guardian.

Principios:
- El riesgo base viene de la severidad local del evento.
- Las repeticiones dentro de la ventana suman, con tope.
- La correlacion entre motores aumenta el riesgo.
- La inteligencia externa (Crowd) contribuye como maximo EXTERNAL_CAP y
  jamas basta por si sola para alcanzar el nivel de restriccion.
"""
from .events import SEVERITY_BASE_RISK

EXTERNAL_CAP = 25
REPETITION_STEP = 10
REPETITION_CAP = 30
CORRELATION_BONUS = 20

RESTRICT_RISK = 60  # umbral minimo para solicitar/aplicar restriccion


def score_event(event, occurrences=1, correlated=False, intel_score=0):
    base = SEVERITY_BASE_RISK.get(event.get("severity", "info"), 10)
    score = base
    score += min(max(occurrences - 1, 0), 3) * REPETITION_STEP
    if correlated:
        score += CORRELATION_BONUS
    if intel_score:
        score += min(int(intel_score), EXTERNAL_CAP)
    return min(int(score), 100)


def external_only_reaches_restrict(score, intel_score, occurrences):
    """Un aviso externo aislado nunca provoca restriccion automatica.

    Devuelve True solo si existe evidencia local: ocurrencias locales
    repetidas o eventos locales no derivados unicamente de intel.
    """
    local_score = score - min(int(intel_score), EXTERNAL_CAP)
    return local_score >= RESTRICT_RISK and occurrences >= 2
