"""Transparent Windows overlay and animation loop."""
import ctypes
import math
import random
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from queue import Empty, Queue

from PIL import Image, ImageSequence, ImageTk

from process_lock import InstanceRunning, instance_lock
from settings_store import DATA_DIR, refresh

from . import ENDPOINT
from .endpoint import serve
from .preferences import load

ASSETS = Path(__file__).with_name('assets')
TRANSPARENT = '#ff00fe'
WIDTH, HEIGHT = 342, 360
SEAT_Y = 169
WATCH_ORIGIN = (WIDTH // 2, 61)
PANEL_COLOR = '#141316'


class PetWindow:
    def __init__(self, root, commands):
        self.root, self.commands = root, commands
        layout = load()
        self.panel_y = SEAT_Y + layout['panel_offset_y']
        self.window_height = HEIGHT + max(0, layout['panel_offset_y'])
        root.title('Ada Pet')
        root.overrideredirect(True)
        root.wm_attributes('-topmost', True, '-transparentcolor', TRANSPARENT, '-toolwindow', True)
        x = max(0, root.winfo_screenwidth() - WIDTH - 28)
        y = max(0, root.winfo_screenheight() - self.window_height - 56)
        root.geometry(f'{WIDTH}x{self.window_height}+{x}+{y}')
        self.position = (float(x), float(y))
        self.target = self.position
        self.press = None
        self.dragging = False
        self.moving = False
        self.drag_anchor = (layout['anchor_x'], layout['anchor_y'])
        self.clips = {name: self.load_clip(name, layout[name]) for name in ('idle', 'work', 'blink', 'float')}
        self.clips['click'] = (self.clips['blink'] if layout['click'] == layout['blink']
                               else self.load_clip('blink', layout['click']))
        self.watch_frames = self.load_watch_frames(layout['watch'])
        self.watch_origin_y = round(WATCH_ORIGIN[1] * next(iter(self.watch_frames.values())).height() / (SEAT_Y - 1))
        self.animation = 'idle'
        self.animation_until = None
        self.text_until = None
        self.frame = 0
        now = time.monotonic()
        self.next_frame = now
        self.next_watch = now + random.uniform(15, 55)
        self.height = 9.0
        self.width = 104.0
        self.text = ''
        self.expanded_height = 9
        self.canvas = tk.Canvas(root, width=WIDTH, height=self.window_height, bg=TRANSPARENT, highlightthickness=0)
        self.canvas.pack()
        self.panel = self.canvas.create_polygon(0, 0, 0, 0, smooth=True, fill=PANEL_COLOR)
        self.caption = self.canvas.create_text(20, self.panel_y + 14, anchor='nw', width=WIDTH - 40,
                                               font=('Segoe UI', 11), fill='#f5f1ed', state='hidden')
        self.sprite = self.canvas.create_image(WIDTH // 2, 0, anchor='n', tags=('pet',))
        self.canvas.tag_bind('pet', '<ButtonPress-1>', self.on_press)
        self.canvas.bind('<B1-Motion>', self.on_motion)
        self.canvas.bind('<ButtonRelease-1>', self.on_release)
        root.update_idletasks()
        user32 = ctypes.windll.user32
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        self.hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        self.set_window_pos = user32.SetWindowPos
        self.set_window_pos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, wintypes.UINT]
        self.last_position = (x, y)
        self.tick()

    @staticmethod
    def load_clip(name, height):
        with Image.open(ASSETS / f'{name}.gif') as clip:
            return [(ImageTk.PhotoImage(frame),
                     max(.03, source.info.get('duration', 100) / 1000))
                    for source in ImageSequence.Iterator(clip)
                     for frame in (PetWindow.prepare_frame(source.convert('RGBA'), height),)]

    @staticmethod
    def load_watch_frames(height):
        frames = {}
        for path in (ASSETS / 'watch').glob('*.png'):
            angle = int(path.stem)
            with Image.open(path) as source:
                frame = source.convert('RGBA')
            # Keep the common margins so switching angles does not shift the sprite.
            frame = PetWindow.prepare_frame(frame.crop((0, 24, frame.width, 361)), height)
            frames[angle] = ImageTk.PhotoImage(frame)
        return frames

    @staticmethod
    def prepare_frame(frame, height):
        scale = min(330 / frame.width, height / frame.height)
        size = (max(1, round(frame.width * scale)), max(1, round(frame.height * scale)))
        if size != frame.size:
            frame = frame.resize(size, Image.Resampling.LANCZOS)
        # Win32 color-key transparency cannot represent partially transparent pixels.
        # Avoid blending sprite edges with the canvas key color before Tk paints them.
        alpha = frame.getchannel('A')
        histogram = alpha.histogram()
        if histogram[0] + histogram[255] != frame.width * frame.height:
            frame.putalpha(alpha.point(lambda value: 255 if value >= 128 else 0))
        return frame

    def on_press(self, event):
        self.press = (event.x_root, event.y_root)
        self.canvas.grab_set()

    def on_motion(self, event):
        if self.press is None:
            return
        if not self.dragging and max(abs(event.x_root - self.press[0]), abs(event.y_root - self.press[1])) >= 5:
            self.dragging = True
            self.select('float')
        if self.dragging:
            self.moving = True
            self.target = (event.x_root - self.drag_anchor[0], event.y_root - self.drag_anchor[1])

    def on_release(self, event):
        if self.press is None:
            return
        self.on_motion(event)
        self.canvas.grab_release()
        self.press = None
        if self.dragging:
            self.dragging = False
            self.select('idle')
        else:
            self.select('blink', .62)

    def select(self, name, seconds=None):
        now = time.monotonic()
        self.animation = name
        self.animation_until = now + seconds if seconds else None
        self.frame = 0
        self.next_frame = now
        if name == 'idle':
            self.next_watch = now + random.uniform(15, 55)

    def update_panel(self):
        target_height = self.expanded_height if self.text else 9
        target_width = WIDTH - 12 if self.text else 104
        self.width += (target_width - self.width) * .19
        self.height += (target_height - self.height) * .19
        self.canvas.itemconfigure(self.caption, state='normal' if self.text and
                                  abs(self.height - target_height) < 3 and abs(self.width - target_width) < 6 else 'hidden')
        left, right = (WIDTH - self.width) / 2, (WIDTH + self.width) / 2
        top, bottom = self.panel_y, self.panel_y + self.height
        r = min(13, self.height / 2)
        self.canvas.coords(self.panel, left+r, top, right-r, top, right, top, right, top+r,
                           right, bottom-r, right, bottom, right-r, bottom, left+r, bottom,
                           left, bottom, left, bottom-r, left, top+r, left, top, left+r, top)

    def set_text(self, text):
        self.text = ' '.join(text.split())
        if not self.text:
            return
        self.canvas.itemconfigure(self.caption, text=self.text, state='normal')
        for size in range(11, 5, -1):
            self.canvas.itemconfigure(self.caption, font=('Segoe UI', size))
            bounds = self.canvas.bbox(self.caption)
            self.expanded_height = bounds[3] - self.panel_y + 14
            if self.expanded_height <= self.window_height - self.panel_y - 4:
                break

    def watch_frame(self):
        px, py = self.root.winfo_pointerxy()
        x, y = self.last_position
        dx, dy = px - x - WATCH_ORIGIN[0], py - y - self.watch_origin_y
        angle = math.degrees(math.atan2(dx, -dy)) % 360 if dx or dy else 0
        nearest = min(self.watch_frames, key=lambda frame_angle: abs((frame_angle - angle + 180) % 360 - 180))
        return self.watch_frames[nearest]

    def tick(self):
        now = time.monotonic()
        while True:
            try:
                command = self.commands.get_nowait()
            except Empty:
                break
            if command is None:
                self.root.destroy()
                return
            shared_duration = command.get('duration_ms')
            if 'animation' in command and not self.dragging:
                duration = command.get('animation_duration_ms', shared_duration)
                default = {'click': .62, 'blink': .62, 'watch': 5}.get(command['animation'])
                self.select(command['animation'], duration / 1000 if duration is not None else default)
            if 'text' in command:
                duration = command.get('text_duration_ms', shared_duration)
                self.set_text(command['text'])
                self.text_until = now + duration / 1000 if duration else None
        if self.text_until is not None and now >= self.text_until:
            self.text, self.text_until = '', None
        if self.animation_until is not None and now >= self.animation_until:
            self.select('idle')
        if self.animation == 'idle' and now >= self.next_watch and self.press is None:
            self.select('watch', random.uniform(3, 7))
        if self.moving:
            if self.dragging:
                px, py = self.root.winfo_pointerxy()
                self.target = (px - self.drag_anchor[0], py - self.drag_anchor[1])
            self.position = tuple(goal if abs(goal - current) < .6 else current + (goal - current) * .25
                                  for current, goal in zip(self.position, self.target))
            self.moving = self.dragging or self.position != self.target
            position = tuple(round(value) for value in self.position)
            if position != self.last_position:
                self.set_window_pos(self.hwnd, None, *position, 0, 0, 0x0015)
                self.last_position = position
        if self.animation == 'watch':
            self.canvas.itemconfigure(self.sprite, image=self.watch_frame())
        elif now >= self.next_frame:
            clip = self.clips[self.animation]
            frame, delay = clip[self.frame]
            self.canvas.itemconfigure(self.sprite, image=frame)
            self.next_frame = now + delay
            self.frame = (self.frame + 1) % len(clip)
        self.update_panel()
        self.root.after(16 if self.moving or self.animation == 'watch' else 32, self.tick)


def run(parent_pid):
    try:
        with instance_lock(DATA_DIR / 'pet.lock'):
            run_window(parent_pid)
    except InstanceRunning:
        return


def run_window(parent_pid):
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    parent = kernel.OpenProcess(0x00100000, False, parent_pid)
    if not parent:
        return
    try:
        config = refresh()
        if not config['modules'].get('pet'):
            return
        root = tk.Tk()
        root.withdraw()
        commands = Queue(maxsize=32)
        PetWindow(root, commands)
        server = serve(commands, config['settings']['PET_PORT'])
        try:
            def watch_parent():
                if kernel.WaitForSingleObject(parent, 0) == 258:
                    root.after(1000, watch_parent)
                else:
                    root.destroy()

            root.deiconify()
            watch_parent()
            root.mainloop()
        finally:
            server.shutdown()
            server.server_close()
            ENDPOINT.unlink(missing_ok=True)
    finally:
        kernel.CloseHandle(parent)
