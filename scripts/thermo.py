"""2 m dewpoint and heat index (numpy only), used for both Nested-EAGLE and HRRR.

Nested-EAGLE has no dewpoint output, so it is derived from 2 m specific humidity and surface pressure.
Heat index follows the NWS Weather Prediction Center algorithm
(https://www.wpc.ncep.noaa.gov/html/heatindex_equation.shtml) and is computed the same way for both models.
"""
import numpy as np


def k_to_f(t_k):
    return (t_k - 273.15) * 9.0 / 5.0 + 32.0


def _es_hpa(t_c):
    """Saturation vapour pressure over water (Bolton 1980)."""
    return 6.112 * np.exp(17.67 * t_c / (t_c + 243.5))


def dewpoint_k(q, p_pa, t_k=None):
    """2 m dewpoint (K) from specific humidity (kg/kg) and surface pressure (Pa); capped at t_k if given."""
    q = np.clip(q, 1e-8, None)
    e_hpa = q * (p_pa / 100.0) / (0.622 + 0.378 * q)
    ln = np.log(e_hpa / 6.112)
    td = 243.5 * ln / (17.67 - ln) + 273.15
    return td if t_k is None else np.minimum(td, t_k)


def heat_index_f(t_k, td_k):
    """NWS heat index (degF) from air temperature and dewpoint (K), never below the air temperature. NaN in, NaN out."""
    t = k_to_f(np.asarray(t_k, dtype=np.float64))
    with np.errstate(invalid="ignore", over="ignore"):
        rh = np.clip(100.0 * _es_hpa(np.asarray(td_k) - 273.15) / _es_hpa(np.asarray(t_k) - 273.15), 0.0, 100.0)
        simple = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + rh * 0.094)
        hi = (-42.379 + 2.04901523 * t + 10.14333127 * rh - 0.22475541 * t * rh - 6.83783e-3 * t**2
              - 5.481717e-2 * rh**2 + 1.22874e-3 * t**2 * rh + 8.5282e-4 * t * rh**2 - 1.99e-6 * t**2 * rh**2)
        dry = (rh < 13) & (t >= 80) & (t <= 112)
        hi = np.where(dry, hi - ((13 - rh) / 4) * np.sqrt(np.abs(17 - np.abs(t - 95)) / 17), hi)
        humid = (rh > 85) & (t >= 80) & (t <= 87)
        hi = np.where(humid, hi + ((rh - 85) / 10) * ((87 - t) / 5), hi)
        # The NWS short formula applies when the result is below 80 degF. It can come out below the air
        # temperature in cool, dry air; heat index never makes it feel colder, so it is kept at least t.
        return np.where((simple + t) / 2.0 < 80.0, np.maximum(simple, t), hi)
