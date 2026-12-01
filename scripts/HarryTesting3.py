"""Harry's testing script #3: two-port characterisation of the resonator with
the drive antenna on LibreVNA port 1 and a pickup loop on port 2.

  1. connects and loads the port 1 calibration (as HarryTesting2);
  2. sweeps S11/S21 over a wide span and finds the resonance from the S21
     peak (cleaner than the S11 dip when the coupling is weak), or near --f0;
  3. sweeps a narrow span around it (--repeats times) and fits
       - S11 within ~2 bandwidths of f0: f0, Q_L, beta, Q0, Q_ext (port 1);
       - S21 (resonant Lorentzian on top of a direct leakage term): f0, Q_L
         and the resonant |S21|, from which the loop's external Q follows
         (|S21| = 2 Q_L / sqrt(Q_ext1 Q_ext2));
  4. plots wide S11/S21, the zoomed S11 and S21 with their fits and the S11
     reflection circle, and saves PREFIX_wide.s1p / PREFIX_zoom.s1p (S11, for
     compare_vna_runs.py), PREFIX_2port.npz (all four S-parameters) and
     PREFIX_repeats.csv.

Port 2 is not calibrated, so |S21| (and Q_ext2) are approximate (a few dB).

Usage: uv run scripts/HarryTesting3.py [--f0 MHZ] [--start MHZ] [--stop MHZ] [--repeats N] [--save PREFIX]
"""

import argparse
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from numbat.librevna import LibreVNA, write_s1p
from numbat.resonator import fit_reflection_resonance

DEFAULT_CAL = Path(__file__).resolve().parents[1] / "temp" / "librevna_sol.cal"
TRACES = ("S11", "S21", "S12", "S22")


def db(x):
    return 20 * np.log10(np.abs(x))


def sweep(vna, start_hz, stop_hz, **kwargs):
    vna.configure(start_hz, stop_hz, **kwargs)
    vna.single_sweep()
    data = {k: vna.trace(k) for k in TRACES}
    return data["S11"][0], {k: v[1] for k, v in data.items()}


def fit_two_port(f, s):
    """S21 fit first (clean), then S11 within ~2 bandwidths of its f0."""
    t = fit_reflection_resonance(f, s["S21"])
    half = max(2 * t.f0_hz / t.q_loaded, 20 * (f[1] - f[0]))
    near = np.abs(f - t.f0_hz) <= half
    r = fit_reflection_resonance(f[near], s["S11"][near])
    s21 = abs(t.gamma_resonance - t.gamma_detuned)
    q_ext2 = 4 * t.q_loaded ** 2 / (s21 ** 2 * r.q_external)
    return r, t, s21, q_ext2


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cal", default=str(DEFAULT_CAL), help="port 1 calibration file (default %(default)s)")
    parser.add_argument("--f0", type=float, metavar="MHZ", help="look for the S21 peak within --search MHz of this")
    parser.add_argument("--search", type=float, default=30.0, help="half-width of the --f0 search, MHz")
    parser.add_argument("--start", type=float, default=400.0, help="wide sweep start, MHz")
    parser.add_argument("--stop", type=float, default=600.0, help="wide sweep stop, MHz")
    parser.add_argument("--span", type=float, help="zoom span, MHz (default: ~8 bandwidths from the S21 peak)")
    parser.add_argument("--points", type=int, default=801, help="points in the zoom sweep")
    parser.add_argument("--ifbw", type=float, default=500, help="IF bandwidth, Hz")
    parser.add_argument("--power", type=float, default=-10, help="stimulus power, dBm")
    parser.add_argument("--averages", type=int, default=3, help="sweeps averaged per zoom measurement")
    parser.add_argument("--repeats", type=int, default=3, help="number of zoom measurements")
    parser.add_argument("--save", metavar="PREFIX", help="save files with this prefix instead of showing the plot")
    args = parser.parse_args()
    sweep_kw = dict(ifbw_hz=args.ifbw, power_dbm=args.power)

    with LibreVNA.start() as vna:
        print(vna.info())
        print("port 1 calibration:", vna.load_calibration(args.cal))
        f_wide, s_wide = sweep(vna, args.start * 1e6, args.stop * 1e6, points=2001, **sweep_kw)
        allowed = np.ones(len(f_wide), bool) if args.f0 is None else np.abs(f_wide - args.f0 * 1e6) <= args.search * 1e6
        i = int(np.argmax(np.where(allowed, np.abs(s_wide["S21"]), -1)))
        f_peak = f_wide[i]
        # rough loaded Q from the -3 dB width of the S21 peak
        p = np.abs(s_wide["S21"]) ** 2
        lo = hi = i
        while lo > 0 and p[lo - 1] >= p[i] / 2:
            lo -= 1
        while hi < len(p) - 1 and p[hi + 1] >= p[i] / 2:
            hi += 1
        width = f_wide[hi] - f_wide[lo]
        span = args.span * 1e6 if args.span else float(np.clip(8 * max(width, 2 * (f_wide[1] - f_wide[0])), 2e6, 60e6))
        print(f"S21 peak {db(s_wide['S21'][i]):.1f} dB at {f_peak / 1e6:.3f} MHz; zoom span {span / 1e6:.1f} MHz")

        rows, last = [], None
        t0 = time.monotonic()
        for k in range(args.repeats):
            f, s = sweep(vna, f_peak - span / 2, f_peak + span / 2, points=args.points,
                         averages=args.averages, **sweep_kw)
            r, t, s21, q_ext2 = fit_two_port(f, s)
            rows.append((time.monotonic() - t0, r.f0_hz, r.q_loaded, r.beta, r.q_unloaded, r.q_external,
                         t.f0_hz, t.q_loaded, db(s21), q_ext2))
            last = (f, s, r, t, s21, q_ext2)
            print(f"[{k + 1}/{args.repeats}] S11: {r.summary()} | S21: f0 {t.f0_hz / 1e6:.4f} MHz, "
                  f"Q_L {t.q_loaded:.1f}, resonant |S21| {db(s21):.1f} dB, loop Q_ext2 {q_ext2:.3g}")
        print("calibration still active:", vna.calibration())

    f, s, r, t, s21, q_ext2 = last
    rows = np.array(rows)
    if args.repeats > 1:
        print(f"over {args.repeats} repeats: f0 {rows[:, 1].mean() / 1e6:.4f} MHz ± {rows[:, 1].std() / 1e3:.2f} kHz, "
              f"Q_L {rows[:, 2].mean():.1f} ± {rows[:, 2].std():.1f}, beta {rows[:, 3].mean():.3f} ± {rows[:, 3].std():.3f}, "
              f"|S21| {rows[:, 8].mean():.2f} ± {rows[:, 8].std():.2f} dB")
    if args.save:
        write_s1p(f"{args.save}_wide.s1p", f_wide, s_wide["S11"], "S11, two-port run")
        write_s1p(f"{args.save}_zoom.s1p", f, s["S11"], "S11, two-port run\n" + r.summary())
        np.savez(f"{args.save}_2port.npz", f_wide=f_wide, f=f, **{f"wide_{k}": v for k, v in s_wide.items()}, **s)
        np.savetxt(f"{args.save}_repeats.csv", rows[:, :6], delimiter=",",
                   header="time_s,f0_hz,q_loaded,beta,q_unloaded,q_external")

    fig, ax = plt.subplots(2, 2, figsize=(13, 9))
    ax[0, 0].plot(f_wide / 1e6, db(s_wide["S11"]), label="S11")
    ax[0, 0].plot(f_wide / 1e6, db(s_wide["S21"]), label="S21 (loop, port 2 uncalibrated)")
    ax[0, 0].axvspan(f[0] / 1e6, f[-1] / 1e6, color="gray", alpha=0.15)
    ax[0, 0].set(xlabel="frequency (MHz)", ylabel="dB", title="Wide sweep")
    ax[0, 1].plot(f / 1e6, db(s["S21"]), ".", ms=2, label="S21")
    ax[0, 1].plot(f / 1e6, db(t.model(f)), lw=1, label=f"fit: f0 {t.f0_hz / 1e6:.3f} MHz, Q_L {t.q_loaded:.0f}")
    ax[0, 1].set(xlabel="frequency (MHz)", ylabel="|S21| (dB)",
                 title=f"Loop pickup: resonant |S21| {db(s21):.1f} dB, loop Q_ext ≈ {q_ext2:.2g}")
    near = np.abs(f - t.f0_hz) <= max(2 * t.f0_hz / t.q_loaded, 20 * (f[1] - f[0]))
    ax[1, 0].plot(f / 1e6, db(s["S11"]), ".", ms=2, label="S11")
    ax[1, 0].plot(f[near] / 1e6, db(r.model(f[near])), lw=1.2, label="Q-circle fit (fit window)")
    ax[1, 0].set(xlabel="frequency (MHz)", ylabel="|S11| (dB)", title=f"Drive port: {r.coupling}")
    th = np.linspace(0, 2 * np.pi, 400)
    ax[1, 1].plot(np.cos(th), np.sin(th), color="gray", lw=0.8)
    ax[1, 1].plot(0, 0, "k+", ms=12)
    ax[1, 1].plot(s["S11"].real, s["S11"].imag, ".", ms=2, label="S11")
    ax[1, 1].plot(s["S11"][near].real, s["S11"][near].imag, ".", ms=2, label="fit window")
    ax[1, 1].set(aspect="equal", xlim=(-1.1, 1.1), ylim=(-1.1, 1.1), title="S11 reflection plane")
    for a in ax.flat:
        a.legend(fontsize=8)
        if a is not ax[1, 1]:
            a.grid(alpha=0.3)
    fig.suptitle(f"S11: f0 = {r.f0_hz / 1e6:.3f} MHz, Q_L = {r.q_loaded:.0f}, β = {r.beta:.2f}, "
                 f"Q0 = {r.q_unloaded:.0f}, Q_ext = {r.q_external:.0f}   |   S21: Q_L = {t.q_loaded:.0f}")
    fig.tight_layout()
    if args.save:
        fig.savefig(f"{args.save}.png", dpi=100)
    else:
        plt.show()


if __name__ == "__main__":
    main()
