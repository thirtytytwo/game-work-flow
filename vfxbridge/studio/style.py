STYLE = """
QWidget { background: #171c24; color: #d8e1e9; font-family: "Inter", "Microsoft YaHei UI", "Segoe UI"; font-size: 13px; }
QMainWindow, QWidget#center { background: #0f151d; }
QWidget#top { background: #151a22; border-bottom: 1px solid #2f3844; }
QLabel { background: transparent; }
QLabel#brand { font: bold 21px "Inter", "Segoe UI"; letter-spacing: 1px; color: #f0f5f7; }
QLabel#muted, QLabel#status { color: #98a7b8; }
QLabel#status { font-size: 12px; }
QLabel#heading { font-weight: 650; font-size: 15px; color: #eef4f8; }
QLabel#filename { font-weight: 650; font-size: 19px; color: #edf5fa; }
QLabel#section { color: #aabccd; font-size: 12px; font-weight: bold; padding-top: 8px; padding-bottom: 3px; }
QLabel#mono { font: 12px "IBM Plex Mono", "Consolas"; color: #adbdce; }
QLabel#engine { color: #8fe3ce; font: bold 11px "Consolas"; }
QLabel#error { color: #ffad9c; }
QPushButton, QToolButton, QComboBox { background: #232b36; border: 1px solid #36414e; border-radius: 5px; padding: 5px 9px; }
QPushButton:hover, QToolButton:hover, QComboBox:hover { background: #303c49; border-color: #597082; }
QPushButton:pressed, QToolButton:pressed { background: #354550; }
QPushButton:checked, QToolButton:checked { background: #223a3c; color: #a8f1db; border-color: #39615d; }
QPushButton:disabled, QToolButton:disabled { color: #65717c; border-color: #2b343e; }
QPushButton#primary, QPushButton#play { background: #92e2c8; color: #10281f; border: 1px solid #9de8d0; font-weight: bold; }
QPushButton#primary:hover, QPushButton#play:hover { background: #b2f2db; }
QPushButton#small { font-size: 12px; padding: 4px 8px; }
QLineEdit, QPlainTextEdit, QTableWidget { background: #111720; border: 1px solid #35404d; border-radius: 4px; padding: 4px 6px; selection-background-color: #315d60; }
QLineEdit { font-family: "Inter", "Microsoft YaHei UI", "Segoe UI"; }
QLineEdit:focus, QPlainTextEdit:focus { border-color: #87cbbd; }
QPlainTextEdit#code { font-family: "IBM Plex Mono", "Consolas", "Microsoft YaHei UI"; }
QListWidget { border: none; outline: 0; background: #171c24; }
QListWidget::item { min-height: 32px; border: 1px solid transparent; border-radius: 4px; padding: 2px 5px; }
QListWidget::item:selected { background: #223935; border-color: #38584f; color: #c4f6e4; }
QListWidget::item:hover:!selected { background: #222b35; }
QFrame#rule { color: #303945; background: #303945; border: 0; }
QScrollArea { border: 0; }
QScrollBar:vertical { border: 0; background: #171c24; width: 7px; }
QScrollBar::handle:vertical { background: #414d5a; min-height: 24px; border-radius: 3px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QSplitter::handle { background: #313946; width: 1px; }
QMenu { border: 1px solid #414c59; padding: 5px; }
QMenu::item { padding: 7px 14px; }
QMenu::item:selected { background: #294039; color: #c7f2e4; }
QToolTip { color:#e4ecef; background:#28343d; border:1px solid #435362; }
"""
