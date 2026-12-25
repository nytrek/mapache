<p align="center">
  <img src="assets/branding/logo.svg" width="130" alt="Mapache logo">
</p>
<h1 align="center">Mapache</h1>
<p align="center"><b>Free up space, see what fills your disk, remove programs cleanly and check your security.</b><br>
One terminal tool for Windows and Linux. No third-party dependencies.</p>

<p align="center">
  <a href="https://github.com/nytrek/mapache/actions/workflows/tests.yml"><img src="https://github.com/nytrek/mapache/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <a href="https://github.com/nytrek/mapache/releases/latest"><img src="https://img.shields.io/github/v/release/nytrek/mapache?color=22C990" alt="latest release"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-3A4250" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Linux-Arch%20first-3A4250" alt="Linux, Arch first">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-3A4250" alt="MIT license"></a>
</p>
<p align="center">
  <a href="#install">Install</a> · <a href="#what-it-does">What it does</a> · <a href="#safety">Safety</a> ·
  <a href="#how-it-works">How it works</a> · <a href="README.es.md">Español</a>
</p>

<p align="center"><img src="assets/demo/clean.gif" width="800" alt="Freeing 10.6 GB of caches on Linux in three steps"></p>
<p align="center"><sub>Recorded on Linux with a demo user and made-up files.</sub></p>

## Why Mapache

- **You decide.** It explains every item, shows the exact list and waits for your confirmation.
- **You can practice.** `--simulate` goes through everything without changing anything.
- **It uses the right tool.** `pacman`, `paccache` and `journalctl` on Linux; official uninstallers, DISM and
  VBoxManage on Windows.
- **It is fast.** A Rust scanner reads the disk. On the author's Linux PC, 1.5 million files take 1 to 4 seconds.
- **It is private.** No accounts and no telemetry.

## Install

### Linux

Needs Python 3.12+ and `make`. Download the archive (x86_64) from the
[latest release](https://github.com/nytrek/mapache/releases/latest); it already includes the scanner:

```bash
tar xzf mapache-linux-x86_64.tar.gz
cd mapache-linux-x86_64
sudo make install
mapache
```

<details><summary>Build it from source</summary>

You also need Rust (on Arch: `sudo pacman -S --needed rust make`).

```bash
git clone https://github.com/nytrek/mapache
cd mapache
make                 # builds the scanner, without sudo
sudo make install    # installs to /usr/local
```
</details>

To remove it, run `sudo make uninstall` from the same folder.

### Windows

Download `mapache.exe` from the [latest release](https://github.com/nytrek/mapache/releases/latest) and run it. You do
not need Python.

The file is not signed, so SmartScreen or your antivirus may warn you. GitHub Actions builds it from this
repository; compare its hash with `SHA256SUMS.txt` in the release:

```powershell
Get-FileHash mapache.exe
```

<details><summary>Run it from source</summary>

With Python 3.12+:

```powershell
git clone https://github.com/nytrek/mapache
cd mapache
python -m mapache
```

You can also double-click `Mapache.bat`. Without the Rust scanner it uses a slower one in Python.
</details>

## What it does

| | Linux | Windows |
|---|:---:|:---:|
| **Free up space**: caches, junk, duplicates, large downloads | ✓ | ✓ |
| **Analyze disk**: folders, file types, games, largest files | ✓ | ✓ |
| **Explore folders** by size and send things to the trash | ✓ | — |
| **Programs**: uninstall and clean what they leave behind | ✓ | ✓ |
| **Security audit**, read-only | ✓ | ✓ |
| **Hardening**, reversible | planned | ✓ |
| **Privacy**: telemetry, ads and browser policies | planned | ✓ |
| **Optimization**: startup, tasks and power plan | planned | ✓ |

On Linux, disk analysis, exploring and cache cleaning do not depend on the distro. Package management and system
cleanup are made for **Arch and its derivatives** (pacman), plus Flatpak. The Linux interface is newer and
full-screen; the Windows one is simpler for now.

### See what fills your disk

<p align="center"><img src="assets/demo/disk.gif" width="800" alt="Disk report and folder explorer on Linux"></p>

### Remove programs without leftovers

<p align="center"><img src="assets/demo/programs.gif" width="800" alt="Choosing a program and checking what will be removed"></p>

- **Linux:** pacman, AUR and Flatpak apps, orphaned packages and the settings of programs you already removed.
  Critical packages (kernel, boot, desktop, network) are not offered.
- **Windows:** desktop and Store apps with their real size and last use. It then looks for leftover folders,
  registry keys, services, tasks and firewall rules, and backs up registry keys and tasks before deleting them.

### Protect Windows, and undo it if you change your mind

<p align="center"><img src="assets/screenshots/hardening.png" width="760" alt="Windows hardening settings by level"></p>

The audit runs 48 checks and gives you a score. Hardening, Privacy and Optimization show the risk of each setting and
what it may break, and save its previous value so that **Undo** can restore it. Before applying anything, Mapache asks
Windows for a restore point.

## Use

Run `mapache` for the menu, or go straight to a task:

```bash
mapache clean            # free up space
mapache disk             # what uses your disk
mapache programs         # uninstall programs
mapache audit            # security audit
mapache --simulate       # practice: nothing changes
mapache --lang es        # interface in Spanish
```

| Only on Linux | Only on Windows |
|---|---|
| `mapache explore`: browse folders by size | `mapache harden`: security settings |
| `mapache disk --all`: the whole system | `mapache privacy`: telemetry and browsers |
| `mapache disk --path DIR`: one folder | `mapache optimize`: startup and power |

On Linux, press `?` on the main screens to see what they do and their keys.

## Safety

- Nothing is deleted or changed until you select it and confirm it.
- Your own files (downloads, duplicates, virtual machines, trash) are never preselected.
- **Cleaning is permanent.** On Linux, the explorer and program leftovers use the trash, so you can get them back.
- On Linux, `sudo` is used only for system tasks. Mapache handles your files as your user, does not follow symbolic
  links and does not delete inside other mounted disks.
- On Windows, Microsoft Defender is never disabled.

The audit checks common settings: it is not an antivirus, and no tool replaces backups. To report a vulnerability,
see [SECURITY.md](SECURITY.md).

## How it works

| Part | Linux | Windows |
|---|---|---|
| Scanner (Rust, no dependencies) | parallel folder walk, no `unsafe` | reads the NTFS file table directly |
| Interface and logic (Python, standard library) | `mapache/linux` | `mapache/windows` |
| Settings and logs | `~/.config/mapache`, `~/.local/state/mapache` | `%APPDATA%\Mapache` |

If the Rust scanner is missing or cannot read the disk, a slower Python one takes over, and the report says which one
was used. On Windows, the fast scanner needs administrator rights.

## Roadmap

- [x] One project for Windows and Linux
- [ ] Hardening, privacy and optimization on Linux
- [ ] Debian/Ubuntu (apt) and Fedora (dnf) packages
- [ ] The full-screen interface on Windows

## Contributing

Bug reports, ideas and translations are welcome: open an [issue](https://github.com/nytrek/mapache/issues), or read
[CONTRIBUTING.md](CONTRIBUTING.md) to see how the code is organized.

## License

[MIT](LICENSE)
