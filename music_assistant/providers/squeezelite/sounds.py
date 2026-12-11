"""
The sounds of Lyrion's Sounds & Effects plugin: musical loops, nature sounds, sound effects and alarm tones.

The sound files are not part of Music Assistant. As Lyrion does, each is fetched from the Lyrion community's server the
first time a device plays it, kept in a cache folder after that, and served to the device from the server's own web port,
in a loop that goes on until the device stops it. A device plays one when it is chosen in My Music > Sounds & Effects, or
as the sound of an alarm (see alarmclock).
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp
from aiohttp import web

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from music_assistant import MusicAssistant

LOGGER = logging.getLogger(__name__)

# where Lyrion's Sounds plugin fetches the files from (Slim/Plugin/Sounds/Plugin.pm, BASE_URL)
SOUNDS_HOST = "https://sounds.lms-community.org"
# the path the device fetches a sound from, as on Lyrion
AUDIO_PATH = "/plugins/sounds/audio/"
# how alarms and presets name a sound, as Lyrion does
LOOP_PREFIX = "loop://"
CACHE_FOLDER = "squeezelite_sounds"
# a sound file is small (the largest is well under a megabyte); anything far larger is not one
MAX_FILE_BYTES = 8 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 60
# a loop ends after this long even when the device keeps reading (an alarm times out after an hour)
MAX_LOOP_SECONDS = 2 * 3600

# The sounds by category: the category's title and its sounds (path on the sounds server, title), as in
# Slim/Plugin/Sounds/Plugin.pm with the English titles of its strings.txt. Lyrion's "Alarm Buzzer" is left out: it is a
# file of the Lyrion server itself (html/slim-backup-alarm.mp3), not of the sounds server; an alarm can use the device's
# own tone instead.
CATEGORIES: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "musical": (
        "Musical Sounds",
        (
            ("musical/barn_fire.mp3", "Barn Fire"),
            ("musical/blue_henry.mp3", "Blue Henry"),
            ("musical/blue_orchid.mp3", "Blue Orchid"),
            ("musical/bongo_tech.mp3", "Bongo Tech"),
            ("musical/brainfluid.mp3", "Brainfluid"),
            ("musical/buttery.mp3", "Buttery"),
            ("musical/cappucino.mp3", "Cappucino"),
            ("musical/cool_cats.mp3", "Cool Cats"),
            ("musical/cornflower.mp3", "Cornflower"),
            ("musical/crystalize.mp3", "Crystalize"),
            ("musical/experimental.mp3", "Experimental"),
            ("musical/hibiscus.mp3", "Hibiscus"),
            ("musical/junk_armor.mp3", "Junk Armor"),
            ("musical/melancholy_day.mp3", "Melancholy Day"),
            ("musical/slickbaby.mp3", "Slickbaby"),
            ("musical/slog_it_out.mp3", "Slog It Out"),
            ("musical/soft_horizon.mp3", "Soft Horizon"),
            ("musical/sri_lama.mp3", "Sri Lama"),
            ("musical/stargazer.mp3", "Stargazer"),
            ("musical/super_cheese.mp3", "Super Cheese"),
            ("musical/tail_honker.mp3", "Tail Honker"),
            ("musical/tongue_cheek.mp3", "Tongue & Cheek"),
            ("musical/translab.mp3", "TransLab"),
            ("musical/tweedledum.mp3", "Tweedledum"),
            ("musical/twensa.mp3", "Twensa"),
        ),
    ),
    "natural": (
        "Natural Sounds",
        (
            ("natural/babbling_brook.mp3", "Babbling Brook"),
            ("natural/bubbles.mp3", "Bubbles"),
            ("natural/crickets.mp3", "Crickets"),
            ("natural/fire.mp3", "Fire"),
            ("natural/hard_rain_thunder.mp3", "Hard Rain & Thunder"),
            ("natural/heartbeat_fast.mp3", "Heartbeat Fast"),
            ("natural/heartbeat.mp3", "Heartbeat"),
            ("natural/horse_walking.mp3", "Horse Walking"),
            ("natural/horse_whinny.mp3", "Horse Whinny"),
            ("natural/lapping_waves.mp3", "Lapping Waves"),
            ("natural/meadowlark.mp3", "Meadowlark"),
            ("natural/ocean_surf.mp3", "Ocean Surf"),
            ("natural/rain_thunder.mp3", "Rain & Thunder"),
            ("natural/rain_outside.mp3", "Rain Outside"),
            ("natural/rain_splashing.mp3", "Rain Splashing"),
            ("natural/river.mp3", "River"),
            ("natural/robins.mp3", "Robins"),
            ("natural/rooster_crow.mp3", "Rooster Crow"),
            ("natural/rural.mp3", "Rural"),
            ("natural/shore_seagulls.mp3", "Shore & Seagulls"),
            ("natural/spring_peepers.mp3", "Spring Peepers"),
            ("natural/stream_birds.mp3", "Stream & Birds"),
            ("natural/stream.mp3", "Stream"),
            ("natural/tropical_ambience.mp3", "Tropical Ambience"),
            ("natural/waves.mp3", "Waves"),
            ("natural/wind_whistle.mp3", "Wind Whistle"),
            ("natural/wind.mp3", "Wind"),
        ),
    ),
    "effects": (
        "Sound Effects",
        (
            ("effects/ambulance.mp3", "Ambulance"),
            ("effects/blender.mp3", "Blender"),
            ("effects/city.mp3", "City"),
            ("effects/coins.mp3", "Coins"),
            ("effects/crossing_bells.mp3", "Crossing Bells"),
            ("effects/electro_fuzz.mp3", "Electro Fuzz"),
            ("effects/foghorn.mp3", "Foghorn"),
            ("effects/freight_train_passing.mp3", "Freight Train Passing"),
            ("effects/freight_train.mp3", "Freight Train"),
            ("effects/hair_dryer.mp3", "Hair Dryer"),
            ("effects/magneto_vapor.mp3", "Magneto Vapor"),
            ("effects/motorcycles.mp3", "Motorcycles"),
            ("effects/scuba_diver.mp3", "Scuba Diver"),
            ("effects/spooky_feedback.mp3", "Spooky Feedback"),
            ("effects/steam_train_whistle.mp3", "Steam Train & Whistle"),
            ("effects/sub_alert.mp3", "Sub Alert"),
            ("effects/tea_kettle.mp3", "Tea Kettle"),
            ("effects/traffic.mp3", "Traffic"),
            ("effects/wind_chime_flourish.mp3", "Wind Chime Flourish"),
            ("effects/wind_chime.mp3", "Wind Chime"),
        ),
    ),
    "alarms": (
        "Alarm Sounds",
        (
            ("alarm/alarm-accelerating.mp3", "Accelerating beep"),
            ("alarm/alarm-beep-high.mp3", "High beep"),
            ("alarm/alarm-clock-simple.mp3", "Simple beep"),
            ("alarm/bedside-alarm-clock.mp3", "Quadrupel beep"),
            ("alarm/beep-beep-electronical.mp3", "Electronical beep"),
            ("alarm/digital-alarm.mp3", "Low beep"),
            ("alarm/distorted-alarm.mp3", "Distorted beep"),
            ("alarm/dual-tone-alarm.mp3", "Alternating beep"),
            ("alarm/electronic-alarm-clock.mp3", "Electronical beep 2"),
            ("alarm/futuristic-alarm.mp3", "Futuristic alarm"),
            ("alarm/phone-alarm.mp3", "Ringing phone"),
            ("alarm/ringing-alarm.mp3", "Ringing alarm"),
            ("alarm/ringtone.mp3", "Ringtone"),
            ("alarm/tic-tac.mp3", "Tic-Tac"),
            ("alarm/ticking-clock.mp3", "Ticking clock"),
        ),
    ),
}

# As on Lyrion, the categories and the sounds of each are listed by their titles, so the alarm tones come first
CATEGORIES = {
    key: (title, tuple(sorted(category_sounds, key=lambda sound: sound[1].casefold())))
    for key, (title, category_sounds) in sorted(
        CATEGORIES.items(), key=lambda category: category[1][0].casefold()
    )
}

TITLES: dict[str, str] = {
    path: title for _title, sounds in CATEGORIES.values() for path, title in sounds
}

_locks: dict[str, asyncio.Lock] = {}


def sound_path(value: str | None) -> str | None:
    """
    Return the path of the sound a value names, None when it names none.

    :param value: A sound as an alarm or a preset stores it ("loop://natural/river.mp3"), or its bare path.
    """
    if not value:
        return None
    path = value.removeprefix(LOOP_PREFIX)
    return path if path in TITLES else None


def sound_url(ip_address: str, port: int | None, path: str, loop: bool = True) -> str:
    """
    Return the address a device plays a sound from.

    :param ip_address: The address of the server's web port, as the device reaches it.
    :param port: The server's web port.
    :param path: The sound's path.
    :param loop: Whether the sound plays over and over (False plays it once, to preview it).
    """
    return f"http://{ip_address}:{port}{AUDIO_PATH}{path}{'' if loop else '?loop=0'}"


def categories_menu() -> dict[str, Any]:
    """Return My Music > Sounds & Effects: one row for each category."""
    items = [
        {
            "text": title,
            "actions": {
                "go": {"cmd": ["masounds", "items"], "params": {"menu": 1, "category": key}}
            },
        }
        for key, (title, _sounds) in CATEGORIES.items()
    ]
    return {"count": len(items), "offset": 0, "item_loop": items}


def sounds_menu(category: str) -> dict[str, Any]:
    """
    Return the sounds of a category; choosing one plays it in a loop.

    :param category: The key of the category.
    """
    _title, sounds = CATEGORIES.get(category, ("", ()))
    play = {"player": 0, "cmd": ["masounds", "play"], "nextWindow": "nowPlaying"}
    items = [
        {
            "text": title,
            "style": "itemplay",
            "nextWindow": "nowPlaying",
            "actions": {
                "go": {**play, "params": {"path": path}},
                "play": {**play, "params": {"path": path}},
            },
        }
        for path, title in sounds
    ]
    return {"count": len(items), "offset": 0, "item_loop": items}


async def fetch(mass: MusicAssistant, path: str) -> bytes:
    """
    Return the content of a sound file, fetched from the sounds server the first time and kept in the cache.

    :param mass: The Music Assistant instance.
    :param path: The sound's path; it must be one of TITLES.
    :raises KeyError: When the path is not one of the sounds.
    :raises aiohttp.ClientError: When the sounds server could not be reached or did not send the file.
    """
    if path not in TITLES:
        raise KeyError(path)
    file = Path(mass.cache_path) / CACHE_FOLDER / path
    if content := await asyncio.to_thread(_read, file):
        return content
    async with _locks.setdefault(path, asyncio.Lock()):
        # another request may have fetched it while this one waited
        if content := await asyncio.to_thread(_read, file):
            return content
        LOGGER.info("Fetching the sound %s from %s", path, SOUNDS_HOST)
        async with mass.http_session.get(
            f"{SOUNDS_HOST}/{path}", timeout=aiohttp.ClientTimeout(FETCH_TIMEOUT_SECONDS)
        ) as reply:
            reply.raise_for_status()
            content = await read_limited(reply, MAX_FILE_BYTES)
        if not content:
            raise aiohttp.ClientPayloadError(f"the sound {path} is empty")
        await asyncio.to_thread(_write, file, content)
        return content


async def read_limited(reply: aiohttp.ClientResponse, limit: int) -> bytes:
    """
    Return the whole body of a reply.

    :param reply: The reply.
    :param limit: The most bytes it may have.
    :raises aiohttp.ClientPayloadError: When the body is larger.
    """
    content = bytearray()
    async for chunk in reply.content.iter_chunked(64 * 1024):
        content += chunk
        if len(content) > limit:
            raise aiohttp.ClientPayloadError(f"{reply.url} is larger than {limit} bytes")
    return bytes(content)


def is_sound_url(url: str) -> bool:
    """
    Return whether a url is that of a sound of Sounds & Effects.

    :param url: The url a device plays.
    """
    return AUDIO_PATH in url


def loopable(content: bytes) -> bytes:
    """
    Return an MP3 file without its tags, so that it can be played over and over as one stream.

    :param content: The MP3 file.
    """
    if content[:3] == b"ID3" and len(content) >= 10:
        size = (content[6] << 21) | (content[7] << 14) | (content[8] << 7) | content[9]
        footer = 10 if content[5] & 0x10 else 0
        content = content[10 + size + footer :]
    if len(content) >= 128 and content[-128:-125] == b"TAG":
        content = content[:-128]
    return content


def routes(
    mass: MusicAssistant,
) -> dict[str, Callable[[web.Request], Awaitable[web.StreamResponse]]]:
    """Return the web route the devices fetch the sounds from."""

    async def serve(request: web.Request) -> web.StreamResponse:
        path = request.match_info["path"]
        if path not in TITLES:
            raise web.HTTPNotFound
        try:
            content = loopable(await fetch(mass, path))
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            LOGGER.warning("Could not get the sound %s: %s", path, err)
            raise web.HTTPBadGateway from err
        if not content:
            # nothing left to play once the tags are taken off: the loop below would never wait
            LOGGER.warning("The sound %s holds no audio", path)
            raise web.HTTPBadGateway
        response = web.StreamResponse(
            headers={
                "Content-Type": "audio/mpeg",
                "Cache-Control": "no-store",
                "icy-name": TITLES[path],
            }
        )
        await response.prepare(request)
        # the device reads the stream as it plays, so each write waits until it has room for more
        deadline = time.monotonic() + MAX_LOOP_SECONDS
        try:
            while True:
                await response.write(content)
                if request.query.get("loop") == "0" or time.monotonic() > deadline:
                    break
        except ConnectionError:
            # the device stopped the sound
            pass
        return response

    return {f"{AUDIO_PATH}{{path:.+}}": serve}


def _read(file: Path) -> bytes | None:
    try:
        return file.read_bytes()
    except OSError:
        return None


def _write(file: Path, content: bytes) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    partial = file.with_suffix(".part")
    partial.write_bytes(content)
    partial.replace(file)
