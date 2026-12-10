import subprocess

from PySide6.QtWidgets import QCheckBox


def reveal_output(path):
    subprocess.Popen(f'explorer.exe /select,"{path.absolute()}"')


def reveal_output_checkbox(saved):
    checkbox = QCheckBox("Показать файл после конвертации")
    checkbox.setChecked(bool(saved.get("reveal_file", False)))
    checkbox.setToolTip("При обработке нескольких файлов выделяется последний готовый файл.")
    return checkbox
