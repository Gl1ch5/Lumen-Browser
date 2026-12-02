# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

datas = [
    ('assets', 'assets'),
    ('chrome-extension', 'chrome-extension'),
]
datas += collect_data_files('webview', subdir='lib')
datas += collect_data_files('pythonnet')
datas += collect_data_files('clr_loader')

binaries = []
binaries += collect_dynamic_libs('webview')
binaries += collect_dynamic_libs('pythonnet')
binaries += collect_dynamic_libs('clr_loader')

hiddenimports = [
    'clr',
    'pythonnet',
    'clr_loader',
    'webview',
    'webview.util',
    'sqlite3',
    'cryptography',
    'cryptography.hazmat.primitives.ciphers.aead',
]
hiddenimports += collect_submodules('clr_loader')
hiddenimports += collect_submodules('browser')

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'unittest',
        'pydoc',
        'doctest',
        'matplotlib',
        'numpy',
        'scipy',
        'PIL',
    ],
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='LumenBrowser',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/icon.ico',
    version='installer/browser_version.txt',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='LumenBrowser',
)
