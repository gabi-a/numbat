# NuMBAT

Software to run the NuMBAT experiment.

## Setup

Requires [uv](https://docs.astral.sh/uv/). The hardware drivers live in their own
repos and are installed into the environment as editable local packages, so clone
them into `drivers/`:

```sh
git clone https://github.com/kmpape/sync_board.git drivers/sync_board
git clone https://github.com/gabi-a/SynthNVProDriver.git drivers/SynthNVProDriver
# drivers/korad_kwr (Korad KWR102 magnet supply) has no remote yet
uv sync
```

Then run things with `uv run`, e.g. `uv run python -c "import syncboard, SynthNVProDriver"`.

## Atik camera SDK

The Atik SDKs are proprietary and are not committed. Put these in `vendor/atik/`
(from the Atik Python SDK and Atik Cameras SDK downloads) before `uv sync`:

- `Atik_Python_SDK-1.5.1-py3-none-any.whl`
- `libatikcameras.so` (from `AtikCamerasSDK_*/lib/Linux/64/NoFlyCapture/`)
- `atik.rules` (optional, see below)

Import it via `from numbat.atik import AtikSDK`, which adds `vendor/atik` to
`LD_LIBRARY_PATH` so the native library is found.

To access the cameras over USB without root, install the udev rules once:

```sh
sudo cp vendor/atik/atik.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger
```

## LibreVNA

`numbat.librevna` drives a LibreVNA through the LibreVNA-GUI's SCPI server,
starting the GUI headless (with the Qt 6 libraries from the PyQt6 wheel) when
it is not already running. Put the Ubuntu build of the GUI from the
[LibreVNA releases](https://github.com/jankae/LibreVNA/releases) in
`vendor/librevna/`:

```sh
mkdir -p vendor/librevna && cd vendor/librevna
curl -LO https://github.com/jankae/LibreVNA/releases/download/v1.6.5/LibreVNA-GUI-Ubuntu-v1.6.5.zip
unzip LibreVNA-GUI-Ubuntu-v1.6.5.zip
```

To access the LibreVNA over USB without root, install a udev rule once, then
replug it:

```sh
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="1209", ATTR{idProduct}=="4121", MODE="0666"' | sudo tee /etc/udev/rules.d/99-librevna.rules
sudo udevadm control --reload && sudo udevadm trigger
```

The LibreCAL electronic calibration kit (`numbat.librecal`, over its USB serial
port) needs its own rule:

```sh
echo 'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1209", ATTRS{idProduct}=="4122", MODE:="0666"' | sudo tee /etc/udev/rules.d/52-LibreCAL.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

The Korad KWR102 magnet supply (`korad_kwr`, in `drivers/korad_kwr`, USB serial)
needs one too:

```sh
echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="0416", ATTRS{idProduct}=="5011", MODE="0666"' | sudo tee /etc/udev/rules.d/99-korad.rules
sudo udevadm control --reload && sudo udevadm trigger
```

`KoradKWR.connect()` turns the output off when the program ends, including on
a crash: a watchdog process turns it off if Python dies without running its
exit handlers (SIGKILL, a segfault). See `drivers/korad_kwr/README.md`.
