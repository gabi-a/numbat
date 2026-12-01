"""Compare saved HarryTesting2/3 runs: refit each PREFIX_zoom.s1p within
--window MHz of its resonance (robust when the background is not flat): the
S21 peak when the run has pickup-loop data (PREFIX_2port.npz or
PREFIX_zoom_2port.npz), otherwise the deepest S11 point,
tabulate the resonance parameters and overlay |S11|, phase and the reflection
circles.

beta, Q0 and Q_ext are given as a range when the off-resonance reflection
|Gamma_d| is well below 1: the low end assumes that background loss acts in
parallel with the resonance, the high end (the HarryTesting2 value) that it is
in the feed. "U/P" is the energy stored in the resonance per watt of incident
power at resonance, U/P = (1 - |Gamma0|^2) Q0 / (2 pi f0) with
1 - |Gamma0|^2 = 4 beta / (1 + beta)^2 (feed-loss assumption), relative to the
first run: it scales the field strength squared (for an unchanged mode shape). Also listed: the mean off-resonance level of the wide sweep below
470 and above 520 MHz, and the f0 scatter over repeats (PREFIX_repeats.csv).

Usage: uv run scripts/compare_vna_runs.py PREFIX[=LABEL] [PREFIX[=LABEL] ...] [--window MHZ] [--save PNG]
  e.g. uv run scripts/compare_vna_runs.py temp/vna8=Raw temp/vna9=Mounted temp/vna14
  e.g. uv run scripts/compare_vna_runs.py temp/vna3 temp/vna4 --save temp/vna3_vs_vna4.png
"""

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from numbat.resonator import fit_reflection_resonance


def read_s1p(path):
    data = np.loadtxt(path, comments=("!", "#"))
    return data[:, 0], data[:, 1] + 1j * data[:, 2]


def f0_scatter_khz(prefix):
    path = Path(f"{prefix}_repeats.csv")
    if not path.exists():
        return np.nan
    return np.loadtxt(path, delimiter=",", ndmin=2)[:, 1].std() / 1e3


def background_db(prefix):
    path = Path(f"{prefix}_wide.s1p")
    if not path.exists():
        return np.nan, np.nan
    f, s = read_s1p(path)
    level = 20 * np.log10(np.abs(s))
    return level[f < 470e6].mean(), level[f > 520e6].mean()


def s21_peak_hz(prefix):
    for path, key in ((Path(f"{prefix}_2port.npz"), "S21"), (Path(f"{prefix}_zoom_2port.npz"), "S21")):
        if path.exists():
            d = np.load(path)
            return d["f"][np.argmax(np.abs(d[key]))]
    return None


def beta_parallel(fit):
    """beta if the background loss is in parallel with the resonance
    (circle diameter not normalised by |Gamma_d|)."""
    d = 2 * fit.beta / (1 + fit.beta) * abs(fit.gamma_detuned)
    return d / (2 - d)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("prefixes", nargs="+",
                        help="run prefixes as given to HarryTesting2 --save, optionally =LABEL")
    parser.add_argument("--window", type=float, default=3.0, help="fit within this many MHz of the dip")
    parser.add_argument("--save", metavar="PNG", help="save the plot instead of showing it")
    args = parser.parse_args()

    runs = []
    for arg in args.prefixes:
        prefix, _, label = arg.partition("=")
        f, s = read_s1p(f"{prefix}_zoom.s1p")
        centre = s21_peak_hz(prefix)
        if centre is None:
            centre = f[np.argmin(np.abs(s))]
        near = np.abs(f - centre) <= args.window * 1e6
        runs.append((label or Path(prefix).name, f, s, fit_reflection_resonance(f[near], s[near]), prefix))

    print(f"{'run':10s}{'f0 (MHz)':>10s}{'scatter':>10s}{'Q_L':>7s}{'beta':>13s}{'Q0':>11s}{'Q_ext':>11s}"
          f"{'|Gd|':>7s}{'U/P':>7s}{'min |S11|':>16s}{'bg<470':>8s}{'bg>520':>8s}{'rms':>9s}")
    stored = [4 * x.beta / (1 + x.beta) ** 2 * x.q_unloaded / x.f0_hz for _, _, _, x, _ in runs]
    for (name, f, s, fit, prefix), u in zip(runs, stored):
        bp = beta_parallel(fit)
        rng = lambda a, b: f"{a:.0f}" if abs(a - b) < 0.5 else f"{min(a, b):.0f}-{max(a, b):.0f}"
        brng = f"{fit.beta:.2f}" if abs(bp - fit.beta) < 0.01 else f"{bp:.2f}-{fit.beta:.2f}"
        lo, hi = background_db(prefix)
        i = np.argmin(np.abs(s))
        print(f"{name:10s}{fit.f0_hz / 1e6:10.3f}{f0_scatter_khz(prefix):8.1f}kHz{fit.q_loaded:7.1f}{brng:>13s}"
              f"{rng(fit.q_loaded * (1 + bp), fit.q_unloaded):>11s}"
              f"{rng(fit.q_loaded * (1 + bp) / bp, fit.q_external):>11s}{abs(fit.gamma_detuned):7.3f}{u / stored[0]:7.2f}"
              f"{20 * np.log10(abs(s[i])):7.1f}@{f[i] / 1e6:.2f}{lo:8.2f}{hi:8.2f}{fit.rms_residual:9.1e}")
    base = runs[0][3]
    for name, _, _, fit, _ in runs[1:]:
        df = (fit.f0_hz - base.f0_hz) / 1e6
        x = 2 * base.q_loaded * df * 1e6 / base.f0_hz
        print(f"{name} vs {runs[0][0]}: f0 {df * 1e3:+.1f} kHz ({df / (base.f0_hz / base.q_loaded / 1e6) * 100:+.1f}% "
              f"of the bandwidth), Q_L {100 * (fit.q_loaded / base.q_loaded - 1):+.1f}%, "
              f"Q0 {100 * (fit.q_unloaded / base.q_unloaded - 1):+.1f}%, "
              f"Q_ext {100 * (fit.q_external / base.q_external - 1):+.1f}%, beta {fit.beta - base.beta:+.3f}; "
              f"driving at the old f0 now costs {10 * np.log10(1 + x ** 2):.2f} dB")

    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    ax_m, ax_p, ax_s, ax_t = axes.flat
    th = np.linspace(0, 2 * np.pi, 400)
    ax_s.plot(np.cos(th), np.sin(th), color="gray", lw=0.8)
    ax_s.plot(0, 0, "k+", ms=12)
    for i, (name, f, s, fit, _) in enumerate(runs):
        c = f"C{i}"
        label = f"{name}: f0 {fit.f0_hz / 1e6:.3f} MHz, Q_L {fit.q_loaded:.0f}, β {fit.beta:.2f}"
        ax_m.plot(f / 1e6, 20 * np.log10(np.abs(s)), ".", ms=2, color=c)
        ax_m.plot(f / 1e6, 20 * np.log10(np.abs(fit.model(f))), lw=1, color=c, label=label)
        ax_m.axvline(fit.f0_hz / 1e6, color=c, ls="--", lw=0.8)
        ax_p.plot(f / 1e6, np.degrees(np.angle(s)), ".", ms=2, color=c, label=name)
        ax_s.plot(s.real, s.imag, ".", ms=2, color=c, label=name)
    ax_m.set(xlabel="frequency (MHz)", ylabel="|S11| (dB)", title="Magnitude (points: data, lines: fit)")
    ax_m.legend(fontsize=8)
    ax_p.set(xlabel="frequency (MHz)", ylabel="phase S11 (deg)", title="Phase")
    ax_p.legend(fontsize=8)
    ax_s.set(aspect="equal", xlim=(-1.1, 1.1), ylim=(-1.1, 1.1), title="Reflection plane")
    ax_s.legend(fontsize=8, loc="lower left")
    for ax in (ax_m, ax_p):
        ax.grid(alpha=0.3)

    # accepted power vs drive frequency, from each fit (1 - |Gamma|^2)
    f_all = np.linspace(min(r[1][0] for r in runs), max(r[1][-1] for r in runs), 2000)
    for i, (name, _, _, fit, _) in enumerate(runs):
        ax_t.plot(f_all / 1e6, 100 * (1 - np.abs(fit.model(f_all)) ** 2), color=f"C{i}", label=name)
    ax_t.set(xlabel="drive frequency (MHz)", ylabel="power accepted by antenna (%)",
             title="Accepted power vs drive frequency (from the fits)")
    ax_t.grid(alpha=0.3)
    ax_t.legend(fontsize=8)
    fig.tight_layout()
    if args.save:
        fig.savefig(args.save, dpi=100)
    else:
        plt.show()


if __name__ == "__main__":
    main()
