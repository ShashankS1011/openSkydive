[← openSkydive](../README.md)

# Build the installers

## macOS app and DMG

```bash
scripts/build-dmg.sh
```

This builds `openSkydive.app` and a disk image you drag into Applications. The app includes the agent: a
portable Python 3.12 with computer-use and its helper, built by `scripts/bundle-runtime.sh` (about 4 minutes on an
Apple silicon Mac). On Apple silicon the runtime also has the local model's MLX backend (about 460 MB unpacked,
without the dataset, audio and video packages mlx-vlm asks for and GUI-Actor never loads; the DMG grows from
about 410 MB to about 710 MB); the model's weights are not bundled ([docs/local-model.md](local-model.md)). The app
also includes the screen stream helper, `Contents/Helpers/OpenSkydiveScreenStream.app`, built by
`scripts/build-screen-stream.sh` and signed on its own with the fixed identifier `dev.thinkflowlab.openskydive.capture`
(with `APPLE_SIGNING_IDENTITY`: that identity and the hardened runtime), so the user's Screen Recording permission
for it survives updates. On first use the app copies it to `~/Library/Application Support/openSkydive/` and runs that
copy ([docs/local-model.md](local-model.md#the-screen-stream-macos)). Add `--install` to copy the app into `/Applications` straight away. Without `APPLE_SIGNING_IDENTITY`
the build is ad-hoc signed. The first time, open it, then choose Open Anyway in System Settings → Privacy &
Security.

`--universal` builds one app for Apple silicon and Intel. It has no bundled agent (and no screen stream helper or
MLX backend), because the agent is built for one architecture. Run `scripts/start.sh` in a checkout before opening it.

## Windows setup .exe

```powershell
scripts\build-exe.ps1
```

This builds the agent (`scripts\bundle-runtime.ps1`) and a setup `.exe` in `src-tauri\target\release\bundle\nsis\`
that includes it. Add `-Install` to run it silently for the current user.

## Linux .deb

```bash
scripts/build-linux.sh
```

This builds the agent (`scripts/bundle-runtime.sh`) and a `.deb` package in
`src-tauri/target/release/bundle/deb/` that includes it. Add `--install` to install the `.deb` with apt. The script
then checks the agent inside the package. That check needs a desktop session. On a server, run the script
under `xvfb-run -a`.

The agent's AT-SPI driver runs on the system Python. The build prepares the driver for one Python version: the
system `python3` when it is 3.11 or newer, else the bundled 3.12. The `.deb` depends on that `python3` version
and on `python3-gi`, `gir1.2-atspi-2.0`, `at-spi2-core`, `libx11-6`, `libxss1` and `libxkbcommon0`. apt installs
them with it. `libxss1` lets the agent see that the mouse or keyboard was used on X11 and pause; without it, the
agent does not pause for the user.

`.github/workflows/build.yml` builds the installers for all three systems on GitHub
every night from `main`, and on demand with `gh workflow run build.yml --ref <branch>`. It attaches them to the
run as artifacts. Pushing a `v*` tag also publishes them as a GitHub Release, named
`openSkydive-macOS.dmg`, `openSkydive-Windows-setup.exe` and `openSkydive-Linux.deb`. The download buttons
in the [README](../README.md#download) link to these names. The released Linux package needs
Python 3.12. The build machine, Ubuntu 22.04, has python3 3.10. The build therefore prepares the driver for the
bundled 3.12.
