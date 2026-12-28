# Third-party components

The portable Windows build contains Microsoft .NET, Windows Desktop and WebView2 SDK components. Their license and notice files are under `licenses/`. The installed WebView2 browser runtime is provided separately by Microsoft.

The packaged [Windows Python distribution](https://www.python.org/downloads/release/python-31411/) is under `runtime/` with its license. [NumPy](https://pypi.org/project/numpy/2.6.0/) and [Pillow](https://pypi.org/project/pillow/13.0.0/) include their notices and third-party terms in the respective `.dist-info/licenses` directories under `runtime/Lib/site-packages`. The build verifies the pinned archives before extraction.

The project license applies to the project's source. Components retain their original licenses. Game installations and their assets are separate from these tools.
