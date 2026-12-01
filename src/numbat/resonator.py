"""Q-circle fit of a one-port resonator's complex reflection coefficient.

Near resonance the reflection traces a circle in the complex plane (Kajfez,
"Q factor measurements using a VNA"):

    Gamma(t) = (a1 t + a2) / (a3 t + 1),   t = 2 (f - f_ref) / f_ref

which is linear in a1, a2, a3 once multiplied out, so it is fitted by
(reweighted) linear least squares. A residual line delay between the
calibration plane and the resonator is removed by a 1-D search first.

From the circle: loaded Q and resonance frequency (from a3), the detuned
reflection Gamma_d (t -> infinity) and the reflection at resonance. The circle
diameter normalised to |Gamma_d| (which removes coupling/cable loss) is
d = 2 beta / (1 + beta), so beta = d / (2 - d); beta > 1 (over-coupled) exactly
when the circle encloses the origin.
"""

from dataclasses import dataclass

import numpy as np


@dataclass
class ResonanceFit:
    f0_hz: float
    q_loaded: float
    beta: float
    q_unloaded: float
    q_external: float
    gamma_detuned: complex
    gamma_resonance: complex
    diameter: float            # circle diameter / |gamma_detuned|
    encloses_origin: bool
    delay_s: float             # line delay removed before fitting
    rms_residual: float        # |Gamma| units
    coeffs: tuple

    @property
    def coupling(self):
        if abs(self.beta - 1) < 0.02:
            return "critically coupled"
        return "over-coupled" if self.beta > 1 else "under-coupled"

    def model(self, f_hz):
        """Fitted reflection coefficient (including the removed delay)."""
        a1, a2, a3, f_ref = self.coeffs
        t = 2 * (f_hz - f_ref) / f_ref
        return (a1 * t + a2) / (a3 * t + 1) * np.exp(-2j * np.pi * f_hz * self.delay_s)

    def summary(self):
        return (f"f0 = {self.f0_hz / 1e6:.4f} MHz, Q_L = {self.q_loaded:.1f}, beta = {self.beta:.3f} "
                f"({self.coupling}), Q0 = {self.q_unloaded:.1f}, Q_ext = {self.q_external:.1f}, "
                f"|S11(f0)| = {20 * np.log10(abs(self.gamma_resonance)):.1f} dB, "
                f"delay {self.delay_s * 1e9:.2f} ns, rms residual {self.rms_residual:.2e}")


def _fractional_fit(f, g, f_ref, iterations=8):
    t = 2 * (f - f_ref) / f_ref
    w = np.ones_like(t)
    for _ in range(iterations):
        A = np.column_stack([t, np.ones_like(t), -t * g]) * w[:, None]
        a1, a2, a3 = np.linalg.lstsq(A, g * w, rcond=None)[0]
        w = 1 / np.abs(a3 * t + 1)
    resid = (a1 * t + a2) / (a3 * t + 1) - g
    return (a1, a2, a3), np.sqrt(np.mean(np.abs(resid) ** 2))


def fit_reflection_resonance(f_hz, gamma, max_delay_s=20e-9):
    """Fits the resonance in ``gamma`` (complex S11 over a span of a few
    bandwidths around one resonance). Returns a :class:`ResonanceFit`."""
    f = np.asarray(f_hz, dtype=float)
    g = np.asarray(gamma, dtype=complex)
    f_ref = f[np.argmin(np.abs(g))]

    def cost(tau):
        return _fractional_fit(f, g * np.exp(2j * np.pi * f * tau), f_ref, iterations=3)[1]

    # coarse grid then golden-section refinement of the delay
    taus = np.linspace(-max_delay_s, max_delay_s, 81)
    i = int(np.argmin([cost(t) for t in taus]))
    lo, hi = taus[max(i - 1, 0)], taus[min(i + 1, len(taus) - 1)]
    phi = (np.sqrt(5) - 1) / 2
    for _ in range(40):
        m1, m2 = hi - phi * (hi - lo), lo + phi * (hi - lo)
        if cost(m1) < cost(m2):
            hi = m2
        else:
            lo = m1
    tau = (lo + hi) / 2

    (a1, a2, a3), rms = _fractional_fit(f, g * np.exp(2j * np.pi * f * tau), f_ref)
    inv = 1 / a3
    q_loaded = -1 / inv.imag
    t0 = -inv.real
    f0 = f_ref * (1 + t0 / 2)
    gamma_d = a1 / a3
    gamma_res = (a1 * t0 + a2) / (a3 * t0 + 1)
    diameter = abs(gamma_res - gamma_d) / abs(gamma_d)
    centre = (gamma_res + gamma_d) / 2
    beta = diameter / (2 - diameter) if diameter < 2 else np.inf
    return ResonanceFit(
        f0_hz=f0, q_loaded=q_loaded, beta=beta,
        q_unloaded=q_loaded * (1 + beta), q_external=q_loaded * (1 + beta) / beta,
        gamma_detuned=gamma_d * np.exp(-2j * np.pi * f0 * tau),
        gamma_resonance=gamma_res * np.exp(-2j * np.pi * f0 * tau),
        diameter=diameter, encloses_origin=bool(abs(centre) < abs(gamma_res - gamma_d) / 2),
        delay_s=tau, rms_residual=rms, coeffs=(a1, a2, a3, f_ref))
