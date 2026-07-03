# 自媒体桌面录屏工具

一个面向 Windows 桌面端的录屏工作台，适合录教程、口播、软件演示和后续交给 Codex 剪辑。

## 当前能力

- 全屏录制。
- 指定窗口录制。
- 区域录制：拖动选择浏览器主体、软件局部或屏幕任意区域，避开任务栏、浏览器标签栏等不想展示的部分。
- 选中窗口后显示实时截图预览，避免录错窗口。
- 摄像头默认关闭，可一键开启或关闭；开启后会自动合成到最终视频里。
- 摄像头画中画支持在预览画面里直接拖动位置，拖右下角或使用预览区滑杆调整大小，也可以一键快速归位到四角。
- 麦克风默认开启，可一键开启或关闭，界面实时显示麦克风电平。
- 麦克风在最终合成时会做人声增强、动态归一化、响度标准化和限幅，解决录出来声音偏小的问题。
- 如果电脑有 `立体声混音` / `Stereo Mix` / 虚拟声卡，会显示系统声音电平，并通过系统声音增强合成进最终视频。
- 开始录制后显示红色脉冲状态点和计时器。
- 正式录制前会显示 3-2-1 倒计时，倒计时结束才开始写入视频。
- 录制中窗口标题会显示 `REC`，任务栏图标会切换为红色录制状态图标，最小化后也能看出正在录制。
- 开始录制和停止录制都会播放提示音。
- 最小化录制时，任务栏标题会显示 `REC` 和计时。
- 点击停止后计时器会立即冻结，后台自动生成一个 `项目名.mp4` 最终视频，播放提示音，并打开刚刚生成的素材文件夹。
- 生成后可以一键复制最终视频完整路径，方便粘贴给 Codex。
- 如果最终视频合成失败，会保留 `manifest.json`、`codex_edit_prompt.md`、原始素材和日志，方便排查问题。

## 直接使用

如果已经创建桌面快捷方式，直接双击桌面的“自媒体录屏工具”。

如果快捷方式丢了，运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop-recorder\install-desktop-shortcut.ps1
```

也可以双击：

```text
desktop-recorder/install-desktop-shortcut.bat
```

## 源码模式启动

第一次运行先安装依赖：

```powershell
cd .\desktop-recorder
python -m pip install -r .\requirements.txt
```

然后启动：

```powershell
python .\recorder.py
```

或者：

```powershell
powershell -ExecutionPolicy Bypass -File .\start-recorder.ps1
```

源码模式要求电脑已安装 FFmpeg，并且 `ffmpeg` / `ffprobe` 在 PATH 中。

## 打包给普通 Windows 用户

在开发电脑上运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop-recorder\build-windows.ps1
```

打包结果会生成在：

```text
dist/SelfMediaRecorder/
```

发布给用户时，发送整个 `SelfMediaRecorder` 文件夹，不要只发送单个 exe。

## 输出位置

默认输出到：

```text
%USERPROFILE%\Videos\自媒体录屏工具\
```

每次录制会生成独立文件夹。合成成功时，文件夹里只保留最终视频：

```text
项目名.mp4              最终视频，优先使用这个文件
```

如果最终视频合成失败，软件会临时保留原始素材和日志，方便排查问题。

## 给 Codex 剪辑时怎么说

```text
这是录屏工具生成的最终视频，请直接剪辑这个 mp4。
帮我剪成一条适合自媒体发布的视频。
```

## 系统声音限制

系统声音不是所有 Windows 电脑都能直接回采。需要电脑有 `立体声混音`、`Stereo Mix`、`What U Hear` 或虚拟声卡输入。

如果没有这些设备，软件仍然能录屏、录摄像头、录麦克风，只是系统声音电平和 `system_audio.wav` 不可用。

如果系统声音录出来偏小，可以在“摄像头与声音”里把“系统声音增强”调到 6-8；默认值是 5。
