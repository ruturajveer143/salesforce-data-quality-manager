# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ['app/native_host.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=['app.core.config', 'app.core.security'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'fastapi', 'uvicorn', 'starlette', 'pydantic', 'pydantic_core',
        'sqlalchemy', 'httpx', 'httpcore', 'cryptography',
        'rapidfuzz', 'jellyfish', 'phonenumbers',
        'pandas', 'numpy', 'matplotlib', 'scipy', 'tkinter',
        'unittest', 'pydoc', 'doctest',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='SalesforceDataQualityManager-NativeHost',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
