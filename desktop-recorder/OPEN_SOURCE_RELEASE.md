# 开源与 Windows 分发说明

## 其他 Windows 电脑能不能用

可以，但有两种模式：

1. 源码模式：用户电脑需要安装 Python 3.11+、FFmpeg，然后运行 `pip install -r requirements.txt`。
2. 普通用户模式：开发者运行 `build-windows.ps1` 打包，给用户发送 `dist/SelfMediaRecorder/` 整个文件夹。

普通用户模式更适合 GitHub Release，因为用户不需要自己配置 Python 环境。

## 打包命令

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop-recorder\build-windows.ps1
```

打包产物在：

```text
dist/SelfMediaRecorder/
```

发布时要发送整个文件夹，不要只发送 `SelfMediaRecorder.exe`，因为 FFmpeg、ffprobe 和依赖文件会放在同一个目录里。

## 系统声音说明

麦克风录制使用 FFmpeg DirectShow。

系统声音回采依赖 Windows 上可用的输入设备，例如：

- 立体声混音
- Stereo Mix
- What U Hear
- 虚拟声卡 / CABLE Output

如果用户电脑没有这些设备，软件仍然可以录屏、录摄像头、录麦克风并生成最终 `项目名.mp4`，但系统声音电平和系统声音混入最终视频会不可用。这个限制需要在 GitHub README 中明确写出。

## GitHub 上传建议

- 不要上传 `recordings/` 里的录制素材。
- 不要上传 `dist/` 和 `build/`，除非是在 GitHub Release 里发布打包结果。
- 正式开源前需要选择许可证。常见选择是 MIT 或 Apache-2.0；当前项目尚未自动写入许可证，避免替项目所有者擅自决定授权边界。
