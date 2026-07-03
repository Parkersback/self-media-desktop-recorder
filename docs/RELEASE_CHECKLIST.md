# Release Checklist

## GitHub Release

- [ ] Run `python -m py_compile .\desktop-recorder\recorder.py`
- [ ] Run `powershell -ExecutionPolicy Bypass -File .\desktop-recorder\build-windows.ps1`
- [ ] Zip the complete `dist/SelfMediaRecorder/` folder
- [ ] Generate SHA256 checksum
- [ ] Upload zip to GitHub Release
- [ ] Attach screenshot from `docs/screenshots/main-window.png`
- [ ] Mention system-audio limitations in release notes

## Website

- [ ] Upload the same release zip
- [ ] Upload main screenshot
- [ ] Add short feature list
- [ ] Add system-sound limitation note
- [ ] Link to GitHub repository and license
