"""Harry's testing script #2: characterise a resonant antenna with the LibreVNA.

The antenna is on LibreVNA port 1. The script:
  1. connects (starting the vendored LibreVNA-GUI headless if needed) and
     loads a calibration (--cal, or the last one saved), or runs an
     open/short/load one: --ecal PORT with the LibreCAL (its PORT on the end
     of the cable; saves the calibration and stops, so the antenna can be
     reconnected), or --calibrate with a manual kit (prompts for each standard);
  2. sweeps S11 over a wide span (--start/--stop) and finds the deepest dip;
  3. sweeps a narrow span around it (--span, default about 6 bandwidths)
     and fits the Q circle: resonance f0, loaded Q, coupling beta (including
     whether it is over- or under-coupled), unloaded and external Q;
  4. optionally repeats the narrow sweep (--repeats) to show drift;
  5. plots |S11| (wide and zoomed, with the fit), phase and the Smith-chart
     circle, and saves Touchstone files.

Calibrate at the end of the cable that connects to the antenna: without a
calibration the VNA's own errors distort the circle and beta is unreliable.

Usage: uv run scripts/HarryTesting2.py [--ecal PORT | --calibrate | --cal FILE] [--start MHZ] [--stop MHZ]
       [--f0 MHZ [--search MHZ]] [--span MHZ] [--points N] [--ifbw HZ] [--power DBM] [--averages N] [--repeats N]
       [--save PREFIX]
"""

import argparse
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from numbat.librecal import LibreCAL
from numbat.librevna import LibreVNA, write_s1p
from numbat.resonator import fit_reflection_resonance

TEMP = Path(__file__).resolve().parents[1] / "temp"
DEFAULT_CAL = TEMP / "librevna_sol.cal"


def db(x):
    return 20 * np.log10(np.abs(x))


def estimate_span(f, s11, fallback_hz, near_hz=None, search_hz=15e6):
    """About six half-power bandwidths around the deepest dip of a wide sweep
    (only looking within ``search_hz`` of ``near_hz`` when that is given)."""
    p = np.abs(s11) ** 2
    allowed = np.ones(len(f), bool) if near_hz is None else np.abs(f - near_hz) <= search_hz
    i = int(np.argmin(np.where(allowed, p, np.inf)))
    level = (p[i] + np.median(p)) / 2
    above = np.nonzero(p > level)[0]
    lo, hi = above[above < i], above[above > i]
    if len(lo) == 0 or len(hi) == 0:
        return f[i], fallback_hz
    width = f[hi[0]] - f[lo[-1]]
    return f[i], float(np.clip(6 * width, 1e6, f[-1] - f[0]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cal = parser.add_mutually_exclusive_group()
    cal.add_argument("--calibrate", action="store_true",
                     help="run an interactive open/short/load calibration over the wide span and save it to --cal-file")
    cal.add_argument("--ecal", type=int, metavar="PORT",
                     help="calibrate with the LibreCAL (this port of it on the end of the cable), "
                          "save to --cal-file and exit")
    cal.add_argument("--cal", metavar="FILE", help="load this calibration file")
    parser.add_argument("--cal-file", default=str(DEFAULT_CAL), help="where --calibrate saves (default %(default)s)")
    parser.add_argument("--start", type=float, default=400.0, help="wide sweep start, MHz")
    parser.add_argument("--stop", type=float, default=600.0, help="wide sweep stop, MHz")
    parser.add_argument("--wide-points", type=int, default=2001, help="points in the wide sweep")
    parser.add_argument("--f0", type=float, metavar="MHZ",
                        help="expected resonance: only look for the dip within --search MHz of it "
                             "(default: deepest dip of the wide sweep)")
    parser.add_argument("--search", type=float, default=15.0, help="half-width of the --f0 search, MHz")
    parser.add_argument("--span", type=float, help="zoom span around the resonance, MHz (default: ~6 bandwidths)")
    parser.add_argument("--points", type=int, default=801, help="points in the zoom sweep")
    parser.add_argument("--ifbw", type=float, default=1000, help="IF bandwidth, Hz")
    parser.add_argument("--power", type=float, default=-10, help="stimulus power, dBm")
    parser.add_argument("--averages", type=int, default=3, help="sweeps averaged per zoom measurement")
    parser.add_argument("--repeats", type=int, default=1, help="number of zoom measurements (drift check)")
    parser.add_argument("--interval", type=float, default=0, help="seconds between repeats")
    parser.add_argument("--save", metavar="PREFIX", help="save PREFIX.png, PREFIX_wide.s1p, PREFIX_zoom.s1p "
                                                         "(and PREFIX_repeats.csv) instead of showing the plot")
    args = parser.parse_args()
    sweep = dict(ifbw_hz=args.ifbw, power_dbm=args.power)

    with LibreVNA.start() as vna:
        print(vna.info())
        if args.ecal:
            with LibreCAL.connect() as ecal:
                print(f"LibreCAL {ecal.serial_number} (firmware {ecal.firmware}), port {args.ecal}")
                ecal.wait_for_temperature()
                files = ecal.export_standards(args.ecal, TEMP / "librecal")

                def switch(std):
                    ecal.set_port(args.ecal, std)
                    print(f"measuring {std}")
                    time.sleep(0.3)

                try:
                    vna.calibrate_sol(args.start * 1e6, args.stop * 1e6, args.wide_points, connect=switch,
                                      standard_files=files, save_path=args.cal_file, **sweep)
                finally:
                    ecal.set_port(args.ecal, "NONE")
            print(f"calibration ({vna.calibration()}) saved to {args.cal_file}; "
                  "reconnect the antenna and run without --ecal")
            return
        if args.calibrate:
            vna.calibrate_sol(args.start * 1e6, args.stop * 1e6, args.wide_points, save_path=args.cal_file, **sweep)
            print(f"calibration saved to {args.cal_file}")
            input("Reconnect the antenna, then press Enter ")
        elif args.cal:
            vna.load_calibration(args.cal)
        elif Path(args.cal_file).exists():
            vna.load_calibration(args.cal_file)
        calibration = vna.calibration()
        print(f"calibration: {calibration or 'NONE (beta and Q0 are unreliable; use --calibrate)'}")

        f_wide, s_wide = vna.sweep_s11(args.start * 1e6, args.stop * 1e6, points=args.wide_points, **sweep)
        f_dip, span = estimate_span(f_wide, s_wide, 10e6, args.f0 and args.f0 * 1e6, args.search * 1e6)
        if args.span:
            span = args.span * 1e6
        print(f"deepest dip {db(s_wide).min():.1f} dB at {f_dip / 1e6:.3f} MHz; zoom span {span / 1e6:.2f} MHz")

        fits, zooms = [], []
        t0 = time.monotonic()
        for k in range(args.repeats):
            f_zoom, s_zoom = vna.sweep_s11(f_dip - span / 2, f_dip + span / 2, points=args.points,
                                           averages=args.averages, **sweep)
            fit = fit_reflection_resonance(f_zoom, s_zoom)
            fits.append((time.monotonic() - t0, fit))
            zooms.append(s_zoom)
            print(f"[{k + 1}/{args.repeats}] {fit.summary()}")
            if k == 0 and (fit.q_loaded < 20 or abs(fit.gamma_detuned) < 0.9 or fit.rms_residual > 5e-3):
                print("warning: this does not look like one clean resonance (Q_L < 20, off-resonance "
                      "|S11| < 0.9 or a poor fit); check the wide sweep, use --f0, and treat beta as approximate")
            if k + 1 < args.repeats:
                time.sleep(args.interval)
        zoom_cal = vna.calibration()
        if calibration and not zoom_cal:
            print("warning: the calibration did not apply to the zoom sweep; calibrate over the zoom span")

    fit = fits[-1][1]
    s_zoom = zooms[-1]
    if args.repeats > 1:
        f0s = np.array([x.f0_hz for _, x in fits]) / 1e6
        qls = np.array([x.q_loaded for _, x in fits])
        betas = np.array([x.beta for _, x in fits])
        print(f"over {args.repeats} repeats: f0 {f0s.mean():.4f} MHz ± {f0s.std() * 1e3:.2f} kHz "
              f"({(f0s.max() - f0s.min()) * 1e3:.1f} kHz peak-peak), Q_L {qls.mean():.1f} ± {qls.std():.1f}, "
              f"beta {betas.mean():.3f} ± {betas.std():.3f}")

    if args.save:
        note = f"LibreVNA {vna.serial}, calibration: {calibration or 'none'}"
        write_s1p(f"{args.save}_wide.s1p", f_wide, s_wide, note)
        write_s1p(f"{args.save}_zoom.s1p", f_zoom, s_zoom, note + "\n" + fit.summary())
        if args.repeats > 1:
            np.savetxt(f"{args.save}_repeats.csv",
                       [(t, x.f0_hz, x.q_loaded, x.beta, x.q_unloaded, x.q_external) for t, x in fits],
                       delimiter=",", header="time_s,f0_hz,q_loaded,beta,q_unloaded,q_external")

    nrows = 3 if args.repeats > 1 else 2
    fig = plt.figure(figsize=(13, 4.2 * nrows))
    gs = fig.add_gridspec(nrows, 2)
    ax_w = fig.add_subplot(gs[0, 0])
    ax_w.plot(f_wide / 1e6, db(s_wide), lw=1)
    ax_w.axvspan((f_dip - span / 2) / 1e6, (f_dip + span / 2) / 1e6, color="gray", alpha=0.15, label="zoom span")
    ax_w.set_xlabel("frequency (MHz)")
    ax_w.set_ylabel("|S11| (dB)")
    ax_w.set_title("Wide sweep")
    ax_w.grid(alpha=0.3)
    ax_w.legend()

    model = fit.model(f_zoom)
    ax_z = fig.add_subplot(gs[0, 1])
    ax_z.plot(f_zoom / 1e6, db(s_zoom), ".", ms=3, label="measured")
    ax_z.plot(f_zoom / 1e6, db(model), lw=1.2, label="Q-circle fit")
    ax_z.axhline(-10, color="gray", ls=":", lw=1, label="−10 dB")
    ax_z.axvline(fit.f0_hz / 1e6, color="tab:red", ls="--", lw=1, label=f"f0 = {fit.f0_hz / 1e6:.3f} MHz")
    ax_z.set_xlabel("frequency (MHz)")
    ax_z.set_ylabel("|S11| (dB)")
    ax_z.set_title("Resonance")
    ax_z.grid(alpha=0.3)
    ax_z.legend(fontsize=8)

    ax_p = fig.add_subplot(gs[1, 0])
    ax_p.plot(f_zoom / 1e6, np.degrees(np.angle(s_zoom)), ".", ms=3, label="measured")
    ax_p.plot(f_zoom / 1e6, np.degrees(np.angle(model)), lw=1.2, label="fit")
    ax_p.set_xlabel("frequency (MHz)")
    ax_p.set_ylabel("phase S11 (deg)")
    ax_p.set_title("Phase")
    ax_p.grid(alpha=0.3)
    ax_p.legend(fontsize=8)

    ax_s = fig.add_subplot(gs[1, 1])
    th = np.linspace(0, 2 * np.pi, 400)
    ax_s.plot(np.cos(th), np.sin(th), color="gray", lw=0.8)
    ax_s.axhline(0, color="gray", lw=0.5)
    ax_s.axvline(0, color="gray", lw=0.5)
    ax_s.plot(s_zoom.real, s_zoom.imag, ".", ms=3, label="measured")
    f_dense = np.linspace(f_zoom[0] - 20 * span, f_zoom[-1] + 20 * span, 4000)
    circle = fit.model(f_dense) * np.exp(2j * np.pi * (f_dense - fit.f0_hz) * fit.delay_s)
    ax_s.plot(circle.real, circle.imag, lw=1, label="fitted circle")
    ax_s.plot(*[[v.real for v in (fit.gamma_detuned, fit.gamma_resonance)],
                [v.imag for v in (fit.gamma_detuned, fit.gamma_resonance)]], "o", color="tab:red",
              label="detuned / resonance")
    ax_s.plot(0, 0, "k+", ms=12)
    ax_s.set_aspect("equal")
    ax_s.set_xlim(-1.1, 1.1)
    ax_s.set_ylim(-1.1, 1.1)
    side = "encloses centre → over-coupled" if fit.encloses_origin else "misses centre → under-coupled"
    ax_s.set_title(f"Reflection plane: circle {side}")
    ax_s.legend(fontsize=8, loc="lower left")

    if args.repeats > 1:
        t = np.array([t for t, _ in fits])
        ax_d = fig.add_subplot(gs[2, 0])
        ax_d.plot(t, (f0s - f0s[0]) * 1e3, ".-")
        ax_d.set_xlabel("time (s)")
        ax_d.set_ylabel("f0 change (kHz)")
        ax_d.set_title("Resonance drift")
        ax_d.grid(alpha=0.3)
        ax_q = fig.add_subplot(gs[2, 1])
        ax_q.plot(t, qls, ".-", label="Q_L")
        ax_q.set_xlabel("time (s)")
        ax_q.set_ylabel("Q_L")
        ax_b = ax_q.twinx()
        ax_b.plot(t, betas, ".-", color="tab:orange", label="β")
        ax_b.set_ylabel("β")
        ax_q.set_title("Loaded Q and coupling")
        ax_q.grid(alpha=0.3)

    fig.suptitle(f"Antenna: f0 = {fit.f0_hz / 1e6:.3f} MHz, Q_L = {fit.q_loaded:.0f}, β = {fit.beta:.2f} "
                 f"({fit.coupling}), Q0 = {fit.q_unloaded:.0f}, Q_ext = {fit.q_external:.0f}"
                 + ("" if calibration else "   [UNCALIBRATED]"))
    fig.tight_layout()
    if args.save:
        fig.savefig(f"{args.save}.png", dpi=100)
    else:
        plt.show()


if __name__ == "__main__":
    main()
