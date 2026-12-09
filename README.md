# VizioControl

VizioControl is a Windows remote for compatible VIZIO SmartCast TVs. It was created by [The Decrypter (@the-decrypter)](https://github.com/the-decrypter).

## Get started

1. Download **VizioControl.exe** from [GitHub Releases](https://github.com/the-decrypter/VizioControl/releases/latest).
2. Save it to a folder you can write to, then open it. The Windows EXE includes Python.
3. Turn on your TV and connect the TV and PC to the same local network.
4. Open **TVs**, use **Find TVs** or enter the TV's IPv4 address, then select **Request PIN**. Enter the code displayed on the TV.

Use **Remote** for navigation, power, volume, playback and channels. **Inputs and apps** lists the inputs the TV reports and can load the SmartCast app catalog for the detected hardware. **TVs** stores multiple pairings and can show model and firmware details.

If discovery finds nothing, enter the address from the TV's network menu. The manual field also accepts an explicit port, for example `192.168.1.50:7345`. If the TV only responds while powered on, check whether the TV offers **Quick Start** under its power settings.

## Graphite edition · 2.1

### TV Effects in 2.3

The Windows interface uses the VX logo's navy and cyan, with a branded startup screen. In **TV Effects**, Scare Mode plays a fictional update sequence and stops automatically. Noisy Machine plays an adjustable sine tone after you select **Play tone** on the TV. Set the frequency and volume on the PC before opening the effect. **Stop on TV**, the TV's **Home** button, and the effect's **Exit** control can end the session.

In 2.3.1, enable **Play continuously** to remove the 20-second timer. The screen goes black during playback. Press **OK**, **Back** or **Home** on the TV remote, or **Stop on TV** on the PC, to end playback.

### Accounts and Community Pro in 2.2

Open **Account** to log in or create an account with an email and password. Existing signed-in accounts can set a first password there. In **Manage account**, sharing the project or reporting a direct donation unlocks Community Pro and its custom focus timers. Donations are made on Direct Relief's own site. The public total counts active supporter accounts once each, based on their self-reported participation.

Enable automatic backup with your recovery key to save newly approved TV pairings. This PC can restore approved pairings from your Appwrite account using its Windows-protected copy of the recovery key. Keep the original key for another PC. New TVs and revoked pairings still require the PIN shown by the TV.

The graphite interface uses Windows keyboard navigation and respects the Windows animation preference. Launch a coastal clock, a five-minute break or a 25-minute focus session from **Inputs and apps**. [Preview the TV display](https://the-decrypter.github.io/VizioControl/display/)

Automatic updates are enabled by default. At startup the Windows build checks for a newer stable release, verifies the EXE against GitHub's digest, tests that it starts, replaces the old file and relaunches. You can turn this off in Settings.

On a physical V505-J09 running firmware 1.720.9.1-1, we verified PIN pairing, saved-token reuse, volume changes, HDMI switching and return to SmartCast. Input selection now waits for the TV to confirm its new source.

An optional Account panel supports Appwrite email sign-in and user-encrypted pairing backups when the hosted account service is configured. Save the recovery key separately. A lost key cannot decrypt an existing backup. Donations use Direct Relief's own site.

## Earlier releases

- Rebuilt the app around a traditional Windows control panel with four views, status polling, keyboard navigation, and clearer pairing feedback.
- Added saved TV switching, firmware details and app catalog filtering using the TV's hardware and firmware.
- Added startup update checks and one-click installation. The EXE downloads the newer stable asset from this repository, checks its SHA-256 against GitHub's release metadata, checks that the new build can initialize the interface, and then replaces the current EXE.
- Imports compatible 1.x TV pairings on first run. The new configuration uses Windows DPAPI to encrypt tokens for the current Windows user. New settings live in `%LOCALAPPDATA%\VizioControl`.
- Removed the old App Maker, experimental DNS and raw HTTP tools, and screen mirroring from the Windows remote.

The previous builds are available in the [original release archive](https://github.com/the-decrypter/VizioControl---exe-jailbreaker-for-all-vizio-tv/releases). Download the current release manually when upgrading from 1.x. The downloadable EXE is unsigned.

## Build from source

Use Windows x64 with Python 3.13. From PowerShell in the repository:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.venv\Scripts\python.exe -m viziocontrol
.venv\Scripts\python.exe build_exe.py
```

The build places the executable in `dist\VizioControl.exe`. Use `VizioControl.exe --verify-install` to check that the executable can initialize its interface.

## SmartCast compatibility

- The current Home Assistant integration uses local SmartCast polling and a TV-displayed PIN. Network wake depends on the TV's power mode. [Home Assistant SmartCast documentation](https://www.home-assistant.io/integrations/vizio/)
- VizioControl uses the current vizaio library, which supersedes pyvizio and handles differences between firmware versions, input naming and app availability. Catalog availability can vary by region and firmware. [vizaio](https://github.com/raman325/vizaio) · [pyvizio](https://github.com/raman325/pyvizio)
- The updater uses the SHA-256 digest exposed in GitHub release asset metadata. [GitHub release assets API](https://docs.github.com/en/rest/releases/assets)

VizioControl is an independent project. VIZIO and SmartCast are trademarks of their respective owners.
