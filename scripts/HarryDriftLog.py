"""Log the resonator's parameters over time with the LibreVNA (port 1, S11).

Every --interval seconds for --duration minutes: one zoomed S11 sweep around
the resonance (re-centred on the last fitted f0, so slow drifts are followed),
a Q-circle fit within --window MHz of the dip, and one CSV row with
f0, Q_L, beta, Q0, Q_ext, dip depth, off-resonance |S11| and the LibreVNA's
temperatures (when it reports them). Rows are appended as they are measured,
the plot is refreshed every --plot-every samples and at the end. If the VNA
connection fails, the sample is skipped and the connection re-opened.

Usage: uv run scripts/HarryDriftLog.py [--f0 MHZ] [--duration MIN] [--interval S] [--save PREFIX]
       uv run scripts/HarryDriftLog.py --plot-only PREFIX       # re-plot an existing log
"""

import argparse
import csv
import time
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from numbat.librevna import LibreVNA
from numbat.resonator import fit_reflection_resonance

DEFAULT_CAL = Path(__file__).resolve().parents[1] / "temp" / "librevna_sol.cal"
FIELDS = ["time_iso", "elapsed_min", "f0_hz", "q_loaded", "beta", "q_unloaded", "q_external", "s11_f0_db",
          "dip_db", "dip_hz", "gamma_detuned", "rms", "vna_temps"]


def measure(vna, centre_hz, span_hz, args):
    f, s = vna.sweep_s11(centre_hz - span_hz / 2, centre_hz + span_hz / 2, points=args.points,
                         ifbw_hz=args.ifbw, power_dbm=args.power, averages=args.averages)
    i = int(np.argmin(np.abs(s)))
    near = np.abs(f - f[i]) <= args.window * 1e6
    return f, s, i, fit_reflection_resonance(f[near], s[near])


def plot(prefix):
    rows = list(csv.DictReader(open(f"{prefix}.csv")))
    if not rows:
        return
    t = np.array([float(r["elapsed_min"]) for r in rows])
    col = lambda k: np.array([float(r[k]) for r in rows])
    f0 = col("f0_hz")
    fig, ax = plt.subplots(3, 2, figsize=(13, 10), sharex=True)
    panels = [
        (ax[0, 0], (f0 - f0[0]) / 1e3, f"f0 change (kHz) from {f0[0] / 1e6:.4f} MHz"),
        (ax[0, 1], f0 / col("q_loaded") / 1e3, "bandwidth f0/Q_L (kHz)"),
        (ax[1, 0], col("beta"), "coupling β"),
        (ax[1, 1], col("q_unloaded"), "Q0"),
        (ax[2, 0], col("q_external"), "Q_ext"),
        (ax[2, 1], col("dip_db"), "dip depth |S11| min (dB)"),
    ]
    for a, y, label in panels:
        a.plot(t, y, ".-", ms=3)
        a.set_ylabel(label)
        a.grid(alpha=0.3)
    temps = [r["vna_temps"] for r in rows]
    if any(temps) and all(temps):
        try:
            tv = np.array([[float(x) for x in s.split("/")] for s in temps])
            tw = ax[0, 0].twinx()
            tw.plot(t, tv[:, 0], color="tab:red", lw=0.8, alpha=0.6)
            tw.set_ylabel("VNA temperature (°C)", color="tab:red")
        except ValueError:
            pass
    for a in ax[2]:
        a.set_xlabel("time (min)")
    fig.suptitle(f"Resonator drift log {rows[0]['time_iso']} → {rows[-1]['time_iso']} ({len(rows)} samples): "
                 f"f0 {(f0.max() - f0.min()) / 1e3:.1f} kHz p-p, Q_L {col('q_loaded').mean():.1f} ± {col('q_loaded').std():.1f}, "
                 f"β {col('beta').mean():.3f} ± {col('beta').std():.3f}")
    fig.tight_layout()
    fig.savefig(f"{prefix}.png", dpi=100)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--f0", type=float, default=513.0, help="starting guess for the resonance, MHz")
    parser.add_argument("--span", type=float, default=12.0, help="zoom span, MHz")
    parser.add_argument("--window", type=float, default=3.0, help="fit within this many MHz of the dip")
    parser.add_argument("--points", type=int, default=801)
    parser.add_argument("--ifbw", type=float, default=1000)
    parser.add_argument("--power", type=float, default=-10)
    parser.add_argument("--averages", type=int, default=3)
    parser.add_argument("--duration", type=float, default=180.0, help="minutes")
    parser.add_argument("--interval", type=float, default=60.0, help="seconds between samples")
    parser.add_argument("--plot-every", type=int, default=10, help="refresh the plot every N samples")
    parser.add_argument("--cal", default=str(DEFAULT_CAL))
    parser.add_argument("--save", default="temp/drift", help="output prefix (PREFIX.csv, PREFIX.png)")
    parser.add_argument("--plot-only", metavar="PREFIX", help="only re-plot an existing log")
    args = parser.parse_args()
    if args.plot_only:
        plot(args.plot_only)
        return

    path = Path(f"{args.save}.csv")
    with open(path, "w", newline="") as fh:
        csv.writer(fh).writerow(FIELDS)
    centre, vna, n = args.f0 * 1e6, None, 0
    start = time.monotonic()
    print(f"logging to {path} for {args.duration} min every {args.interval} s", flush=True)
    while (elapsed := time.monotonic() - start) < args.duration * 60:
        try:
            if vna is None:
                vna = LibreVNA.start()
                vna.load_calibration(args.cal)
            f, s, i, fit = measure(vna, centre, args.span * 1e6, args)
            try:
                temps = vna.query(":DEV:INF:TEMP?", timeout=2).replace(",", "/").replace(" ", "")
                [float(x) for x in temps.split("/")]
            except Exception:
                temps = ""
            if abs(fit.f0_hz - centre) < args.span * 1e6 / 2:
                centre = fit.f0_hz
            row = [datetime.now().isoformat(timespec="seconds"), f"{elapsed / 60:.3f}", f"{fit.f0_hz:.1f}",
                   f"{fit.q_loaded:.3f}", f"{fit.beta:.5f}", f"{fit.q_unloaded:.3f}", f"{fit.q_external:.3f}",
                   f"{20 * np.log10(abs(fit.gamma_resonance)):.3f}", f"{20 * np.log10(abs(s[i])):.3f}",
                   f"{f[i]:.1f}", f"{abs(fit.gamma_detuned):.4f}", f"{fit.rms_residual:.2e}", temps]
            with open(path, "a", newline="") as fh:
                csv.writer(fh).writerow(row)
            n += 1
            print(f"[{row[0]}] f0 {fit.f0_hz / 1e6:.5f} MHz, Q_L {fit.q_loaded:.1f}, beta {fit.beta:.3f}, "
                  f"Q0 {fit.q_unloaded:.1f}, dip {row[8]} dB {('T ' + temps) if temps else ''}", flush=True)
            if n % args.plot_every == 0:
                plot(args.save)
        except Exception as exc:
            print(f"[{datetime.now().isoformat(timespec='seconds')}] sample failed: {exc!r}; reconnecting", flush=True)
            if vna is not None:
                try:
                    vna.close()
                except Exception:
                    pass
                vna = None
        time.sleep(max(0.0, args.interval - (time.monotonic() - start - elapsed)))
    if vna is not None:
        vna.close()
    plot(args.save)
    print(f"done: {n} samples, plot {args.save}.png", flush=True)


if __name__ == "__main__":
    main()
