
# Quick Youtube Downloader

An accessible YouTube video and audio downloader designed for blind and visually impaired users of NVDA.

The add-on provides keyboard-accessible controls for searching YouTube, selecting download formats, downloading videos and audio, managing playlists, and monitoring download activity.

## Project Information

| Item | Details |
|---|---|
| Project Name | Quick Youtube Downloader |
| Developer | KMSaini-dev |
| Version | 1.9.8 |
| Minimum NVDA Version | 2023.1 |
| Last Tested NVDA Version | 2026.3.1 |
| License | GNU General Public License v2 or later |

## Features

- Search for videos on YouTube.
- Download videos and audio.
- Select available audio and video quality options.
- Download playlists.
- Select playlist videos by number or range.
- View download history.
- Pause, resume, and cancel downloads.
- Handle duplicate files in website and YouTube Search downloads by skipping, renaming, or overwriting existing files. Playlist downloads use their own existing-file handling behaviour.
- Download and verify the required yt-dlp and FFmpeg components.
- Use keyboard shortcuts and NVDA announcements to access important functions.

## Keyboard Shortcuts

The following are the intended default keyboard shortcuts:

| Shortcut | Action |
|---|---|
| NVDA + Alt + Y | Open the home window |
| NVDA + Alt + A | Choose audio format for the current video |
| NVDA + Alt + V | Choose video format for the current video |
| NVDA + Alt + L | Open the playlist dialog |
| NVDA + Alt + P | Announce download progress |
| NVDA modifier key + Alt + Spacebar | Pause or resume downloads |
| NVDA + Alt + X | Cancel a download |
| NVDA + Alt + O | Open the latest download folder |
| NVDA + Alt + U | Update or install the download engine |

## Installation

1. Open the Releases page of this repository.
2. Download the latest `.nvda-addon` package.
3. Open the downloaded file.
4. NVDA will ask whether you want to install the add-on.
5. Confirm the installation.
6. Restart NVDA if requested.

## First-Time Setup

The add-on may need to download and configure its external download components.

- yt-dlp is used for retrieving video and audio information and downloading media.
- FFmpeg is used for media processing and conversion when required.

An internet connection is required for downloading these components and accessing YouTube.

## System Requirements

- Windows operating system.
- NVDA screen reader.
- NVDA version 2023.1 or later.
- Internet connection.
- Sufficient storage space for downloaded media.

## Compatibility

Minimum NVDA version: 2023.1

Last tested NVDA version: 2026.3.1

## Documentation

Additional documentation is available in:

`doc/en/readme.html`

## Download

Visit the Releases page to download an available version:

https://github.com/KMSaini-dev/Quick-Youtube-Downloader/releases

## Report Issues

If you encounter a problem, report it through the GitHub Issues page:

https://github.com/KMSaini-dev/Quick-Youtube-Downloader/issues

Please include your NVDA version, add-on version, and a description of the problem.

## License

This project is licensed under the GNU General Public License v2 or later.

See the `LICENSE` file included with the project for the complete licence text.

## Third-Party Software

This add-on uses third-party software, including yt-dlp and FFmpeg. These components are downloaded separately when required.

For third-party licensing information, see:

`THIRD_PARTY_NOTICES.txt`

## Responsible Use

Please respect YouTube's Terms of Service, copyright laws, and the rights of content creators. Download only content that you are authorized to download.

## Developer

Developed and maintained by **KMSaini-dev**.

GitHub Repository:

https://github.com/KMSaini-dev/Quick-Youtube-Downloader
    
