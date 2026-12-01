"""Control a LibreVNA through the vendored LibreVNA-GUI's SCPI server.

The GUI (``vendor/librevna/LibreVNA-GUI``, from the LibreVNA GitHub releases)
owns the USB connection; this module starts it headless if no server is
already listening, and talks SCPI to it over TCP. The GUI needs Qt 6, which
is taken from the PyQt6 wheel in this environment::

    from numbat.librevna import LibreVNA

    with LibreVNA.start() as vna:
        f, s11 = vna.sweep_s11(400e6, 600e6, points=1001)

On Linux the user needs write access to the USB device (see README).
"""

import os
import re
import socket
import subprocess
import time
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
GUI_PATH = _ROOT / "vendor" / "librevna" / "LibreVNA-GUI"
DEFAULT_PORT = 19542


class LibreVNAError(Exception):
    pass


def _qt_env():
    """Environment for running the GUI against PyQt6's bundled Qt 6."""
    import PyQt6

    qt = Path(PyQt6.__file__).parent / "Qt6"
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = os.pathsep.join(
        [str(qt / "lib"), *filter(None, env.get("LD_LIBRARY_PATH", "").split(os.pathsep))])
    env["QT_PLUGIN_PATH"] = str(qt / "plugins")
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return env


class LibreVNA:
    """SCPI client for the LibreVNA-GUI. Use :meth:`start` to get a connected
    instance; :meth:`close` stops the GUI again if this instance started it."""

    def __init__(self, host="localhost", port=DEFAULT_PORT, timeout=10.0, process=None):
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._timeout = timeout
        self._buffer = b""
        self._process = process

    @classmethod
    def start(cls, port=DEFAULT_PORT, device_timeout=10.0, log_path=None):
        """Connects to a running GUI on ``port``, or starts the vendored one
        headless, then waits for it to connect to a LibreVNA."""
        process = None
        if not _listening(port):
            if not GUI_PATH.exists():
                raise LibreVNAError(f"LibreVNA-GUI not found at {GUI_PATH} (see README)")
            log = open(log_path, "w") if log_path else subprocess.DEVNULL
            process = subprocess.Popen([str(GUI_PATH), "--port", str(port), "--no-gui"],
                                       cwd=GUI_PATH.parent, env=_qt_env(),
                                       stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 20
            while not _listening(port):
                if process.poll() is not None or time.monotonic() > deadline:
                    process.kill()
                    raise LibreVNAError("LibreVNA-GUI did not start its SCPI server")
                time.sleep(0.2)
        vna = cls(port=port, process=process)
        try:
            vna.connect_device(device_timeout)
        except Exception:
            vna.close()
            raise
        return vna

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        try:
            self._sock.close()
        finally:
            if self._process is not None:
                self._process.terminate()
                try:
                    self._process.wait(5)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                self._process = None

    # --- SCPI primitives ---

    def _send(self, command):
        self._sock.sendall((command + "\n").encode())

    def _readline(self, timeout):
        deadline = time.monotonic() + timeout
        while b"\n" not in self._buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("no reply from LibreVNA-GUI")
            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                raise LibreVNAError("LibreVNA-GUI closed the connection")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        return line.decode().strip()

    def query(self, command, timeout=None):
        self._send(command)
        return self._readline(self._timeout if timeout is None else timeout)

    def cmd(self, command):
        """Sends an event command and raises if the GUI flags an error."""
        self._send(command)
        status = int(self.query("*ESR?"))
        if status & 0x3C:
            raise LibreVNAError(f"{command!r} failed (*ESR? = {status:#04x})")

    # --- device ---

    def connect_device(self, timeout=10.0):
        deadline = time.monotonic() + timeout
        while (serial := self.query(":DEV:CONN?")) == "Not connected":
            if time.monotonic() > deadline:
                raise LibreVNAError("no LibreVNA connected (is it plugged in, and is the USB "
                                    "device writable? see README)")
            self._send(":DEV:CONN")
            time.sleep(0.5)
        self.serial = serial
        return serial

    def info(self):
        return {"serial": self.serial, "idn": self.query("*IDN?"),
                "firmware": self.query(":DEV:INF:FWREV?"), "hardware": self.query(":DEV:INF:HWREV?")}

    # --- measurements ---

    def configure(self, start_hz, stop_hz, points=1001, ifbw_hz=1000, power_dbm=-10, averages=1):
        self.cmd(":DEV:MODE VNA")
        self.cmd(":VNA:SWEEP FREQUENCY")
        self.cmd(f":VNA:STIM:LVL {power_dbm}")
        self.cmd(f":VNA:ACQ:IFBW {ifbw_hz:.0f}")
        self.cmd(f":VNA:ACQ:AVG {int(averages)}")
        self.cmd(f":VNA:ACQ:POINTS {int(points)}")
        self.cmd(f":VNA:FREQ:START {start_hz:.0f}")
        self.cmd(f":VNA:FREQ:STOP {stop_hz:.0f}")

    def single_sweep(self, timeout=120.0):
        """Triggers a sweep (with the configured averaging) and waits for it."""
        self.cmd(":VNA:ACQ:SINGLE TRUE")
        deadline = time.monotonic() + timeout
        while self.query(":VNA:ACQ:FIN?") != "TRUE":
            if time.monotonic() > deadline:
                raise LibreVNAError("sweep did not finish")
            time.sleep(0.05)

    def trace(self, name="S11"):
        """Returns ``(frequency_hz, complex values)`` of a trace."""
        values = np.array(re.sub(r"[\[\]]", "", self.query(f":VNA:TRACE:DATA? {name}")).split(","),
                          dtype=float).reshape(-1, 3)
        return values[:, 0], values[:, 1] + 1j * values[:, 2]

    def sweep_s11(self, start_hz, stop_hz, **kwargs):
        self.configure(start_hz, stop_hz, **kwargs)
        self.single_sweep()
        return self.trace("S11")

    # --- calibration ---

    def calibration(self):
        """Name of the active calibration, or "" when uncalibrated."""
        active = self.query(":VNA:CAL:ACTIVE?")
        return "" if active.lower() in ("", "none") else active

    def load_calibration(self, path):
        if self.query(f":VNA:CAL:LOAD? {Path(path).resolve()}") != "TRUE":
            raise LibreVNAError(f"could not load calibration {path}")
        return self.calibration()

    def _define_standards(self, files):
        """Replaces the calibration kit by OPEN/SHORT/LOAD standards defined by
        Touchstone files ``{"OPEN": path, ...}``; returns their names."""
        self.cmd(":VNA:CAL:KIT:STA:CLEAR")
        names = {}
        for std, path in files.items():
            name = f"FILE_{std}"
            self.cmd(f":VNA:CAL:KIT:STA:NEW {std.capitalize()} {name}")
            index = int(self.query(":VNA:CAL:KIT:STA:NUM?"))  # standards are numbered from 1
            if self.query(f":VNA:CAL:KIT:STA:{index}:NAME?") != name:
                raise LibreVNAError(f"could not find the new calibration standard {name}")
            self.cmd(f":VNA:CAL:KIT:STA:{index}:FILE {Path(path).resolve()}")
            names[std] = name
        return names

    def calibrate_sol(self, start_hz, stop_hz, points, ifbw_hz, power_dbm, connect=None,
                      standard_files=None, save_path=None):
        """One-port open/short/load calibration on port 1 over the given sweep.

        ``connect(standard)`` must put that standard on the end of the port 1
        cable (default: ask the user). ``standard_files`` optionally defines
        the standards by measured Touchstone data instead of ideal ones."""
        if connect is None:
            connect = lambda std: input(f"Connect the {std} standard to the end of the port 1 cable, "
                                        "then press Enter ")
        self.configure(start_hz, stop_hz, points=points, ifbw_hz=ifbw_hz, power_dbm=power_dbm)
        self.cmd(":VNA:ACQ:SINGLE FALSE")
        self.cmd(":VNA:ACQ:RUN")
        names = self._define_standards(standard_files) if standard_files else {}
        self.cmd(":VNA:CAL:RESET")
        standards = ["OPEN", "SHORT", "LOAD"]
        for std in standards:
            self.cmd(f":VNA:CAL:ADD {std} {names.get(std, '')}".rstrip())
        first = int(self.query(":VNA:CAL:NUM?")) - len(standards)
        for i, std in enumerate(standards):
            n = first + i
            self.cmd(f":VNA:CAL:PORT {n} 1")
            connect(std)
            self.cmd(f":VNA:CAL:MEAS {n}")
            time.sleep(0.5)
            while self.query(":VNA:CAL:BUSY?") == "TRUE":
                time.sleep(0.2)
        available = self.query(":VNA:CAL:ACT?").split(",")
        kind = next((t for t in available if re.fullmatch(r"(SOL|OSL)_?1", t.strip(), re.I)), None)
        if kind is None:
            raise LibreVNAError(f"no one-port calibration available (got {available})")
        self.cmd(f":VNA:CAL:ACT {kind.strip()}")
        if save_path:
            self.cmd(f":VNA:CAL:SAVE {Path(save_path).resolve()}")
        return self.calibration()


def _listening(port, host="localhost"):
    try:
        socket.create_connection((host, port), timeout=0.5).close()
        return True
    except OSError:
        return False


def write_s1p(path, f_hz, s11, comment=""):
    """Writes a one-port Touchstone file (Hz, real/imaginary, 50 ohm)."""
    with open(path, "w") as fh:
        for line in comment.splitlines():
            fh.write(f"! {line}\n")
        fh.write("# HZ S RI R 50\n")
        for f, s in zip(f_hz, s11):
            fh.write(f"{f:.1f} {s.real:.9f} {s.imag:.9f}\n")
