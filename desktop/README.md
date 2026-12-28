# MapForge desktop for Windows

Extract the entire Windows x64 ZIP to a writable folder and run **MapForge.exe**. The ZIP includes the local service, UI, .NET runtime, Python, NumPy and Pillow. Windows needs Microsoft Edge WebView2 Runtime. The Windows builds contain no game files. Set game folders and external tools for the importers you want in Settings.

The app can use an existing checkout with `MapForge.exe --root "D:\Projects\NicJK-MapForge"`. Choose only a project you trust. Your `config.local.json` Python setting takes priority. A source build with no bundled interpreter uses Python on PATH. The original batch launcher is still available.

The window connects to an existing local service or starts one on the configured loopback port. Closing an idle window releases a service it owns. A running job or pending timer keeps the window minimized. If a paused or running job remains on disk without a live service, opening the queue will offer the original MapForge interruption and Retry workflow. Choose No to leave the queue untouched.

## Build and test

On Windows x64, install PowerShell 7, Git, Python 3.11 or newer and the .NET 10 SDK. From the repository root run

```powershell
python -m pip install numpy Pillow
python -m unittest discover -s tests
python tools/release_windows.py
```

The build produces `artifacts/MapForge-windows-x64.zip` and its SHA-256 checksum. Use a fresh output directory with `--out` for subsequent builds. The desktop host alone builds with `pwsh -File desktop/Icon.ps1` and `dotnet publish desktop/MapForge.csproj -c Release`. A standalone host still needs a MapForge project.

For an isolated startup check use `MapForge.exe --verify <folder>` with a fresh project containing the mapforge and ui directories, an unused port set in its own config.local.json and no jobs directory.
