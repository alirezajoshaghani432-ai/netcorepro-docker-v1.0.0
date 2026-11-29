# -*- mode: python ; coding: utf-8 -*-
# ============================================================
# PyInstaller spec - builds a distributable Windows executable
# Build:  pyinstaller scripts/trading_bot.spec
# Output: dist/TehranTradingBot/TehranTradingBot.exe
# ============================================================

block_cipher = None

datas = [
    ("app/dashboard/templates", "app/dashboard/templates"),
    ("app/dashboard/static", "app/dashboard/static"),
    (".env.example", "."),
    ("README.md", "."),
    ("INSTALL.md", "."),
    ("alembic.ini", "."),
]

hiddenimports = [
    "aiohttp",
    "flask",
    "flask_socketio",
    "simple_websocket",
    "sqlalchemy",
    "alembic",
    "cryptography",
    "openpyxl",
    "dotenv",
    "engineio",
    "socketio",
    # app packages (templates referenced dynamically)
    "app.routes.api",
    "app.services.app_factory",
]

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy.tests"],
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TehranTradingBot",
    console=True,          # keep console for logs; dashboard runs in browser
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name="TehranTradingBot",
    upx=False,
)
