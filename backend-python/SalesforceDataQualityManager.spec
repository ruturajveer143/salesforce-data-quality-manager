# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('app', 'app')]
binaries = []
hiddenimports = [
    'uvicorn',
    'uvicorn.loops',
    'uvicorn.loops.auto',
    'uvicorn.loops.asyncio',
    'uvicorn.protocols',
    'uvicorn.protocols.http',
    'uvicorn.protocols.http.auto',
    'uvicorn.protocols.http.h11_impl',
    'uvicorn.protocols.http.httptools_impl',
    'uvicorn.protocols.websockets',
    'uvicorn.protocols.websockets.auto',
    'uvicorn.lifespan',
    'uvicorn.lifespan.on',
    'httpx',
    'httpcore',
    'sqlalchemy.dialects.sqlite',
    'cryptography',
    'cryptography.hazmat.primitives.ciphers.aead',
    'rapidfuzz',
    'jellyfish',
    'phonenumbers',
    'fastapi',
    'starlette',
    'pydantic',
    'pydantic_core',
    'app.core.lifecycle',
    'app.tray',
    'app.scanning',
    'app.scanning.dpapi_crypto',
    'app.scanning.workspace',
    'app.scanning.api_limit_guard',
    'app.scanning.salesforce_retriever',
    'app.scanning.scalable_engine',
    'app.scanning.mp_workers',
    'app.scanning.job_manager'
]

for pkg in ['uvicorn', 'httpx', 'httpcore', 'rapidfuzz', 'jellyfish', 'phonenumbers', 'sqlalchemy']:
    d, b, h = collect_all(pkg)
    datas.extend(d)
    binaries.extend(b)
    hiddenimports.extend(h)

a = Analysis(
    ['app/main.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['pandas', 'numpy', 'matplotlib', 'scipy', 'tkinter'],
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
    name='SalesforceDataQualityManager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=r'..\dist\SalesforceDataQualityManager\SalesforceDataQualityManager.ico',
)
