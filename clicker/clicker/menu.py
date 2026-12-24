"""The settings menu, drawn over the picture when someone presses C.

The menu is a stack of screens, each a list of items. Up/down choose an item,
left/right change a value, Enter picks and Esc goes back. It's meant for
whoever looks after the box, not the viewer: the IR remote only reaches it if
a button is mapped to "menu".

Screens build their items fresh each time they're shown, so labels like
"Volume levelling: On" stay current. The player draws the menu with mpv's
osd-overlay command, as ASS subtitle markup.
"""

import os
import shutil
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from . import __version__
from .channels import count_channels, find_channel_folders, list_subdirs

# Drawing area; mpv scales it to the screen.
RES_X, RES_Y = 1280, 720
VISIBLE_ROWS = 10
HINT = "↑ ↓ choose    ← → change    Enter select    Esc back    C close"


@dataclass
class Item:
    label: str
    select: Optional[Callable[[], None]] = None
    adjust: Optional[Callable[[int], None]] = None


@dataclass
class Screen:
    title: str
    build: Callable[[], List[Item]]
    index: int = 0
    items: List[Item] = field(default_factory=list)

    def refresh(self) -> None:
        self.items = self.build()
        if self.items:
            self.index = max(0, min(self.index, len(self.items) - 1))


class Menu:
    def __init__(self, root: Screen):
        self.stack: List[Screen] = []
        self.status = ""
        self.closed = False
        self.push(root)

    @property
    def screen(self) -> Screen:
        return self.stack[-1]

    def push(self, screen: Screen) -> None:
        self.status = ""
        screen.refresh()
        self.stack.append(screen)

    def replace(self, screen: Screen) -> None:
        self.stack.pop()
        self.push(screen)

    def back(self) -> None:
        self.stack.pop()
        self.status = ""
        if self.stack:
            self.screen.refresh()
        else:
            self.closed = True

    def close(self) -> None:
        self.closed = True

    def move(self, step: int) -> None:
        n = len(self.screen.items)
        if n:
            self.screen.index = (self.screen.index + step) % n

    def adjust(self, step: int) -> None:
        item = self._item()
        if item is not None and item.adjust is not None:
            item.adjust(step)
            self._refresh_if_open()

    def select(self) -> None:
        item = self._item()
        if item is None:
            return
        screen = self.screen
        if item.select is not None:
            item.select()
        elif item.adjust is not None:
            item.adjust(1)
        if not self.closed and self.stack and self.screen is screen:
            screen.refresh()

    def _item(self) -> Optional[Item]:
        s = self.screen
        return s.items[s.index] if s.items else None

    def _refresh_if_open(self) -> None:
        if not self.closed and self.stack:
            self.screen.refresh()

    # ----- drawing -----------------------------------------------------------------

    def render(self, accent: str = "#4CFF4C") -> str:
        """ASS events for mpv's osd-overlay."""
        s = self.screen
        hi = ass_color(accent)
        out = [
            # Dim the whole picture.
            r"{\an7\pos(0,0)\bord0\shad0\1c&H000000&\1a&H40&\p1}m 0 0 l %d 0 %d %d 0 %d{\p0}"
            % (RES_X, RES_X, RES_Y, RES_Y),
            r"{\an7\pos(80,40)\fs46\b1\bord0\shad0\1c&HFFFFFF&}" + ass_escape(shorten(s.title, 48)),
        ]
        first = max(0, min(s.index - VISIBLE_ROWS // 2, len(s.items) - VISIBLE_ROWS))
        rows = s.items[first:first + VISIBLE_ROWS]
        y = 120
        if first > 0:
            out.append(r"{\an7\pos(80,%d)\fs26\bord0\shad0\1c&H999999&}▲" % (y - 26))
        for i, item in enumerate(rows, start=first):
            chosen = i == s.index
            color = hi if chosen else "&HDDDDDD&"
            mark = "▶ " if chosen else "    "
            out.append(r"{\an7\pos(80,%d)\fs36\bord0\shad0\1c%s}%s%s"
                       % (y, color, mark, ass_escape(shorten(item.label, 58))))
            y += 50
        if first + VISIBLE_ROWS < len(s.items):
            out.append(r"{\an7\pos(80,%d)\fs26\bord0\shad0\1c&H999999&}▼" % y)
        footer = self.status or HINT
        color = hi if self.status else "&H999999&"
        out.append(r"{\an1\pos(80,690)\fs28\bord0\shad0\1c%s}%s" % (color, ass_escape(footer)))
        return "\n".join(out)


def ass_escape(text: str) -> str:
    """Make text safe to show as-is in ASS markup."""
    return (text.replace("\\", "\\\ufeff")
                .replace("{", "\\{")
                .replace("}", "\\}")
                .replace("\n", "\\N"))


def ass_color(hex_rgb: str) -> str:
    """'#RRGGBB' -> ASS '&HBBGGRR&'."""
    h = hex_rgb.lstrip("#")
    if len(h) != 6:
        return "&HFFFFFF&"
    return "&H%s%s%s&" % (h[4:6], h[2:4], h[0:2])


def shorten(text: str, limit: int) -> str:
    """Keep the end of long paths, where the interesting part is."""
    return text if len(text) <= limit else "…" + text[-(limit - 1):]


def plural(n: int, word: str) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def local_addresses() -> List[str]:
    """This box's IP address(es), for finding it on the network."""
    addrs = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))  # picks the outgoing interface; sends nothing
            addrs.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    return [a for a in addrs if not a.startswith("127.")] or ["not connected"]


# ----- the screens ----------------------------------------------------------------


def build_settings_menu(player) -> Menu:
    """The menu for a Player. Uses only the player's public methods."""
    menu: Menu

    def main_items() -> List[Item]:
        cur = player.current
        items = [
            Item(folders_label(), select=lambda: menu.push(folders_screen())),
            Item("Look for new channels", select=rescan),
        ]
        if cur is not None:
            items.append(Item("Start channel %s over from the beginning" % cur.label,
                              select=lambda: menu.push(confirm_screen(
                                  "Start channel %s over?" % cur.label,
                                  "Yes, start it over",
                                  lambda: done(player.reset_channel(cur))))))
        items += [
            Item("Start every channel over from the beginning",
                 select=lambda: menu.push(confirm_screen(
                     "Start every channel over?", "Yes, start them all over",
                     lambda: done(player.reset_all_channels())))),
            Item("Volume levelling:  " + ("On" if player.cfg.normalize_audio else "Off"),
                 adjust=lambda _step: player.set_normalize_audio(not player.cfg.normalize_audio)),
            Item("About this box", select=lambda: menu.push(about_screen())),
            Item("Restart the player",
                 select=lambda: menu.push(confirm_screen(
                     "Restart the player?", "Yes, restart it", player.restart))),
            Item("Close", select=lambda: menu.close()),
        ]
        return items

    def done(message: str) -> None:
        menu.back()
        menu.status = message

    def rescan() -> None:
        menu.status = "Found " + plural(player.rescan(), "channel")

    def confirm_screen(title: str, yes: str, action: Callable[[], None]) -> Screen:
        # "No" comes first, so a stray Enter does nothing.
        return Screen(title, lambda: [Item("No, go back", select=menu.back),
                                      Item(yes, select=action)])

    def folders_label() -> str:
        dirs = player.channels_dirs
        if len(dirs) == 1:
            return "Channels folder:  " + shorten(str(dirs[0]), 34)
        return "Channels folders:  %s + %d more" % (shorten(str(dirs[0]), 26), len(dirs) - 1)

    def in_use(path: Path) -> bool:
        return any(_same(path, d) or path == d for d in player.channels_dirs)

    def folders_screen() -> Screen:
        # The folders in use (ticked) first, then others found on the drives.
        def items() -> List[Item]:
            dirs = player.channels_dirs
            roots = [Path(d) for d in player.cfg.media_search_dirs]
            roots += [Path(player.default_channels_dir)] + dirs
            found = dict(find_channel_folders(roots))
            out = []
            for d in dirs:
                n = next((v for k, v in found.items() if _same(k, d)), count_channels(d))
                state = plural(n, "channel") if d.is_dir() else "not there now"
                out.append(Item("✓ %s  (%s)" % (d, state),
                                select=lambda p=d: menu.push(used_folder_screen(p))))
            for path, n in sorted(found.items(), key=lambda kv: str(kv[0])):
                if not in_use(path):
                    out.append(Item("%s  (%s)" % (path, plural(n, "channel")),
                                    select=lambda p=path: offer(p)))
            out.append(Item("Browse for another folder…",
                            select=lambda: menu.push(browse_screen(_start_dir(dirs[0])))))
            return out
        return Screen("Channels folders", items)

    def used_folder_screen(path: Path) -> Screen:
        def items() -> List[Item]:
            if len(player.channels_dirs) < 2:
                return [Item("This is the only channels folder."),
                        Item("To play from more, pick another folder"),
                        Item("and choose \"Add its channels\"."),
                        Item("Back", select=menu.back)]
            return [Item("No, go back", select=menu.back),
                    Item("Stop playing from this folder",
                         select=lambda: done(player.remove_channels_dir(path))),
                    Item("Play only from this folder",
                         select=lambda: player.change_channels_dir(path))]
        return Screen(str(path), items)

    def offer(path: Path) -> None:
        if count_channels(path) == 0:
            menu.status = "No numbered channel folders (1, 2, 3 …) in there"
            return
        if in_use(path):
            menu.status = "Already playing from that folder"
            return
        n = count_channels(path)

        def items() -> List[Item]:
            return [Item("Add its channels to the ones I have", select=lambda: added(path)),
                    Item("Play only from this folder",
                         select=lambda: player.change_channels_dir(path)),
                    Item("Back", select=menu.back)]
        menu.push(Screen("%s  (%s)" % (shorten(str(path), 40), plural(n, "channel")), items))

    def added(path: Path) -> None:
        message = player.add_channels_dir(path)
        # Back to the list of folders, now with this one ticked.
        while len(menu.stack) > 1 and menu.screen.title != "Channels folders":
            menu.back()
        menu.status = message

    def browse_screen(path: Path) -> Screen:
        def items() -> List[Item]:
            n = count_channels(path)
            out = [Item("Use this folder  (%s)" % plural(n, "channel"),
                        select=lambda: offer(path))]
            if path.parent != path:
                out.append(Item("⬑ Up to " + str(path.parent),
                                select=lambda: menu.replace(browse_screen(path.parent))))
            try:
                subdirs = list_subdirs(path)
            except OSError as e:
                menu.status = "Can't read this folder (%s)" % (e.strerror or e)
                subdirs = []
            for sub in subdirs:
                out.append(Item(sub.name + "/", select=lambda s=sub: menu.replace(browse_screen(s))))
            return out
        return Screen(str(path), items)

    def about_screen() -> Screen:
        def items() -> List[Item]:
            lines = ["Network address:  " + ", ".join(local_addresses()),
                     "Name:  " + socket.gethostname()]
            for root in player.channels_dirs:
                try:
                    space = "%.1f GB free" % (shutil.disk_usage(str(root)).free / 1e9)
                except OSError:
                    space = "not there now"
                lines.append("Channels folder:  %s  (%s)" % (shorten(str(root), 34), space))
            lines += ["Channels:  %d" % len(player.channels.scan()),
                      "clicker version %s" % __version__]
            return [Item(line) for line in lines] + [Item("Back", select=menu.back)]
        return Screen("About this box", items)

    menu = Menu(Screen("Settings", main_items))
    return menu


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _start_dir(here: Path) -> Path:
    """Where Browse starts: the folder holding the current channels folder."""
    try:
        here = here.expanduser().resolve()
    except OSError:
        pass
    return here.parent if here.parent.is_dir() else Path("/")
