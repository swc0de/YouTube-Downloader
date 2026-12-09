<div align="center">

# YouTube Downloader

**A clean, dark-themed desktop app for downloading your YouTube videos, one at a time or a whole channel at once.**

![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![yt-dlp](https://img.shields.io/badge/powered%20by-yt--dlp-e53935)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-555)
![UI](https://img.shields.io/badge/UI-Tkinter-2b2b2b)

<img src="docs/screenshots/choose-videos.png" alt="Choosing videos from a channel" width="620">

</div>

---

## Contents

- [Features](#features)
- [Screenshots](#screenshots)
- [Requirements](#requirements)
- [Installation](#installation)
- [How to use](#how-to-use)
- [Where files are saved](#where-files-are-saved)
- [Troubleshooting](#troubleshooting)
- [Responsible use](#responsible-use)
- [Credits](#credits)

---

## Features

| | |
|---|---|
| **Single video or whole channel** | Paste a video link or a channel link (`youtube.com/@name`) and pick a mode. |
| **Choose exactly what you want** | Browse a channel's uploads with thumbnails, titles, upload dates, views and lengths, then tick the ones you want. |
| **Search and bulk select** | Filter the list by title, then use *Select all* or *Select none*. |
| **Size before you download** | The total download size appears as soon as you paste a link, and updates when you change quality or selection. |
| **Automatic channel folders** | Channel downloads go into a new folder named after the channel, inside the folder you choose. |
| **Only grab new uploads** | *Skip videos already downloaded* remembers what you have, so re-running only fetches new videos. |
| **Quality options** | Best (MP4), 1080p, 720p, or Audio only (MP3). |
| **Live progress** | Progress bar with speed, time left and "Video 7 of 23", a log and a Cancel button. |
| **Dark theme throughout** | Including a dark title bar on Windows 10/11. |

---

## Screenshots

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/single-video.png" alt="Single video mode"><br>
      <sub><b>Single video</b>: size appears as soon as you paste a link</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/downloading.png" alt="Downloading a channel"><br>
      <sub><b>Downloading a channel</b>: live progress and log</sub>
    </td>
  </tr>
  <tr>
    <td align="center" colspan="2">
      <img src="docs/screenshots/choose-videos.png" alt="Choose videos list" width="60%"><br>
      <sub><b>Choose videos</b>: the list opens right under the Videos tabs</sub>
    </td>
  </tr>
</table>

---

## Requirements

| Requirement | Why it's needed |
|---|---|
| **Python 3.11 or newer** | Required by the current versions of yt-dlp and Pillow. |
| **Tkinter** | The user interface. Included with the python.org installers. |
| **[yt-dlp](https://github.com/yt-dlp/yt-dlp)** | Does the actual downloading. |
| **[Pillow](https://python-pillow.org/)** | Shows thumbnails in the video list (optional, the app works without it). |
| **[ffmpeg](https://ffmpeg.org/)** *(recommended)* | Needed for the highest qualities and MP3 conversion. Without it, downloads fall back to the best single-file format (often 720p). |

---

## Installation

**1. Get the code**

```bash
git clone https://github.com/<your-username>/youtube-downloader.git
cd youtube-downloader
```

**2. Install the Python packages**

```bash
pip install -r requirements.txt
```

**3. Install ffmpeg**

| OS | Command |
|---|---|
| Windows | `winget install ffmpeg` |
| macOS | `brew install ffmpeg` |
| Ubuntu / Debian | `sudo apt install ffmpeg` |

> **Linux note:** if you get `No module named 'tkinter'`, install it with `sudo apt install python3-tk`.

**4. Run it**

```bash
python youtube_downloader.py
```

---

## How to use

### Download one video

1. Leave **Mode** on **Single video**.
2. Paste the video link. The **Size** line fills in after a moment.
3. Choose where to save and the quality, then click **Download**.

### Download a whole channel

1. Set **Mode** to **Entire channel** and paste the channel link, for example `https://www.youtube.com/@YourChannel`.
2. Leave **Videos** on **All videos**.
3. Click **Download**. A folder named after the channel is created inside *Save to*, and every video goes in there.

### Pick specific videos from a channel

1. In **Entire channel** mode, click **Choose videos**.
2. The channel's uploads appear underneath. Click a row (or its checkbox) to tick it, or use **Search**, **Select all** and **Select none**.
3. The **Size** line shows the total for your selection. Click **Download** when you're ready.

> **Tip:** Upload dates fill in a few seconds after the list appears, while the app looks up each video's exact date.

---

## Where files are saved

```
Downloads/                         ← the folder you chose in "Save to"
└── Your Channel/                  ← created automatically in channel mode
    ├── 2026-11-28 - Building my home studio from scratch (full tour) [vid000].mp4
    ├── 2026-11-14 - I tried editing a video in one hour [vid001].mp4
    └── downloaded.txt             ← used by "Skip videos already downloaded"
```

- Channel videos are named `date - title [video id]`, so they sort in upload order.
- Single videos are saved as `title [video id]` directly in the chosen folder.
- Delete `downloaded.txt` if you want the app to download everything again.

---

## Troubleshooting

<details>
<summary><b>Downloads stop working or show errors</b></summary>

YouTube changes often, and yt-dlp is updated to keep up. Update it first:

```bash
pip install -U yt-dlp
```
</details>

<details>
<summary><b>Videos only download in 720p</b></summary>

ffmpeg isn't installed or isn't on your PATH. Install it (see [Installation](#installation)) and restart the app. The log tells you at start-up if ffmpeg is missing.
</details>

<details>
<summary><b>Thumbnails are blank boxes</b></summary>

Pillow isn't installed: `pip install pillow`
</details>

<details>
<summary><b>The size says "≈"</b></summary>

Sizes are estimates. YouTube gives exact sizes for most videos but only approximate ones for some, and MP3 sizes are worked out from the video length. On large channels the total sharpens as each video is checked.
</details>

<details>
<summary><b>Shorts or livestreams aren't included</b></summary>

Channel mode downloads the channel's main **Videos** tab. Shorts and past livestreams live on separate tabs and aren't included.
</details>

---

## Responsible use

This tool is intended for downloading **content you own or have permission to download**, such as backing up your own channel. YouTube's Terms of Service restrict downloading other people's videos without permission. You are responsible for how you use it.

---

## Credits

- Built with [yt-dlp](https://github.com/yt-dlp/yt-dlp), [Pillow](https://python-pillow.org/) and Python's Tkinter.
- Screenshots use sample data and placeholder thumbnails.
