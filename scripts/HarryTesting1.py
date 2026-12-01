"""Harry's testing script #1.

Sweeps the SynthNV Pro output frequency and measures the power arriving at
its RFin, then plots the loss (dB) = set output power - power measured at RFin.
What that loss means depends on the setup (--setup):

  loopback    RFout -> attenuator -> RFin: the attenuator's insertion loss.
  reflection  RFout -> circulator (port 3 terminated) -> bidirectional coupler
              -> DUT; the coupler's reverse coupled port -> RFin. The loss is
              circulator + coupling factor + DUT return loss, so the DUT's
              return loss is this minus the (frequency-dependent) coupling and
              circulator losses. Forward power leaking into the reverse port
              (finite coupler directivity) adds to the reading, so return
              losses larger than the directivity cannot be resolved.
              Terminate the unused (forward) coupled port: left open, it
              reflects the forward-coupled wave out of the reverse port.

The SynthNV Pro cannot measure reflected power by itself: RFin is a plain
power detector and RFout has no directional coupler, hence the external one.

Before the sweep, RFin is read with the output off to get the detector's noise
floor; points that are not well above it do not give a real loss.

Usage: uv run scripts/HarryTesting1.py [--setup loopback|reflection]
       [--start MHZ] [--stop MHZ] [--step MHZ]
       [--power DBM] [--averages N] [--settle S] [--port PORT] [--save PNG] [--csv FILE]
"""

import argparse
import time

import matplotlib.pyplot as plt
import numpy as np

from SynthNVProDriver import SynthNVPro

FLOOR_MARGIN_DB = 6.0  # received power must be this far above the floor to trust the point

SETUPS = {
    "loopback": {"title": "SynthNV Pro loopback through attenuator",
                 "received": "received (RFin)", "loss": "attenuation"},
    "reflection": {"title": "SynthNV Pro reflection via circulator + bidirectional coupler",
                   "received": "reflected, coupled (RFin)", "loss": "coupled return loss"},
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", choices=SETUPS, default="loopback", help="what is connected (see above)")
    parser.add_argument("--start", type=float, default=400.0, help="start frequency, MHz")
    parser.add_argument("--stop", type=float, default=600.0, help="stop frequency, MHz")
    parser.add_argument("--step", type=float, default=5.0, help="frequency step, MHz")
    parser.add_argument("--power", type=float, default=-10.0, help="output power, dBm (also the safety cap)")
    parser.add_argument("--averages", type=int, default=10, help="detector readings averaged per point")
    parser.add_argument("--settle", type=float, default=0.05, help="settle time after each frequency change, s")
    parser.add_argument("--port", help="serial port (default: auto-discover)")
    parser.add_argument("--save", metavar="PNG", help="save the plot to this file instead of showing it")
    parser.add_argument("--csv", metavar="FILE", help="also save the sweep data to this CSV file")
    parser.add_argument("--title", help="plot title (default: depends on --setup)")
    args = parser.parse_args()
    labels = SETUPS[args.setup]

    if args.step <= 0 or args.start >= args.stop:
        parser.error("need start < stop and step > 0")
    freqs = np.arange(args.start, args.stop + args.step / 2, args.step)
    measured = np.empty((len(freqs), 2))  # mean, std per point
    calibrated = np.ones(len(freqs), dtype=bool)

    with SynthNVPro.connect(args.port, max_power_dbm=args.power) as synth:
        print(synth.info())
        print(f"temperature: {synth.get_temperature()} C")
        synth.disable()  # the device may boot with its output on; start from a known-off state

        floor = np.mean(synth.detector.read(50))
        print(f"RFin noise floor (output off): {floor:.2f} dBm\n")

        synth.set_frequency(float(freqs[0]))
        synth.set_power(args.power)
        synth.enable()
        try:
            for i, f in enumerate(freqs):
                synth.set_frequency(float(f))
                time.sleep(args.settle)
                readings = synth.detector.read(args.averages)
                measured[i] = np.mean(readings), np.std(readings)
                calibrated[i] = synth.is_calibrated()
                note = "" if calibrated[i] else "  (output not calibrated)"
                print(f"{f:8.1f} MHz  {measured[i, 0]:7.2f} dBm (±{measured[i, 1]:.2f})  "
                      f"{labels['loss']} {args.power - measured[i, 0]:6.2f} dB{note}")
        finally:
            synth.disable()

    received, std = measured[:, 0], measured[:, 1]
    attenuation = args.power - received
    valid = received > floor + FLOOR_MARGIN_DB
    print(f"\n{labels['loss']}: mean {attenuation.mean():.2f} dB, min {attenuation.min():.2f} at "
          f"{freqs[attenuation.argmin()]:.1f} MHz, max {attenuation.max():.2f} at "
          f"{freqs[attenuation.argmax()]:.1f} MHz")
    if not valid.all():
        print(f"warning: {np.count_nonzero(~valid)} point(s) within {FLOOR_MARGIN_DB:g} dB of the "
              f"noise floor; raise --power or reduce the attenuation")

    if args.csv:
        np.savetxt(args.csv, np.column_stack([freqs, received, std, attenuation, calibrated, valid]),
                   delimiter=",", fmt="%.4f",
                   header=f"setup {args.setup}, set power {args.power:g} dBm, floor {floor:.2f} dBm\n"
                          "frequency_mhz,received_dbm,received_std_db,attenuation_db,calibrated,above_floor")

    fig, (ax_p, ax_a) = plt.subplots(2, 1, figsize=(9, 7), sharex=True)
    ax_p.plot(freqs, received, ".-", label=labels["received"])
    ax_p.fill_between(freqs, received - std, received + std, alpha=0.3)
    ax_p.axhline(args.power, color="gray", ls="--", label=f"set power ({args.power:g} dBm)")
    ax_p.axhline(floor, color="tab:red", ls=":", label=f"noise floor ({floor:.1f} dBm)")
    ax_p.set_ylabel("power (dBm)")
    ax_p.set_title(args.title or labels["title"])
    ax_p.grid(alpha=0.3)
    ax_p.legend()

    ax_a.plot(freqs, attenuation, ".-", color="tab:orange")
    ax_a.fill_between(freqs, attenuation - std, attenuation + std, color="tab:orange", alpha=0.3)
    if not valid.all():
        ax_a.plot(freqs[~valid], attenuation[~valid], "x", color="tab:red", label="near noise floor")
        ax_a.legend()
    ax_a.set_xlabel("frequency (MHz)")
    ax_a.set_ylabel(f"{labels['loss']} (dB)")
    ax_a.grid(alpha=0.3)
    # Linear power ratio P_out / P_in on the right-hand axis.
    lin = ax_a.secondary_yaxis("right", functions=(lambda db: 10 ** (db / 10),
                                                   lambda x: 10 * np.log10(np.maximum(x, 1e-12))))
    lin.set_ylabel(f"{labels['loss']} (linear power ratio)")

    fig.tight_layout()
    if args.save:
        fig.savefig(args.save, dpi=100)
    else:
        plt.show()


if __name__ == "__main__":
    main()
