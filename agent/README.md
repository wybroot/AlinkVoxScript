# 本地采集 Agent

采集机安装 Python 3.11 和带 ALSA（Linux）或 DirectShow（Windows）输入支持的 FFmpeg，并将 ffmpeg 加入 PATH。脚本首次运行在本目录建立 .venv，按 requirements.lock 安装依赖。离线现场请预先运行一次设备枚举。

1. 连接调音台，在 agent 目录执行 `./run_agent.sh --list-devices`，Windows 使用 `run_agent.bat --list-devices`。记下输入编号。换设备后重新枚举。
2. 主持人在「新建实时转写」的「输入设备」选择「本地采集 Agent」，开始后页面提供服务器地址、会话 ID 和采集令牌。使用采集机可访问的地址，跨机器时不要填 localhost。令牌只在当前页临时展示，接入或刷新后隐藏。丢失时由主持人确认重置，旧令牌立即失效，原连接断开。
3. 执行 `./run_agent.sh --server https://会议服务器 --session 会话UUID --device 0`，Windows 替换为 `run_agent.bat`，在隐藏提示中输入令牌。也可用 VOX_SERVER、VOX_CAPTURE_TOKEN。支持 --token，但命令行可能留历史记录。
4. 主持台核对连接状态、计时和字幕；结束时点击「结束会话」等待归档。Ctrl+C 只断开本机，不替代服务端停止。令牌轮换后需用新令牌重启采集。

每包 100 ms，16 kHz 单声道 s16le。断线时仅保留最近 2 秒未发送音频，无服务端逐包确认；长断线可能形成缺口。默认宽限 30 秒，修改后台设置后用 --grace 秒数保持一致。超时、令牌失效或采集冲突时退出。

在已安装依赖的环境运行 `python test_capture.py` 验证输入解析、重连、拒绝、缓冲与超时。现场记录设备与系统版本、短时断线情况、录音回放和文字是否一致。测试报告见 [M4-11](../docs/reports/m4-11.md)。
