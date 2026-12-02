import os
import sys
import asyncio
import threading
import collections
import traceback

from kivy.app import App
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
_buf = collections.deque(maxlen=500)
_loop = None
_thread = None
_bot = None


class Sink:
    def write(self, s):
        if s:
            for line in s.splitlines():
                if line.strip():
                    _buf.append(line.rstrip())
        return len(s)

    def flush(self):
        pass


class Root(BoxLayout):
    def __init__(self, **kw):
        super().__init__(orientation="vertical", padding=8, spacing=8, **kw)

        self.sid = TextInput(hint_text="sessionid (blank = resume saved)",
                             multiline=False, size_hint_y=None, height="44dp")
        self.add_widget(self.sid)

        row = BoxLayout(size_hint_y=None, height="48dp", spacing=8)
        b1 = Button(text="Start")
        b1.bind(on_release=self.start)
        b2 = Button(text="Stop")
        b2.bind(on_release=self.stop)
        row.add_widget(b1)
        row.add_widget(b2)
        self.add_widget(row)

        self.scroll = ScrollView()
        self.log = Label(text="", size_hint_y=None, halign="left", valign="top",
                         font_size="12sp")
        self.log.bind(texture_size=lambda w, v: setattr(w, "height", v[1]))
        self.log.bind(width=lambda w, v: setattr(w, "text_size", (v, None)))
        self.scroll.add_widget(self.log)
        self.add_widget(self.scroll)

        Clock.schedule_interval(self.paint, 0.5)

    def paint(self, _dt):
        text = "\n".join(list(_buf)[-200:])
        if text != self.log.text:
            self.log.text = text
            self.scroll.scroll_y = 0

    def start(self, *_):
        global _thread
        if _thread and _thread.is_alive():
            _buf.append("already running")
            return
        _thread = threading.Thread(target=self.run_bot,
                                   args=(self.sid.text.strip(),), daemon=True)
        _thread.start()

    def stop(self, *_):
        if _loop is not None and _bot is not None and _bot.STOP is not None:
            _loop.call_soon_threadsafe(_bot.STOP.set)
            _buf.append("stopping")

    def run_bot(self, sid):
        global _loop, _bot
        data = App.get_running_app().user_data_dir
        os.makedirs(data, exist_ok=True)
        os.environ.update({
            "IG_SESSION_DIR": os.path.join(data, "ig_sessions"),
            "IG_OWNERS_FILE": os.path.join(data, "ig_owners.json"),
            "IG_RAPID_FILE": os.path.join(data, "ig_rapid.json"),
            "IG_REACT_FILE": os.path.join(data, "ig_react.json"),
            "IG_FLAGS_FILE": os.path.join(data, "ig_flags.json"),
            "QUIET": "1",
            "FAST": "1",
            "UNSEND_LOGIN": "1",
        })
        if sid:
            os.environ["IG_SESSIONID"] = sid
        os.chdir(data)
        if CODE_DIR not in sys.path:
            sys.path.insert(0, CODE_DIR)

        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = Sink()
        try:
            import ig_swipe_bot as bot
            _bot = bot
            _loop = asyncio.new_event_loop()
            asyncio.set_event_loop(_loop)
            _loop.run_until_complete(bot.main())
        except Exception:
            _buf.append(traceback.format_exc())
        finally:
            sys.stdout, sys.stderr = old_out, old_err
            _buf.append("stopped")


class BotApp(App):
    def build(self):
        return Root()


if __name__ == "__main__":
    BotApp().run()