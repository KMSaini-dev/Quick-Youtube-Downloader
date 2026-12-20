# -*- coding: UTF-8 -*-
# Copyright (C) 2026 KMSaini-dev
# SPDX-License-Identifier: GPL-2.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

# Quick Youtube Downloader - NVDA global plugin (v1.9.8)
# Uses yt-dlp and ffmpeg. Download only content you have the right to download.

import os
import ctypes
import re
import json
import threading
import time
import datetime
import subprocess
import zipfile
import urllib.request
import urllib.error
import ssl
import webbrowser

import wx
import gui
import ui
import api
import tones
import globalVars
import queueHandler
import globalPluginHandler
import addonHandler
from scriptHandler import script
from logHandler import log
from gui import guiHelper

addonHandler.initTranslation()
def _create_ssl_context():
    """Create a secure SSL context using Windows trusted certificates."""
    context = ssl.create_default_context()
    certificates = []

    for store in ("ROOT", "CA"):
        try:
            for cert, encoding, trust in ssl.enum_certificates(store):
                if encoding == "x509_asn":
                    certificates.append(ssl.DER_cert_to_PEM_cert(cert))
        except OSError:
            continue

    if certificates:
        context.load_verify_locations(cadata="".join(certificates))

    return context

ADDON_NAME = "Quick Youtube Downloader"
CONFIG = globalVars.appArgs.configPath
OLD_DIR = os.path.join(CONFIG, "ytDownloader")           # folder of the earlier test version
DATA_DIR = os.path.join(CONFIG, "quickYoutubeDownloader")
YTDLP = os.path.join(DATA_DIR, "yt-dlp.exe")
FFMPEG = os.path.join(DATA_DIR, "ffmpeg.exe")
SETTINGS = os.path.join(DATA_DIR, "settings.json")
SEARCH_SETTINGS = os.path.join(DATA_DIR, "search_settings.json")
HISTORY_FILE = os.path.join(DATA_DIR, "download_history.json")
DEFAULT_FOLDER = os.path.join(os.path.expanduser("~"), "Downloads", "Quick Youtube Downloader")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
FFMPEG_URL = ("https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/"
              "ffmpeg-master-latest-win64-gpl.zip")

URL_RE = re.compile(r"^https?://", re.I)
PERCENT_RE = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%")
DEST_RE = re.compile(r"Destination:\s+(.+)$")
MERGE_RE = re.compile(r'Merging formats into "(.+)"')
ITEM_RE = re.compile(r"\[download\] Downloading item (\d+) of (\d+)")
LIST_RE = re.compile(r"[?&]list=([A-Za-z0-9_-]+)")
ARCHIVE_DIR = os.path.join(DATA_DIR, "archives")
UPDATE_CHECK = os.path.join(DATA_DIR, "update_check.json")
RELEASE_PAGE = "https://github.com/yt-dlp/yt-dlp/releases/latest"
UPDATE_EVERY_HOURS = 6
PLAYLIST_TMPL = "%(playlist_title).80B/%(playlist_index)s - %(title).120B.%(ext)s"

AUDIO_TMPL = "%(title).150B.%(ext)s"
AUDIO_EXACT_TMPL = "%(title).140B (audio %(format_id)s).%(ext)s"
VIDEO_TMPL = "%(title).140B (%(height)sp).%(ext)s"

CONTAINERS = ["mp4", "mkv", "webm"]
STD_HEIGHTS = [2160, 1440, 1080, 720, 480, 360, 240, 144]
# label, ffmpeg format name, quality, rough bitrate in kbps (for size estimates)
AUDIO_CONVERT = [
    # MP3 conversion presets. FFmpeg cannot restore detail that is absent
    # from the source; these are requested output bitrates, not guarantees
    # of the source's original quality.
    ("MP3, best available quality (VBR)", "mp3", "0", 245),
    ("MP3, 320 kbps", "mp3", "320K", 320),
    ("MP3, 256 kbps", "mp3", "256K", 256),
    ("MP3, 192 kbps", "mp3", "192K", 192),
    ("MP3, 128 kbps", "mp3", "128K", 128),
    ("M4A, AAC audio", "m4a", "0", 130),
    ("AAC", "aac", "0", 130),
    ("OPUS", "opus", "0", 130),
    ("OGG Vorbis", "vorbis", "0", 160),
    ("FLAC, lossless, large file", "flac", "0", 850),
    ("WAV, uncompressed, very large file", "wav", "0", 1411),
]
DEFAULT_SETTINGS = {"kind": "video", "key": "v|mp4|720", "folder": DEFAULT_FOLDER}


# ====================================================== pure helpers (no GUI)
def say(text):
    queueHandler.queueFunction(queueHandler.eventQueue, ui.message, text)


def verTuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def mb(n):
    return "%.1f MB" % (n / 1048576.0)


def short(codec):
    return (codec or "").split(".")[0]


def fmtDur(sec):
    try:
        sec = int(sec)
    except Exception:
        return ""
    if sec <= 0:
        return ""
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return ("%d:%02d:%02d" % (h, m, s)) if h else ("%d:%02d" % (m, s))


def usableFormats(info):
    allf = []
    for f in (info or {}).get("formats", []) or []:
        v = f.get("vcodec") or "none"
        a = f.get("acodec") or "none"
        if v == "none" and a == "none":
            continue
        if f.get("ext") == "mhtml":
            continue
        allf.append(f)
    http = [f for f in allf if str(f.get("protocol", "")).startswith("http")]
    return http or allf


def formatFileSize(size):
    """Return a readable file size for Download History."""
    if size is None:
        return "Size unavailable"
    try:
        size = max(0, int(size))
    except (TypeError, ValueError):
        return "Size unavailable"
    units = ("bytes", "KB", "MB", "GB", "TB")
    value = float(size)
    unit = units[0]
    for unit in units:
        if value < 1024 or unit == units[-1]:
            break
        value /= 1024.0
    if unit == "bytes":
        return "%d bytes" % size
    return "%.2f %s" % (value, unit)


def historyFileSize(item):
    """Use the saved size, or calculate it from the downloaded file."""
    size = item.get("size")
    if size is not None:
        return formatFileSize(size)
    path = item.get("path") or ""
    if path and os.path.isfile(path):
        try:
            size = os.path.getsize(path)
            item["size"] = size
            return formatFileSize(size)
        except OSError:
            pass
    return "Size unavailable"


def fsize(f, dur):
    if not f:
        return 0
    s = f.get("filesize") or f.get("filesize_approx")
    if s:
        return int(s)
    br = f.get("tbr") or f.get("abr") or f.get("vbr") or 0
    return int(br * 1000 / 8 * dur) if (br and dur) else 0


def bestAudio(info, ext=None):
    best = None
    for f in usableFormats(info):
        if (f.get("vcodec") or "none") == "none" and (f.get("acodec") or "none") != "none":
            if ext and f.get("ext") != ext:
                continue
            if best is None or (f.get("abr") or f.get("tbr") or 0) > (best.get("abr") or best.get("tbr") or 0):
                best = f
    return best


def withSize(label, info, n, approx):
    if info is None:
        return label
    if not n:
        return "%s, size unknown" % label
    return "%s, %s%s" % (label, "about " if approx else "", mb(n))


def specAudioConvert(fmt, q):
    return {"t": "args", "args": ["-x", "--audio-format", fmt, "--audio-quality", q],
            "ffmpeg": True, "tmpl": AUDIO_TMPL}


SPEC_AUDIO_ORIGINAL = {"t": "args", "args": ["-f", "bestaudio"], "ffmpeg": False, "tmpl": AUDIO_TMPL}
SPEC_VIDEO_SMALL = {"t": "args", "args": ["-f", "b[height<=360][ext=mp4]/b[height<=360]/b"],
                    "ffmpeg": False, "tmpl": VIDEO_TMPL}


def specFromKey(key):
    """Turn a saved setting key into a download spec."""
    try:
        p = key.split("|")
        if p[0] == "a":
            if p[1] == "orig":
                return SPEC_AUDIO_ORIGINAL
            return specAudioConvert(p[1], p[2])
        if p[1] == "small":
            return SPEC_VIDEO_SMALL
        return {"t": "height", "h": None if p[2] == "best" else int(p[2]), "container": p[1]}
    except Exception:
        return specFromKey(DEFAULT_SETTINGS["key"])


def labelFromKey(key):
    try:
        p = key.split("|")
        if p[0] == "a":
            if p[1] == "orig":
                return "Original audio, no conversion"
            for label, fmt, q, _ in AUDIO_CONVERT:
                if p[1] == fmt and p[2] == q:
                    return label
            return "Audio " + p[1]
        if p[1] == "small":
            return "Smallest file, 360p MP4, no ffmpeg needed"
        h = "Best available video quality" if p[2] == "best" else "%sp" % p[2]
        return "%s, %s" % (h, p[1].upper())
    except Exception:
        return "Saved format"


def resolveSpec(spec):
    """Return (yt-dlp args, needs ffmpeg, output template)."""
    t = spec["t"]
    if t == "args":
        return spec["args"], spec.get("ffmpeg", False), spec.get("tmpl", AUDIO_TMPL)
    if t == "height":
        h = spec.get("h")
        c = spec.get("container", "mp4")
        hf = "[height<=%d]" % h if h else ""
        if c == "mp4":
            f = "bv*%s[ext=mp4]+ba[ext=m4a]/bv*%s+ba/b%s/b" % (hf, hf, hf)
            merge = "mp4/mkv"
        elif c == "webm":
            f = "bv*%s[ext=webm]+ba[ext=webm]/bv*%s+ba/b%s/b" % (hf, hf, hf)
            merge = "webm/mkv"
        else:
            f = "bv*%s+ba/b%s/b" % (hf, hf)
            merge = "mkv"
        return ["-f", f, "--merge-output-format", merge], True, VIDEO_TMPL
    if t == "exact":
        fid, kind, ext = spec["id"], spec["kind"], spec.get("ext", "")
        if kind == "audio":
            return ["-f", fid], False, AUDIO_EXACT_TMPL
        if kind == "both":
            return ["-f", fid], False, VIDEO_TMPL
        if ext == "mp4":
            return ["-f", "%s+ba[ext=m4a]/%s+ba/%s" % (fid, fid, fid),
                    "--merge-output-format", "mp4/mkv"], True, VIDEO_TMPL
        if ext == "webm":
            return ["-f", "%s+ba[ext=webm]/%s+ba/%s" % (fid, fid, fid),
                    "--merge-output-format", "webm/mkv"], True, VIDEO_TMPL
        return ["-f", "%s+ba/%s" % (fid, fid), "--merge-output-format", "mkv"], True, VIDEO_TMPL
    raise ValueError(t)


def videoSize(info, h, cont, dur):
    vids = [f for f in usableFormats(info)
            if (f.get("vcodec") or "none") != "none" and (h is None or (f.get("height") or 0) <= h)]
    if not vids:
        return 0
    pref = [f for f in vids if f.get("ext") == cont] if cont in ("mp4", "webm") else []
    v = max(pref or vids, key=lambda f: ((f.get("height") or 0), f.get("tbr") or 0))
    if (v.get("acodec") or "none") != "none":
        return fsize(v, dur)
    a = bestAudio(info, {"mp4": "m4a", "webm": "webm"}.get(cont)) or bestAudio(info)
    return fsize(v, dur) + fsize(a, dur)


def audioOptions(info, exact=True):
    """List of (label with size, spec, key). Exact streams have key None."""
    dur = (info or {}).get("duration") or 0
    opts = []
    for label, fmt, q, kbps in AUDIO_CONVERT:
        n = int(kbps * 1000 / 8 * dur) if dur else 0
        opts.append((withSize(label, info, n, True), specAudioConvert(fmt, q), "a|%s|%s" % (fmt, q)))
    opts.append((withSize("Original best audio, no conversion", info, fsize(bestAudio(info), dur), False),
                 SPEC_AUDIO_ORIGINAL, "a|orig"))
    if exact:
        ex = []
        for f in usableFormats(info):
            if (f.get("vcodec") or "none") == "none":
                lang = f.get("language")
                label = "Exact audio stream: %s, %s, %s kbps%s, ID %s" % (
                    f.get("ext", "?"), short(f.get("acodec")), int(f.get("abr") or 0),
                    (", language " + lang) if lang else "", f.get("format_id"))
                ex.append((f.get("abr") or 0,
                           withSize(label, info, fsize(f, dur), False),
                           {"t": "exact", "id": f["format_id"], "kind": "audio", "ext": f.get("ext", "")}))
        for _, label, spec in sorted(ex, key=lambda x: -x[0]):
            opts.append((label, spec, None))
    return opts


def videoOptions(info, exact=True):
    dur = (info or {}).get("duration") or 0
    fm = usableFormats(info)
    heights = sorted({f["height"] for f in fm
                      if (f.get("vcodec") or "none") != "none" and f.get("height")}, reverse=True)
    heights = heights or STD_HEIGHTS
    opts = []
    for cont in CONTAINERS:
        for h in [None] + heights:
            key = "v|%s|%s" % (cont, "best" if h is None else h)
            opts.append((withSize(labelFromKey(key), info, videoSize(info, h, cont, dur) if info else 0, True),
                         specFromKey(key), key))
    small = 0
    if info:
        c = [f for f in fm if (f.get("vcodec") or "none") != "none" and (f.get("acodec") or "none") != "none"
             and (f.get("height") or 0) <= 360]
        if c:
            small = fsize(max(c, key=lambda f: f.get("height") or 0), dur)
    opts.append((withSize(labelFromKey("v|small"), info, small, False), SPEC_VIDEO_SMALL, "v|small"))
    if exact:
        ex = []
        for f in fm:
            if (f.get("vcodec") or "none") == "none":
                continue
            fps = int(f.get("fps") or 0)
            if (f.get("acodec") or "none") == "none":
                label = "Exact video stream: %sp, %s fps, %s %s, sound added automatically, ID %s" % (
                    f.get("height") or "?", fps, f.get("ext", "?"), short(f.get("vcodec")), f.get("format_id"))
                kind = "video"
            else:
                label = "Exact video with sound: %sp, %s, ID %s" % (
                    f.get("height") or "?", f.get("ext", "?"), f.get("format_id"))
                kind = "both"
            ex.append((f.get("height") or 0, f.get("tbr") or 0,
                       withSize(label, info, fsize(f, dur), False),
                       {"t": "exact", "id": f["format_id"], "kind": kind, "ext": f.get("ext", "")}))
        for _, _, label, spec in sorted(ex, key=lambda x: (-x[0], -x[1])):
            opts.append((label, spec, None))
    return opts


def loadSettings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS, "r", encoding="utf-8") as f:
            d = json.load(f)
        if d.get("kind") in ("audio", "video") and isinstance(d.get("key"), str) \
                and d["key"].startswith(d["kind"][0] + "|"):
            s["kind"], s["key"] = d["kind"], d["key"]
        if isinstance(d.get("folder"), str) and d["folder"].strip():
            s["folder"] = d["folder"]
    except Exception:
        pass
    return s


def saveSettings(data):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        log.error("quickYoutubeDownloader: could not save settings", exc_info=True)


def loadSearchSettings():
    """Load search-download preferences independently of website-download settings."""
    settings = {"folder": DEFAULT_FOLDER}
    try:
        with open(SEARCH_SETTINGS, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data.get("folder"), str) and data["folder"].strip():
            settings["folder"] = data["folder"].strip()
    except FileNotFoundError:
        pass
    except Exception:
        log.error("quickYoutubeDownloader: could not read search settings", exc_info=True)
    return settings


def saveSearchSettings(data):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(SEARCH_SETTINGS, "w", encoding="utf-8") as f:
            json.dump({"folder": data.get("folder", DEFAULT_FOLDER)}, f)
    except Exception:
        log.error("quickYoutubeDownloader: could not save search settings", exc_info=True)


PLAYLIST_SETTINGS = os.path.join(DATA_DIR, "playlist.json")


def loadPlaylistFolder():
    try:
        with open(PLAYLIST_SETTINGS, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d.get("folder"), str) and d["folder"].strip():
            return d["folder"]
    except Exception:
        pass
    return DEFAULT_FOLDER


def savePlaylistFolder(folder):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(PLAYLIST_SETTINGS, "w", encoding="utf-8") as f:
            json.dump({"folder": folder}, f)
    except Exception:
        log.error("quickYoutubeDownloader: could not save playlist folder", exc_info=True)


def parseRange(text, count):
    """Parse '5-9', '3', '1,4,7', '1,3,7-10', '5-' or '' (all).
    Returns (ok, items for yt-dlp, number of videos, spoken text, error text)."""
    t = (text or "").replace(" ", "")
    if not t:
        return True, "", count, "All %d videos" % count, ""
    bad = ("Please type video numbers like 5-9, or 1,3,7, or 5- for video 5 to the end. "
           "The playlist has %d videos." % count)
    nums = set()
    for part in t.split(","):
        m = re.fullmatch(r"(\d+)(?:(-)(\d*))?", part)
        if not m:
            return False, "", 0, "", bad
        a = int(m.group(1))
        b = (int(m.group(3)) if m.group(3) else count) if m.group(2) else a
        if a < 1 or b < 1 or a > count or b > count:
            return False, "", 0, "", "The playlist has only %d videos. %s" % (count, "Please choose numbers from 1 to %d." % count)
        if a > b:
            return False, "", 0, "", "In a range the first number must be smaller, for example 5-9."
        nums.update(range(a, b + 1))
    ordered = sorted(nums)
    groups = []
    start = prev = ordered[0]
    for n in ordered[1:]:
        if n == prev + 1:
            prev = n
            continue
        groups.append((start, prev))
        start = prev = n
    groups.append((start, prev))
    items = ",".join(("%d" % a) if a == b else ("%d-%d" % (a, b)) for a, b in groups)
    n = len(ordered)
    if len(groups) == 1:
        a, b = groups[0]
        spoken = ("Video %d" % a) if a == b else ("Videos %d to %d, %d videos" % (a, b, n))
    else:
        spoken = "%d videos selected: %s" % (n, items)
    return True, items, n, spoken, ""


def videoId(url):
    """YouTube video id from a link, or an empty string."""
    u = url or ""
    if "youtube.com" not in u and "youtu.be" not in u:
        return ""
    m = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})", u)
    return m.group(1) if m else ""


# ============================================================ dialogs (GUI)
class MoreOptionsDialog(wx.Dialog):
    def __init__(self, parent, entry, settingsLabel):
        super().__init__(parent, title="More options - %s" % entry["title"])
        self.entry = entry
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(wx.StaticText(self, label="Download will use: %s" % settingsLabel), 0, wx.ALL, 8)
        dl = wx.Button(self, wx.ID_OK, label="&Download")
        cp = wx.Button(self, label="Copy &link")
        br = wx.Button(self, label="Open in &browser")
        cl = wx.Button(self, wx.ID_CANCEL, label="&Close")
        for b in (dl, cp, br, cl):
            s.Add(b, 0, wx.EXPAND | wx.ALL, 6)
        dl.SetDefault()
        cp.Bind(wx.EVT_BUTTON, self.onCopy)
        br.Bind(wx.EVT_BUTTON, self.onBrowser)
        self.SetSizerAndFit(s)
        self.CentreOnScreen()
        dl.SetFocus()

    def onCopy(self, evt):
        try:
            api.copyToClip(self.entry["url"])
            ui.message("Link copied.")
        except Exception:
            ui.message("Could not copy the link.")

    def onBrowser(self, evt):
        webbrowser.open(self.entry["url"])
        ui.message("Opening in your browser.")


class FormatPickerDialog(wx.Dialog):
    """Combo box of formats for the current video. Press Enter to download."""

    def __init__(self, parent, plugin, kind, url, info, opts):
        title = info.get("title") or ""
        super().__init__(parent, title="%s - %s" % (ADDON_NAME, title) if title else ADDON_NAME)
        self.plugin, self.url, self.opts = plugin, url, opts
        h = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
        label = "&Audio format and file size (press Enter to download):" if kind == "audio" \
            else "&Video format and file size (press Enter to download):"
        self.box = h.addLabeledControl(label, wx.Choice, choices=[o[0] for o in opts])
        self.box.SetSelection(0)
        h.addDialogDismissButtons(wx.OK | wx.CANCEL)
        self.FindWindowById(wx.ID_OK).SetLabel("&Download")
        main = wx.BoxSizer(wx.VERTICAL)
        main.Add(h.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
        self.SetSizerAndFit(main)
        self.Bind(wx.EVT_BUTTON, self.onOk, id=wx.ID_OK)
        self.box.SetFocus()
        self.CentreOnScreen()

    def onOk(self, evt):
        label, spec, key = self.opts[self.box.GetSelection()]
        self.Destroy()
        self.plugin.startDownload(self.url, spec, self.plugin.getSettings()["folder"], label)


class SearchResultDownloadDialog(wx.Dialog):
    """Search-result download dialog with a media-type choice followed by its formats."""

    def __init__(self, parent, plugin, entry, info):
        title = info.get("title") or entry.get("title") or ""
        super().__init__(parent, title="Download options - %s" % title)
        self.plugin, self.entry, self.info = plugin, entry, info
        self.opts = []
        h = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
        self.typeBox = h.addLabeledControl(
            "Media &type:", wx.Choice, choices=["Video", "Audio"])
        self.typeBox.SetSelection(0)
        self.formatBox = h.addLabeledControl("Video/audio &format:", wx.Choice, choices=["-"])
        self.formatBox.SetMinSize((520, -1))
        self.folderBox = h.addLabeledControl(
            "Save downloaded file to:", wx.TextCtrl, value=plugin.getSearchSettings()["folder"])
        self.folderBox.SetMinSize((520, -1))
        self.browseBtn = h.addItem(wx.Button(self, label="&Browse for folder..."))
        h.addDialogDismissButtons(wx.OK | wx.CANCEL)
        self.FindWindowById(wx.ID_OK).SetLabel("&Download")
        main = wx.BoxSizer(wx.VERTICAL)
        main.Add(h.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
        self.SetSizerAndFit(main)
        self.typeBox.Bind(wx.EVT_CHOICE, self.onType)
        self.browseBtn.Bind(wx.EVT_BUTTON, self.onBrowse)
        self.Bind(wx.EVT_BUTTON, self.onDownload, id=wx.ID_OK)
        self.onType(None)
        self.typeBox.SetFocus()
        self.CentreOnScreen()

    def onType(self, evt):
        isVideo = self.typeBox.GetSelection() == 0
        self.opts = (videoOptions if isVideo else audioOptions)(self.info, True)
        self.formatBox.Set([o[0] for o in self.opts])
        if self.opts:
            self.formatBox.SetSelection(0)

    def onBrowse(self, evt):
        folder = self.folderBox.GetValue().strip() or DEFAULT_FOLDER
        d = wx.DirDialog(self, "Choose a folder to save the downloaded file", defaultPath=folder)
        if d.ShowModal() == wx.ID_OK:
            self.folderBox.SetValue(d.GetPath())
        d.Destroy()

    def onDownload(self, evt):
        i = self.formatBox.GetSelection()
        if i == wx.NOT_FOUND or not self.opts:
            ui.message("Choose a video or audio format first.")
            self.formatBox.SetFocus()
            return
        folder = self.folderBox.GetValue().strip() or DEFAULT_FOLDER
        label, spec, key = self.opts[i]
        title = self.entry.get("title") or "Selected video"
        kind = "video" if self.typeBox.GetSelection() == 0 else "audio"
        self.Destroy()
        self.plugin.startDownload(self.entry["url"], spec, folder,
                                  "%s, %s, %s" % (title, kind, label), source="YouTube Search")


class PlaylistDialog(wx.Dialog):
    """Playlist download with its own folder preference."""

    def __init__(self, parent, plugin, listId, title, count):
        super().__init__(parent, title="Playlist: %s, %d videos" % (title, count))
        self.plugin, self.listId, self.plTitle, self.count = plugin, listId, title, count
        self.opts = []
        h = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
        self.kindBox = h.addLabeledControl("Download t&ype:", wx.Choice, choices=["Video", "Audio"])
        self.kindBox.SetSelection(0)
        self.fmtBox = h.addLabeledControl("&Format:", wx.Choice, choices=["-"])
        self.fmtBox.SetMinSize((380, -1))
        self.rangeBox = h.addLabeledControl(
            "&Videos to download (for example 5-9, leave empty for all):", wx.TextCtrl)
        self.rangeBox.SetMinSize((380, -1))
        self.folderBox = h.addLabeledControl("Save to f&older:", wx.TextCtrl, value=loadPlaylistFolder())
        self.folderBox.SetMinSize((380, -1))
        self.browseBtn = h.addItem(wx.Button(self, label="&Browse for folder..."))
        h.addDialogDismissButtons(wx.OK | wx.CANCEL)
        self.FindWindowById(wx.ID_OK).SetLabel("&Download")
        main = wx.BoxSizer(wx.VERTICAL)
        main.Add(h.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
        self.SetSizerAndFit(main)
        self.kindBox.Bind(wx.EVT_CHOICE, self.onKind)
        self.browseBtn.Bind(wx.EVT_BUTTON, self.onBrowse)
        self.Bind(wx.EVT_BUTTON, self.onOk, id=wx.ID_OK)
        self.onKind(None)
        self.kindBox.SetFocus()
        self.CentreOnScreen()

    def onKind(self, evt):
        self.opts = (videoOptions, audioOptions)[self.kindBox.GetSelection()](None, False)
        self.fmtBox.Set([o[0] for o in self.opts])
        self.fmtBox.SetSelection(0)

    def onBrowse(self, evt):
        d = wx.DirDialog(self, "Choose a folder to save the playlist", defaultPath=self.folderBox.GetValue())
        if d.ShowModal() == wx.ID_OK:
            self.folderBox.SetValue(d.GetPath())
        d.Destroy()

    def onOk(self, evt):
        ok, items, n, spoken, err = parseRange(self.rangeBox.GetValue(), self.count)
        if not ok:
            ui.message(err)
            self.rangeBox.SetFocus()
            return
        label, spec, key = self.opts[self.fmtBox.GetSelection()]
        label = ("Audio" if self.kindBox.GetSelection() == 1 else "Video") + ", " + label
        if n > 50:
            d = wx.MessageDialog(self, "You selected %d videos. Do you want to download all of them?" % n,
                                 "Large selection", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
            rc = d.ShowModal()
            d.Destroy()
            if rc != wx.ID_YES:
                return
        folder = self.folderBox.GetValue().strip() or DEFAULT_FOLDER
        savePlaylistFolder(folder)
        self.Destroy()
        self.plugin.startPlaylist(self.listId, self.plTitle, n, spec, key, label, items, folder, spoken)


class DownloadHistoryPanel(wx.Panel):
    """Keyboard-accessible Download History page inside the home window."""

    def __init__(self, parent, plugin):
        super().__init__(parent)
        self.plugin = plugin
        self.records = []
        h = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
        self.listBox = h.addLabeledControl("&Download history:", wx.ListBox, choices=[], style=wx.LB_SINGLE)
        self.listBox.SetMinSize((650, 220))
        self.details = h.addItem(wx.StaticText(self, label="Select a download to hear its details."))
        self.openFileBtn = h.addItem(wx.Button(self, label="Open downloaded &file"))
        self.openFolderBtn = h.addItem(wx.Button(self, label="Open containing &folder"))
        self.copyBtn = h.addItem(wx.Button(self, label="&Copy file path"))
        self.removeBtn = h.addItem(wx.Button(self, label="&Remove selected entry"))
        self.clearBtn = h.addItem(wx.Button(self, label="C&lear history"))
        main = wx.BoxSizer(wx.VERTICAL)
        main.Add(h.sizer, 1, wx.ALL | wx.EXPAND, guiHelper.BORDER_FOR_DIALOGS)
        self.SetSizer(main)

        self.listBox.Bind(wx.EVT_LISTBOX, self.onSelect)
        self.openFileBtn.Bind(wx.EVT_BUTTON, self.onOpenFile)
        self.openFolderBtn.Bind(wx.EVT_BUTTON, self.onOpenFolder)
        self.copyBtn.Bind(wx.EVT_BUTTON, self.onCopyPath)
        self.removeBtn.Bind(wx.EVT_BUTTON, self.onRemove)
        self.clearBtn.Bind(wx.EVT_BUTTON, self.onClear)
        self.refresh()

    def refresh(self):
        self.records = self.plugin.getHistoryRecords()
        labels = []
        for item in self.records:
            labels.append("%s | %s | %s | %s | %s" % (
                item.get("title") or "Unknown title",
                item.get("media_type") or "Media",
                item.get("status") or "Completed",
                item.get("date") or "Date unknown",
                historyFileSize(item)))
        self.listBox.Set(labels)
        if self.records:
            self.listBox.SetSelection(0)
            self.onSelect(None)
        else:
            self.details.SetLabel("No download history is available yet.")
        self.Layout()

    def selectedRecord(self):
        i = self.listBox.GetSelection()
        if i == wx.NOT_FOUND or i >= len(self.records):
            return None
        return self.records[i]

    def onSelect(self, evt):
        item = self.selectedRecord()
        if not item:
            self.details.SetLabel("No download selected.")
            return
        self.details.SetLabel(
            "Title: %s\nSource: %s\nMedia type: %s\nFormat: %s\nDate: %s\nFile size: %s\nStatus: %s\nFile: %s" % (
                item.get("title") or "Unknown",
                item.get("source") or "Website",
                item.get("media_type") or "Unknown",
                item.get("format") or "Unknown",
                item.get("date") or "Unknown",
                historyFileSize(item),
                item.get("status") or "Completed",
                item.get("path") or "File path unavailable"))
        self.Layout()

    def onOpenFile(self, evt):
        item = self.selectedRecord()
        path = item.get("path") if item else ""
        if path and os.path.isfile(path):
            try:
                os.startfile(path)
            except Exception:
                ui.message("Could not open the downloaded file.")
        else:
            ui.message("The downloaded file could not be found.")

    def onOpenFolder(self, evt):
        item = self.selectedRecord()
        path = item.get("path") if item else ""
        folder = os.path.dirname(path) if path else (item.get("folder") if item else "")
        if folder and os.path.isdir(folder):
            try:
                os.startfile(folder)
            except Exception:
                ui.message("Could not open the download folder.")
        else:
            ui.message("The download folder could not be found.")

    def onCopyPath(self, evt):
        item = self.selectedRecord()
        path = item.get("path") if item else ""
        if path:
            try:
                api.copyToClip(path)
                ui.message("File path copied.")
            except Exception:
                ui.message("Could not copy the file path.")
        else:
            ui.message("No file path is available for this entry.")

    def onRemove(self, evt):
        i = self.listBox.GetSelection()
        if i == wx.NOT_FOUND:
            ui.message("Select a history entry first.")
            return
        self.plugin.removeHistoryRecord(i)
        self.refresh()
        ui.message("History entry removed.")

    def onClear(self, evt):
        if not self.records:
            ui.message("The download history is already empty.")
            return
        d = wx.MessageDialog(self, "Clear all download history entries? Downloaded files will not be deleted.",
                             "Clear download history", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
        result = d.ShowModal()
        d.Destroy()
        if result == wx.ID_YES:
            self.plugin.clearHistoryRecords()
            self.refresh()
            ui.message("Download history cleared. Downloaded files were not deleted.")


class HomeDialog(wx.Dialog):
    """Single-page home window for searching and downloading videos."""

    def __init__(self, parent, plugin, info):
        super().__init__(parent, title=ADDON_NAME)
        self.plugin, self.info = plugin, info
        self.results = []
        self.closed = False
        self.searching = False

        self.notebook = wx.Notebook(self)
        self.searchPage = wx.Panel(self.notebook)
        h = guiHelper.BoxSizerHelper(self.searchPage, orientation=wx.VERTICAL)
        self.queryBox = h.addLabeledControl(
            "&Search YouTube for (video name or topic):", wx.TextCtrl, style=wx.TE_PROCESS_ENTER)
        self.searchBtn = h.addItem(wx.Button(self.searchPage, label="Se&arch"))
        self.resultsBox = h.addLabeledControl("&Results:", wx.ListBox, choices=[], style=wx.LB_SINGLE)
        self.resultsBox.SetMinSize((560, 190))
        self.moreBtn = h.addItem(wx.Button(self.searchPage, label="&More options"))
        searchSizer = wx.BoxSizer(wx.VERTICAL)
        searchSizer.Add(h.sizer, 1, wx.ALL | wx.EXPAND, guiHelper.BORDER_FOR_DIALOGS)
        self.searchPage.SetSizer(searchSizer)
        self.notebook.AddPage(self.searchPage, "Search Videos")

        self.historyPage = DownloadHistoryPanel(self.notebook, plugin)
        self.notebook.AddPage(self.historyPage, "Download History")

        closeBtn = wx.Button(self, id=wx.ID_CANCEL, label="C&lose")
        main = wx.BoxSizer(wx.VERTICAL)
        main.Add(self.notebook, 1, wx.ALL | wx.EXPAND, 8)
        main.Add(closeBtn, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(main)

        self.searchBtn.Bind(wx.EVT_BUTTON, self.onSearch)
        self.queryBox.Bind(wx.EVT_TEXT_ENTER, self.onSearch)
        self.moreBtn.Bind(wx.EVT_BUTTON, self.onMore)
        self.resultsBox.Bind(wx.EVT_LISTBOX_DCLICK, self.onPlay)
        closeBtn.Bind(wx.EVT_BUTTON, self.onClose)
        self.Bind(wx.EVT_CLOSE, self.onClose)
        self.Bind(wx.EVT_CHAR_HOOK, self.onCharHook)

        self.notebook.SetSelection(0)
        self.queryBox.SetFocus()
        self.CentreOnScreen()

    def onClose(self, evt):
        self.closed = True
        self.plugin.home = None
        self.Destroy()

    def onSearch(self, evt):
        q = self.queryBox.GetValue().strip()
        if not q:
            ui.message("Type a video name or topic first.")
            self.queryBox.SetFocus()
            return
        if self.searching:
            ui.message("Still searching. Please wait.")
            return
        self.searching = True
        ui.message("Searching YouTube for %s" % q)
        threading.Thread(target=self._searchWorker, args=(q,), daemon=True).start()

    def _searchWorker(self, q):
        results = None
        try:
            p = subprocess.run([YTDLP, "--flat-playlist", "-J", "--no-warnings", "ytsearch15:" + q],
                               capture_output=True, creationflags=NO_WINDOW, timeout=60)
            if p.returncode == 0:
                data = json.loads(p.stdout.decode("utf-8", "replace"))
                results = []
                for e in data.get("entries") or []:
                    if not e:
                        continue
                    vid = e.get("id") or ""
                    url = e.get("url") or ""
                    if not url.startswith("http"):
                        url = "https://www.youtube.com/watch?v=%s" % (vid or url)
                    title = e.get("title") or "Untitled"
                    chan = e.get("channel") or e.get("uploader") or ""
                    label = ", ".join(x for x in (title, chan, fmtDur(e.get("duration"))) if x)
                    results.append({"title": title, "url": url, "label": label})
        except Exception:
            log.error("quickYoutubeDownloader: search failed", exc_info=True)
        wx.CallAfter(self.showResults, results)

    def showResults(self, results):
        self.searching = False
        if self.closed:
            return
        if results is None:
            ui.message("Search failed. Check your internet connection and try again.")
            return
        if not results:
            ui.message("No videos found. Try different words.")
            return
        self.results = results
        self.resultsBox.Set([r["label"] for r in results])
        self.resultsBox.SetSelection(0)
        self.resultsBox.SetFocus()
        wx.CallLater(600, ui.message, "%d videos found. Use the arrow keys to move through the list. "
                     "Press Enter to play the selected video, or Tab for More options." % len(results))

    def onCharHook(self, evt):
        if evt.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self.FindFocus() is self.resultsBox:
            self.onPlay(None)
            return
        evt.Skip()

    def onPlay(self, evt):
        i = self.resultsBox.GetSelection()
        if i == wx.NOT_FOUND or not self.results:
            ui.message("Search for a video first, then choose one from the results list.")
            return
        entry = self.results[i]
        self.plugin.playVideo(entry["url"], entry["title"])

    def onMore(self, evt):
        i = self.resultsBox.GetSelection()
        if i == wx.NOT_FOUND or not self.results:
            ui.message("Search for a video first, then choose one from the results list.")
            return
        entry = self.results[i]
        dlg = MoreOptionsDialog(self, entry, "Choose a download action")
        rc = dlg.ShowModal()
        dlg.Destroy()
        if rc == wx.ID_OK:
            self.plugin.openSearchResultDownload(self, entry)
        self.resultsBox.SetFocus()


# ================================================================== plugin
def _duplicatePathFromLine(line, folder):
    """Extract yt-dlp's existing output path from its duplicate notice."""
    phrase = " has already been downloaded"
    if phrase not in (line or ""):
        return ""
    value = (line.split(phrase, 1)[0] or "").strip()
    value = re.sub(r"^\[download\]\s*", "", value, flags=re.I).strip().strip('"')
    if not value:
        return ""
    if not os.path.isabs(value):
        value = os.path.join(folder or "", value)
    return os.path.abspath(value)


def _withDifferentFilename(cmd):
    """Return a yt-dlp command whose output template adds unique video/time suffixes."""
    result = list(cmd)
    try:
        i = result.index("-o") + 1
        template = result[i]
    except (ValueError, IndexError):
        return result
    suffix = " [%(id)s] [%(epoch)s]"
    if ".%(ext)s" in template:
        template = template.replace(".%(ext)s", suffix + ".%(ext)s")
    else:
        template += suffix
    result[i] = template
    return result


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    scriptCategory = ADDON_NAME

    def __init__(self):
        super().__init__()
        try:
            if os.path.isdir(OLD_DIR) and not os.path.isdir(DATA_DIR):
                os.rename(OLD_DIR, DATA_DIR)
        except Exception:
            log.error("quickYoutubeDownloader: could not move old folder", exc_info=True)
        os.makedirs(DATA_DIR, exist_ok=True)
        self.proc = None
        self.busy = False
        self.fetching = False
        self.playing = False
        self.inPlaylist = False
        self.installing = False
        self.autoUpdating = False
        self.engineLabel = ""
        self.enginePercent = None
        self.engineExtract = False
        self._timer = None
        self.plIndex = 0
        self.plTotal = 0
        self.playlistTitle = ""
        self.playlistUrl = ""
        self.lastFolder = None
        self.home = None
        self.historyLock = threading.Lock()
        self.currentDownload = {}
        self.lastOutputPath = ""
        self.lastPercent = 0
        self.lastName = ""
        self.cancelled = False
        self.downloadPaused = False
        self.settings = loadSettings()
        try:
            if os.path.isfile(YTDLP) and os.path.isfile(FFMPEG):
                self._timer = wx.CallLater(60000, self._startUpdateCheck)
            else:
                self._timer = wx.CallLater(10000, self._autoInstall)
        except Exception:
            log.error("quickYoutubeDownloader: could not schedule startup task", exc_info=True)

    def terminate(self):
        try:
            if self._timer:
                self._timer.Stop()
        except Exception:
            pass
        self._kill()
        try:
            if self.home:
                wx.CallAfter(self.home.Destroy)
        except Exception:
            pass

    def _showDuplicateChoice(self, path, title, result, finished):
        """Show an accessible duplicate choice dialog on NVDA's GUI thread."""
        choices = [
            "Skip the existing file",
            "Download with a different filename",
            "Overwrite the existing file",
        ]
        parent = gui.mainFrame
        try:
            if parent:
                parent.prePopup()
            message = "A file with the same name already exists:\\n%s\\n\\nChoose what Quick Youtube Downloader should do." % path
            dlg = wx.SingleChoiceDialog(parent, message, "Duplicate file", choices)
            try:
                if dlg.ShowModal() == wx.ID_OK:
                    selection = dlg.GetSelection()
                    result["choice"] = ("skip", "different", "overwrite")[selection]
                else:
                    result["choice"] = "cancel"
            finally:
                dlg.Destroy()
        except Exception:
            log.error("quickYoutubeDownloader: duplicate choice dialog failed", exc_info=True)
            result["choice"] = "cancel"
        finally:
            if parent:
                try:
                    parent.postPopup()
                except Exception:
                    pass
            finished.set()

    def _askDuplicateChoice(self, path, title):
        """Ask the user how to handle an existing target file from a worker thread."""
        result = {"choice": "cancel"}
        finished = threading.Event()
        wx.CallAfter(self._showDuplicateChoice, path, title, result, finished)
        # The GUI thread remains free to display and process the modal dialog.
        finished.wait()
        return result["choice"]

    @staticmethod
    def _commandForDuplicateChoice(cmd, choice):
        result = list(cmd)
        if choice == "different":
            return _withDifferentFilename(result)
        if choice == "overwrite":
            result = [arg for arg in result if arg != "--no-overwrites"]
            if "--force-overwrites" not in result:
                result.insert(1, "--force-overwrites")
        return result

    # ---- download history
    def getHistoryRecords(self):
        try:
            with self.historyLock:
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _writeHistoryRecords(self, records):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with self.historyLock:
                tmp = HISTORY_FILE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(records[:500], f, ensure_ascii=False, indent=2)
                os.replace(tmp, HISTORY_FILE)
        except Exception:
            log.error("quickYoutubeDownloader: could not save download history", exc_info=True)

    def addHistoryRecord(self, record):
        records = self.getHistoryRecords()
        records.insert(0, record)
        self._writeHistoryRecords(records)
        if self.home and getattr(self.home, "historyPage", None):
            wx.CallAfter(self.home.historyPage.refresh)

    def removeHistoryRecord(self, index):
        records = self.getHistoryRecords()
        if 0 <= index < len(records):
            del records[index]
            self._writeHistoryRecords(records)

    def clearHistoryRecords(self):
        self._writeHistoryRecords([])

    # ---- settings
    def getSettings(self):
        return self.settings

    def getSearchSettings(self):
        return loadSearchSettings()

    def saveSearchSettings(self, settings):
        saveSearchSettings(settings)

    def applySettings(self, kind, key, folder, persist):
        self.settings = {"kind": kind, "key": key, "folder": folder}
        if persist:
            saveSettings(self.settings)

    # ---- helpers
    def _kill(self):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
        except Exception:
            pass

    def _getUrl(self):
        try:
            ti = api.getFocusObject().treeInterceptor
            if ti is not None:
                url = ti.documentConstantIdentifier
                if url and URL_RE.match(url):
                    return url
        except Exception:
            pass
        try:
            clip = api.getClipData()
            if clip:
                first = clip.strip().splitlines()[0].strip()
                if URL_RE.match(first):
                    return first
        except Exception:
            pass
        return ""

    def _ready(self):
        if self.autoUpdating:
            ui.message("The download engine is updating in the background. Please try again in a few seconds.")
            return False
        if self.installing:
            ui.message("The download engine is still being prepared. Please wait until you hear that it is ready.")
            return False
        if not os.path.isfile(YTDLP):
            ui.message("The download engine is not installed yet. "
                       "Press NVDA plus Alt plus U to install it. It needs internet.")
            return False
        return True

    def _fetchInfo(self, url):
        try:
            p = subprocess.run([YTDLP, "-J", "--no-playlist", "--no-warnings", url],
                               capture_output=True, creationflags=NO_WINDOW, timeout=90)
            if p.returncode != 0:
                return None
            info = json.loads(p.stdout.decode("utf-8", "replace"))
            if info.get("_type") == "playlist":
                ents = [e for e in (info.get("entries") or []) if e]
                info = ents[0] if ents else None
            return info if isinstance(info, dict) else None
        except Exception:
            log.error("quickYoutubeDownloader: reading formats failed", exc_info=True)
            return None

    # ---- home window
    @script(description="Open the Quick Youtube Downloader home window", gesture="kb:NVDA+alt+y")
    def script_openHome(self, gesture):
        if not self._ready():
            return
        if self.home:
            wx.CallAfter(self.home.Raise)
            ui.message("The home window is already open.")
            return
        url = self._getUrl()
        wx.CallAfter(self._showHome, url)

    def _showHome(self, url):
        gui.mainFrame.prePopup()
        self.home = HomeDialog(gui.mainFrame, self, None)
        self.home.Show()
        self.home.Raise()
        gui.mainFrame.postPopup()

    # ---- format pickers (audio / video)
    @script(description="Choose an audio format for the current video and download it", gesture="kb:NVDA+alt+a")
    def script_audioPicker(self, gesture):
        self._startPicker("audio")

    @script(description="Choose a video format for the current video and download it", gesture="kb:NVDA+alt+v")
    def script_videoPicker(self, gesture):
        self._startPicker("video")

    def _startPicker(self, kind):
        if not self._ready():
            return
        if self.busy:
            ui.message("A download is already running. Press NVDA plus Alt plus P to hear progress.")
            return
        if self.fetching:
            ui.message("Still reading the formats. Please wait.")
            return
        url = self._getUrl()
        if not url:
            ui.message("No video link found. Open a video page, or copy the link first.")
            return
        self.fetching = True
        ui.message("Reading the available %s formats. Please wait." % kind)
        threading.Thread(target=self._pickerWorker, args=(kind, url), daemon=True).start()

    def _pickerWorker(self, kind, url):
        info = self._fetchInfo(url)
        self.fetching = False
        if info is None:
            say("No downloadable video was found on this page, or the internet is not working.")
            return
        wx.CallAfter(self._showPicker, kind, url, info)

    def _showPicker(self, kind, url, info):
        opts = (audioOptions if kind == "audio" else videoOptions)(info, True)
        gui.mainFrame.prePopup()
        dlg = FormatPickerDialog(gui.mainFrame, self, kind, url, info, opts)
        dlg.Show()
        dlg.Raise()
        gui.mainFrame.postPopup()

    def openSearchResultDownload(self, parent, entry):
        """Fetch this search result's available formats, then show its own dialog.
        These choices are local to this search download and do not change website settings.
        """
        if self.busy:
            ui.message("A download is already running. Press NVDA plus Alt plus P to hear progress.")
            return
        if self.fetching:
            ui.message("Still reading video information. Please wait.")
            return
        self.fetching = True
        ui.message("Reading available video and audio formats. Please wait.")
        threading.Thread(target=self._searchResultDownloadWorker,
                         args=(parent, entry), daemon=True).start()

    def _searchResultDownloadWorker(self, parent, entry):
        info = self._fetchInfo(entry["url"])
        self.fetching = False
        if info is None:
            say("Could not read the available formats for this video. Please try again.")
            return
        wx.CallAfter(self._showSearchResultDownload, parent, entry, info)

    def _showSearchResultDownload(self, parent, entry, info):
        if parent is None or not parent:
            return
        dlg = SearchResultDownloadDialog(parent, self, entry, info)
        dlg.ShowModal()
        dlg.Destroy()

    # ---- playlist download
    @script(description="Download a YouTube playlist", gesture="kb:NVDA+alt+l")
    def script_playlist(self, gesture):
        if not self._ready():
            return
        if self.busy or self.installing or self.autoUpdating:
            ui.message("Another download or engine task is already running. Please wait until it finishes.")
            return
        if self.fetching:
            ui.message("Still reading video information. Please wait.")
            return
        pageUrl = self._getUrl()
        match = LIST_RE.search(pageUrl or "")
        if not match:
            ui.message("No YouTube playlist was found. Open a playlist page or a video that belongs to a playlist, then try again.")
            return
        listId = match.group(1)
        playlistUrl = "https://www.youtube.com/playlist?list=%s" % listId
        self.fetching = True
        ui.message("Reading playlist information. Please wait.")
        threading.Thread(target=self._playlistInfoWorker,
                         args=(listId, playlistUrl), daemon=True).start()

    def _playlistInfoWorker(self, listId, playlistUrl):
        title = "YouTube Playlist"
        count = 0
        error = ""
        try:
            p = subprocess.run(
                [YTDLP, "--flat-playlist", "-J", "--no-warnings", "--ignore-errors", playlistUrl],
                capture_output=True, creationflags=NO_WINDOW, timeout=180)
            raw = p.stdout.decode("utf-8", "replace")
            if not raw.strip():
                error = p.stderr.decode("utf-8", "replace").strip() or "The playlist information was empty."
            else:
                info = json.loads(raw)
                if info.get("_type") != "playlist" and not info.get("entries"):
                    error = "The link did not return a YouTube playlist."
                else:
                    title = info.get("title") or title
                    entries = info.get("entries") or []
                    # Keep the original playlist positions, including unavailable
                    # entries, because --playlist-items uses playlist positions.
                    count = len(entries)
                    if not count:
                        count = int(info.get("playlist_count") or 0)
                    if count <= 0:
                        error = "No available videos were found in this playlist."
        except subprocess.TimeoutExpired:
            error = "Reading the playlist took too long. Check your internet connection and try again."
        except Exception as e:
            log.error("quickYoutubeDownloader: playlist information failed", exc_info=True)
            error = "Could not read the playlist. %s" % str(e)[:120]
        self.fetching = False
        wx.CallAfter(self._showPlaylistDialog, listId, playlistUrl, title, count, error)

    def _showPlaylistDialog(self, listId, playlistUrl, title, count, error):
        if error:
            ui.message(error)
            return
        if not self.home and not gui.mainFrame:
            ui.message("Could not open the playlist download dialog.")
            return
        gui.mainFrame.prePopup()
        try:
            dlg = PlaylistDialog(gui.mainFrame, self, listId, title, count)
            dlg.ShowModal()
            dlg.Destroy()
        finally:
            gui.mainFrame.postPopup()

    def startPlaylist(self, listId, title, count, spec, key, label, items, folder, spoken):
        if self.busy or self.installing or self.autoUpdating:
            ui.message("Another download or engine task is already running. Please wait until it finishes.")
            return
        if not os.path.isfile(YTDLP):
            ui.message("The download engine is missing. Press NVDA plus Alt plus U to install it, then try again.")
            return
        args, needsFfmpeg, tmpl = resolveSpec(spec)
        if needsFfmpeg and not self._ffmpegIsUsable():
            ui.message("FFmpeg is missing or not working. Press NVDA plus Alt plus U to install or repair it, then try again.")
            return
        folder = os.path.abspath(os.path.expanduser(folder or DEFAULT_FOLDER))
        try:
            os.makedirs(folder, exist_ok=True)
            if not os.path.isdir(folder):
                raise NotADirectoryError(folder)
            probe = os.path.join(folder, ".qyd-playlist-write-test-%s" % threading.get_ident())
            with open(probe, "w", encoding="utf-8") as f:
                f.write("Quick Youtube Downloader playlist write test")
                f.flush()
                os.fsync(f.fileno())
            os.remove(probe)
        except Exception as e:
            log.error("quickYoutubeDownloader: playlist folder is not usable: %s (%s)" % (folder, e), exc_info=True)
            ui.message("Cannot save the playlist to the selected folder: %s. Check the path, drive connection and write permission, or choose another folder." % str(e)[:120])
            return
        playlistUrl = "https://www.youtube.com/playlist?list=%s" % listId
        cmd = [YTDLP, "--newline", "--windows-filenames", "--no-colors", "--yes-playlist",
               "--ignore-errors", "--no-abort-on-error", "--continue", "--no-overwrites",
               "--retries", "10", "--retry-sleep", "2", "--fragment-retries", "10",
               "--file-access-retries", "3", "--ffmpeg-location", DATA_DIR,
               "-P", folder, "-o", PLAYLIST_TMPL]
        if items:
            cmd += ["--playlist-items", items]
        cmd += args + [playlistUrl]
        self.busy = True
        self.cancelled = False
        self.downloadPaused = False
        self.inPlaylist = True
        self.plIndex = 0
        self.plTotal = count
        self.lastFolder = folder
        self.lastPercent = 0
        self.lastName = ""
        self.lastOutputPath = ""
        self.playlistTitle = title
        self.playlistUrl = playlistUrl
        self.currentDownload = {
            "url": playlistUrl, "label": "Playlist, %s, %s" % (spoken, label),
            "folder": folder, "source": "YouTube Playlist", "started": time.time()
        }
        ui.message("Starting playlist download. %s. %d videos selected." % (title, count))
        threading.Thread(target=self._playlistDownloadWorker, args=(cmd,), daemon=True).start()

    def _recordPlaylistItem(self, path, title, status, already=False):
        context = dict(self.currentDownload or {})
        if path and not os.path.isabs(path):
            path = os.path.join(context.get("folder") or self.lastFolder or "", path)
        record = {
            "title": title or "Playlist video %d" % self.plIndex,
            "source": "YouTube Playlist",
            "media_type": "Audio" if "audio" in (context.get("label") or "").lower() else "Video",
            "format": context.get("label") or "Playlist download",
            "date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "status": "Already downloaded" if already else status,
            "path": path or "",
            "folder": context.get("folder") or self.lastFolder or "",
            "url": context.get("url") or self.playlistUrl or ""
        }
        if path and os.path.isfile(path):
            try:
                record["size"] = os.path.getsize(path)
            except Exception:
                pass
        self.addHistoryRecord(record)

    def _playlistDownloadWorker(self, cmd):
        currentPath = ""
        currentName = ""
        currentAlready = False
        currentIndex = 0
        nextMark = 25
        lastLine = ""
        completed = 0
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NO_WINDOW,
                text=True, encoding="utf-8", errors="replace")
            for rawLine in self.proc.stdout:
                line = rawLine.strip()
                if not line:
                    continue
                lastLine = line
                itemMatch = ITEM_RE.search(line)
                if itemMatch:
                    if currentIndex and (currentPath or currentAlready):
                        self._recordPlaylistItem(currentPath, currentName, "Completed", currentAlready)
                        completed += 1
                    currentIndex = int(itemMatch.group(1))
                    self.plIndex = currentIndex
                    self.plTotal = int(itemMatch.group(2))
                    currentPath = ""
                    currentName = ""
                    currentAlready = False
                    nextMark = 25
                    self.lastPercent = 0
                    self.lastName = "Playlist video %d" % currentIndex
                    say("Starting playlist video %d of %d." % (self.plIndex, self.plTotal))
                    continue
                if "has already been downloaded" in line:
                    currentAlready = True
                    existingName = line.split(" has already been downloaded", 1)[0]
                    existingName = re.sub(r"^\[download\]\s*", "", existingName).strip().strip('"')
                    if existingName:
                        currentPath = existingName
                        currentName = self._cleanName(existingName)
                        self.lastOutputPath = existingName
                        self.lastName = currentName
                mergeMatch = MERGE_RE.search(line)
                if mergeMatch:
                    currentPath = mergeMatch.group(1).strip().strip('"')
                    currentName = self._cleanName(currentPath)
                    self.lastOutputPath = currentPath
                    self.lastFolder = os.path.dirname(currentPath) or self.lastFolder
                    self.lastName = currentName
                    say("Joining video and sound, please wait.")
                    continue
                destMatch = DEST_RE.search(line)
                if destMatch:
                    currentPath = destMatch.group(1).strip().strip('"')
                    currentName = self._cleanName(currentPath)
                    self.lastOutputPath = currentPath
                    self.lastFolder = os.path.dirname(currentPath) or self.lastFolder
                    self.lastName = currentName
                    say("Downloading playlist video %d of %d: %s" %
                        (self.plIndex or 1, self.plTotal, currentName))
                    nextMark = 25
                    continue
                percentMatch = PERCENT_RE.search(line)
                if percentMatch:
                    self.lastPercent = float(percentMatch.group(1))
                    if nextMark <= self.lastPercent < 100:
                        say("Playlist video %d of %d, %d percent." %
                            (self.plIndex, self.plTotal, nextMark))
                        nextMark += 25
                if line.startswith("[ExtractAudio]") and "Not converting" not in line or line.startswith("[VideoConvertor]"):
                    say("Converting playlist video, please wait.")
            code = self.proc.wait()
            if currentIndex and (currentPath or currentAlready):
                itemStatus = "Completed" if code == 0 or not self.cancelled else "Cancelled"
                if code != 0 and not self.cancelled:
                    itemStatus = "Failed"
                self._recordPlaylistItem(currentPath, currentName, itemStatus, currentAlready)
                completed += 1
            if self.cancelled:
                say("Playlist download cancelled. %d video files were completed." % completed)
            elif code == 0:
                tones.beep(880, 150)
                say("Playlist download finished. %d video files were processed. Open the playlist folder with NVDA plus Alt plus O." % completed)
            else:
                tones.beep(200, 400)
                say("Playlist download stopped with an error after %d completed video files. %s" % (completed, lastLine[:120]))
                log.error("quickYoutubeDownloader playlist failed: %s" % lastLine)
        except Exception:
            log.error("quickYoutubeDownloader playlist worker error", exc_info=True)
            say("The playlist download stopped because of an unexpected error. Completed files have been kept where possible.")
            if currentIndex and (currentPath or currentAlready):
                try:
                    self._recordPlaylistItem(currentPath, currentName, "Failed", currentAlready)
                except Exception:
                    log.error("quickYoutubeDownloader: could not record playlist item", exc_info=True)
        finally:
            self.busy = False
            self.downloadPaused = False
            self.inPlaylist = False
            self.proc = None

    # ---- play search results on the normal YouTube watch page
    def playVideo(self, url, title):
        """Open the normal YouTube page without requesting automatic playback."""
        if self.playing:
            ui.message("Still opening the previous video. Please wait.")
            return
        self.playing = True
        ui.message("Opening on YouTube: %s" % title)
        threading.Thread(target=self._playWorker, args=(url, title), daemon=True).start()

    def _playWorker(self, url, title):
        try:
            vid = videoId(url)
            if vid:
                # Use YouTube's standard watch page, not the restricted embed player.
                # Do not request autoplay; let the user choose whether to start playback.
                watchUrl = "https://www.youtube.com/watch?v=%s" % vid
                webbrowser.open(watchUrl, new=2)
                say("Opening the video on YouTube. Press Space or K when you want to start playback.")
            else:
                webbrowser.open(url, new=2)
                say("This is not a YouTube video, so the link is opening in your browser.")
        except Exception:
            log.error("quickYoutubeDownloader: play failed", exc_info=True)
            say("Could not open the video in your browser.")
        finally:
            self.playing = False

    # ---- other scripts
    @script(description="Report download progress", gesture="kb:NVDA+alt+p")
    def script_progress(self, gesture):
        if self.installing:
            if self.engineExtract:
                ui.message("Setting up ffmpeg. Almost done.")
            elif self.engineLabel:
                msg = "Downloading %s" % self.engineLabel
                if self.enginePercent is not None:
                    msg += ", %d percent" % self.enginePercent
                msg += "."
                if self.engineLabel == "ffmpeg" and os.path.isfile(YTDLP):
                    msg += " yt-dlp is already downloaded."
                ui.message(msg)
            else:
                ui.message("Preparing the download engine. Please wait.")
            return
        if self.autoUpdating:
            ui.message("The download engine is updating in the background.")
            return
        if not self.busy:
            ui.message("No download is running.")
        else:
            if self.inPlaylist:
                ui.message("Video %d of %d, %d percent. %s" % (self.plIndex, self.plTotal,
                                                              int(self.lastPercent), self.lastName))
            else:
                ui.message("%s percent. %s" % (int(self.lastPercent), self.lastName))

    @script(description="Pause or resume the active download", gesture="kb:NVDA+alt+space")
    def script_pauseResume(self, gesture):
        """Toggle pause/resume for the active yt-dlp process."""
        proc = self.proc
        if not self.busy or proc is None:
            ui.message("No download is running.")
            return
        try:
            if proc.poll() is not None:
                self.downloadPaused = False
                ui.message("The download is no longer running.")
                return
            ntdll = ctypes.WinDLL("ntdll")
            if self.downloadPaused:
                operation = ntdll.NtResumeProcess
                action = "resumed"
            else:
                operation = ntdll.NtSuspendProcess
                action = "paused"
            operation.argtypes = [ctypes.c_void_p]
            operation.restype = ctypes.c_long
            status = operation(ctypes.c_void_p(int(proc._handle)))
            if status != 0:
                raise OSError("Windows process control returned status 0x%08X" % (status & 0xFFFFFFFF))
            self.downloadPaused = not self.downloadPaused
            if self.downloadPaused:
                ui.message("Download paused. Press your NVDA modifier key plus Alt plus Spacebar again to resume.")
            else:
                ui.message("Download resumed.")
        except Exception as e:
            log.error("quickYoutubeDownloader: pause or resume failed", exc_info=True)
            ui.message("Could not pause or resume the download. %s" % str(e)[:120])

    @script(description="Cancel the running download", gesture="kb:NVDA+alt+x")
    def script_cancel(self, gesture):
        if self.busy:
            self.cancelled = True
            self._kill()
            ui.message("Cancelling download.")
        else:
            ui.message("No download is running.")

    @script(description="Open the download folder", gesture="kb:NVDA+alt+o")
    def script_openFolder(self, gesture):
        folder = self.lastFolder or self.getSettings()["folder"]
        try:
            os.makedirs(folder, exist_ok=True)
            os.startfile(folder)
            ui.message("Opening download folder.")
        except Exception:
            log.error("quickYoutubeDownloader: could not open download folder", exc_info=True)
            ui.message("Could not open the download folder. Check that the folder path is valid and accessible.")

    @script(description="Install or update the download engine (yt-dlp and ffmpeg)", gesture="kb:NVDA+alt+u")
    def script_install(self, gesture):
        if self.busy:
            ui.message("Please wait, another task is running.")
            return
        self.busy = True
        self.installing = True
        if os.path.isfile(YTDLP):
            ui.message("Updating the download engine. You will hear progress.")
        else:
            ui.message("Installing the download engine. This can take several minutes. You will hear progress.")
        threading.Thread(target=self._installWorker, args=(True, not self._ffmpegIsUsable(), False),
                         daemon=True).start()

    def _autoInstall(self):
        """Runs once after NVDA starts if the engine files are missing."""
        if self.busy:
            self._timer = wx.CallLater(30000, self._autoInstall)
            return
        self.busy = True
        self.installing = True
        ui.message("Quick Youtube Downloader is preparing the download engine for the first time. "
                   "This can take a few minutes. You will hear progress, and you can press "
                   "NVDA plus Alt plus P at any time to hear it again.")
        threading.Thread(target=self._installWorker,
                         args=(not os.path.isfile(YTDLP), not os.path.isfile(FFMPEG), True),
                         daemon=True).start()

    # ---- install
    def _fetchWithCurl(self, url, dest, label, quiet=False):
        """Download with Windows curl/Schannel while keeping TLS verification enabled."""
        # Windows' built-in curl uses the Windows certificate store (Schannel),
        # which can succeed when the certificate bundle used by Python cannot.
        command = [
            "curl.exe",
            "--fail",
            "--location",
            "--silent",
            "--show-error",
            "--output", dest,
            "--connect-timeout", "30",
            "--max-time", "900",
            "--user-agent", "NVDA-quickYoutubeDownloader",
            "--", url,
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                creationflags=NO_WINDOW,
                timeout=930,
                check=False,
            )
        except FileNotFoundError as e:
            raise RuntimeError(
                "Python certificate verification failed, and Windows curl.exe was not found."
            ) from e
        except subprocess.TimeoutExpired as e:
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except OSError:
                pass
            raise RuntimeError("The curl download timed out.") from e

        if result.returncode != 0:
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except OSError:
                pass
            detail = (result.stderr or b"").decode("utf-8", "replace").strip()
            raise RuntimeError(
                "Windows curl could not download %s (exit code %s): %s" %
                (label, result.returncode, detail or "no additional error information")
            )

        if not os.path.isfile(dest) or os.path.getsize(dest) == 0:
            raise RuntimeError("Windows curl returned success but the %s file is empty." % label)
        self.enginePercent = 100
        if not quiet:
            say("%s: download complete" % label)

    def _fetch(self, url, dest, label, quiet=False):
        req = urllib.request.Request(url, headers={"User-Agent": "NVDA-quickYoutubeDownloader"})
        self.engineLabel = label
        self.enginePercent = None
        self.engineExtract = False
        try:
            with urllib.request.urlopen(req, timeout=60, context=_create_ssl_context()) as r, open(dest, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got, nextMark = 0, 25
                while True:
                    chunk = r.read(1024 * 256)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if total:
                        self.enginePercent = int(got * 100 / total)
                    if total and got * 100 / total >= nextMark:
                        if not quiet:
                            say("%s: %d percent" % (label, nextMark))
                        nextMark += 25
        except urllib.error.URLError as e:
            # Only switch download clients for certificate-verification errors.
            # Other network failures should be reported rather than hidden.
            reason = getattr(e, "reason", None)
            if not isinstance(reason, ssl.SSLCertVerificationError):
                raise
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except OSError:
                pass
            if not quiet:
                say("Python certificate verification failed. Trying Windows secure download.")
            log.warning(
                "quickYoutubeDownloader: Python TLS verification failed for %s; "
                "retrying with Windows curl and certificate validation enabled.", label
            )
            self._fetchWithCurl(url, dest, label, quiet=quiet)

    def _engineVersion(self):
        try:
            p = subprocess.run([YTDLP, "--version"], capture_output=True, creationflags=NO_WINDOW, timeout=30)
            return p.stdout.decode("utf-8", "replace").strip()
        except Exception:
            return ""

    def _ffmpegIsUsable(self, path=None):
        """Check that FFmpeg exists and can actually start, not just that its file exists."""
        path = path or FFMPEG
        if not os.path.isfile(path):
            return False
        try:
            check = subprocess.run([path, "-version"], capture_output=True,
                                   creationflags=NO_WINDOW, timeout=15)
            output = (check.stdout or b"") + (check.stderr or b"")
            return check.returncode == 0 and b"ffmpeg version" in output.lower()
        except Exception:
            log.debugWarning("quickYoutubeDownloader: FFmpeg validation failed", exc_info=True)
            return False

    def _installWorker(self, doYtdlp=True, doFfmpeg=True, first=False):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            if doYtdlp:
                say("Downloading yt-dlp")
                tmp = YTDLP + ".part"
                self._fetch(YTDLP_URL, tmp, "yt-dlp")
                if not os.path.isfile(tmp) or os.path.getsize(tmp) < 5 * 1024 * 1024:
                    raise ValueError("The yt-dlp download is incomplete or too small.")
                check = subprocess.run([tmp, "--version"], capture_output=True,
                                        creationflags=NO_WINDOW, timeout=60)
                if check.returncode != 0 or not verTuple(check.stdout.decode("utf-8", "replace").strip()):
                    raise ValueError("The downloaded yt-dlp executable failed its version check.")
                os.replace(tmp, YTDLP)
            if doFfmpeg:
                say("Downloading ffmpeg, a large file")
                zpath = os.path.join(DATA_DIR, "ffmpeg.zip")
                self._fetch(FFMPEG_URL, zpath, "ffmpeg")
                self.engineExtract = True
                extracted = FFMPEG + ".new"
                try:
                    if os.path.isfile(extracted):
                        os.remove(extracted)
                except OSError:
                    pass
                found = False
                with zipfile.ZipFile(zpath) as z:
                    bad_member = z.testzip()
                    if bad_member:
                        raise ValueError("The FFmpeg archive failed its integrity check.")
                    for name in z.namelist():
                        if name.lower().endswith("/bin/ffmpeg.exe"):
                            with z.open(name) as src, open(extracted, "wb") as dst:
                                while True:
                                    chunk = src.read(1024 * 1024)
                                    if not chunk:
                                        break
                                    dst.write(chunk)
                            found = True
                            break
                if not found or not os.path.isfile(extracted) or os.path.getsize(extracted) < 1024 * 1024:
                    raise ValueError("FFmpeg executable was not found or extraction was incomplete.")
                if not self._ffmpegIsUsable(extracted):
                    raise ValueError("The extracted FFmpeg executable failed its version check.")
                os.replace(extracted, FFMPEG)
                if not self._ffmpegIsUsable(FFMPEG):
                    raise ValueError("FFmpeg failed validation after installation.")
                os.remove(zpath)
            tones.beep(880, 150)
            if first:
                say("The download engine is ready. Press NVDA plus Alt plus Y to open Quick Youtube Downloader.")
                wx.CallAfter(self._scheduleUpdateChecks)
            else:
                v = self._engineVersion()
                say("The download engine is up to date.%s" % ((" yt-dlp version %s." % v) if v else ""))
                try:
                    with open(UPDATE_CHECK, "w", encoding="utf-8") as f:
                        json.dump({"last": time.time()}, f)
                except Exception:
                    pass
        except Exception:
            log.error("quickYoutubeDownloader install failed", exc_info=True)
            tones.beep(200, 400)
            if first:
                say("Could not prepare the download engine. Check your internet connection and available disk space, then press NVDA plus Alt plus U to try again.")
            else:
                say("The engine update or FFmpeg installation failed validation. Check your internet connection and available disk space, then try again.")
        finally:
            self.busy = False
            self.installing = False
            self.engineLabel = ""
            self.enginePercent = None
            self.engineExtract = False

    # ---- automatic silent update of yt-dlp (checked every few hours, nothing is spoken)
    def _scheduleUpdateChecks(self):
        try:
            self._timer = wx.CallLater(UPDATE_EVERY_HOURS * 3600 * 1000, self._startUpdateCheck)
        except Exception:
            log.error("quickYoutubeDownloader: could not schedule update check", exc_info=True)

    def _startUpdateCheck(self):
        threading.Thread(target=self._updateCheckWorker, daemon=True).start()
        self._scheduleUpdateChecks()

    def _writeCheckTime(self):
        try:
            with open(UPDATE_CHECK, "w", encoding="utf-8") as f:
                json.dump({"last": time.time()}, f)
        except Exception:
            pass

    def _updateCheckWorker(self):
        updating = False
        tmp = os.path.join(DATA_DIR, "yt-dlp-new.exe")
        try:
            if not os.path.isfile(YTDLP):
                return
            if self.busy or self.fetching or self.playing or self.installing:
                return  # something is running; try again at the next scheduled check
            last = 0
            try:
                with open(UPDATE_CHECK, "r", encoding="utf-8") as f:
                    last = float(json.load(f).get("last", 0))
            except Exception:
                pass
            if time.time() - last < 86400:
                return
            local = self._engineVersion()
            req = urllib.request.Request(RELEASE_PAGE, headers={"User-Agent": "NVDA-quickYoutubeDownloader"})
            with urllib.request.urlopen(req, timeout=20) as r:
                tag = r.geturl().rstrip("/").split("/")[-1]
            lv, rv = verTuple(local), verTuple(tag)
            if not rv:
                return
            if lv and rv <= lv:
                self._writeCheckTime()
                return
            if self.busy:
                return
            updating = True
            self.busy = True
            self.autoUpdating = True
            self._fetch(YTDLP_URL, tmp, "yt-dlp", quiet=True)
            if os.path.getsize(tmp) < 5 * 1024 * 1024:
                raise ValueError("downloaded file is too small")
            p = subprocess.run([tmp, "--version"], capture_output=True, creationflags=NO_WINDOW, timeout=60)
            if not verTuple(p.stdout.decode("utf-8", "replace").strip()):
                raise ValueError("downloaded file does not run")
            os.replace(tmp, YTDLP)
            self._writeCheckTime()
            log.info("quickYoutubeDownloader: yt-dlp updated to %s" % tag)
        except Exception:
            log.debugWarning("quickYoutubeDownloader: automatic update did not finish", exc_info=True)
        finally:
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            if updating:
                self.busy = False
                self.autoUpdating = False

    def _failHint(self, line):
        l = (line or "").lower()
        if any(k in l for k in ("unable to extract", "http error 403", "nsig")):
            return " If this keeps happening, press NVDA plus Alt plus U to update the download engine."
        return ""

    # ---- download
    def startDownload(self, url, spec, folder, label, source="Website"):
        # Recheck here as well as in the calling dialogs: a dialog may remain open
        # while another workflow starts a download.
        if self.busy or self.installing or self.autoUpdating:
            ui.message("Another download or engine task is already running. Please wait until it finishes.")
            return
        if not os.path.isfile(YTDLP):
            ui.message("The download engine is missing. Press NVDA plus Alt plus U to install it, then try again.")
            return
        args, needsFfmpeg, tmpl = resolveSpec(spec)
        if needsFfmpeg and not self._ffmpegIsUsable():
            ui.message("FFmpeg is missing or not working. Press NVDA plus Alt plus U to install or repair it, then try again.")
            return
        folder = os.path.abspath(os.path.expanduser(folder or DEFAULT_FOLDER))
        try:
            os.makedirs(folder, exist_ok=True)
            if not os.path.isdir(folder):
                raise NotADirectoryError(folder)
            probe = os.path.join(folder, ".qyd-write-test-%s" % threading.get_ident())
            with open(probe, "w", encoding="utf-8") as f:
                f.write("Quick Youtube Downloader write test")
                f.flush()
                os.fsync(f.fileno())
            os.remove(probe)
        except Exception as e:
            log.error("quickYoutubeDownloader: download folder is not usable: %s (%s)" % (folder, e), exc_info=True)
            ui.message("Cannot save to the selected folder: %s. Check that the path is valid, the drive is available, and you have write permission. Choose another folder with Browse." % str(e)[:140])
            return
        if source == "YouTube Search":
            self.saveSearchSettings({"folder": folder})
        cmd = [YTDLP, "--newline", "--windows-filenames", "--no-colors", "--no-playlist",
               "--no-overwrites", "--continue", "--retries", "10", "--retry-sleep", "2",
               "--fragment-retries", "10", "--file-access-retries", "3",
               "--ffmpeg-location", DATA_DIR, "-P", folder, "-o", tmpl] + args + [url]
        self.busy = True
        self.cancelled = False
        self.downloadPaused = False
        self.inPlaylist = False
        self.lastFolder = folder
        self.lastPercent = 0
        self.lastName = ""
        self.lastOutputPath = ""
        self.currentDownload = {
            "url": url, "label": label, "folder": folder, "source": source,
            "started": time.time()
        }
        ui.message("Starting download: %s" % label)
        threading.Thread(target=self._downloadWorker, args=(cmd,), daemon=True).start()

    def _cleanName(self, path):
        name = os.path.splitext(os.path.basename(path))[0]
        return re.sub(r"\.f\d+$", "", name)

    def _recordDownload(self, status, already=False):
        context = dict(self.currentDownload or {})
        path = self.lastOutputPath or ""
        if path and not os.path.isabs(path):
            path = os.path.join(context.get("folder") or self.lastFolder or "", path)
        label = context.get("label") or self.lastName or "Downloaded file"
        title = self.lastName or label.split(",")[0]
        media = "Audio" if "audio" in label.lower() else "Video"
        record = {
            "title": title,
            "source": context.get("source") or "Website",
            "media_type": media,
            "format": label,
            "date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "status": "Already downloaded" if already else status,
            "path": path,
            "folder": context.get("folder") or self.lastFolder or "",
            "url": context.get("url") or ""
        }
        if path and os.path.isfile(path):
            try:
                record["size"] = os.path.getsize(path)
            except Exception:
                pass
        self.addHistoryRecord(record)

    def _downloadWorker(self, cmd):
        try:
            nextMark = 25
            announced = False
            already = False
            skipped = False
            lastLine = ""
            duplicateRetried = False
            while True:
                self.proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NO_WINDOW,
                    text=True, encoding="utf-8", errors="replace")
                retryWithChoice = False
                for line in self.proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    lastLine = line
                    if "has already been downloaded" in line:
                        existing = _duplicatePathFromLine(line, self.lastFolder)
                        if existing and os.path.isfile(existing) and not duplicateRetried:
                            # yt-dlp has identified the collision before starting the transfer.
                            try:
                                self.proc.terminate()
                                self.proc.wait(timeout=5)
                            except Exception:
                                try:
                                    self.proc.kill()
                                except Exception:
                                    pass
                            choice = self._askDuplicateChoice(existing, self.lastName or "Downloaded file")
                            if choice == "skip":
                                self.lastOutputPath = existing
                                already = True
                                skipped = True
                                break
                            if choice == "cancel":
                                self.cancelled = True
                                break
                            cmd = self._commandForDuplicateChoice(cmd, choice)
                            duplicateRetried = True
                            retryWithChoice = True
                            break
                        already = True
                    m = MERGE_RE.search(line)
                    if m:
                        self.lastOutputPath = m.group(1).strip().strip('"')
                        self.lastName = self._cleanName(self.lastOutputPath)
                        say("Joining video and sound, please wait.")
                        continue
                    if (line.startswith("[ExtractAudio]") and "Not converting" not in line) \
                            or line.startswith("[VideoConvertor]"):
                        say("Converting, please wait.")
                    m = DEST_RE.search(line)
                    if m:
                        self.lastOutputPath = m.group(1).strip().strip('"')
                        self.lastName = self._cleanName(self.lastOutputPath)
                        if not announced:
                            say("Downloading: %s" % self.lastName)
                            announced = True
                        nextMark = 25
                        continue
                    m = PERCENT_RE.search(line)
                    if m:
                        self.lastPercent = float(m.group(1))
                        if nextMark <= self.lastPercent < 100:
                            say("%d percent" % nextMark)
                            nextMark += 25
                if retryWithChoice:
                    continue
                if skipped or self.cancelled:
                    break
                code = self.proc.wait()
                break

            if skipped:
                say("Skipped. The existing file was not changed. %s" % os.path.basename(self.lastOutputPath))
                self._recordDownload("Skipped - existing file")
            elif self.cancelled:
                say("Download cancelled.")
                self._recordDownload("Cancelled")
            elif code == 0:
                tones.beep(880, 150)
                if already:
                    say("This file was already downloaded. %s" % self.lastName)
                else:
                    say("Download finished. %s. Press NVDA plus Alt plus O to open the folder." % self.lastName)
                self._recordDownload("Completed", already)
            else:
                tones.beep(200, 400)
                low = lastLine.lower()
                if any(word in low for word in ("timed out", "connection reset", "network is unreachable", "unable to download", "temporary failure", "connection aborted", "http error 5")):
                    say("The download was interrupted by a network or server problem. Any partial file has been kept where possible. Run the same download again to resume; the website must support resuming. %s" % lastLine[:100])
                elif any(word in low for word in ("permission denied", "no such file", "not a directory", "unable to open", "no space left", "disk full", "access is denied")):
                    say("The download could not write to the selected folder or the drive may be full. Check the folder path, drive connection, free space, and permissions, then try again. %s" % lastLine[:100])
                else:
                    say("Download failed. %s%s" % (lastLine[:120], self._failHint(lastLine)))
                self._recordDownload("Failed")
                log.error("quickYoutubeDownloader failed: %s" % lastLine)
        except Exception:
            log.error("quickYoutubeDownloader worker error", exc_info=True)
            say("The download stopped because of an unexpected error. Check the download folder and try again; partial files are kept where possible for resuming.")
            try:
                self._recordDownload("Failed")
            except Exception:
                log.error("quickYoutubeDownloader: could not record failed download", exc_info=True)
        finally:
            self.busy = False
            self.downloadPaused = False
            self.proc = None
