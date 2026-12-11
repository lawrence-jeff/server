"""Tests for the sounds of Lyrion's Sounds & Effects plugin."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self, cast
from unittest.mock import MagicMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from music_assistant.providers.squeezelite import sounds

FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 60


def _id3(body: bytes) -> bytes:
    """Return an ID3v2 tag holding the given bytes."""
    size = len(body)
    syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    return b"ID3\x03\x00\x00" + syncsafe + body


class _Reply:
    """A reply whose body arrives in small chunks, as a large file does."""

    def __init__(self, content: bytes, status: int = 200) -> None:
        self.content = SimpleNamespace(iter_chunked=self._chunks)
        self.status = status
        self.url = "https://example.invalid/file"
        self._body = content

    async def _chunks(self, _size: int) -> AsyncIterator[bytes]:
        for start in range(0, len(self._body), 7):
            yield self._body[start : start + 7]

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise aiohttp.ClientResponseError(MagicMock(), (), status=self.status)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None


def _mass(tmp_path: Path, content: bytes = FRAME, status: int = 200) -> Any:
    mass = MagicMock()
    mass.cache_path = str(tmp_path)
    mass.http_session.get = MagicMock(return_value=_Reply(content, status))
    return mass


def test_the_catalogue_has_the_sounds_of_the_lyrion_sounds_server() -> None:
    """Four categories, as in Slim/Plugin/Sounds/Plugin.pm, with the alarm tones under alarm/."""
    # Lyrion has 88; its Alarm Buzzer is a file of the Lyrion server, not of the sounds server
    assert len(sounds.TITLES) == 87
    assert list(sounds.CATEGORIES) == ["alarms", "musical", "natural", "effects"]
    assert sounds.TITLES["natural/river.mp3"] == "River"
    assert all(path.startswith("alarm/") for path, _ in sounds.CATEGORIES["alarms"][1])


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("loop://natural/river.mp3", "natural/river.mp3"),
        ("natural/river.mp3", "natural/river.mp3"),
        ("loop://../../etc/passwd", None),
        ("library://playlist/3", None),
        ("", None),
        (None, None),
    ],
)
def test_only_the_sounds_of_the_catalogue_are_sounds(
    value: str | None, expected: str | None
) -> None:
    """Anything else, a path outside the catalogue above all, names no sound."""
    assert sounds.sound_path(value) == expected


def test_a_device_fetches_a_sound_from_the_server_web_port() -> None:
    """The path is Lyrion's, so a device sees the same addresses as with Lyrion."""
    assert (
        sounds.sound_url("192.168.0.5", 9000, "alarm/ringtone.mp3")
        == "http://192.168.0.5:9000/plugins/sounds/audio/alarm/ringtone.mp3"
    )


def test_the_menus_list_the_categories_and_their_sounds() -> None:
    """A sound plays when it is chosen, and the device goes to Now Playing."""
    categories = sounds.categories_menu()["item_loop"]
    # sorted by title, as on Lyrion, so the alarm tones come first
    assert [row["text"] for row in categories] == [
        "Alarm Sounds",
        "Musical Sounds",
        "Natural Sounds",
        "Sound Effects",
    ]
    alarm_titles = [row["text"] for row in sounds.sounds_menu("alarms")["item_loop"]]
    assert alarm_titles == sorted(alarm_titles, key=str.casefold)
    rows = sounds.sounds_menu("natural")["item_loop"]
    river = next(row for row in rows if row["text"] == "River")
    assert river["actions"]["go"]["cmd"] == ["masounds", "play"]
    assert river["actions"]["go"]["params"] == {"path": "natural/river.mp3"}
    assert sounds.sounds_menu("nothing")["item_loop"] == []


def test_the_tags_are_taken_off_so_the_file_can_loop() -> None:
    """An ID3v2 tag at the start and an ID3v1 tag at the end would sound as noise between the loops."""
    tagged = _id3(b"x" * 20) + FRAME + b"TAG" + b"\x00" * 125
    assert sounds.loopable(tagged) == FRAME
    assert sounds.loopable(FRAME) == FRAME


async def test_a_sound_is_fetched_once_and_then_read_from_the_cache(tmp_path: Path) -> None:
    """Lyrion's sounds server is asked the first time only."""
    mass = _mass(tmp_path)
    assert await sounds.fetch(mass, "natural/river.mp3") == FRAME
    assert await sounds.fetch(mass, "natural/river.mp3") == FRAME
    mass.http_session.get.assert_called_once()
    assert (
        mass.http_session.get.call_args.args[0]
        == "https://sounds.lms-community.org/natural/river.mp3"
    )
    assert (tmp_path / sounds.CACHE_FOLDER / "natural" / "river.mp3").read_bytes() == FRAME


async def test_a_path_outside_the_catalogue_is_never_fetched(tmp_path: Path) -> None:
    """Only the sounds of the catalogue are asked for."""
    mass = _mass(tmp_path)
    with pytest.raises(KeyError):
        await sounds.fetch(mass, "../secret.mp3")
    mass.http_session.get.assert_not_called()


async def test_a_failed_fetch_keeps_nothing_in_the_cache(tmp_path: Path) -> None:
    """The next request tries again."""
    mass = _mass(tmp_path, status=404)
    with pytest.raises(aiohttp.ClientResponseError):
        await sounds.fetch(mass, "natural/river.mp3")
    assert not (tmp_path / sounds.CACHE_FOLDER / "natural" / "river.mp3").exists()


async def _serve(
    tmp_path: Path, query: str, content: bytes = FRAME, read: int = 0
) -> tuple[int, bytes]:
    app = web.Application()
    for route, handler in sounds.routes(_mass(tmp_path, content)).items():
        app.router.add_get(route, handler)
    async with (
        TestServer(app) as server,
        aiohttp.ClientSession() as session,
        session.get(server.make_url(f"/plugins/sounds/audio/{query}")) as reply,
    ):
        body = await (reply.content.read(read) if read else reply.read())
        return reply.status, body


async def test_the_device_gets_the_sound_in_a_loop(tmp_path: Path) -> None:
    """The stream goes on, the file over and over, until the device stops reading."""
    status, body = await _serve(tmp_path, "natural/river.mp3", read=len(FRAME) * 5)
    assert status == 200
    assert body == FRAME * 5


async def test_loop_0_sends_the_sound_once(tmp_path: Path) -> None:
    """For a single play the stream ends with the file."""
    assert await _serve(tmp_path, "natural/river.mp3?loop=0") == (200, FRAME)


async def test_an_unknown_sound_is_not_found(tmp_path: Path) -> None:
    """The route serves the sounds of the catalogue only."""
    status, _body = await _serve(tmp_path, "natural/nothing.mp3")
    assert status == 404


async def test_a_reply_larger_than_the_limit_is_refused() -> None:
    """A file far larger than a sound is not one, and is not kept."""
    with pytest.raises(aiohttp.ClientPayloadError):
        await sounds.read_limited(cast("Any", _Reply(b"x" * 100)), 50)
    assert await sounds.read_limited(cast("Any", _Reply(b"x" * 50)), 50) == b"x" * 50


async def test_a_file_that_is_only_a_tag_is_not_served(tmp_path: Path) -> None:
    """Nothing is left to loop once the tag is taken off, so the stream is refused."""
    only_tag = b"ID3\x04\x00\x00\x00\x00\x00\x10" + b"\x00" * 16
    status, _body = await _serve(tmp_path, "natural/river.mp3", content=only_tag)
    assert status == 502
