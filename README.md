<p align="center">
  <a href="https://diamondbond.github.io/q2-pod/"><img src="assets/readme-banner.svg" alt="Q2 Pod: iPod-style firmware for the Shanling Q2. The Q2's screen fades through Now Playing, Home and Cover Flow in the Classic and Minimal themes" width="100%"></a>
</p>

<p align="center">
  <a href="https://github.com/DiamondBond/q2-pod/releases/latest"><img alt="Download the latest release" src="https://img.shields.io/github/v/release/DiamondBond/q2-pod?label=download&style=flat-square&labelColor=3D424B&color=2F6FDE" height="26"></a>
  <a href="https://diamondbond.github.io/q2-pod/"><img alt="Website" src="https://img.shields.io/badge/website-3D424B?style=flat-square" height="26"></a>
  <a href="#install"><img alt="Install" src="https://img.shields.io/badge/install-3D424B?style=flat-square" height="26"></a>
  <a href="https://github.com/DiamondBond/q2-pod/releases/tag/guide"><img alt="User guide" src="https://img.shields.io/badge/user%20guide-3D424B?style=flat-square" height="26"></a>
  <a href="docs/changelog.md"><img alt="Changelog" src="https://img.shields.io/badge/changelog-3D424B?style=flat-square" height="26"></a>
  <a href="https://www.youtube.com/watch?v=cc581MRAtp0"><img alt="Watch on YouTube" src="https://img.shields.io/badge/YouTube-3D424B?style=flat-square&logo=youtube&logoColor=FF4B45" height="26"></a>
  <a href="https://discord.gg/MY3FTNuAdG"><img alt="Join the Discord" src="https://img.shields.io/badge/Discord-3D424B?style=flat-square&logo=discord&logoColor=8C97FF" height="26"></a>
</p>

<details>
<summary><h2>Screenshots</h2></summary>

<p align="center">
  <img src="assets/screenshots/screens.svg" alt="Home, the menu beside the playing album's cover, and Now Playing, the cover beside the title, artist and album over the progress bar: the Minimal theme fading to Classic and back" width="86%">
</p>

</details>

## Features

Q2 Pod turns the Shanling Q2 into an iPod-style music player that feels finished. The wheel glides, Cover Flow flips through your albums, songs play gapless or crossfade, and four themes look right in light and dark. Stream Spotify, Tidal and Internet Radio, play from your iPhone over AirPlay, follow synced lyrics, and let the rest stay out of your way.

**[Everything Q2 Pod does →](docs/features.md)**

## Installing & Updating

### Installing
1. **Download** `update.tar` from the [latest release][release].
2. **Plug the Q2 into your computer** with the USB-C cable. The card shows up as a drive.
3. **Copy** `update.tar` to the root of the card (not inside a folder), then eject and unplug.
4. **Update:** open **System settings → System Update → TF card update**. Leave the card in until the Q2 restarts.

### Updating
- **Over Wi-Fi:** **System settings → System Update → Network update**.
- **By hand:** repeat the [install steps](#install) with the newest release.

## Controls

| Control                        | Action                                                                                   |
| ------------------------------ | ---------------------------------------------------------------------------------------- |
| **Wheel**                      | Scroll. Spin faster to speed up. Adjust a slider when one is open.                       |
| **Centre**                     | Open the selected item. Double-press to turn the screen off.                             |
| **Hold Play/Pause**            | View the playing queue, or open track, playlist and shuffle/repeat options.              |
| **Hold Return**                | Jump to Now Playing; hold again to go back. Controls can make it go Home.                |
| **Hold the heart**             | On Now Playing: rate the song.                                                           |
| **Pull the Library list down** | Search. In the Classic themes, select **Search**.                                        |
| **Swipe down from the top**    | Quick Settings. Hold Play/Pause there to switch the wheel between brightness and volume. |

The [user guide][guide] covers every control, EQ, Cover Flow and more tips.

## Apps and games

The App Store on the Q2 adds more over Wi-Fi: Rockbox, Spotify, Jellyfin, Plex, podcasts, books and videos, and games from Wordle to Doom. Install, update and remove each one from the Q2 itself.

**[Browse the apps and games →](docs/apps.md)**

## Restoring stock firmware

- **Back to Shanling's firmware:** install the [official Shanling firmware](https://en.shanling.com/download/150) the same way.
- **If the Q2 won't start up:** copy the `recovery-update` folder from [Shanling's recovery package](https://drive.google.com/file/d/1aINQfJu6n0JTQ4hOzzD1uSpSj3TS_NJj/view?usp=drive_link) to the card, then hold **Previous** and power on with **Centre**.

## Help

- **Question or suggestion?** Join the [Discord](https://discord.gg/MY3FTNuAdG).
- **Found a bug?** [Open an issue](https://github.com/DiamondBond/q2-pod/issues).
- **Security problem?** Report it privately, as [SECURITY.md](SECURITY.md) describes.

## Documentation

- **For users:** [User guide][guide] · [Setup](docs/setup.md) · [Library](docs/library.md) · [Changelog](docs/changelog.md) · [Accessibility](ACCESSIBILITY.md)
- **Hardware:** [Specs and internals](docs/hardware.md) · [Replacing the battery](docs/battery.md) · [Teardown photo](docs/teardown.jpg)
- **For developers:** [Building](docs/building.md) · [Releasing](docs/releasing.md) · [Internals](docs/internals.md) · [Remote control (dev builds)](docs/remote.md) · [Contributing](CONTRIBUTING.md) · [Making a card app](CONTRIBUTING.md#adding-an-app)

## From the community

Made by others, not part of Q2 Pod: use them at your own risk.

- **[Q2 Emulator](https://github.com/bryanmario/q2-emulator)**, by bryanmario: runs a Q2 Pod build on a computer.
- **[EQ Studio for iPhone and iPad](https://github.com/js-surya/q2-eq-studio-ios)**, by js-surya: shape [EQ Studio](https://github.com/DiamondBond/q2-eq-studio)'s curve on your phone.
- **[Q2 Theme Studio](https://tyleree.github.io/q2-themes/)**, by tyleree: make themes and EQ presets in the browser.
- **[Q2 Sync](https://github.com/PaleoLabs/Q2-Sync)**, by PaleoLabs: sync the music files in your Mac's Music app to the Q2.

<details>
<summary><h2>License</h2></summary>

Q2 Pod's code, tools, tests, documentation and artwork are under the [GNU General Public License, version 3](LICENSE) (GPL-3.0-only). The fonts in `assets/fonts` keep their own licences: Liberation Sans (OFL, shipped cut down and unhinted, with a ▶ added, and renamed Q2 Pod Sans) and TeX Gyre Heros (GUST Font License, shipped cut down and unhinted, with a ▶ added, and renamed Q2 Pod Classic Light, see `assets/fonts/README-classic-light.txt`). The Shanling firmware included in release images remains Shanling's. Q2 Pod is an independent project and is not affiliated with Shanling, Apple or Google. Cover Flow, iPod, iPhone, AirPods and AirPlay are trademarks of Apple Inc. Google Cast is a trademark of Google LLC. Cover Flow in Q2 Pod is Q2 Pod's own software. It contains no software or artwork from Apple.

</details>

## Support

Q2 Pod is free and built with love in spare time. If it has made your Q2 better and you'd like to give something back, you can [support development on Ko-fi](https://ko-fi.com/diamondbond). Otherwise if you can, please consider donating to a good cause instead ❤️

[guide]: https://github.com/DiamondBond/q2-pod/releases/tag/guide
[release]: https://github.com/DiamondBond/q2-pod/releases/latest
