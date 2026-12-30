import logging
import yt_dlp
import os
from dotenv import load_dotenv

log = logging.getLogger(__name__)
load_dotenv()

def download_audio_with_ytdlp(query, download_dir="Music_Downloads_Folder"):
    #search youtube for the query and download the first result as an mp3
    ydl_opts = {
    "format": "bestaudio/best",
    "outtmpl": "%(title)s.%(ext)s", #song title
    "paths": {"home": download_dir}, #where songs stored
    "quiet": False,
    "noplaylist": True,
    "postprocessors": [
        {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"},
        {"key": "FFmpegMetadata"},
    ],
    "ffmpeg_location": os.getenv("FFMPEG_PATH")
    }

    log.info("Searching and downloading: %r", query)
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        #"ytsearch1:" makes yt-dlp search youtube itself and take the first result
        info = ydl.extract_info(f"ytsearch1:{query}", download=True)

    #a search comes back as a list of results, even when we only asked for one
    results = info["entries"]
    if not results:
        return None  #nothing found
    song = results[0]
    log.info("Download complete: %r", song.get('title', 'Unknown Title'))
    #return the path of the mp3 this call made (yt-dlp updates it after converting to mp3)
    return song["requested_downloads"][0]["filepath"]

if __name__ == "__main__":
    try:
        q = input("Enter search query: ")
        song_path = download_audio_with_ytdlp(q)
        if not song_path:
            log.warning("Could not find video.")
    except Exception as e:
        log.exception("Test run failed")