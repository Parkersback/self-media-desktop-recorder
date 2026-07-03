# Contributing

欢迎提交 issue、建议和 pull request。

## 本地开发

```powershell
cd .\desktop-recorder
python -m pip install -r .\requirements.txt
python .\recorder.py
```

## 打包测试

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop-recorder\build-windows.ps1
```

## 提交前检查

```powershell
python -m py_compile .\desktop-recorder\recorder.py
```

请不要提交本地录制素材、`dist/`、`build/` 或包含个人隐私的截图。
