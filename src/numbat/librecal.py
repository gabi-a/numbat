"""Minimal client for the LibreCAL electronic calibration module (SCPI over its
USB virtual COM port; see the LibreCAL SCPI programming guide).

Each of its four ports can be switched to an OPEN, SHORT or LOAD standard (or a
THROUGH to another port). The standards are not ideal: the device stores their
individually measured S-parameters ("coefficients"), which a calibration must
use as the standard definitions::

    with LibreCAL.connect() as cal:
        cal.wait_for_temperature()
        cal.set_port(1, "OPEN")
        f_hz, s11 = cal.coefficient("P1_OPEN")
"""

import time
from pathlib import Path

import numpy as np
import serial
from serial.tools import list_ports

USB_ID = (0x1209, 0x4122)
STANDARDS = ("OPEN", "SHORT", "LOAD")


class LibreCALError(Exception):
    pass


class LibreCAL:
    def __init__(self, port, timeout=2.0):
        self._serial = serial.Serial(port, timeout=timeout)
        self._serial.reset_input_buffer()
        idn = self.query("*IDN?").split(",")
        if idn[0] != "LibreCAL":
            raise LibreCALError(f"{port} is not a LibreCAL: {idn}")
        self.serial_number, self.firmware = idn[2], idn[3]

    @classmethod
    def connect(cls, port=None):
        if port is None:
            ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == USB_ID]
            if not ports:
                raise LibreCALError("no LibreCAL found (is it plugged in, and is its serial port "
                                    "accessible? see README)")
            port = ports[0]
        return cls(port)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._serial.close()

    def query(self, command):
        """Every LibreCAL command answers with one line (empty for most events)."""
        self._serial.write((command + "\n").encode())
        line = self._serial.readline()
        if not line.endswith(b"\n"):
            raise LibreCALError(f"no reply to {command!r}")
        return line.decode().strip()

    def cmd(self, command):
        reply = self.query(command)
        if reply:
            raise LibreCALError(f"{command!r} failed: {reply}")

    def set_port(self, port, standard):
        self.cmd(f":PORT {port} {standard}")
        if self.query(f":PORT? {port}") != standard:
            raise LibreCALError(f"port {port} did not switch to {standard}")

    def temperature(self):
        return float(self.query(":TEMP?"))

    def wait_for_temperature(self, timeout=600, report=print):
        """The standards are only accurate at the regulated temperature (the
        heater takes a few minutes after power-up)."""
        deadline = time.monotonic() + timeout
        while self.query(":TEMP:STABLE?") != "TRUE":
            if time.monotonic() > deadline:
                raise LibreCALError("temperature did not stabilise")
            report(f"LibreCAL warming up: {self.temperature():.1f} C")
            time.sleep(10)

    def coefficient(self, name, set_name="FACTORY"):
        """Returns ``(frequency_hz, s11)`` of a reflection coefficient, e.g. ``P1_OPEN``."""
        n = int(self.query(f":COEFF:NUM? {set_name} {name}"))
        data = np.array([self.query(f":COEFF:GET? {set_name} {name} {i}").split(",") for i in range(n)],
                        dtype=float)
        return data[:, 0] * 1e9, data[:, 1] + 1j * data[:, 2]

    def export_standards(self, port, directory, set_name="FACTORY"):
        """Writes the OPEN/SHORT/LOAD coefficients of ``port`` as Touchstone
        files (cached per serial number); returns ``{standard: path}``."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        paths = {}
        for std in STANDARDS:
            path = directory / f"LibreCAL_{self.serial_number}_{set_name}_P{port}_{std}.s1p"
            if not path.exists():
                f, s = self.coefficient(f"P{port}_{std}", set_name)
                with open(path, "w") as fh:
                    fh.write(f"! LibreCAL {self.serial_number} {set_name} P{port}_{std}\n# GHZ S RI R 50\n")
                    for fi, si in zip(f, s):
                        fh.write(f"{fi / 1e9:.9f} {si.real:.9f} {si.imag:.9f}\n")
            paths[std] = path
        return paths
