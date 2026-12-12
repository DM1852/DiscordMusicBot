import logging
from logging.handlers import RotatingFileHandler
import os
import discord
from discord.ext import commands
from discord import app_commands
from dotenv import load_dotenv
import asyncio
import discord_bot_yt_search
import tempfile
import pyttsx3
import subprocess
import shutil

log = logging.getLogger(__name__)
load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
#download the songs into a specific folder(__file__ is used to get the path to this .py file to place the folder with it)
DOWNLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Music_Downloads_Folder")
GUILD_ID = 730099461816189009
HOME_GUILD = discord.Object(id=GUILD_ID)  #stand-in object that only carries the server's id
POWERSHELL_PATH = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" #path to powershell exe
SCRIPT_PATH = r"C:\Users\AMDUser1\Desktop\PZ_Server_Scripts\pz.ps1" #path to project zomboid remote server control script
SONG_QUEUES = {}
LAST_PLAYED = {}

# ---------------- Discord Setup ----------------
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

def setup_logging():
    #console output: reuse discord.py nice coloured formatter, but apply it to the
    #ROOT logger so our own modules' messages appear too, not just discord.py's
    discord.utils.setup_logging(level=logging.INFO, root=True)

    #file output: bot.log, rotated so it can never grow forever, capped at 5mb
    file_handler = RotatingFileHandler(
        "bot.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    #set format of time and date for logger system
    file_handler.setFormatter(logging.Formatter(
        "[{asctime}] [{levelname:<8}] {name}: {message}",
        "%Y-%m-%d %H:%M:%S",
        style="{",
    ))
    logging.getLogger().addHandler(file_handler)

def get_queue(guild_id):
    if guild_id not in SONG_QUEUES:
        SONG_QUEUES[guild_id] = [] #per server queues
    return SONG_QUEUES[guild_id]

def clear_guild_downloads(guild_id):
    """delete a servers downloaded songs, except the last one played (so /replay still works)."""
    folder = guild_download_dir(guild_id)
    if not os.path.isdir(folder):
        return  #nothing downloaded for this server yet

    keep = LAST_PLAYED.get(guild_id)
    for name in os.listdir(folder):
        path = os.path.join(folder, name) #joins the path to the song names
        if keep and os.path.abspath(path) == os.path.abspath(keep):
            continue  #skip the last played song
        try:  #windows won't delete a file another program (e.g. ffmpeg) still has open, so do not delete until bot is run again
            os.remove(path)
        except OSError as e:
            log.warning("Couldn't delete %s: %s", path, e)

def guild_download_dir(guild_id):
    #each server gets its own folder(incase bot is used by more than 1 server)
    return os.path.join(DOWNLOAD_DIR, str(guild_id))

# ---------------- Play next Command ----------------
async def play_next(guild):
    queue = get_queue(guild.id)

    if not queue:
        #if queue empty disconnect if its still connected
        vc = guild.voice_client
        if vc:
            await vc.disconnect()
        return

    next_song = queue.pop(0)  #get first song

    ffmpeg_path = r"C:\CODE_FOLDER\Python\Virtual_Environments\Python_DiscordBot\discordENV2\bin\ffmpeg\ffmpeg.exe"
    audio_source = discord.FFmpegPCMAudio(next_song, executable=ffmpeg_path)

    vc = guild.voice_client
    if vc is None:
        log.warning("play_next: no voice client in guild %s, dropping %r", guild.id, next_song)
        return  #shouldn't happen

    def after_playing(err):
        if err:
            log.error("Playback error in guild %s: %s", guild.id, err)
        coro = play_next(guild)
        asyncio.run_coroutine_threadsafe(coro, bot.loop)
    LAST_PLAYED[guild.id] = next_song
    vc.play(audio_source, after=after_playing)

# ---------------- Play Command ----------------
@bot.tree.command(name="play", description="Play a song from YouTube.")
@app_commands.guild_only()
@app_commands.describe(song_query="Song name or query")
async def play(interaction: discord.Interaction, song_query: str):
    await interaction.response.defer()

    user_vc = getattr(interaction.user.voice, "channel", None)
    if not user_vc:
        await interaction.followup.send("❌ You must be in a voice channel.")
        return

    #voice connect/move logic
    voice_client = interaction.guild.voice_client
    if voice_client is None:
        voice_client = await user_vc.connect()
    elif voice_client.channel != user_vc:
        await voice_client.move_to(user_vc)

    await interaction.followup.send(f"🔎 Searching YouTube for: **{song_query}**...")

    #YT search
    url, cookies = await asyncio.to_thread(discord_bot_yt_search.yt_search, song_query)
    if not url:
        log.warning("No YouTube results for query %r", song_query)
        await interaction.followup.send("❌ No results found.")
        return

    #save cookies
    tmp_cookiefile = os.path.join(tempfile.gettempdir(), "yt_cookies.txt")
    discord_bot_yt_search.save_selenium_cookies(cookies, tmp_cookiefile)

    #download the song as an mp3 into this server's folder
    song_path = await asyncio.to_thread(
        discord_bot_yt_search.download_audio_with_ytdlp,
        url,
        tmp_cookiefile,
        guild_download_dir(interaction.guild.id)
    )

    #add to queue
    queue = get_queue(interaction.guild.id)
    queue.append(song_path)

    await interaction.followup.send(f"🎶 Added to queue: **{os.path.basename(song_path)}**")

    #if bot isn't playing anything start
    if not voice_client.is_playing():
        await play_next(interaction.guild)

# ---------------- Replay Command ----------------
@bot.tree.command(name="replay", description="Play the last song again.")
@app_commands.guild_only()
async def replay(interaction: discord.Interaction):
    await interaction.response.defer()

    last_song = LAST_PLAYED.get(interaction.guild.id)
    if not last_song or not os.path.exists(last_song):
        await interaction.followup.send("❌ Nothing to replay yet.")
        return

    user_vc = getattr(interaction.user.voice, "channel", None)
    if not user_vc:
        await interaction.followup.send("❌ You must be in a voice channel.")
        return

    #voice connect/move logic (same as /play)
    voice_client = interaction.guild.voice_client
    if voice_client is None:
        voice_client = await user_vc.connect()
    elif voice_client.channel != user_vc:
        await voice_client.move_to(user_vc)

    #put the song at the front of the queue so it plays next
    queue = get_queue(interaction.guild.id)
    queue.insert(0, last_song)

    await interaction.followup.send(f"🔁 Replaying: **{os.path.basename(last_song)}**")

    if voice_client.is_playing():
        voice_client.stop()   #ends the current song; after_playing -> play_next picks up our song
    else:
        await play_next(interaction.guild)


# ---------------- Skip Command ----------------
@bot.tree.command(name="skip", description="Skip the current song.")
@app_commands.guild_only()
async def skip(interaction: discord.Interaction):
    vc = interaction.guild.voice_client

    if not vc or not vc.is_playing():
        await interaction.response.send_message("❌ Nothing is currently playing.")
        return

    vc.stop()
    await interaction.response.send_message("⏭️ Skipped!")

# ---------------- Stop Command ----------------
@bot.tree.command(name="stop", description="Stop playback and clear the queue.")
@app_commands.guild_only()
async def stop(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    queue = get_queue(guild_id)
    queue.clear()

    vc = interaction.guild.voice_client
    if vc:
        vc.stop()
        await vc.disconnect()

    await interaction.response.send_message("⛔ Stopped playback & cleared queue.")


# ---------------- Say Command ----------------
@bot.tree.command(name="say", description="Make the bot join and say something in your voice channel.")
@app_commands.guild_only()
async def say(interaction: discord.Interaction, text: app_commands.Range[str, 1, 1800]): 
    if not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.response.send_message("❌ You need to be in a voice channel first!", ephemeral=True)
        return
    if interaction.guild.voice_client is not None:
        await interaction.response.send_message("❌ I'm busy playing music.", ephemeral=True)
        return

    await interaction.response.send_message(f"🎙️ Saying: **{text}**", ephemeral=True)

    voice_client = await interaction.user.voice.channel.connect()

    tts_path = "tts_output.mp3"
    try:
        #generate speech with pyttsx3
        engine = pyttsx3.init()
        voices = engine.getProperty('voices')
        engine.setProperty('voice', voices[0].id)  #choose male/female sounding voice
        engine.setProperty('volume', 0.8)  #0.0 to 1.0
        engine.setProperty('rate', 150)
        engine.save_to_file(text, tts_path)
        await asyncio.to_thread(engine.runAndWait)

        #play the file through Discord voice
        ffmpeg_path = r"C:\CODE_FOLDER\Python\Virtual_Environments\Python_DiscordBot\discordENV2\bin\ffmpeg\ffmpeg.exe" #path to ffmpeg exe

        audio_source = discord.FFmpegPCMAudio(tts_path, executable=ffmpeg_path)
        voice_client.play(audio_source)

        #wait until finished
        while voice_client.is_playing():
            await asyncio.sleep(1)
    finally:
        #runs even if something above crashes, so the bot always leaves and the file gets deleted
        await voice_client.disconnect()
        if os.path.exists(tts_path):
            os.remove(tts_path)



@bot.tree.command(name="pz", description="Control the Project Zomboid server", guild=HOME_GUILD)
@app_commands.choices(action=[
    app_commands.Choice(name="start", value="start"),
    app_commands.Choice(name="stop", value="stop"),
    app_commands.Choice(name="restart", value="restart"),
    app_commands.Choice(name="status", value="status"),
])
async def pz(interaction: discord.Interaction, action: app_commands.Choice[str]):
    #acknowledge immediately
    await interaction.response.defer(thinking=True)

    #move the blocking call into a background function
    def run_powershell():
        process = subprocess.Popen(
            [POWERSHELL_PATH, "-ExecutionPolicy", "Bypass", "-File", SCRIPT_PATH, action.value],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            stdout, stderr = process.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            #took too long: kill powershell and anything it started
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
            process.communicate()
            raise
        return stdout

    #run it without blocking Discord
    try:
        output = await asyncio.to_thread(run_powershell)
    except subprocess.TimeoutExpired:
        await interaction.followup.send("⌛ The script took too long(over 90 seconds), so I stopped it.")
        return

    #discord messages can only be 2000 characters, so keep the last 1800
    output = output.strip()[-1800:] or "No output."
    await interaction.followup.send(
        f"🧟 **Project Zomboid — {action.value}**\n```\n{output}\n```"
    )

@bot.tree.error
async def on_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    #safety net: runs when any slash command crashes with an error it did not catch itself
    command_name = interaction.command.name if interaction.command else "unknown"
    log.error("Command /%s crashed", command_name, exc_info=error)

    message = "❌ Something went wrong running that command."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)

@bot.event
async def on_voice_state_update(member, before, after):
    #fires for everyones voice change but we only care about the bot itself leaving a channel
    bot_left_voice = (member.id == bot.user.id and before.channel is not None and after.channel is None)
    if bot_left_voice:
        get_queue(member.guild.id).clear()  #the queued files are about to be deleted, so forget them
        clear_guild_downloads(member.guild.id)
        log.info("Left voice in guild %s, deleted downloaded songs", member.guild.id)

@bot.event
async def on_ready():
    synced = await bot.tree.sync() #global list
    home_synced = await bot.tree.sync(guild=HOME_GUILD) #own servers list
    log.info("Globally synced %d commands", len(synced))
    log.info("Locally synced %d commands", len(home_synced))
    for c in synced + home_synced:
        log.info(" * %s", c.name)
    log.info("%s is online", bot.user)

setup_logging()
if not TOKEN:
    log.critical("DISCORD_TOKEN not found - is the .env file in the bot folder?")
    raise SystemExit(1)

#delete anything left over from last time (e.g. if the bot crashed or the window was closed)
shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)
try:
    bot.run(TOKEN, log_handler=None)
finally:
    #bot has shut down, delete all downloaded songs
    shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)