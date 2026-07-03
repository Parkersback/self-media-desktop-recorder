# Self Media Desktop Recorder

Windows 桌面录屏工作台，面向教程录制、软件演示、口播内容和后续交给 Codex / AI 剪辑的素材生产。

![Main window](docs/screenshots/main-window.png)

## 主要功能

- 全屏录制、指定窗口录制、区域录制。
- 3-2-1 倒计时后正式开始录制。
- 录制中红色状态点、任务栏 `REC` 标题和红色录制图标提示。
- 摄像头画中画，可在预览中拖动位置、调整大小，并以圆角样式合成进最终视频。
- 麦克风录制、电平显示、人声增强、响度标准化和限幅。
- 系统声音回采支持，带系统声音增强和电平反馈。
- 停止后自动合成一个最终 `项目名.mp4`，成功时默认只保留最终视频。
- 一键复制最终视频路径，方便交给 Codex 或其他剪辑流程。
- 可用 PyInstaller 打包为普通 Windows 用户可运行的软件文件夹。

## 下载与使用

推荐普通用户从 GitHub Releases 下载 `SelfMediaRecorder-windows.zip`。

解压后运行：

```text
SelfMediaRecorder/SelfMediaRecorder.exe
```

注意：请保留整个 `SelfMediaRecorder` 文件夹，不要只复制单个 exe。FFmpeg 和依赖文件会随程序放在同一目录。

## 源码运行

环境要求：

- Windows 10 / 11
- Python 3.11+
- FFmpeg 和 ffprobe 已加入 PATH

安装依赖并启动：

```powershell
cd .\desktop-recorder
python -m pip install -r .\requirements.txt
python .\recorder.py
```

## 打包 Windows 软件

开发者可在仓库根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop-recorder\build-windows.ps1
```

打包结果：

```text
dist/SelfMediaRecorder/
```

发布给普通用户时，压缩整个 `dist/SelfMediaRecorder/` 文件夹。

## 系统声音说明

系统声音录制依赖 Windows 可用的回采输入设备，例如：

- 立体声混音
- Stereo Mix
- What U Hear
- 虚拟声卡 / CABLE Output

如果电脑没有这些设备，软件仍可录屏、录摄像头和录麦克风，但系统声音无法混入最终视频。不同声卡驱动对系统回采支持不同，这是 Windows 设备层限制。

## 隐私说明

本软件默认只在本机录制和处理素材，不上传录屏、摄像头、麦克风或系统声音到云端。生成的视频默认保存在：

```text
%USERPROFILE%\Videos\自媒体录屏工具\
```

## 项目结构

```text
desktop-recorder/
  recorder.py                  主程序
  build-windows.ps1            Windows 打包脚本
  install-desktop-shortcut.ps1 桌面快捷方式安装脚本
  requirements.txt             运行依赖
  requirements-dev.txt         打包依赖
docs/
  screenshots/                 截图资源
```

## 许可证

MIT License. See [LICENSE](LICENSE).
