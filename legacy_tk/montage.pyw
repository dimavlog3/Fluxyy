"""Запуск видеомонтажа отдельным окном."""
import runpy
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

converter = runpy.run_path(str(Path(__file__).with_name("converter.pyw")))
converter["load_settings"]()
root = converter["TkinterDnD"].Tk() if converter["HAS_DND"] else converter["tk"].Tk()
root.title("Видеомонтаж")
converter["setup_style"](root)
converter["dark_titlebar"](root)

from legacy_tk.video_editor import Editor

editor = Editor(root, root.destroy, converter["ensure_ffmpeg"],
                converter["find_ffmpeg"], converter["probe"],
                converter["SETTINGS"], converter["save_settings"], converter["dark_titlebar"])
editor.exit_button.configure(text="Закрыть")
editor.exit_button.configure(command=editor.close_window)
root.geometry("%dx%d" % editor.win_size)
root.minsize(*editor.min_size)
editor.pack(fill="both", expand=True)
root.mainloop()
